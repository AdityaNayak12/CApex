"""H2: PATCH /entities/{id} edits name, GSTIN, sector, rule pack and constitution."""

import uuid

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.db.models import AuditActivity
from app.main import app
from conftest import TestingSessionLocal

client = TestClient(app)


def _register() -> dict[str, str]:
    response = client.post("/auth/register", json={
        "organization_name": f"Firm {uuid.uuid4().hex}",
        "email": f"{uuid.uuid4().hex}@example.com",
        "password": "Password123!",
    })
    assert response.status_code == 201, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _entity(headers, **extra) -> int:
    response = client.post("/entities", headers=headers, json={"name": "P1 Client", "materiality_threshold": "1000.00", **extra})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _activities(entity_id: int) -> list[AuditActivity]:
    with TestingSessionLocal() as db:
        return db.scalars(select(AuditActivity).where(AuditActivity.entity_id == entity_id).order_by(AuditActivity.id)).all()


def test_patch_updates_fields_and_logs_each_change():
    headers = _register()
    entity_id = _entity(headers, sector="trading")
    response = client.patch(f"/entities/{entity_id}", headers=headers, json={"name": " Renamed Ltd ", "sector": "manufacturing", "rule_pack": "manufacturing_v1"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["name"], body["sector"], body["rule_pack"]) == ("Renamed Ltd", "manufacturing", "manufacturing_v1")

    rows = {row.action: row.metadata_json for row in _activities(entity_id)}
    assert rows["entity.name.updated"] == {"before": "P1 Client", "after": "Renamed Ltd"}
    assert rows["entity.sector.updated"] == {"before": "trading", "after": "manufacturing"}
    assert rows["entity.rule_pack.updated"] == {"before": None, "after": "manufacturing_v1"}

    # Null clears the pack back to core rules; unchanged fields write no activity.
    count = len(_activities(entity_id))
    cleared = client.patch(f"/entities/{entity_id}", headers=headers, json={"rule_pack": None, "sector": "manufacturing"})
    assert cleared.status_code == 200 and cleared.json()["rule_pack"] is None
    assert [row.action for row in _activities(entity_id)[count:]] == ["entity.rule_pack.updated"]


def test_patch_rejects_unknown_rule_pack():
    headers = _register()
    entity_id = _entity(headers)
    response = client.patch(f"/entities/{entity_id}", headers=headers, json={"rule_pack": "made_up_v9"})
    assert response.status_code == 400
    assert client.patch(f"/entities/{entity_id}", headers=headers, json={"rule_pack": "forensic_v1"}).json()["rule_pack"] == "forensic_v1"


def test_manufacturing_pack_requires_manufacturing_sector():
    headers = _register()
    entity_id = _entity(headers, sector="trading")
    assert client.patch(f"/entities/{entity_id}", headers=headers, json={"rule_pack": "manufacturing_v1"}).status_code == 400

    # The rule holds on the resulting pair: moving the sector away from a manufacturing pack is refused too.
    manufacturer = _entity(headers, sector="manufacturing", rule_pack="manufacturing_v1")
    assert client.patch(f"/entities/{manufacturer}", headers=headers, json={"sector": "trading"}).status_code == 400
    assert client.patch(f"/entities/{manufacturer}", headers=headers, json={"sector": None}).status_code == 400
    assert client.get("/entities", headers=headers).json()[-1]["sector"] == "manufacturing"


def test_patch_validates_name_sector_and_gstin():
    headers = _register()
    entity_id = _entity(headers)
    assert client.patch(f"/entities/{entity_id}", headers=headers, json={"name": "  "}).status_code == 400
    assert client.patch(f"/entities/{entity_id}", headers=headers, json={"sector": "space_mining"}).status_code == 400
    assert client.patch(f"/entities/{entity_id}", headers=headers, json={"gstin": "NOT-A-GSTIN"}).status_code == 400


def test_patch_other_org_entity_is_404():
    owner = _register()
    entity_id = _entity(owner)
    outsider = _register()
    assert client.patch(f"/entities/{entity_id}", headers=outsider, json={"rule_pack": "forensic_v1"}).status_code == 404
    assert client.get("/entities", headers=owner).json()[0]["rule_pack"] is None
