import gzip
import hashlib
import json
import logging
import re
import threading
import zlib
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.orm import undefer

from app.db.models import ConnectorUploadPart, Entity, ImportBatch, User
from app.ingestion import connector_upload
from app.main import app
from conftest import TestingSessionLocal, engine
from test_connector_tokens import INVALID_BODY, _make_user, _mint

client = TestClient(app)
FIXTURE = Path(__file__).parent / "fixtures" / "tally_prime_collection_synthetic.xml"
COMPANY = "Synthetic Traders LLP"
GUID = "guid-synthetic-traders-0001"
PERIOD_START = "2025-04-01"
PERIOD_END = "2026-03-31"


@pytest.fixture(autouse=True)
def _reset_rate_limiter():
    connector_upload.rate_limiter.reset()
    yield
    connector_upload.rate_limiter.reset()


def _xml() -> bytes:
    return FIXTURE.read_bytes()


def _empty_voucher_xml() -> bytes:
    return re.sub(rb"<VOUCHER\b.*?</VOUCHER>", b"", _xml(), flags=re.S)


def _create_entity(org_id: int, name: str = "Synthetic Traders", **kwargs) -> int:
    with TestingSessionLocal() as db:
        entity = Entity(organization_id=org_id, name=name, materiality_threshold=Decimal("1000"), **kwargs)
        db.add(entity)
        db.commit()
        return entity.id


def _setup(role: str = "admin"):
    jwt, user_id, org_id = _make_user(role)
    minted = _mint(jwt).json()
    entity_id = _create_entity(org_id)
    return {
        "jwt": jwt,
        "user_id": user_id,
        "org_id": org_id,
        "token": minted["token"],
        "token_id": minted["id"],
        "token_prefix": minted["token_prefix"],
        "entity_id": entity_id,
    }


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _metadata(xml: bytes | None = None, **overrides) -> dict:
    xml = _xml() if xml is None else xml
    meta = {
        "company_guid": GUID,
        "company_name": COMPANY,
        "report_type": "ledger_vouchers",
        "period_start": PERIOD_START,
        "period_end": PERIOD_END,
        "connector_version": "0.1.0",
        "idempotency_key": hashlib.sha256(xml).hexdigest(),
    }
    meta.update(overrides)
    return {k: v for k, v in meta.items() if v is not None}


def _upload(token: str, *, xml: bytes | None = None, gz: bytes | None = None, raw_metadata=None, **overrides):
    xml = _xml() if xml is None else xml
    body = gzip.compress(xml) if gz is None else gz
    metadata = json.dumps(_metadata(xml, **overrides)) if raw_metadata is None else raw_metadata
    return client.post(
        "/connector/uploads",
        headers=_bearer(token),
        files={"file": ("tally.xml.gz", body, "application/gzip")},
        data={"metadata": metadata},
    )


def _batches(entity_id: int) -> list[ImportBatch]:
    with TestingSessionLocal() as db:
        return list(db.scalars(select(ImportBatch).options(undefer(ImportBatch.raw_source_bytes)).where(ImportBatch.entity_id == entity_id).order_by(ImportBatch.id)))


def _staged_parts(entity_id: int) -> int:
    with TestingSessionLocal() as db:
        return db.query(ConnectorUploadPart).filter(ConnectorUploadPart.entity_id == entity_id).count()


def _entity_row(entity_id: int) -> Entity:
    with TestingSessionLocal() as db:
        entity = db.get(Entity, entity_id)
        db.expunge(entity)
        return entity


# --- whoami / entities ---


def test_whoami_ok_and_revoked_401():
    ctx = _setup()
    response = client.get("/connector/whoami", headers=_bearer(ctx["token"]))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["organization_id"] == ctx["org_id"]
    assert body["organization_name"].startswith("Firm ")
    assert body["token_name"] == "Office PC"
    assert body["token_prefix"] == ctx["token_prefix"]
    assert body["scopes"] == "ingest"
    assert body["min_connector_version"] == "0.1.0"

    assert client.delete(f"/connector/tokens/{ctx['token_id']}", headers=ctx["jwt"]).status_code == 204
    revoked = client.get("/connector/whoami", headers=_bearer(ctx["token"]))
    assert revoked.status_code == 401
    assert revoked.json() == INVALID_BODY


def test_entities_scoped_to_org_and_ordered_by_name():
    ctx = _setup()
    _create_entity(ctx["org_id"], name="Aardvark Co", tally_company_guid="g-a", tally_company_name="Aardvark Tally")
    other = _setup()
    _create_entity(other["org_id"], name="Other Org Entity")
    response = client.get("/connector/entities", headers=_bearer(ctx["token"]))
    assert response.status_code == 200
    rows = response.json()
    assert [r["name"] for r in rows] == ["Aardvark Co", "Synthetic Traders"]
    assert set(rows[0]) == {"id", "name", "tally_company_guid", "tally_company_name"}
    assert rows[0]["tally_company_guid"] == "g-a"
    assert rows[1]["tally_company_guid"] is None


# --- bind-company ---


def _bind(ctx, entity_id=None, guid=GUID, name=COMPANY, rebind=None):
    params = {} if rebind is None else {"rebind": str(rebind).lower()}
    return client.post(
        f"/connector/entities/{entity_id or ctx['entity_id']}/bind-company",
        headers=_bearer(ctx["token"]),
        params=params,
        json={"company_guid": guid, "company_name": name},
    )


def test_bind_company_ok_and_idempotent():
    ctx = _setup()
    first = _bind(ctx)
    assert first.status_code == 200, first.text
    assert first.json() == {
        "id": ctx["entity_id"],
        "name": "Synthetic Traders",
        "tally_company_guid": GUID,
        "tally_company_name": COMPANY,
    }
    assert _bind(ctx).json() == first.json()
    row = _entity_row(ctx["entity_id"])
    assert (row.tally_company_guid, row.tally_company_name) == (GUID, COMPANY)


def test_bind_guid_bound_elsewhere_409():
    ctx = _setup()
    second = _create_entity(ctx["org_id"], name="Second")
    assert _bind(ctx).status_code == 200
    response = _bind(ctx, entity_id=second)
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "guid_bound_elsewhere"
    assert _entity_row(second).tally_company_guid is None


