"""Acceptance tests for the P1 spec item H2: PATCH /entities/{id} and the rule-pack checks.

Written from the acceptance criteria, not from the implementation. Each test registers its own firm.
"""

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.auth.security import create_access_token, hash_password
from app.db.models import AuditActivity, Entity, User
from app.gstin import check_char
from app.main import app
from conftest import TestingSessionLocal

client = TestClient(app)
PASSWORD = "Password123!"


def _register():
    response = client.post("/auth/register", json={
        "organization_name": f"H2 Firm {uuid.uuid4().hex}",
        "email": f"{uuid.uuid4().hex}@example.com",
        "password": PASSWORD,
    })
    assert response.status_code == 201, response.text
    with TestingSessionLocal() as db:
        org_id = db.scalar(select(User.organization_id).where(User.email == response.json()["email"]))
    return {"Authorization": f"Bearer {response.json()['access_token']}"}, org_id


def _user(org_id: int, role: str) -> dict[str, str]:
    with TestingSessionLocal() as db:
        user = User(organization_id=org_id, email=f"{uuid.uuid4().hex}@example.com", hashed_password=hash_password(PASSWORD), role=role)
        db.add(user)
        db.commit()
        return {"Authorization": f"Bearer {create_access_token(user.id, user.organization_id)}"}


def _entity(headers, **fields) -> int:
    body = {"name": "H2 Client", "materiality_threshold": "1000.00", **fields}
    response = client.post("/entities", headers=headers, json=body)
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _patch(headers, entity_id, body):
    return client.patch(f"/entities/{entity_id}", headers=headers, json=body)


def _activities(entity_id: int, action_prefix: str = "entity.") -> list[AuditActivity]:
    with TestingSessionLocal() as db:
        rows = db.scalars(
            select(AuditActivity).where(AuditActivity.object_type == "entity", AuditActivity.object_id == entity_id, AuditActivity.action.startswith(action_prefix)).order_by(AuditActivity.id)
        ).all()
        for row in rows:
            db.expunge(row)
        return rows


def _gstin(prefix: str = "27AAACA1234A1Z") -> str:
    """A GSTIN with a correct check character (state 27, PAN holder type C)."""
    return prefix[:14] + check_char(prefix[:14])


# --- H2: the fields PATCH accepts and what it writes ---


def test_patch_sets_each_field_and_writes_one_before_after_activity_per_field():
    headers, org_id = _register()
    entity_id = _entity(headers)
    gstin = _gstin()
    response = _patch(headers, entity_id, {
        "name": "Renamed Ltd",
        "gstin": gstin.lower(),
        "sector": "trading",
        "rule_pack": "forensic_v1",
        "constitution": "llp",
    })
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["name"] == "Renamed Ltd"
    assert body["gstin"] == gstin  # stored in the canonical upper-case form
    assert body["sector"] == "trading"
    assert body["rule_pack"] == "forensic_v1"
    assert body["constitution"] == "llp"

    activities = {row.action: row for row in _activities(entity_id)}
    assert set(activities) == {
        "entity.name.updated", "entity.gstin.updated", "entity.pan.updated", "entity.sector.updated", "entity.rule_pack.updated", "entity.constitution.updated",
    }
    assert activities["entity.name.updated"].metadata_json == {"before": "H2 Client", "after": "Renamed Ltd"}
    assert activities["entity.gstin.updated"].metadata_json == {"before": None, "after": gstin}
    assert activities["entity.pan.updated"].metadata_json == {"before": None, "after": f"{gstin[2:7]}****{gstin[11]}"}  # follows the GSTIN, masked
    assert activities["entity.sector.updated"].metadata_json == {"before": None, "after": "trading"}
    assert activities["entity.rule_pack.updated"].metadata_json == {"before": None, "after": "forensic_v1"}
    assert activities["entity.constitution.updated"].metadata_json == {"before": None, "after": "llp"}
    for row in activities.values():
        assert row.organization_id == org_id
        assert row.object_type == "entity" and row.object_id == entity_id


