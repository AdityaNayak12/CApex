"""HTTP client for the connector endpoints of the ledger server (standard library only)."""

from __future__ import annotations

import http.client
import json
import os
import random
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from typing import Any, Callable, Dict, List, Optional, Tuple, TypeVar

from . import __version__
from .auth import redact

T = TypeVar("T")

_ERROR_BODY_LIMIT = 64 * 1024
_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
# 403 codes that re-pairing (a fresh token) fixes; everything else 4xx is about the data.
_AUTH_403_CODES = {"token_owner_invalid", "scope_missing"}


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message

    def __str__(self) -> str:
        return self.message


class AuthError(ApiError):
    """401, or a 403 that only a new token fixes. Pair the connector again."""


class PermanentApiError(ApiError):
    """Other 4xx: retrying the same request can never succeed."""


class TransientApiError(ApiError):
    """5xx, 429, network failure or timeout: worth retrying later."""

    def __init__(self, status: int, code: str, message: str, retry_after: Optional[float] = None):
        super().__init__(status, code, message)
        self.retry_after = retry_after


def retry(fn: Callable[[], T], max_retries: int, base: float = 1.0, cap: float = 60.0,
          sleep: Callable[[float], None] = time.sleep, rand: Callable[[], float] = random.random,
          on_retry: Optional[Callable[[int, float, ApiError], None]] = None,
          should_stop: Optional[Callable[[], bool]] = None) -> T:
    """Call fn, retrying only TransientApiError.

    Delay is the server's Retry-After (clamped to cap) or full jitter:
    rand() * min(cap, base * 2 ** attempt).

    should_stop (e.g. a Cancel flag) is checked before and after each backoff sleep; once it is
    true the last TransientApiError is raised instead of trying again.
    """
    attempt = 0
    while True:
        try:
            return fn()
        except TransientApiError as exc:
            if attempt >= max_retries or (should_stop is not None and should_stop()):
                raise
            if exc.retry_after is not None:
                delay = min(float(exc.retry_after), cap)
            else:
                delay = rand() * min(cap, base * (2 ** attempt))
            attempt += 1
            if on_retry is not None:
                on_retry(attempt, delay, exc)
            sleep(delay)
            if should_stop is not None and should_stop():
                raise


class _MultipartBody:
    """Streams: head bytes, then the file from disk, then the closing boundary."""

    def __init__(self, fields: List[Tuple[str, str]], file_field: str, filename: str,
                 file_path: str, content_type: str):
        self.boundary = uuid.uuid4().hex
        pieces = []
        for name, value in fields:
            pieces.append(
                '--{b}\r\nContent-Disposition: form-data; name="{n}"\r\n\r\n{v}\r\n'.format(
                    b=self.boundary, n=name, v=value))
        pieces.append(
            '--{b}\r\nContent-Disposition: form-data; name="{n}"; filename="{f}"\r\n'
            "Content-Type: {c}\r\n\r\n".format(b=self.boundary, n=file_field, f=filename, c=content_type))
        self._head = "".join(pieces).encode("utf-8")
        self._tail = "\r\n--{}--\r\n".format(self.boundary).encode("utf-8")
        self._file = open(file_path, "rb")
        self.length = len(self._head) + os.path.getsize(file_path) + len(self._tail)
        self._stage = 0
        self._pos = 0

    @property
    def content_type(self) -> str:
        return "multipart/form-data; boundary={}".format(self.boundary)

    def read(self, size: int = -1) -> bytes:
        if size is None or size < 0:
            size = self.length
        out = []
        remaining = size
        while remaining > 0 and self._stage < 3:
            if self._stage == 1:
                chunk = self._file.read(remaining)
                if not chunk:
                    self._stage, self._pos = 2, 0
                    continue
            else:
                data = self._head if self._stage == 0 else self._tail
                chunk = data[self._pos:self._pos + remaining]
                self._pos += len(chunk)
                if self._pos >= len(data):
                    self._stage, self._pos = self._stage + 1, 0
            out.append(chunk)
            remaining -= len(chunk)
        return b"".join(out)

    def close(self) -> None:
        self._file.close()


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Never follow redirects: the token must only ever go to the URL the user configured."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None  # urllib then raises the 3xx as an HTTPError, which _from_http reports


# The server parses and imports before it answers; the last part of a large export can take minutes.
UPLOAD_TIMEOUT_S = 900.0
REPORT_TIMEOUT_S = 15.0