def test_bind_entity_bound_to_other_company_409_then_rebind():
    ctx = _setup()
    assert _bind(ctx).status_code == 200
    conflict = _bind(ctx, guid="guid-other", name="Other Co")
    assert conflict.status_code == 409
    assert conflict.json()["detail"]["code"] == "entity_bound_to_other_company"
    assert _entity_row(ctx["entity_id"]).tally_company_guid == GUID

    rebound = _bind(ctx, guid="guid-other", name="Other Co", rebind=True)
    assert rebound.status_code == 200
    assert rebound.json()["tally_company_guid"] == "guid-other"
    assert _entity_row(ctx["entity_id"]).tally_company_name == "Other Co"


def test_bind_wrong_org_404():
    ctx = _setup()
    other = _setup()
    response = _bind(ctx, entity_id=other["entity_id"])
    assert response.status_code == 404
    assert _entity_row(other["entity_id"]).tally_company_guid is None
    assert _bind(ctx, entity_id=999999).status_code == 404


def test_bind_requires_valid_token():
    ctx = _setup()
    response = client.post(
        f"/connector/entities/{ctx['entity_id']}/bind-company",
        headers=_bearer("tcn_nope"),
        json={"company_guid": GUID, "company_name": COMPANY},
    )
    assert response.status_code == 401


# --- uploads ---


def test_upload_happy_path_creates_active_batch():
    ctx = _setup()
    response = _upload(ctx["token"], entity_id=ctx["entity_id"])
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["entity_id"] == ctx["entity_id"]
    assert body["idempotent_replay"] is False
    assert body["ledgers"] == 12
    assert body["vouchers"] == 7
    assert isinstance(body["message"], str)

    batches = _batches(ctx["entity_id"])
    assert [b.id for b in batches] == [body["import_batch_id"]]
    batch = batches[0]
    assert batch.status == "ACTIVE"
    assert batch.source == "tally_connector"
    assert batch.uploaded_by_user_id == ctx["user_id"]
    assert batch.content_sha256 == hashlib.sha256(_xml()).hexdigest()
    assert batch.original_filename == "tally-connector-2026-03-31.xml"
    metadata = batch.source_metadata
    assert metadata["connector"] == "tally_connector"
    assert metadata["token_id"] == ctx["token_id"]
    assert metadata["company_guid"] == GUID
    assert metadata["company_name"] == COMPANY
    assert metadata["connector_version"] == "0.1.0"
    assert metadata["report_type"] == "ledger_vouchers"
    assert metadata["idempotency_key"] == hashlib.sha256(_xml()).hexdigest()

    entity = _entity_row(ctx["entity_id"])
    assert (entity.tally_company_guid, entity.tally_company_name) == (GUID, COMPANY)

    [period] = client.get(f"/entities/{ctx['entity_id']}/periods", headers=ctx["jwt"]).json()
    assert period["tally_company"] == COMPANY
    assert period["original_filename"] == "tally-connector-2026-03-31.xml"
    assert period["imported_at"]


def test_second_upload_maps_by_guid_without_entity_id():
    ctx = _setup()
    assert _upload(ctx["token"], entity_id=ctx["entity_id"]).status_code == 200
    # different content (extra trailing comment) so it is a new batch, same company
    xml2 = _xml() + b"\n<!-- second run -->"
    response = _upload(ctx["token"], xml=xml2)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["entity_id"] == ctx["entity_id"]
    assert body["idempotent_replay"] is False
    assert len(_batches(ctx["entity_id"])) == 2


def test_unmapped_company_422():
    ctx = _setup()
    response = _upload(ctx["token"])
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "company_not_mapped"
    assert _batches(ctx["entity_id"]) == []


def test_replay_returns_same_batch():
    ctx = _setup()
    first = _upload(ctx["token"], entity_id=ctx["entity_id"]).json()
    second = _upload(ctx["token"])
    assert second.status_code == 200, second.text
    body = second.json()
    assert body["import_batch_id"] == first["import_batch_id"]
    assert body["idempotent_replay"] is True
    assert body["ledgers"] == 12 and body["vouchers"] == 7
    assert len(_batches(ctx["entity_id"])) == 1


def test_idempotency_key_mismatch_422():
    ctx = _setup()
    response = _upload(ctx["token"], entity_id=ctx["entity_id"], idempotency_key="a" * 64)
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "idempotency_mismatch"
    assert _batches(ctx["entity_id"]) == []
    # binding must not persist when the upload is rejected before ingest
    assert _entity_row(ctx["entity_id"]).tally_company_guid is None


def test_replay_with_pending_binding_persists_binding():
    ctx = _setup()
    first = _upload(ctx["token"], entity_id=ctx["entity_id"]).json()
    with TestingSessionLocal() as db:
        entity = db.get(Entity, ctx["entity_id"])
        entity.tally_company_guid = None
        entity.tally_company_name = None
        db.commit()
    assert _entity_row(ctx["entity_id"]).tally_company_guid is None

    response = _upload(ctx["token"], entity_id=ctx["entity_id"])
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["idempotent_replay"] is True
    assert body["import_batch_id"] == first["import_batch_id"]
    entity = _entity_row(ctx["entity_id"])
    assert (entity.tally_company_guid, entity.tally_company_name) == (GUID, COMPANY)
    assert len(_batches(ctx["entity_id"])) == 1


def test_superseded_duplicate_is_reactivated():
    ctx = _setup()
    first = _upload(ctx["token"], entity_id=ctx["entity_id"]).json()
    with TestingSessionLocal() as db:
        db.get(ImportBatch, first["import_batch_id"]).status = "SUPERSEDED"
        db.commit()
    # A later, different export for the same period is now the active batch.
    other = _upload(ctx["token"], xml=_xml().replace(b"</ENVELOPE>", b"<!-- re-export --></ENVELOPE>"))
    assert other.status_code == 200, other.text
    other_id = other.json()["import_batch_id"]

    response = _upload(ctx["token"])
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["idempotent_replay"] is False
    assert body["import_batch_id"] == first["import_batch_id"]
    assert {b.id: b.status for b in _batches(ctx["entity_id"])} == {
        first["import_batch_id"]: "ACTIVE",
        other_id: "SUPERSEDED",
    }


def test_empty_voucher_xml_rejected_without_batch():
    ctx = _setup()
    xml = _empty_voucher_xml()
    assert not re.search(rb"<VOUCHER[ >]", xml)
    response = _upload(ctx["token"], xml=xml, entity_id=ctx["entity_id"])
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "invalid_tally_data"
    assert _batches(ctx["entity_id"]) == []
    assert _entity_row(ctx["entity_id"]).tally_company_guid is None


