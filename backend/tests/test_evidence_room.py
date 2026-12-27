import email.message
import io
import uuid
from pathlib import Path

import pytest
from fastapi import UploadFile
from sqlalchemy import select

from app.audit.evidence import (
    EvidenceRequest,
    EvidenceVersion,
    cleanup_evidence_version,
    store_evidence_version,
    transition_request,
)
from app.audit.planning import EngagementMember
from app.auth.security import create_access_token
from app.db.models import AuditActivity, User
from app.main import app
from conftest import TestingSessionLocal, sign_up
from fastapi.testclient import TestClient


client = TestClient(app)


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    monkeypatch.setenv("SECRET_KEY", "test-secret-key-for-evidence-tests")
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "test-google-client-id.apps.googleusercontent.com")
    monkeypatch.setenv("EVIDENCE_STORAGE_ROOT", str(tmp_path))


def _register(role: str = "preparer") -> dict[str, str]:
    response = sign_up(client, {
            "organization_name": f"Firm {uuid.uuid4().hex}",
            "email": f"{uuid.uuid4().hex}@example.com",
            "password": "Password123!",
        },
    )
    assert response.status_code == 200, response.text
    headers = {"Authorization": f"Bearer {response.json()['access_token']}"}
    if role != "preparer":
        with TestingSessionLocal() as db:
            user = db.scalar(select(User).where(User.email == response.json()["email"]))
            user.role = role
            db.commit()
    return headers


def _engagement(headers: dict[str, str]) -> int:
    entity = client.post(
        "/entities",
        headers=headers,
        json={"name": "Evidence Client", "materiality_threshold": "1000.00"},
    )
    assert entity.status_code == 201, entity.text
    engagement = client.post(
        "/engagements",
        headers=headers,
        json={
            "entity_id": entity.json()["id"],
            "name": "FY25 evidence engagement",
            "period_start": "2025-04-01",
            "period_end": "2026-03-31",
        },
    )
    assert engagement.status_code == 201, engagement.text
    return engagement.json()["id"]


def test_rejected_request_must_be_resubmitted_before_review():
    request_record = EvidenceRequest(status="rejected", evidence_file_id=7, rejected_version_id=11)
    with pytest.raises(ValueError):
        transition_request(request_record, "under_review")
    assert transition_request(request_record, "resubmitted").status == "resubmitted"
    with pytest.raises(ValueError):
        transition_request(request_record, "under_review")
    assert transition_request(request_record, "under_review", newer_version_attached=True).status == "under_review"


def test_store_evidence_version_uses_uuid_key_and_hashes_content(tmp_path, monkeypatch):
    monkeypatch.setenv("EVIDENCE_STORAGE_ROOT", str(tmp_path))
    upload = UploadFile(filename="../bank statement.pdf", file=io.BytesIO(b"%PDF-1.7 evidence"), headers={"content-type": "application/pdf"})
    version = store_evidence_version(upload, organization_id=7, engagement_id=11, uploader_id=3)
    assert version.storage_key != "../bank statement.pdf"
    assert Path(version.storage_path).read_bytes() == b"%PDF-1.7 evidence"
    assert "/" not in version.storage_key
    assert version.content_sha256 == "9e8c0ceac32564d501b881dee18a9324aa8ab6c2b4d47c777f3d5ecdd0b18952"


def test_cleanup_removes_a_stored_version_that_was_not_committed(tmp_path, monkeypatch):
    monkeypatch.setenv("EVIDENCE_STORAGE_ROOT", str(tmp_path))
    upload = UploadFile(filename="statement.pdf", file=io.BytesIO(b"%PDF-1.7 evidence"), headers={"content-type": "application/pdf"})
    version = store_evidence_version(upload, organization_id=7, engagement_id=11, uploader_id=3)
    assert Path(version.storage_path).is_file()
    cleanup_evidence_version(version)
    assert not Path(version.storage_path).exists()
    cleanup_evidence_version(None)  # nothing stored, nothing to do


