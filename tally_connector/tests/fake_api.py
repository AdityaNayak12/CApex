"""In-process fake of the ledger server's /connector endpoints."""

from __future__ import annotations

import email
import email.policy
import gzip
import hashlib
import http.server
import json
import threading
from typing import Any, Dict, List, Optional

TOKEN_INVALID = {"detail": {"code": "token_invalid",
                            "message": "Connector token is invalid or revoked. Pair the connector again."}}


class FakeApi:
    """Behaviours are queued in `script`; each upload pops one entry.

    Entries: ("status", code, body_dict, headers_dict), ("drop_before",) closes the socket after
    reading part of the body, ("drop_after",) stores the batch then closes without replying.

    The last part of a set starts an import job, as on the server for connector 0.4. Each poll of a job pops one
    entry of `job_script` (a job body without its id); with none left the job has succeeded.
    """

    def __init__(self, token: str = "tcn_" + "a" * 43):
        self.token = token
        self.entities: List[Dict[str, Any]] = [
            {"id": 1, "name": "Synthetic Traders", "tally_company_guid": None, "tally_company_name": None}]
        self.batches: Dict[str, Dict[str, Any]] = {}  # idempotency_key -> {id, entity_id, xml, metadata}
        self.requests: List[Dict[str, Any]] = []
        self.script: List[tuple] = []
        self.jobs: Dict[str, Dict[str, Any]] = {}  # job id -> the reply the import ends with
        self.job_script: List[Dict[str, Any]] = []
        self.org_name = "Test Firm"
        self.web_url: Optional[str] = "https://app.example.test/app/import?sync=1"
        self.reports: List[Dict[str, Any]] = []  # each PUT /connector/syncs/{id} body
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _read_body(self) -> bytes:
                return self.rfile.read(int(self.headers.get("Content-Length") or 0))

            def _send(self, status: int, body: Any, headers: Optional[Dict[str, str]] = None) -> None:
                payload = json.dumps(body).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                for key, value in (headers or {}).items():
                    self.send_header(key, value)
                self.end_headers()
                self.wfile.write(payload)

            def _authorized(self) -> bool:
                outer.requests.append({"method": self.command, "path": self.path,
                                       "authorization": self.headers.get("Authorization"),
                                       "user_agent": self.headers.get("User-Agent")})
                if self.headers.get("Authorization") != "Bearer " + outer.token:
                    self._send(401, TOKEN_INVALID)
                    return False
                return True

            def do_GET(self):
                if not self._authorized():
                    return
                if self.path == "/connector/whoami":
                    self._send(200, {"organization_id": 1, "organization_name": outer.org_name,
                                     "token_name": "Office PC", "token_prefix": outer.token[4:12],
                                     "scopes": "ingest", "min_connector_version": "0.1.0"})
                elif self.path == "/connector/entities":
                    self._send(200, outer.entities)
                elif self.path.startswith("/connector/jobs/") and self.path[len("/connector/jobs/"):] in outer.jobs:
                    job_id = self.path[len("/connector/jobs/"):]
                    body = outer.job_script.pop(0) if outer.job_script else {
                        "status": "succeeded", "result": outer.jobs[job_id], "error": None}
                    self._send(200, dict(body, job_id=job_id))
                else:
                    self._send(404, {"detail": "Not Found"})

            def do_POST(self):
                if not self._authorized():
                    return
                if self.path.startswith("/connector/entities/") and "/bind-company" in self.path:
                    self._bind()
                elif self.path == "/connector/uploads":
                    self._upload()
                elif self.path == "/connector/syncs":
                    outer.requests[-1]["json"] = json.loads(self._read_body())
                    self._send(201, {"id": "sync-1", "web_url": outer.web_url})
                else:
                    self._send(404, {"detail": "Not Found"})

            def do_PUT(self):
                if not self._authorized():
                    return
                body = json.loads(self._read_body())
                if self.path != "/connector/syncs/sync-1":
                    self._send(404, {"detail": "Not Found"})
                    return
                outer.reports.append(body)
                self.send_response(204)
                self.end_headers()

            def _bind(self):
                body = json.loads(self._read_body())
                entity_id = int(self.path.split("/")[3])
                outer.requests[-1]["json"] = body
                outer.requests[-1]["query"] = self.path.partition("?")[2]
                entity = next((e for e in outer.entities if e["id"] == entity_id), None)
                if entity is None:
                    self._send(404, {"detail": {"code": "not_found", "message": "Entity not found."}})
                    return
                rebind = "rebind=true" in self.path
                if entity["tally_company_guid"] and entity["tally_company_guid"] != body["company_guid"] and not rebind:
                    self._send(409, {"detail": {"code": "entity_bound_to_other_company",
                                                "message": "Entity is bound to another company."}})
                    return
                entity["tally_company_guid"] = body["company_guid"]
                entity["tally_company_name"] = body["company_name"]
                self._send(200, entity)

            def _upload(self):
                record = outer.requests[-1]
                step = outer.script.pop(0) if outer.script else None
                if step and step[0] == "drop_before":
                    self.rfile.read(min(1024, int(self.headers.get("Content-Length") or 0)))
                    self.close_connection = True
                    self.connection.close()
                    return
                raw = self._read_body()
                record["content_type"] = self.headers.get("Content-Type")
                record["content_length"] = int(self.headers.get("Content-Length") or 0)
                record["body_length"] = len(raw)
                if step and step[0] == "status":
                    self._send(step[1], step[2], step[3] if len(step) > 3 else None)
                    return
                fields = parse_multipart(self.headers.get("Content-Type", ""), raw)
                record["fields"] = fields
                metadata = json.loads(fields["metadata"]["data"])
                xml = gzip.decompress(fields["file"]["data"])
                key = metadata["idempotency_key"]
                if hashlib.sha256(xml).hexdigest() != key:
                    self._send(422, {"detail": {"code": "idempotency_mismatch", "message": "Key does not match file."}})
                    return
                replay = key in outer.batches
                if not replay:
                    outer.batches[key] = {"id": len(outer.batches) + 1, "xml": xml, "metadata": metadata}
                batch = outer.batches[key]
                if step and step[0] == "drop_after":
                    self.close_connection = True
                    self.connection.close()
                    return
                if metadata.get("part_count", 1) > 1:  # like the server: import only once every part is here
                    got = {b["metadata"]["part_index"] for b in outer.batches.values()
                           if b["metadata"].get("upload_id") == metadata["upload_id"]}
                    if len(got) < metadata["part_count"]:
                        self._send(200, {"import_batch_id": None, "entity_id": metadata.get("entity_id") or 1,
                                         "idempotent_replay": False, "ledgers": 0, "vouchers": 0,
                                         "parts_received": len(got), "part_count": metadata["part_count"],
                                         "message": "part received"})
                        return
                    reply = {"import_batch_id": batch["id"], "entity_id": metadata.get("entity_id") or 1,
                             "idempotent_replay": replay, "ledgers": 5, "vouchers": 7, "message": "ok"}
                    job_id = "job-{}".format(len(outer.jobs) + 1)
                    outer.jobs[job_id] = reply
                    self._send(202, {"job_id": job_id, "status": "queued", "status_url": "/connector/jobs/" + job_id})
                    return
                self._send(200, {"import_batch_id": batch["id"], "entity_id": metadata.get("entity_id") or 1,
                                 "idempotent_replay": replay, "ledgers": 5, "vouchers": 7,
                                 "message": "ok"})

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.url = "http://127.0.0.1:{}".format(self.port)
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        self.thread.start()

    def uploads(self) -> List[Dict[str, Any]]:
        return [r for r in self.requests if r["path"] == "/connector/uploads"]

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()


def parse_multipart(content_type: str, body: bytes) -> Dict[str, Dict[str, Any]]:
    """Parse multipart/form-data with the email package (no cgi, removed in 3.13)."""
    message = email.message_from_bytes(
        b"Content-Type: " + content_type.encode("ascii") + b"\r\nMIME-Version: 1.0\r\n\r\n" + body,
        policy=email.policy.HTTP)
    fields: Dict[str, Dict[str, Any]] = {}
    for part in message.iter_parts():
        name = part.get_param("name", header="content-disposition")
        raw = part.get_payload(decode=True)
        fields[name] = {"data": raw, "filename": part.get_filename(), "content_type": part.get_content_type()}
    return fields