def test_patch_logs_only_the_fields_that_actually_changed():
    headers, _ = _register()
    entity_id = _entity(headers, name="Same Name", sector="trading")
    response = _patch(headers, entity_id, {"name": "Same Name", "sector": "trading", "constitution": "company"})
    assert response.status_code == 200, response.text
    assert [row.action for row in _activities(entity_id)] == ["entity.constitution.updated"]


def test_patch_leaves_fields_that_were_not_sent_alone():
    headers, _ = _register()
    entity_id = _entity(headers, name="Keep Me", gstin=_gstin(), sector="services")
    response = _patch(headers, entity_id, {"constitution": "partnership"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["name"], body["gstin"], body["sector"]) == ("Keep Me", _gstin(), "services")
    assert [row.action for row in _activities(entity_id)] == ["entity.constitution.updated"]


def test_patch_with_an_empty_body_changes_nothing_and_logs_nothing():
    headers, _ = _register()
    entity_id = _entity(headers, name="Untouched")
    response = _patch(headers, entity_id, {})
    assert response.status_code == 200, response.text
    assert response.json()["name"] == "Untouched"
    assert _activities(entity_id) == []


def test_explicit_null_clears_gstin_sector_rule_pack_and_constitution():
    headers, _ = _register()
    entity_id = _entity(headers, gstin=_gstin(), sector="trading", rule_pack="forensic_v1", constitution="trust")
    response = _patch(headers, entity_id, {"gstin": None, "sector": None, "rule_pack": None, "constitution": None})
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["gstin"], body["sector"], body["rule_pack"], body["constitution"]) == (None, None, None, None)
    befores = {row.action: row.metadata_json for row in _activities(entity_id)}
    assert befores["entity.constitution.updated"] == {"before": "trust", "after": None}
    assert befores["entity.gstin.updated"] == {"before": _gstin(), "after": None}


def test_blank_gstin_is_treated_as_clearing_it():
    headers, _ = _register()
    entity_id = _entity(headers, gstin=_gstin())
    response = _patch(headers, entity_id, {"gstin": "   "})
    assert response.status_code == 200, response.text
    assert response.json()["gstin"] is None


def test_name_is_trimmed_before_it_is_stored_and_logged():
    headers, _ = _register()
    entity_id = _entity(headers)
    response = _patch(headers, entity_id, {"name": "  Padded Ltd  "})
    assert response.status_code == 200, response.text
    assert response.json()["name"] == "Padded Ltd"
    assert _activities(entity_id)[0].metadata_json == {"before": "H2 Client", "after": "Padded Ltd"}


# --- H2: validation ---


@pytest.mark.parametrize("body", [
    {"rule_pack": "made_up_v9"},
    {"rule_pack": ""},
    {"sector": "aerospace"},
    {"sector": ""},
    {"gstin": "27AAACA1234A1ZX"},  # wrong check character
    {"gstin": "27AAACA1234A"},  # too short
    {"name": ""},
    {"name": "   "},
    {"name": None},
    {"constitution": "cooperative"},
])
def test_patch_rejects_bad_values_and_changes_nothing(body):
    headers, _ = _register()
    entity_id = _entity(headers, name="Before", sector="trading")
    response = _patch(headers, entity_id, body)
    assert response.status_code in (400, 422), response.text
    with TestingSessionLocal() as db:
        entity = db.get(Entity, entity_id)
        assert (entity.name, entity.sector, entity.rule_pack, entity.gstin) == ("Before", "trading", None, None)
    assert _activities(entity_id) == []


def test_bad_rule_pack_is_400_with_a_clear_reason():
    headers, _ = _register()
    entity_id = _entity(headers)
    response = _patch(headers, entity_id, {"rule_pack": "made_up_v9"})
    assert response.status_code == 400
    assert "rule pack" in response.json()["detail"].lower()


def test_bad_gstin_is_400():
    headers, _ = _register()
    entity_id = _entity(headers)
    response = _patch(headers, entity_id, {"gstin": "27AAACA1234A1ZX"})
    assert response.status_code == 400, response.text


def test_bad_sector_is_400():
    headers, _ = _register()
    entity_id = _entity(headers)
    response = _patch(headers, entity_id, {"sector": "aerospace"})
    assert response.status_code == 400, response.text
    assert response.json()["detail"] == "Unsupported sector."