def test_upload_list_and_download_do_not_expose_storage_path():
    headers = _register()
    engagement_id = _engagement(headers)
    response = client.post(
        f"/engagements/{engagement_id}/evidence/files",
        headers=headers,
        files={"file": ("invoice.pdf", b"%PDF-1.7 evidence", "application/pdf")},
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert "storage_key" not in body
    assert "storage_path" not in body
    listed = client.get(f"/engagements/{engagement_id}/evidence", headers=headers)
    assert listed.status_code == 200, listed.text
    assert listed.json()["files"][0]["versions"][0]["content_sha256"]
    downloaded = client.get(body["download_url"], headers=headers)
    assert downloaded.status_code == 200
    assert downloaded.content == b"%PDF-1.7 evidence"
    assert "storage_key" not in downloaded.text


def test_request_cannot_enter_uploaded_review_or_accepted_without_a_version():
    headers = _register()
    engagement_id = _engagement(headers)
    created = client.post(
        f"/engagements/{engagement_id}/evidence/requests",
        headers=headers,
        json={"title": "Signed confirmation"},
    )
    request_id = created.json()["id"]
    for target in ("uploaded", "under_review", "accepted"):
        response = client.post(
            f"/engagements/{engagement_id}/evidence/requests/{request_id}/transition",
            headers=headers,
            json={"status": target},
        )
        assert response.status_code == 409, response.text


def test_upload_rejects_oversized_body_with_413(monkeypatch):
    monkeypatch.setenv("EVIDENCE_MAX_BYTES", "3")
    headers = _register()
    engagement_id = _engagement(headers)
    response = client.post(
        f"/engagements/{engagement_id}/evidence/files",
        headers=headers,
        files={"file": ("too-large.csv", b"1234", "text/csv")},
    )
    assert response.status_code == 413, response.text


def test_second_version_preserves_lineage_hash_and_immutable_rows():
    headers = _register()
    engagement_id = _engagement(headers)
    first = client.post(
        f"/engagements/{engagement_id}/evidence/files",
        headers=headers,
        files={"file": ("trial.csv", b"a,b\n1,2", "text/csv")},
    )
    assert first.status_code == 201, first.text
    file_id = first.json()["id"]
    second = client.post(
        f"/engagements/{engagement_id}/evidence/files/{file_id}/versions",
        headers=headers,
        files={"file": ("trial.csv", b"a,b\n2,3", "text/csv")},
    )
    assert second.status_code == 201, second.text
    versions = second.json()["versions"]
    assert [version["version_number"] for version in versions] == [1, 2]
    assert versions[0]["content_sha256"] != versions[1]["content_sha256"]
    with TestingSessionLocal() as db:
        row = db.get(EvidenceVersion, versions[0]["id"])
        row.original_filename = "tampered.csv"
        with pytest.raises(ValueError, match="immutable"):
            db.commit()


def test_evidence_text_fields_reject_whitespace_and_links_are_typed():
    headers = _register()
    engagement_id = _engagement(headers)
    blank_folder = client.post(f"/engagements/{engagement_id}/evidence/folders", headers=headers, json={"name": "   "})
    blank_request = client.post(f"/engagements/{engagement_id}/evidence/requests", headers=headers, json={"title": "\t"})
    assert blank_folder.status_code == 422
    assert blank_request.status_code == 422
    upload = client.post(
        f"/engagements/{engagement_id}/evidence/files",
        headers=headers,
        files={"file": ("note.pdf", b"%PDF-1.7 note", "application/pdf")},
    )
    file_id = upload.json()["id"]
    blank_comment = client.post(f"/engagements/{engagement_id}/evidence/files/{file_id}/comments", headers=headers, json={"body": "  "})
    invalid_link = client.post(f"/engagements/{engagement_id}/evidence/files/{file_id}/links", headers=headers, json={"target_type": "not-supported", "target_id": 1})
    assert blank_comment.status_code == 422
    assert invalid_link.status_code == 422


def test_upload_rejects_traversal_size_and_type():
    headers = _register()
    engagement_id = _engagement(headers)
    bad_type = client.post(
        f"/engagements/{engagement_id}/evidence/files",
        headers=headers,
        files={"file": ("evil.exe", b"x", "application/octet-stream")},
    )
    assert bad_type.status_code == 415
    traversal = client.post(
        f"/engagements/{engagement_id}/evidence/files",
        headers=headers,
        files={"file": ("../../secret.pdf", b"%PDF-1.7 traversal", "application/pdf")},
    )
    assert traversal.status_code == 201
    assert "secret.pdf" in traversal.json()["versions"][0]["original_filename"]


def test_upload_rejects_pdf_with_invalid_magic_signature():
    headers = _register()
    engagement_id = _engagement(headers)
    response = client.post(
        f"/engagements/{engagement_id}/evidence/files",
        headers=headers,
        files={"file": ("invalid.pdf", b"not-a-pdf", "application/pdf")},
    )
    assert response.status_code == 415
    assert "signature" in response.json()["detail"].lower()


def test_foreign_engagement_and_file_access_is_hidden():
    owner = _register()
    engagement_id = _engagement(owner)
    upload = client.post(
        f"/engagements/{engagement_id}/evidence/files",
        headers=owner,
        files={"file": ("invoice.csv", b"a,b\n1,2", "text/csv")},
    )
    assert upload.status_code == 201, upload.text
    foreign = _register()
    assert client.get(f"/engagements/{engagement_id}/evidence", headers=foreign).status_code == 404
    assert client.get(upload.json()["download_url"], headers=foreign).status_code == 404


def test_request_lifecycle_and_activity_records():
    headers = _register()
    engagement_id = _engagement(headers)
    created = client.post(
        f"/engagements/{engagement_id}/evidence/requests",
        headers=headers,
        json={"title": "Bank confirmation", "due_date": "2026-04-30"},
    )
    assert created.status_code == 201, created.text
    request_id = created.json()["id"]
    assert created.json()["status"] == "requested"
    upload = client.post(
        f"/engagements/{engagement_id}/evidence/requests/{request_id}/upload",
        headers=headers,
        files={"file": ("confirmation.pdf", b"%PDF-1.7", "application/pdf")},
    )
    assert upload.status_code == 201, upload.text
    assert client.post(f"/engagements/{engagement_id}/evidence/requests/{request_id}/transition", headers=headers, json={"status": "under_review"}).status_code == 200
    assert client.post(f"/engagements/{engagement_id}/evidence/requests/{request_id}/transition", headers=headers, json={"status": "accepted"}).status_code == 200
    with TestingSessionLocal() as db:
        actions = db.scalars(select(AuditActivity).where(AuditActivity.engagement_id == engagement_id)).all()
        assert any(action.action == "evidence.request_transition" for action in actions)


def test_rejection_records_version_and_resubmission_requires_new_version():
    headers = _register()
    engagement_id = _engagement(headers)
    created = client.post(
        f"/engagements/{engagement_id}/evidence/requests",
        headers=headers,
        json={"title": "Signed confirmation"},
    )
    assert created.status_code == 201, created.text
    request_id = created.json()["id"]
    first_upload = client.post(
        f"/engagements/{engagement_id}/evidence/requests/{request_id}/upload",
        headers=headers,
        files={"file": ("confirmation.pdf", b"%PDF-1.7 first", "application/pdf")},
    )
    assert first_upload.status_code == 201, first_upload.text
    file_id = first_upload.json()["id"]
    assert client.post(
        f"/engagements/{engagement_id}/evidence/requests/{request_id}/transition",
        headers=headers,
        json={"status": "under_review"},
    ).status_code == 200
    rejected = client.post(
        f"/engagements/{engagement_id}/evidence/requests/{request_id}/transition",
        headers=headers,
        json={"status": "rejected", "note": "Replace the signed page"},
    )
    assert rejected.status_code == 200, rejected.text
    rejected_version_id = rejected.json()["rejected_version_id"]
    assert rejected_version_id == first_upload.json()["versions"][0]["id"]
    assert client.post(
        f"/engagements/{engagement_id}/evidence/requests/{request_id}/transition",
        headers=headers,
        json={"status": "resubmitted"},
    ).status_code == 200
    assert client.post(
        f"/engagements/{engagement_id}/evidence/requests/{request_id}/transition",
        headers=headers,
        json={"status": "under_review"},
    ).status_code == 409
    second_upload = client.post(
        f"/engagements/{engagement_id}/evidence/files/{file_id}/versions",
        headers=headers,
        files={"file": ("confirmation.pdf", b"%PDF-1.7 second", "application/pdf")},
    )
    assert second_upload.status_code == 201, second_upload.text
    reviewed = client.post(
        f"/engagements/{engagement_id}/evidence/requests/{request_id}/transition",
        headers=headers,
        json={"status": "under_review"},
    )
    assert reviewed.status_code == 200, reviewed.text
    assert reviewed.json()["rejected_version_id"] == rejected_version_id


def test_download_keeps_a_non_ascii_filename():
    headers = _register()
    engagement_id = _engagement(headers)
    name = "बैंक statement – März.pdf"
    upload = client.post(
        f"/engagements/{engagement_id}/evidence/files",
        headers=headers,
        files={"file": (name, b"%PDF-1.7 evidence", "application/pdf")},
    )
    assert upload.status_code == 201, upload.text
    file_body = upload.json()
    for url in (file_body["download_url"], f"/engagements/{engagement_id}/evidence/versions/{file_body['versions'][0]['id']}/download"):
        downloaded = client.get(url, headers=headers)
        assert downloaded.status_code == 200
        disposition = downloaded.headers["content-disposition"]
        assert disposition.startswith("attachment;")
        assert "filename*=utf-8''" in disposition
        message = email.message.Message()
        message["content-disposition"] = disposition
        assert message.get_filename() == name


def test_download_quotes_in_filename_cannot_break_the_header():
    headers = _register()
    engagement_id = _engagement(headers)
    upload = client.post(
        f"/engagements/{engagement_id}/evidence/files",
        headers=headers,
        files={"file": ('a"; filename="evil.html.pdf', b"%PDF-1.7 evidence", "application/pdf")},
    )
    assert upload.status_code == 201, upload.text
    disposition = client.get(upload.json()["download_url"], headers=headers).headers["content-disposition"]
    message = email.message.Message()
    message["content-disposition"] = disposition
    assert message.get_filename() == upload.json()["versions"][0]["original_filename"]
    assert [key for key, _ in message.get_params(header="content-disposition")] == ["attachment", "filename"]  # one parameter: the quote cannot inject a second


def test_move_request_between_folders_and_delete_folder_keeps_contents():
    headers = _register()
    eid = _engagement(headers)
    base = f"/engagements/{eid}/evidence"
    a = client.post(f"{base}/folders", headers=headers, json={"name": "A"}).json()["id"]
    b = client.post(f"{base}/folders", headers=headers, json={"name": "B", "parent_id": a}).json()["id"]
    req = client.post(f"{base}/requests", headers=headers, json={"title": "Bank letter", "folder_id": a}).json()["id"]
    up = client.post(f"{base}/requests/{req}/upload", headers=headers, files={"file": ("n.pdf", b"%PDF-1.7 n", "application/pdf")})
    assert up.status_code == 201, up.text
    file_id = up.json()["id"]

    moved = client.patch(f"{base}/requests/{req}", headers=headers, json={"folder_id": b})
    assert moved.status_code == 200 and moved.json()["folder_id"] == b
    room = client.get(base, headers=headers).json()
    assert next(f for f in room["files"] if f["id"] == file_id)["folder_id"] == b
    assert client.patch(f"{base}/requests/{req}", headers=headers, json={"folder_id": 99999}).status_code == 404

    # deleting A removes subfolder B too; the request and its file survive at Root
    assert client.delete(f"{base}/folders/{a}", headers=headers).status_code == 204
    room = client.get(base, headers=headers).json()
    assert room["folders"] == []
    assert next(r for r in room["requests"] if r["id"] == req)["folder_id"] is None
    assert next(f for f in room["files"] if f["id"] == file_id)["folder_id"] is None
    assert client.delete(f"{base}/folders/{a}", headers=headers).status_code == 404


def test_remove_uploaded_file_only_before_review():
    headers = _register()
    eid = _engagement(headers)
    base = f"/engagements/{eid}/evidence"
    req = client.post(f"{base}/requests", headers=headers, json={"title": "Bank letter"}).json()["id"]
    assert client.delete(f"{base}/requests/{req}/file", headers=headers).status_code == 409  # nothing uploaded
    up = client.post(f"{base}/requests/{req}/upload", headers=headers, files={"file": ("n.pdf", b"%PDF-1.7 n", "application/pdf")})
    assert up.status_code == 201, up.text
    assert client.delete(f"{base}/requests/{req}/file", headers=headers).status_code == 204
    room = client.get(base, headers=headers).json()
    row = next(r for r in room["requests"] if r["id"] == req)
    assert row["status"] == "requested" and row["evidence_file_id"] is None
    assert room["files"] == []
    # can upload again, and once under review the file can no longer be removed
    assert client.post(f"{base}/requests/{req}/upload", headers=headers, files={"file": ("n2.pdf", b"%PDF-1.7 n2", "application/pdf")}).status_code == 201
    assert client.post(f"{base}/requests/{req}/transition", headers=headers, json={"status": "under_review"}).status_code == 200
    assert client.delete(f"{base}/requests/{req}/file", headers=headers).status_code == 409


def test_delete_request_only_without_uploaded_file():
    headers = _register()
    eid = _engagement(headers)
    base = f"/engagements/{eid}/evidence"
    req = client.post(f"{base}/requests", headers=headers, json={"title": "Wrong ask"}).json()["id"]
    client.post(f"{base}/requests/{req}/comments", headers=headers, json={"body": "note"})
    assert client.delete(f"{base}/requests/{req}", headers=headers).status_code == 204
    assert client.get(f"{base}/requests/{req}", headers=headers).status_code == 404
    assert client.delete(f"{base}/requests/{req}", headers=headers).status_code == 404

    kept = client.post(f"{base}/requests", headers=headers, json={"title": "Has file"}).json()["id"]
    client.post(f"{base}/requests/{kept}/upload", headers=headers, files={"file": ("n.pdf", b"%PDF-1.7 n", "application/pdf")})
    assert client.delete(f"{base}/requests/{kept}", headers=headers).status_code == 409
    assert client.delete(f"{base}/requests/{kept}/file", headers=headers).status_code == 204
    assert client.delete(f"{base}/requests/{kept}", headers=headers).status_code == 204


def _login(owner: dict, role: str, engagement: int | None = None) -> tuple[dict[str, str], User]:
    """Another login in the owner's firm, listed on the engagement as a client when one is given."""
    with TestingSessionLocal() as db:
        user = User(organization_id=db.get(User, owner["id"]).organization_id, email=f"{role}.{uuid.uuid4().hex[:8]}@example.com", hashed_password="x", role=role)
        db.add(user)
        db.flush()
        if engagement is not None:
            db.add(EngagementMember(engagement_id=engagement, user_id=user.id, role="client"))
        db.commit()
        db.refresh(user)
        db.expunge(user)
    return {"Authorization": f"Bearer {create_access_token(user.id, user.organization_id)}"}, user


def test_staff_get_the_firms_staff_and_this_engagements_clients_with_the_evidence_room():
    headers = _register()
    owner = client.get("/org/people", headers=headers).json()[0]
    engagement = _engagement(headers)
    preparer_headers, preparer = _login(owner, "preparer")
    _, client_user = _login(owner, "client", engagement)
    _login(owner, "client", _engagement(headers))  # another client, who could not open this room
    _register()  # another firm

    people = client.get(f"/engagements/{engagement}/evidence", headers=preparer_headers).json()["people"]
    assert {p["email"] for p in people} == {owner["email"], preparer.email, client_user.email}
    assert set(people[0]) == {"id", "email", "role", "is_active"}


def test_a_client_login_never_receives_staff_or_another_clients_people():
    headers = _register()
    owner = client.get("/org/people", headers=headers).json()[0]
    engagement = _engagement(headers)
    client_headers, client_user = _login(owner, "client", engagement)
    _, colleague = _login(owner, "client", engagement)
    # Staff stay hidden even when the engagement lists them under the client role.
    _, staff_member = _login(owner, "manager", engagement)
    _, other_client = _login(owner, "client", _engagement(headers))
    # Every place a staff id appears in the room.
    assigned = client.post(f"/engagements/{engagement}/evidence/requests", headers=headers, json={"title": "Bank letter", "assigned_to_user_id": staff_member.id}).json()
    assert client.post(f"/engagements/{engagement}/evidence/requests/{assigned['id']}/comments", headers=headers, json={"body": "Please send the signed copy"}).status_code == 201
    upload = client.post(f"/engagements/{engagement}/evidence/requests/{assigned['id']}/upload", headers=headers, files={"file": ("bank.pdf", b"%PDF-1.4 bank", "application/pdf")})
    assert upload.status_code == 201, upload.text

    response = client.get(f"/engagements/{engagement}/evidence", headers=client_headers)
    assert response.status_code == 200, response.text
    room = response.json()
    assert len(room["requests"]) == len(room["comments"]) == len(room["files"]) == 1
    assert {p["id"] for p in room["people"]} == {client_user.id, colleague.id}
    for hidden in (owner["email"], staff_member.email, other_client.email):
        assert hidden not in response.text
    assert client.get("/org/people", headers=client_headers).status_code == 403


def _pdf(name: str, body: str = "x") -> dict:
    return {"file": (name, f"%PDF-1.4 {body}".encode(), "application/pdf")}


def test_a_client_login_never_receives_the_firms_internal_files():
    headers = _register()
    owner = client.get("/org/people", headers=headers).json()[0]
    engagement = _engagement(headers)
    client_headers, _ = _login(owner, "client", engagement)
    base = f"/engagements/{engagement}/evidence"

    def request(title: str, draft: bool) -> int:
        return client.post(f"{base}/requests", headers=headers, json={"title": title, "draft": draft}).json()["id"]

    def upload(path: str, name: str, who: dict = headers) -> dict:
        response = client.post(f"{base}/{path}", headers=who, files=_pdf(name))
        assert response.status_code == 201, response.text
        return response.json()

    sent, draft = request("Bank letter", False), request("Fraud follow-up", True)
    memo = upload("files", "memo internal.pdf")
    unsent = upload(f"requests/{draft}/upload", "draft internal.pdf")
    shared = upload(f"requests/{sent}/upload", "shared letter.pdf")
    own = upload("files", "own ledger.pdf", client_headers)
    for file in (memo, shared, own):
        assert client.post(f"{base}/files/{file['id']}/comments", headers=headers, json={"body": f"on {file['name']}"}).status_code == 201
        assert client.post(f"{base}/files/{file['id']}/links", headers=headers, json={"target_type": "engagement", "target_id": engagement}).status_code == 201

    room = client.get(base, headers=client_headers).json()
    visible = {shared["id"], own["id"]}
    assert {f["id"] for f in room["files"]} == {f["id"] for f in client.get(f"{base}/files", headers=client_headers).json()} == visible
    assert {c["evidence_file_id"] for c in room["comments"]} == visible
    assert room["links"] == []
    for file in (memo, unsent):
        for path in (f"files/{file['id']}", f"files/{file['id']}/download", f"versions/{file['versions'][0]['id']}/download"):
            assert client.get(f"{base}/{path}", headers=client_headers).status_code == 404, path
        assert client.post(f"{base}/files/{file['id']}/versions", headers=client_headers, files=_pdf("swap.pdf")).status_code == 404
        assert client.post(f"{base}/files/{file['id']}/comments", headers=client_headers, json={"body": "?"}).status_code == 404
    for file in (shared, own):
        assert client.get(f"{base}/files/{file['id']}/download", headers=client_headers).status_code == 200
        assert client.get(f"{base}/versions/{file['versions'][0]['id']}/download", headers=client_headers).status_code == 200

    assert client.get(f"/engagements/{engagement}/search?q=internal", headers=client_headers).json()["results"] == []
    told = [n["action"] for n in client.get("/notifications", headers=client_headers).json()["items"]]
    assert told.count("evidence.version_uploaded") == 1  # the shared letter; not the memo, the draft's file or their own
    assert told.count("evidence.comment_added") == 2

    assert len(client.get(base, headers=headers).json()["files"]) == 4  # the firm still sees everything
    assert client.post(f"{base}/requests/send", headers=headers, json={"request_ids": [draft]}).status_code == 200
    assert client.get(f"{base}/files/{unsent['id']}/download", headers=client_headers).status_code == 200


def test_evidence_cannot_be_replaced_once_review_starts():
    headers = _register()
    owner = client.get("/org/people", headers=headers).json()[0]
    engagement = _engagement(headers)
    client_headers, _ = _login(owner, "client", engagement)
    base = f"/engagements/{engagement}/evidence"
    request_id = client.post(f"{base}/requests", headers=headers, json={"title": "Bank letter"}).json()["id"]
    file_id = client.post(f"{base}/requests/{request_id}/upload", headers=client_headers, files=_pdf("letter.pdf", "first")).json()["id"]

    assert client.post(f"{base}/files/{file_id}/versions", headers=client_headers, files=_pdf("letter.pdf", "before review")).status_code == 201
    for status in ("under_review", "accepted"):
        assert client.post(f"{base}/requests/{request_id}/transition", headers=headers, json={"status": status}).status_code == 200
        for who in (client_headers, headers):
            assert client.post(f"{base}/files/{file_id}/versions", headers=who, files=_pdf("letter.pdf", "swapped")).status_code == 409
    assert client.get(f"{base}/files/{file_id}/download", headers=headers).content == b"%PDF-1.4 before review"