def test_vouchers_outside_period_are_skipped_and_counted():
    ctx = _setup()
    xml = _xml().replace(b'<DATE TYPE="Date">20250405</DATE>', b'<DATE TYPE="Date">20260405</DATE>', 1)
    response = _upload(ctx["token"], xml=xml, entity_id=ctx["entity_id"])
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["vouchers"], body["vouchers_outside_period"]) == (6, 1)
    (batch,) = _batches(ctx["entity_id"])
    assert batch.status == "ACTIVE"
    assert batch.validation_report["voucher_count"] == 6
    assert batch.validation_report["vouchers_outside_period"] == 1

    replay = _upload(ctx["token"], xml=xml, entity_id=ctx["entity_id"]).json()
    assert replay["idempotent_replay"] is True
    assert (replay["vouchers"], replay["vouchers_outside_period"]) == (6, 1)


def test_invalid_voucher_outside_period_is_skipped_not_validated():
    ctx = _setup()
    xml = _xml()
    start = xml.index(b"<VOUCHER ")
    end = xml.index(b"</VOUCHER>", start)
    # First voucher moved out of the period and given a ledger line with no name, which the parser rejects.
    first = xml[start:end].replace(b"20250405", b"20260405").replace(
        b'<LEDGERNAME TYPE="String">Fixed Deposit 001</LEDGERNAME>', b"", 1)
    response = _upload(ctx["token"], xml=xml[:start] + first + xml[end:], entity_id=ctx["entity_id"])
    assert response.status_code == 200, response.text
    assert (response.json()["vouchers"], response.json()["vouchers_outside_period"]) == (6, 1)


def test_same_export_for_a_different_period_is_refused_not_replayed():
    ctx = _setup()
    assert _upload(ctx["token"], entity_id=ctx["entity_id"]).status_code == 200
    response = _upload(ctx["token"], entity_id=ctx["entity_id"], period_end="2025-06-30")
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "duplicate_period_mismatch"
    assert len(_batches(ctx["entity_id"])) == 1


def test_all_vouchers_outside_period_rejected_without_batch():
    ctx = _setup()
    xml = re.sub(rb'<DATE TYPE="Date">\d{8}</DATE>', b'<DATE TYPE="Date">20260501</DATE>', _xml())
    response = _upload(ctx["token"], xml=xml, entity_id=ctx["entity_id"])
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "invalid_tally_data"
    assert _batches(ctx["entity_id"]) == []


def test_export_that_names_a_different_company_422():
    """Covers exports that DO name a company (<COMPANY> block): a mismatch with the metadata is refused.

    Real TDL collection replies carry no <COMPANY>/BOOKSFROM, so for those the wrong-company guard is
    client-side (see test_collection_export_without_company_uses_metadata).
    """
    ctx = _setup()
    xml = _xml().replace(
        b"<DATA>",
        b"<DATA><COMPANY><RENAME>Body Company Pvt Ltd</RENAME><BOOKSFROM>20250401</BOOKSFROM>"
        b"<BOOKSTO>20260331</BOOKSTO></COMPANY>",
        1,
    )
    assert xml != _xml()
    response = _upload(ctx["token"], xml=xml, entity_id=ctx["entity_id"])
    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == "invalid_tally_data"
    assert _batches(ctx["entity_id"]) == []


def test_collection_export_without_company_uses_metadata():
    """Documents a known limitation: the real-shaped collection fixture names no company or period,
    so the parser falls back to the metadata and the server cannot detect a wrong-company export.
    The client-side verify_company_loaded guard (and AC-7 on real Tally) is what protects this case."""
    upper = _xml().upper()  # the only <COMPANY> is the <CMPINFO> flag "0"; no name, no books period
    assert b"<COMPANY>0</COMPANY>" in upper and b"RENAME" not in upper and b"BOOKSFROM" not in upper
    assert b"SVCURRENTCOMPANY" not in upper
    ctx = _setup()
    response = _upload(ctx["token"], entity_id=ctx["entity_id"], company_name="Some Other Company Pvt Ltd")
    assert response.status_code == 200, response.text
    batches = _batches(ctx["entity_id"])
    assert len(batches) == 1
    assert _entity_row(ctx["entity_id"]).tally_company_name == "Some Other Company Pvt Ltd"


def test_oversize_compressed_413(monkeypatch):
    ctx = _setup()
    monkeypatch.setattr(connector_upload, "MAX_UPLOAD_BYTES", 100)
    response = _upload(ctx["token"], entity_id=ctx["entity_id"], gz=b"\x00" * 101)
    assert response.status_code == 413
    assert response.json()["detail"]["code"] == "payload_too_large"
    assert _batches(ctx["entity_id"]) == []


def test_gzip_bomb_413(monkeypatch):
    ctx = _setup()
    cap = 50_000
    monkeypatch.setenv("MAX_CONNECTOR_XML_BYTES", str(cap))
    bomb = gzip.compress(b"\x00" * (cap + 1))
    assert len(bomb) < 1000
    response = _upload(ctx["token"], entity_id=ctx["entity_id"], gz=bomb)
    assert response.status_code == 413
    assert response.json()["detail"]["code"] == "payload_too_large"
    assert _batches(ctx["entity_id"]) == []


def test_corrupt_gzip_422():
    ctx = _setup()
    response = _upload(ctx["token"], entity_id=ctx["entity_id"], gz=b"this is not gzip data at all")
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "invalid_gzip"
    truncated = gzip.compress(_xml())[:-20]
    response = _upload(ctx["token"], entity_id=ctx["entity_id"], gz=truncated)
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "invalid_gzip"


def test_ingest_failure_returns_422_and_rolls_back_binding(monkeypatch):
    ctx = _setup()

    def boom(*_args, **_kwargs):
        raise ValueError("normalizer exploded")

    monkeypatch.setattr("app.ingestion.pipeline.normalize_tally_data", boom)
    response = _upload(ctx["token"], entity_id=ctx["entity_id"])
    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "ingestion_failed"
    assert detail["failed_batch_status"] == "FAILED"
    assert detail["entity_id"] == ctx["entity_id"]
    assert [b.status for b in _batches(ctx["entity_id"])] == ["FAILED"]
    entity = _entity_row(ctx["entity_id"])
    assert (entity.tally_company_guid, entity.tally_company_name) == (None, None)