class ApiClient:
    def __init__(self, base_url: str, token: str, timeout_s: float = 60.0,
                 user_agent: Optional[str] = None):
        self.base_url = base_url.rstrip("/")
        self._token = token
        self.timeout_s = timeout_s
        self.user_agent = user_agent or "TallyConnector/{}".format(__version__)
        host = (urllib.parse.urlsplit(self.base_url).hostname or "").lower()
        if host in _LOCAL_HOSTS:  # never send localhost traffic through a system proxy
            self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)
        else:
            self._opener = urllib.request.build_opener(_NoRedirect)

    def __repr__(self) -> str:
        return "ApiClient(base_url={!r})".format(self.base_url)

    # --- endpoints ---

    def whoami(self) -> Dict[str, Any]:
        return self._json("GET", "/connector/whoami")

    def entities(self) -> List[Dict[str, Any]]:
        return self._json("GET", "/connector/entities")

    def bind_company(self, entity_id: int, guid: str, name: str, rebind: bool = False) -> Dict[str, Any]:
        path = "/connector/entities/{}/bind-company".format(int(entity_id))
        if rebind:
            path += "?rebind=true"
        body = json.dumps({"company_guid": guid, "company_name": name}).encode("utf-8")
        return self._json("POST", path, body=body, content_type="application/json")

    def upload(self, gz_path: str, metadata: Dict[str, Any]) -> Dict[str, Any]:
        key = str(metadata.get("idempotency_key", "upload"))
        body = _MultipartBody([("metadata", json.dumps(metadata))], "file", "{}.xml.gz".format(key),
                              gz_path, "application/gzip")
        try:
            return self._json("POST", "/connector/uploads", body=body, content_type=body.content_type,
                              content_length=body.length, timeout_s=max(self.timeout_s, UPLOAD_TIMEOUT_S))
        finally:
            body.close()

    def import_job(self, job_id: str) -> Dict[str, Any]:
        """The server's import of a sync set, started by its last part (connector 0.4)."""
        return self._json("GET", "/connector/jobs/{}".format(urllib.parse.quote(str(job_id), safe="")))

    def start_sync(self, entity_id: int, period_start: str, period_end: str) -> Dict[str, Any]:
        """Announce a sync. The reply holds its id and web_url, the page that shows it."""
        body = json.dumps({"entity_id": entity_id, "period_start": period_start, "period_end": period_end})
        return self._json("POST", "/connector/syncs", body=body.encode("utf-8"), content_type="application/json")

    def report_sync(self, sync_id: str, state: Dict[str, Any]) -> None:
        self._json("PUT", "/connector/syncs/{}".format(urllib.parse.quote(str(sync_id), safe="")),
                   body=json.dumps(state).encode("utf-8"), content_type="application/json",
                   timeout_s=min(self.timeout_s, REPORT_TIMEOUT_S))

    # --- plumbing ---

    def _json(self, method: str, path: str, body: Any = None, content_type: Optional[str] = None,
              content_length: Optional[int] = None, timeout_s: Optional[float] = None) -> Any:
        headers = {
            "Authorization": "Bearer {}".format(self._token),
            "Accept": "application/json",
            "User-Agent": self.user_agent,
        }
        if body is not None:
            headers["Content-Type"] = content_type or "application/octet-stream"
            headers["Content-Length"] = str(content_length if content_length is not None else len(body))
        request = urllib.request.Request(self.base_url + path, data=body, headers=headers, method=method)
        try:
            with self._opener.open(request, timeout=timeout_s or self.timeout_s) as resp:
                raw = resp.read()
        except urllib.error.HTTPError as exc:
            raise self._from_http(exc) from None
        except (urllib.error.URLError, OSError, http.client.HTTPException) as exc:
            reason = getattr(exc, "reason", exc)
            raise TransientApiError(
                0, "network_error",
                "Cannot reach the server ({}).".format(type(reason).__name__)) from None
        if not raw:  # 204
            return None
        try:
            return json.loads(raw.decode("utf-8"))
        except ValueError:
            raise TransientApiError(200, "bad_response", "Server sent a reply that is not JSON.") from None

    def _from_http(self, exc: urllib.error.HTTPError) -> ApiError:
        status = exc.code
        code, message = "http_{}".format(status), "Server answered HTTP {}.".format(status)
        try:
            payload = json.loads(exc.read(_ERROR_BODY_LIMIT).decode("utf-8", "replace"))
        except (ValueError, OSError, http.client.HTTPException):
            payload = None
        detail = payload.get("detail") if isinstance(payload, dict) else None
        if isinstance(detail, dict):
            code = str(detail.get("code") or code)
            message = str(detail.get("message") or message)
        elif isinstance(detail, str) and detail:
            message = detail
        elif isinstance(detail, list) and detail:
            message = "Server rejected the request as malformed."
        message = redact(message, self._token)[:500]
        if 300 <= status < 400:
            return PermanentApiError(
                status, "redirect_refused",
                "The server redirected the request (HTTP {}). Redirects are refused so the token is never "
                "sent elsewhere. Check the server URL in the connector settings.".format(status))
        if status == 401 or (status == 403 and code in _AUTH_403_CODES):
            return AuthError(status, code, message)
        if status == 429 or status >= 500:
            return TransientApiError(status, code, message, retry_after=_retry_after(exc))
        return PermanentApiError(status, code, message)


def _retry_after(exc: urllib.error.HTTPError) -> Optional[float]:
    value = exc.headers.get("Retry-After") if exc.headers is not None else None
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        return None  # HTTP-date form: fall back to jitter
