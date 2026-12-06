"""Entity PAN (AIS M0): defaults from the GSTIN, must agree with it, masked in activity; ledger GSTIN from Tally."""

import uuid
from datetime import date

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.db.models import AuditActivity
from app.ingestion.tally_parser import parse_tally_xml
from app.main import app
from conftest import TestingSessionLocal

client = TestClient(app)
GSTIN = "27AAPFU0939F1ZV"  # PAN AAPFU0939F


def _headers() -> dict[str, str]:
    response = client.post("/auth/register", json={"organization_name": f"Firm {uuid.uuid4().hex}", "email": f"{uuid.uuid4().hex}@example.com", "password": "Password123!"})
    assert response.status_code == 201, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _create(headers, **extra):
    return client.post("/entities", headers=headers, json={"name": "PAN Client", "materiality_threshold": "1000.00", **extra})


def test_pan_defaults_from_gstin_and_is_normalised():
    headers = _headers()
    assert _create(headers, gstin=GSTIN).json()["pan"] == "AAPFU0939F"
    assert _create(headers, pan=" aaacb1234c ").json()["pan"] == "AAACB1234C"
    assert _create(headers).json()["pan"] is None


def test_pan_must_be_valid_and_match_gstin():
    headers = _headers()
    assert _create(headers, pan="PANNOTAVBL").status_code == 400
    response = _create(headers, gstin=GSTIN, pan="AAACB1234C")
    assert response.status_code == 400 and "GSTIN" in response.json()["detail"]


def test_patch_pan_follows_gstin_and_is_masked_in_activity():
    headers = _headers()
    entity_id = _create(headers, pan="AAPFU0939F").json()["id"]
    assert client.patch(f"/entities/{entity_id}", headers=headers, json={"pan": "AAACB1234C"}).status_code == 200
    # A GSTIN change without a PAN moves the PAN to the GSTIN's.
    body = client.patch(f"/entities/{entity_id}", headers=headers, json={"gstin": GSTIN}).json()
    assert body["pan"] == "AAPFU0939F"
    # A PAN that contradicts the stored GSTIN is refused.
    assert client.patch(f"/entities/{entity_id}", headers=headers, json={"pan": "AAACB1234C"}).status_code == 400
    with TestingSessionLocal() as db:
        logged = [row.metadata_json for row in db.scalars(select(AuditActivity).where(AuditActivity.entity_id == entity_id, AuditActivity.action == "entity.pan.updated"))]
    assert logged == [{"before": "AAPFU****F", "after": "AAACB****C"}, {"before": "AAACB****C", "after": "AAPFU****F"}]


def test_tally_ledger_party_gstin_is_captured():
    xml = b"""<ENVELOPE><BODY><DATA><COLLECTION>
      <LEDGER NAME="Harbor Fintech"><PARENT>Sundry Debtors</PARENT><OPENINGBALANCE>0</OPENINGBALANCE>
        <PARTYGSTIN>09aabch7777h1z4</PARTYGSTIN></LEDGER>
    </COLLECTION></DATA></BODY></ENVELOPE>"""
    parsed = parse_tally_xml(xml, fallback_entity_name="X", fallback_period_start=date(2025, 4, 1), fallback_period_end=date(2026, 3, 31), balance_sign="tally")
    assert parsed["ledgers"][0]["tax_details"] == {"gstin": "09AABCH7777H1Z4"}


def test_entity_pan_migration_backfills_from_gstin(tmp_path):
    from sqlalchemy import create_engine, inspect, text
    from test_connector_tokens import _alembic

    db_path = tmp_path / "m.db"
    assert _alembic(db_path, "upgrade", "20261203_reconciliation_discard").returncode == 0
    engine = create_engine(f"sqlite:///{db_path}")
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO organizations (id, name) VALUES (1, 'Firm')"))
        conn.execute(text(f"INSERT INTO entities (id, organization_id, name, materiality_threshold, gstin) VALUES (1, 1, 'A', 1000, '{GSTIN}'), (2, 1, 'B', 1000, NULL)"))
    up = _alembic(db_path, "upgrade", "head")
    assert up.returncode == 0, up.stderr
    with engine.connect() as conn:
        assert dict(conn.execute(text("SELECT id, pan FROM entities ORDER BY id")).all()) == {1: "AAPFU0939F", 2: None}
    down = _alembic(db_path, "downgrade", "20261203_reconciliation_discard")
    assert down.returncode == 0, down.stderr
    assert "pan" not in {c["name"] for c in inspect(create_engine(f"sqlite:///{db_path}")).get_columns("entities")}