def test_read_gzip_bounded_unit():
    data = b"hello world " * 100
    assert connector_upload.read_gzip_bounded(gzip.compress(data), 10_000) == data
    with pytest.raises(connector_upload.GzipTooLargeError):
        connector_upload.read_gzip_bounded(gzip.compress(data), 100)
    with pytest.raises(connector_upload.GzipTooLargeError):
        connector_upload.read_gzip_bounded(gzip.compress(b"\x00" * 100_000), 10_000_000, max_ratio=200)
    with pytest.raises(connector_upload.InvalidGzipError):
        connector_upload.read_gzip_bounded(b"nope", 1000)
    with pytest.raises(connector_upload.InvalidGzipError):
        connector_upload.read_gzip_bounded(zlib.compress(data), 10_000)


def test_revoked_token_upload_401():
    ctx = _setup()
    assert client.delete(f"/connector/tokens/{ctx['token_id']}", headers=ctx["jwt"]).status_code == 204
    response = _upload(ctx["token"], entity_id=ctx["entity_id"])
    assert response.status_code == 401
    assert response.json() == INVALID_BODY


def test_cross_org_entity_id_404():
    ctx = _setup()
    other = _setup()
    response = _upload(ctx["token"], entity_id=other["entity_id"])
    assert response.status_code == 404
    assert _batches(other["entity_id"]) == []
    assert _entity_row(other["entity_id"]).tally_company_guid is None


@pytest.mark.parametrize(
    "overrides",
    [
        {"report_type": "trial_balance"},
        {"period_start": "2026-04-01"},
        {"period_start": "not-a-date"},
        {"idempotency_key": "XYZ"},
        {"company_guid": ""},
        {"company_name": None},
        {"connector_version": None},
    ],
)
def test_bad_metadata_422(overrides):
    ctx = _setup()
    response = _upload(ctx["token"], entity_id=ctx["entity_id"], **overrides)
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "invalid_metadata"


def test_metadata_not_json_422():
    ctx = _setup()
    response = _upload(ctx["token"], raw_metadata="{not json")
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "invalid_metadata"


def test_rate_limit_429(monkeypatch):
    assert connector_upload.UPLOAD_RATE_LIMIT == 30
    assert connector_upload.UPLOAD_RATE_WINDOW_SECONDS == 60
    ctx = _setup()
    other = _setup()
    monkeypatch.setattr(connector_upload.rate_limiter, "limit", 3)
    for _ in range(3):
        assert _upload(ctx["token"], gz=b"junk").status_code == 422
    blocked = _upload(ctx["token"], gz=b"junk")
    assert blocked.status_code == 429
    assert blocked.json()["detail"]["code"] == "rate_limited"
    assert int(blocked.headers["Retry-After"]) >= 1
    # other token is unaffected
    assert _upload(other["token"], gz=b"junk").status_code == 422


def test_token_owner_invalid_403():
    ctx = _setup()
    with TestingSessionLocal() as db:
        db.get(User, ctx["user_id"]).role = "client"
        db.commit()
    response = _upload(ctx["token"], entity_id=ctx["entity_id"])
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "token_owner_invalid"
    assert _batches(ctx["entity_id"]) == []


def test_deactivated_token_owner_403():
    ctx = _setup()
    with TestingSessionLocal() as db:
        db.get(User, ctx["user_id"]).is_active = False
        db.commit()
    response = _upload(ctx["token"], entity_id=ctx["entity_id"])
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "token_owner_invalid"
    assert _batches(ctx["entity_id"]) == []


def test_token_never_logged(caplog):
    ctx = _setup()
    with caplog.at_level(logging.DEBUG):
        client.get("/connector/whoami", headers=_bearer(ctx["token"]))
        _upload(ctx["token"], entity_id=ctx["entity_id"])
        _upload(ctx["token"], gz=b"junk")
        client.get("/connector/whoami", headers=_bearer(ctx["token"] + "x"))
    assert ctx["token"] not in caplog.text
    assert "Synthetic Traders LLP" not in caplog.text or "<ENVELOPE" not in caplog.text


def test_entity_response_exposes_tally_binding():
    ctx = _setup()
    assert _upload(ctx["token"], entity_id=ctx["entity_id"]).status_code == 200
    response = client.get("/entities", headers=ctx["jwt"])
    assert response.status_code == 200, response.text
    row = next(r for r in response.json() if r["id"] == ctx["entity_id"])
    assert row["tally_company_guid"] == GUID
    assert row["tally_company_name"] == COMPANY


def test_last_used_commit_failure_does_not_fail_request():
    from types import SimpleNamespace

    from app.auth.connector_auth import get_connector_token, hash_token

    row = SimpleNamespace(
        token_hash=hash_token("tcn_abc"), revoked_at=None, scopes="ingest", last_used_at=None
    )

    class StubDb:
        rolled_back = False

        def query(self, *_):
            return self

        def filter(self, *_):
            return self

        def first(self):
            return row

        def commit(self):
            raise RuntimeError("db down")

        def rollback(self):
            self.rolled_back = True

    db = StubDb()
    assert get_connector_token("Bearer tcn_abc", db) is row
    assert db.rolled_back


def _break_owner(ctx):
    with TestingSessionLocal() as db:
        db.get(User, ctx["user_id"]).role = "client"
        db.commit()


def test_bind_company_requires_valid_token_owner():
    ctx = _setup()
    _break_owner(ctx)
    response = _bind(ctx)
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "token_owner_invalid"
    assert _entity_row(ctx["entity_id"]).tally_company_guid is None


def test_list_entities_requires_valid_token_owner():
    ctx = _setup()
    _break_owner(ctx)
    response = client.get("/connector/entities", headers=_bearer(ctx["token"]))
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "token_owner_invalid"


@pytest.mark.skipif(engine.dialect.name != "postgresql", reason="advisory locks need Postgres")
def test_single_upload_waits_for_the_upload_already_running_on_its_entity():
    ctx = _setup()
    key = {"ns": connector_upload._UPLOAD_LOCK_NAMESPACE, "entity_id": ctx["entity_id"]}
    replies = []
    with engine.connect() as running:  # stands in for an earlier attempt still importing
        running.execute(text("SELECT pg_advisory_lock(:ns, :entity_id)"), key)
        retry = threading.Thread(target=lambda: replies.append(_upload(ctx["token"], entity_id=ctx["entity_id"])))
        retry.start()
        retry.join(1.0)
        assert retry.is_alive()
        running.execute(text("SELECT pg_advisory_unlock(:ns, :entity_id)"), key)
        retry.join(30)
    [reply] = replies
    assert reply.status_code == 200, reply.text
    assert len(_batches(ctx["entity_id"])) == 1