# --- H2: manufacturing_v1 needs the manufacturing sector on the resulting pair ---


def test_manufacturing_pack_alone_on_an_entity_without_a_sector_is_400():
    headers, _ = _register()
    entity_id = _entity(headers)
    response = _patch(headers, entity_id, {"rule_pack": "manufacturing_v1"})
    assert response.status_code == 400, response.text
    assert "manufacturing" in response.json()["detail"]


def test_manufacturing_pack_with_a_non_manufacturing_sector_is_400():
    headers, _ = _register()
    entity_id = _entity(headers, sector="trading")
    response = _patch(headers, entity_id, {"rule_pack": "manufacturing_v1"})
    assert response.status_code == 400, response.text


def test_manufacturing_pack_is_accepted_when_the_same_request_sets_manufacturing():
    headers, _ = _register()
    entity_id = _entity(headers)
    response = _patch(headers, entity_id, {"sector": "manufacturing", "rule_pack": "manufacturing_v1"})
    assert response.status_code == 200, response.text
    assert (response.json()["sector"], response.json()["rule_pack"]) == ("manufacturing", "manufacturing_v1")


def test_changing_the_sector_away_from_manufacturing_is_refused_while_the_pack_needs_it():
    headers, _ = _register()
    entity_id = _entity(headers, sector="manufacturing", rule_pack="manufacturing_v1")
    response = _patch(headers, entity_id, {"sector": "trading"})
    assert response.status_code == 400, response.text
    with TestingSessionLocal() as db:
        assert db.get(Entity, entity_id).sector == "manufacturing"


def test_clearing_the_sector_while_the_pack_needs_it_is_refused():
    headers, _ = _register()
    entity_id = _entity(headers, sector="manufacturing", rule_pack="manufacturing_v1")
    response = _patch(headers, entity_id, {"sector": None})
    assert response.status_code == 400, response.text


def test_clearing_the_pack_frees_the_sector_to_change():
    headers, _ = _register()
    entity_id = _entity(headers, sector="manufacturing", rule_pack="manufacturing_v1")
    response = _patch(headers, entity_id, {"rule_pack": None, "sector": "trading"})
    assert response.status_code == 200, response.text
    assert (response.json()["sector"], response.json()["rule_pack"]) == ("trading", None)


def test_sector_neutral_pack_fits_any_sector():
    headers, _ = _register()
    entity_id = _entity(headers, sector="services")
    response = _patch(headers, entity_id, {"rule_pack": "compliance_v1"})
    assert response.status_code == 200, response.text


# --- H2: roles, tenancy ---


@pytest.mark.parametrize("role", ["admin", "partner", "manager", "preparer"])
def test_every_auditor_role_can_patch(role):
    headers, org_id = _register()
    entity_id = _entity(headers)
    auditor = _user(org_id, role)
    response = _patch(auditor, entity_id, {"name": f"By {role}"})
    assert response.status_code == 200, response.text
    assert response.json()["name"] == f"By {role}"


def test_client_role_cannot_patch_and_nothing_changes():
    headers, org_id = _register()
    entity_id = _entity(headers, name="Client Safe")
    client_headers = _user(org_id, "client")
    response = _patch(client_headers, entity_id, {"name": "Hacked"})
    assert response.status_code == 403, response.text
    with TestingSessionLocal() as db:
        assert db.get(Entity, entity_id).name == "Client Safe"
    assert _activities(entity_id) == []


def test_another_firms_entity_is_404_and_is_not_changed():
    owner, _ = _register()
    entity_id = _entity(owner, name="Owner Firm")
    intruder, _ = _register()
    response = _patch(intruder, entity_id, {"name": "Intruder"})
    assert response.status_code == 404, response.text
    with TestingSessionLocal() as db:
        assert db.get(Entity, entity_id).name == "Owner Firm"


def test_unknown_entity_is_404():
    headers, _ = _register()
    response = _patch(headers, 987654, {"name": "Nobody"})
    assert response.status_code == 404, response.text


def test_patch_without_a_token_is_401():
    headers, _ = _register()
    entity_id = _entity(headers)
    response = client.patch(f"/entities/{entity_id}", json={"name": "Anon"})
    assert response.status_code == 401, response.text