# --- multi-part uploads ---


def _split_fixture(sizes: tuple[int, ...]) -> list[bytes]:
    """Cut the fixture into parts that each repeat the masters and carry `sizes` vouchers in turn."""
    xml = _xml()
    start = xml.index(b"<VOUCHER REMOTEID")
    end = xml.rindex(b"</VOUCHER>") + len(b"</VOUCHER>")
    vouchers = re.findall(rb"\s*<VOUCHER REMOTEID.*?</VOUCHER>", xml[start - 5:end], flags=re.S)
    assert sum(sizes) == len(vouchers) == 7
    parts, taken = [], 0
    for size in sizes:
        parts.append(xml[:start] + b"".join(vouchers[taken:taken + size]) + xml[end:])
        taken += size
    return parts


def _upload_part(token: str, parts: list[bytes], index: int, xml: bytes | None = None, **overrides):
    upload_id = hashlib.sha256(_xml()).hexdigest()
    return _upload(token, xml=parts[index] if xml is None else xml, report_type="ledger_vouchers_part",
                   upload_id=upload_id, part_index=index, part_count=len(parts), **overrides)


def test_multipart_upload_ingests_one_batch_after_the_last_part():
    ctx = _setup()
    single = _setup()
    expected = _upload(single["token"], entity_id=single["entity_id"]).json()
    parts = _split_fixture((3, 2, 2))

    first = _upload_part(ctx["token"], parts, 0, entity_id=ctx["entity_id"])
    second = _upload_part(ctx["token"], parts, 1, entity_id=ctx["entity_id"])
    assert first.status_code == 200, first.text
    assert first.json()["import_batch_id"] is None
    assert (first.json()["parts_received"], second.json()["parts_received"]) == (1, 2)
    assert second.json()["part_count"] == 3
    assert _batches(ctx["entity_id"]) == []

    last = _upload_part(ctx["token"], parts, 2, entity_id=ctx["entity_id"])
    assert last.status_code == 200, last.text
    body = last.json()
    assert body["import_batch_id"] is not None
    assert (body["vouchers"], body["ledgers"], body["vouchers_outside_period"]) == (
        expected["vouchers"], expected["ledgers"], expected["vouchers_outside_period"])
    [batch] = _batches(ctx["entity_id"])
    assert batch.status == "ACTIVE"
    assert gzip.decompress(batch.raw_source_bytes) == b"".join(parts)
    assert batch.source_metadata["idempotency_key"] == hashlib.sha256(_xml()).hexdigest()
    assert batch.source_metadata["part_count"] == 3
    assert _staged_parts(ctx["entity_id"]) == 0  # the batch holds the raw export; the parts would double it


def test_multipart_parts_arrive_in_any_order_and_retries_replay():
    ctx = _setup()
    parts = _split_fixture((4, 3))
    assert _upload_part(ctx["token"], parts, 1, entity_id=ctx["entity_id"]).json()["parts_received"] == 1
    assert _upload_part(ctx["token"], parts, 1, entity_id=ctx["entity_id"]).json()["parts_received"] == 1

    done = _upload_part(ctx["token"], parts, 0, entity_id=ctx["entity_id"])
    assert done.status_code == 200, done.text
    assert done.json()["idempotent_replay"] is False

    again = _upload_part(ctx["token"], parts, 1, entity_id=ctx["entity_id"])
    assert again.status_code == 200, again.text
    assert again.json()["idempotent_replay"] is True
    assert again.json()["import_batch_id"] == done.json()["import_batch_id"]
    assert (again.json()["vouchers"], again.json()["ledgers"]) == (done.json()["vouchers"], done.json()["ledgers"])
    assert len(_batches(ctx["entity_id"])) == 1
    assert _staged_parts(ctx["entity_id"]) == 0  # the re-sent part is not staged again


def test_multipart_last_part_whose_parts_vanished_asks_for_the_export_again(monkeypatch):
    ctx = _setup()
    parts = _split_fixture((4, 3))
    assert _upload_part(ctx["token"], parts, 0, entity_id=ctx["entity_id"]).status_code == 200
    monkeypatch.setattr(connector_upload, "_assemble_parts", lambda *args: None)  # parts gone, no batch
    reply = _upload_part(ctx["token"], parts, 1, entity_id=ctx["entity_id"])
    assert reply.status_code == 422, reply.text
    assert reply.json()["detail"]["code"] == "invalid_tally_data"
    assert _batches(ctx["entity_id"]) == []


def test_multipart_rejects_a_different_part_under_the_same_number():
    ctx = _setup()
    parts = _split_fixture((4, 3))
    assert _upload_part(ctx["token"], parts, 0, entity_id=ctx["entity_id"]).status_code == 200
    clash = _upload_part(ctx["token"], parts, 0, xml=parts[1], entity_id=ctx["entity_id"])
    assert clash.status_code == 422
    assert clash.json()["detail"]["code"] == "part_mismatch"


def test_multipart_metadata_fields_go_together():
    ctx = _setup()
    response = _upload(ctx["token"], entity_id=ctx["entity_id"], part_index=0)
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "invalid_metadata"
    response = _upload(ctx["token"], entity_id=ctx["entity_id"], report_type="ledger_vouchers_part",
                       upload_id="a" * 64, part_index=2, part_count=2)
    assert response.status_code == 422
    # Part fields under the whole-export type are refused, as an older server refuses the part type.
    response = _upload(ctx["token"], entity_id=ctx["entity_id"], upload_id="a" * 64, part_index=0, part_count=2)
    assert response.status_code == 422


def test_multipart_rejects_a_voucher_repeated_across_parts():
    ctx = _setup()
    parts = _split_fixture((4, 3))
    overlap = _split_fixture((3, 4))[1]  # holds voucher 4 again
    assert _upload_part(ctx["token"], parts, 0, entity_id=ctx["entity_id"]).status_code == 200
    response = _upload_part(ctx["token"], parts, 1, xml=overlap, entity_id=ctx["entity_id"])
    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == "invalid_tally_data"
    assert _batches(ctx["entity_id"]) == []


def _imported_rows(entity_id: int) -> dict:
    from app.db.models import JournalEntry, JournalLine, LedgerAccount, Transaction, TrialBalanceSnapshot
    with TestingSessionLocal() as db:
        names = {a.id: a.name for a in db.scalars(select(LedgerAccount).where(LedgerAccount.entity_id == entity_id))}
        [batch] = db.scalars(select(ImportBatch).where(ImportBatch.entity_id == entity_id)).all()
        lines = db.execute(
            select(JournalEntry.source_document_id, JournalEntry.posting_date, JournalEntry.narration,
                   JournalLine.source_row_number, JournalLine.ledger_account_id, JournalLine.amount, JournalLine.side,
                   JournalLine.source_metadata)
            .join(JournalLine, JournalLine.journal_entry_id == JournalEntry.id)
            .where(JournalEntry.entity_id == entity_id)
        ).all()
        snapshots = db.execute(select(TrialBalanceSnapshot.ledger_account_id, TrialBalanceSnapshot.total_debits,
                                      TrialBalanceSnapshot.total_credits, TrialBalanceSnapshot.closing_balance)
                               .where(TrialBalanceSnapshot.entity_id == entity_id)).all()
        transactions = db.execute(select(Transaction.date, Transaction.debit_account_id, Transaction.credit_account_id,
                                         Transaction.amount, Transaction.source_voucher_id)
                                  .where(Transaction.entity_id == entity_id)).all()
        report = {k: v for k, v in batch.validation_report.items() if "batch_ids" not in k}
        return {
            "lines": sorted((r[0], r[1], r[2], r[3], names[r[4]], r[5], r[6], json.dumps(r[7], sort_keys=True)) for r in lines),
            "snapshots": sorted((names[r[0]], r[1], r[2], r[3]) for r in snapshots),
            "transactions": sorted((r[0], names[r[1]], names[r[2]], r[3], r[4]) for r in transactions),
            "report": report,
            "voucher_count": batch.source_metadata["voucher_count"],
        }


def test_chunked_import_writes_the_same_rows_as_one_chunk(monkeypatch):
    from app.ingestion import tally_normalizer
    whole = _setup()
    assert _upload(whole["token"], entity_id=whole["entity_id"]).status_code == 200
    monkeypatch.setattr(tally_normalizer, "VOUCHER_CHUNK", 2)
    chunked = _setup()
    assert _upload(chunked["token"], entity_id=chunked["entity_id"]).status_code == 200
    assert _imported_rows(chunked["entity_id"]) == _imported_rows(whole["entity_id"])


def test_multipart_import_matches_a_single_upload(monkeypatch):
    from app.ingestion import tally_normalizer
    monkeypatch.setattr(tally_normalizer, "VOUCHER_CHUNK", 2)
    single = _setup()
    assert _upload(single["token"], entity_id=single["entity_id"]).status_code == 200
    ctx = _setup()
    parts = _split_fixture((3, 2, 2))
    for index in range(len(parts)):
        assert _upload_part(ctx["token"], parts, index, entity_id=ctx["entity_id"]).status_code == 200
    expected = _imported_rows(single["entity_id"])
    actual = _imported_rows(ctx["entity_id"])
    # The resolved dataset fingerprint hashes the raw upload, which differs (one file vs parts).
    for rows in (expected, actual):
        rows["report"].pop("dataset_fingerprint")
    assert actual == expected


# --- connector 0.3 sync sets (tally_sync_part) ------------------------------------

IDENTITY = f'<COMPANY NAME="{COMPANY}"><GUID TYPE="String">{GUID}</GUID></COMPANY>'.encode()


def _sync_parts(sizes: tuple[int, ...], identity: bytes = IDENTITY) -> list[bytes]:
    """Part 0: groups, ledgers and the company identity, no vouchers. Then voucher-only parts of `sizes`."""
    xml = _xml()
    data_start = xml.index(b"<GROUP NAME")
    start = xml.index(b"<VOUCHER REMOTEID")
    end = xml.rindex(b"</VOUCHER>") + len(b"</VOUCHER>")
    vouchers = re.findall(rb"\s*<VOUCHER REMOTEID.*?</VOUCHER>", xml[start - 5:end], flags=re.S)
    assert sum(sizes) == len(vouchers) == 7
    parts = [xml[:data_start] + identity + xml[data_start:start] + xml[end:]]
    taken = 0
    for size in sizes:
        parts.append(xml[:data_start] + b"".join(vouchers[taken:taken + size]) + xml[end:])
        taken += size
    return parts


def _sync_upload(ctx, parts: list[bytes], voucher_count: int = 7):
    upload_id = hashlib.sha256(b"".join(parts)).hexdigest()
    responses = [_upload(ctx["token"], xml=part, entity_id=ctx["entity_id"], report_type="tally_sync_part",
                         upload_id=upload_id, part_index=index, part_count=len(parts), voucher_count=voucher_count,
                         connector_version="0.3.0")
                 for index, part in enumerate(parts)]
    for response in responses[:-1]:
        assert response.status_code == 200, response.text
    return responses[-1]


def test_sync_set_imports_masters_part_and_voucher_only_parts():
    ctx = _setup()
    single = _setup()
    expected = _upload(single["token"], entity_id=single["entity_id"]).json()
    last = _sync_upload(ctx, _sync_parts((4, 3)))
    assert last.status_code == 200, last.text
    body = last.json()
    assert (body["vouchers"], body["ledgers"]) == (expected["vouchers"], expected["ledgers"])
    [batch] = _batches(ctx["entity_id"])
    assert batch.status == "ACTIVE" and batch.source_metadata["part_count"] == 3
    assert _staged_parts(ctx["entity_id"]) == 0


def test_sync_set_from_another_company_is_rejected():
    ctx = _setup()
    other = f'<COMPANY NAME="{COMPANY}"><GUID TYPE="String">guid-other</GUID></COMPANY>'.encode()
    response = _sync_upload(ctx, _sync_parts((4, 3), identity=other))
    assert response.status_code == 422, response.text
    assert "does not name the company" in response.json()["detail"]["message"]
    assert _batches(ctx["entity_id"]) == []


def test_sync_set_short_of_the_census_is_rejected():
    ctx = _setup()
    response = _sync_upload(ctx, _sync_parts((4, 3)), voucher_count=8)
    assert response.status_code == 422, response.text
    assert "hold 7 vouchers but Tally listed 8" in response.json()["detail"]["message"]
    assert _batches(ctx["entity_id"]) == []


def test_sync_set_whose_ledgers_do_not_roll_forward_lists_them():
    ctx = _setup()
    parts = _sync_parts((4, 3))
    petty = re.search(rb'<LEDGER NAME="Petty Cash".*?</LEDGER>', parts[0], flags=re.S).group(0)
    parts[0] = parts[0].replace(petty, petty.replace(b">-5000.00</CLOSINGBALANCE>", b">-6000.00</CLOSINGBALANCE>"))
    response = _sync_upload(ctx, parts)
    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "rollforward_mismatch" and detail["ledger_count"] == 1
    assert detail["ledgers"] == [{"ledger": "Petty Cash", "opening": "20000.00", "vouchers": "-15000.00",
                                  "closing": "6000.00", "difference": "-1000.00"}]
    assert _batches(ctx["entity_id"]) == []


def test_sync_ledger_name_with_a_tab_or_newline_still_matches_its_vouchers():
    # XML turns a literal tab or newline into a space in the master's NAME attribute, but not in LEDGERNAME text.
    for gap in (b"\t", b"\r\n", b"&#9;"):
        ctx = _setup()
        parts = [part.replace(b'NAME="Petty Cash"', b'NAME="Petty' + gap + b'Cash"')
                     .replace(b">Petty Cash<", b">Petty" + gap + b"Cash<") for part in _sync_parts((4, 3))]
        response = _sync_upload(ctx, parts)
        assert response.status_code == 200, (gap, response.text)


def test_sync_rejection_names_the_voucher_ledgers_that_match_no_ledger():
    ctx = _setup()
    parts = [part.replace(b">Petty Cash<", b">Petty Csh<") for part in _sync_parts((4, 3))]
    response = _sync_upload(ctx, parts)
    assert response.status_code == 422, response.text
    assert _entity_row(ctx["entity_id"]).tally_rollforward_rejection["unmatched_names"] == ["Petty Csh"]


def test_sync_set_skips_cancelled_and_optional_vouchers_but_counts_them():
    ctx = _setup()
    parts = _sync_parts((4, 3))
    flagged = b"<ISOPTIONAL>Yes</ISOPTIONAL><ALLLEDGERENTRIES.LIST><LEDGERNAME>Petty Cash</LEDGERNAME>" \
              b"<AMOUNT>-1.00</AMOUNT></ALLLEDGERENTRIES.LIST>"
    extra = b'<VOUCHER REMOTEID="optional-1" VCHTYPE="Journal"><DATE>20250410</DATE>' + flagged + b"</VOUCHER>"
    parts[2] = parts[2].replace(b"</COLLECTION>", extra + b"</COLLECTION>", 1)
    response = _sync_upload(ctx, parts, voucher_count=8)
    assert response.status_code == 200, response.text
    assert response.json()["vouchers"] == 7  # the unbalanced optional voucher is neither imported nor rolled forward


@pytest.mark.parametrize("overrides", [
    {"report_type": "tally_sync_part", "upload_id": "a" * 64, "part_index": 0, "part_count": 1, "voucher_count": 1},
    {"report_type": "tally_sync_part", "upload_id": "a" * 64, "part_index": 0, "part_count": 2},
    {"voucher_count": 7},
])
def test_sync_metadata_rules(overrides):
    ctx = _setup()
    response = _upload(ctx["token"], entity_id=ctx["entity_id"], **overrides)
    assert response.status_code == 422 and response.json()["detail"]["code"] == "invalid_metadata", response.text


def test_roll_forward_skips_the_computed_profit_and_loss_ledger():
    ledgers = [{"name": "Profit & Loss A/c", "group_name": "Primary", "opening_balance": Decimal("0"),
                "closing_balance": Decimal("-53700")},
               {"name": "Cash", "group_name": "Cash-in-Hand", "opening_balance": Decimal("10"),
                "closing_balance": Decimal("4.995")}]
    assert connector_upload.roll_forward_differences(ledgers, {"Cash": Decimal("-5")}) == []


# --- approver override for ledgers that do not roll forward -------------------------

def _unrolled_parts() -> list[bytes]:
    parts = _sync_parts((4, 3))
    petty = re.search(rb'<LEDGER NAME="Petty Cash".*?</LEDGER>', parts[0], flags=re.S).group(0)
    parts[0] = parts[0].replace(petty, petty.replace(b">-5000.00</CLOSINGBALANCE>", b">-6000.00</CLOSINGBALANCE>"))
    return parts


def _override(ctx, method: str = "post", headers=None):
    return client.request(method.upper(), f"/entities/{ctx['entity_id']}/tally-rollforward-override",
                          headers=headers or ctx["jwt"])


def test_refused_sync_is_kept_on_the_entity_for_an_approver():
    ctx = _setup()
    assert _sync_upload(ctx, _unrolled_parts()).status_code == 422
    rejection = _entity_row(ctx["entity_id"]).tally_rollforward_rejection
    assert rejection["ledger_count"] == 1 and rejection["ledgers"][0]["ledger"] == "Petty Cash"
    assert (rejection["period_start"], rejection["period_end"]) == (PERIOD_START, PERIOD_END)
    listed = client.get("/entities", headers=ctx["jwt"]).json()
    assert next(e for e in listed if e["id"] == ctx["entity_id"])["tally_rollforward_rejection"] == rejection


def test_approver_lets_the_next_sync_import_once_and_it_is_recorded():
    ctx = _setup()
    parts = _unrolled_parts()
    assert _sync_upload(ctx, parts).status_code == 422

    allowed = _override(ctx)
    assert allowed.status_code == 200, allowed.text
    assert allowed.json()["tally_rollforward_override"]["by_user_id"] == ctx["user_id"]

    imported = _sync_upload(ctx, parts)  # the connector syncs again; the refused set's parts are still staged
    assert imported.status_code == 200, imported.text
    [batch] = _batches(ctx["entity_id"])
    record = batch.source_metadata["rollforward_override"]
    assert record["by_user_id"] == ctx["user_id"] and record["ledger_count"] == 1
    assert record["ledgers"][0]["ledger"] == "Petty Cash"
    entity = _entity_row(ctx["entity_id"])
    assert entity.tally_rollforward_override is None and entity.tally_rollforward_rejection is None
    with TestingSessionLocal() as db:
        actions = [row[0] for row in db.execute(text(
            "select action from audit_activities where entity_id = :e"), {"e": ctx["entity_id"]})]
    assert "tally_rollforward_override_allowed" in actions


def test_override_needs_a_refused_sync_and_an_approver():
    ctx = _setup()
    assert _override(ctx).status_code == 409
    assert _sync_upload(ctx, _unrolled_parts()).status_code == 422
    preparer, _, _ = _make_user("preparer", ctx["org_id"])
    assert _override(ctx, headers=preparer).status_code == 403
    outsider, _, _ = _make_user("admin")
    assert _override(ctx, headers=outsider).status_code == 404
    assert _entity_row(ctx["entity_id"]).tally_rollforward_override is None


def test_withdrawn_override_refuses_the_next_sync_again():
    ctx = _setup()
    parts = _unrolled_parts()
    assert _sync_upload(ctx, parts).status_code == 422
    assert _override(ctx).status_code == 200
    withdrawn = _override(ctx, "delete")
    assert withdrawn.status_code == 200 and withdrawn.json()["tally_rollforward_override"] is None
    # The refused set is still staged, so its first part re-sent is refused at once.
    again = _upload(ctx["token"], xml=parts[0], entity_id=ctx["entity_id"], report_type="tally_sync_part",
                    upload_id=hashlib.sha256(b"".join(parts)).hexdigest(), part_index=0, part_count=3,
                    voucher_count=7, connector_version="0.3.0")
    assert again.json()["detail"]["code"] == "rollforward_mismatch"
    assert _batches(ctx["entity_id"]) == []


def test_clean_sync_settles_an_earlier_refusal():
    ctx = _setup()
    assert _sync_upload(ctx, _unrolled_parts()).status_code == 422
    assert _sync_upload(ctx, _sync_parts((4, 3))).status_code == 200
    assert _entity_row(ctx["entity_id"]).tally_rollforward_rejection is None
    [batch] = _batches(ctx["entity_id"])
    assert "rollforward_override" not in batch.source_metadata


# --- connector 0.4: the import runs as a background job the connector polls ---

@pytest.fixture
def background(monkeypatch):
    """Sync import jobs wait until `run()`, after the request that queued them: run inside it, on Postgres a job
    would join the request's transaction on the shared test connection and be rolled back when the request ends."""
    from app import jobs
    from app.jobs import runner

    monkeypatch.delenv("REDIS_URL", raising=False)
    monkeypatch.setattr(runner, "SessionLocal", TestingSessionLocal)
    queued: list[str] = []
    monkeypatch.setattr(jobs, "start_thread", queued.append)

    class Jobs:
        @staticmethod
        def run():
            while queued:
                runner.run_job(queued.pop(0))

    return Jobs


def _async_sync_upload(ctx, parts: list[bytes], voucher_count: int = 7):
    upload_id = hashlib.sha256(b"".join(parts)).hexdigest()
    responses = [_upload(ctx["token"], xml=part, entity_id=ctx["entity_id"], report_type="tally_sync_part",
                         upload_id=upload_id, part_index=index, part_count=len(parts), voucher_count=voucher_count,
                         connector_version="0.4.0")
                 for index, part in enumerate(parts)]
    for response in responses[:-1]:
        assert response.status_code == 200, response.text
    return responses[-1]


def _poll(token: str, reply) -> dict:
    assert reply.status_code == 202, reply.text
    assert reply.json()["status_url"] == f"/connector/jobs/{reply.json()['job_id']}"
    response = client.get(reply.json()["status_url"], headers=_bearer(token))
    assert response.status_code == 200, response.text
    return response.json()


def test_last_part_of_a_04_sync_queues_the_import_and_the_job_holds_the_reply(background):
    ctx = _setup()
    reply = _async_sync_upload(ctx, _sync_parts((4, 3)))
    assert reply.json()["parts_received"] == 3 and reply.json()["import_batch_id"] is None
    background.run()
    job = _poll(ctx["token"], reply)
    assert job["status"] == "succeeded" and job["error"] is None
    assert job["result"]["vouchers"] > 0 and job["result"]["import_batch_id"] is not None
    [batch] = _batches(ctx["entity_id"])
    assert batch.status == "ACTIVE" and batch.id == job["result"]["import_batch_id"]
    assert _staged_parts(ctx["entity_id"]) == 0


def test_04_sync_refused_for_roll_forward_fails_the_job_with_the_same_detail(background):
    ctx = _setup()
    reply = _async_sync_upload(ctx, _unrolled_parts())
    background.run()
    job = _poll(ctx["token"], reply)
    assert job["status"] == "failed" and job["result"] is None
    assert job["error"]["status_code"] == 422
    assert job["error"]["detail"]["code"] == "rollforward_mismatch"
    assert _entity_row(ctx["entity_id"]).tally_rollforward_rejection["ledger_count"] == 1
    assert _batches(ctx["entity_id"]) == []


def test_last_part_sent_again_while_the_import_waits_polls_the_same_job(background):
    ctx = _setup()
    parts = _sync_parts((4, 3))
    first = _async_sync_upload(ctx, parts)
    again = _upload(ctx["token"], xml=parts[-1], entity_id=ctx["entity_id"], report_type="tally_sync_part",
                    upload_id=hashlib.sha256(b"".join(parts)).hexdigest(), part_index=len(parts) - 1,
                    part_count=len(parts), voucher_count=7, connector_version="0.4.0")
    assert again.status_code == 202 and again.json()["job_id"] == first.json()["job_id"]
    assert _poll(ctx["token"], again)["status"] == "queued"


def test_import_job_is_hidden_from_other_tokens(background):
    ctx = _setup()
    other = _setup()
    reply = _async_sync_upload(ctx, _sync_parts((4, 3)))
    assert client.get(reply.json()["status_url"], headers=_bearer(other["token"])).status_code == 404
    assert client.get("/connector/jobs/no-such-job", headers=_bearer(ctx["token"])).status_code == 404


def test_03_sync_still_imports_in_the_last_parts_request(background):
    ctx = _setup()
    reply = _sync_upload(ctx, _sync_parts((4, 3)))
    assert reply.status_code == 200 and reply.json()["import_batch_id"] is not None


def test_import_cut_off_by_a_restart_is_closed_when_the_api_starts(background):
    from app.jobs import runner
    from app.jobs.models import BackgroundJob

    ctx = _setup()
    reply = _async_sync_upload(ctx, _sync_parts((4, 3)))
    assert runner.fail_orphaned_thread_jobs() == 1
    job = _poll(ctx["token"], reply)
    assert job["status"] == "failed" and job["error"]["detail"]["code"] == "import_interrupted"
    with TestingSessionLocal() as db:
        assert db.get(BackgroundJob, reply.json()["job_id"]).payload is None
