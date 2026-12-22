"""Multi-branch phases 1-3: a group entity with branches, and one findings queue read across them."""

import uuid
from datetime import date
from decimal import Decimal

from fastapi.testclient import TestClient

from app.audit.planning import Engagement
from app.auth.security import create_access_token, hash_password
from app.db.models import AuditException, Entity, Organization, User
from app.main import app
from conftest import TestingSessionLocal, sign_up

client = TestClient(app)
FY = (date(2025, 4, 1), date(2026, 3, 31))


def _register() -> dict[str, str]:
    response = sign_up(client, {"organization_name": f"Firm {uuid.uuid4().hex}", "email": f"{uuid.uuid4().hex}@example.com", "password": "Password123!"})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _entity(headers, **extra):
    return client.post("/entities", headers=headers, json={"name": "Client", "materiality_threshold": "1000.00", **extra})


def test_branch_is_created_under_a_group_with_its_tan():
    headers = _register()
    group = _entity(headers, name="Group Ltd").json()["id"]
    branch = _entity(headers, name="Pune branch", parent_entity_id=group, tan=" pnea12345b ")
    assert branch.status_code == 201, branch.text
    assert (branch.json()["parent_entity_id"], branch.json()["tan"]) == (group, "PNEA12345B")
    listed = {row["id"]: row["parent_entity_id"] for row in client.get("/entities", headers=headers).json()}
    assert listed == {group: None, branch.json()["id"]: group}


def test_branch_rules_one_level_same_firm_valid_tan():
    headers = _register()
    group = _entity(headers).json()["id"]
    branch = _entity(headers, parent_entity_id=group).json()["id"]
    assert _entity(headers, parent_entity_id=branch).status_code == 400  # a branch of a branch
    assert _entity(headers, tan="BADTAN").status_code == 400
    assert _entity(_register(), parent_entity_id=group).status_code == 400  # another firm's group
    assert client.patch(f"/entities/{group}", headers=headers, json={"parent_entity_id": branch}).status_code == 400  # group has branches
    assert client.patch(f"/entities/{group}", headers=headers, json={"parent_entity_id": group}).status_code == 400
    # A group with branches cannot be deleted until they are detached.
    assert client.delete(f"/entities/{group}", headers=headers).status_code == 409
    detached = client.patch(f"/entities/{branch}", headers=headers, json={"parent_entity_id": None})
    assert detached.status_code == 200 and detached.json()["parent_entity_id"] is None
    assert client.delete(f"/entities/{group}", headers=headers).status_code == 204



MUMBAI = "27AAPFU0939F1ZV"  # PAN AAPFU0939F
SURAT = "24AAPFU0939F1Z1"  # same PAN, Gujarat
OTHER = "27AABCS1429B1ZU"  # PAN AABCS1429B


def test_branches_share_the_company_pan():
    headers = _register()
    group = _entity(headers, name="Group", gstin=MUMBAI).json()["id"]
    # Same PAN in another state: fine. No GSTIN: takes the company's PAN.
    assert _entity(headers, name="Surat", parent_entity_id=group, gstin=SURAT).json()["pan"] == "AAPFU0939F"
    bare = _entity(headers, name="Depot", parent_entity_id=group)
    assert bare.json()["pan"] == "AAPFU0939F"
    # A GSTIN or PAN carrying another PAN is refused, on create and on edit.
    refused = _entity(headers, name="Typo", parent_entity_id=group, gstin=OTHER)
    assert refused.status_code == 400 and "share one PAN" in refused.json()["detail"]
    assert _entity(headers, parent_entity_id=group, pan="AABCS1429B").status_code == 400
    assert client.patch(f"/entities/{bare.json()['id']}", headers=headers, json={"gstin": OTHER}).status_code == 400
    assert client.patch(f"/entities/{group}", headers=headers, json={"gstin": OTHER}).status_code == 400  # the group too
    # Attaching an entity with another PAN is refused; one with no PAN is fine.
    stranger = _entity(headers, name="Other Co", gstin=OTHER).json()["id"]
    assert client.patch(f"/entities/{stranger}", headers=headers, json={"parent_entity_id": group}).status_code == 400
    loose = _entity(headers, name="Loose").json()["id"]
    attached = client.patch(f"/entities/{loose}", headers=headers, json={"parent_entity_id": group})
    assert attached.status_code == 200 and attached.json()["pan"] == "AAPFU0939F"


def test_first_branch_sets_the_pan_when_the_group_has_none():
    headers = _register()
    group = _entity(headers, name="Group").json()["id"]
    assert _entity(headers, name="HO", parent_entity_id=group, gstin=MUMBAI).status_code == 201
    assert _entity(headers, name="Typo", parent_entity_id=group, gstin=OTHER).status_code == 400
    assert _entity(headers, name="Depot", parent_entity_id=group).json()["pan"] == "AAPFU0939F"

def _finding(db, entity, code):
    row = AuditException(entity_id=entity.id, period_start=FY[0], period_end=FY[1], rule_name=code, rule_id="ANALYTICS-VARIANCE",
                         rule_version="analytics-v1", severity="warning", message=code, status="open")
    db.add(row)
    return row


def test_group_queue_reads_every_branch_and_filters_by_branch():
    db = TestingSessionLocal()
    org = Organization(name=f"Firm {uuid.uuid4().hex}")
    db.add(org)
    db.flush()
    user = User(email=f"{uuid.uuid4().hex}@example.com", organization_id=org.id, role="preparer", hashed_password=hash_password("password-123"), email_verified=True)
    group = Entity(organization_id=org.id, name="Group", materiality_threshold=Decimal("100"))
    db.add_all([user, group])
    db.flush()
    ho = Entity(organization_id=org.id, name="Head office", materiality_threshold=Decimal("100"), parent_entity_id=group.id)
    pune = Entity(organization_id=org.id, name="Pune", materiality_threshold=Decimal("100"), parent_entity_id=group.id)
    other = Entity(organization_id=org.id, name="Unrelated", materiality_threshold=Decimal("100"))
    db.add_all([ho, pune, other])
    db.flush()
    engagements = {e: Engagement(organization_id=org.id, entity_id=e.id, name="FY25", period_start=FY[0], period_end=FY[1]) for e in (group, ho, pune, other)}
    # A branch engagement for another year stays out of this year's group queue.
    db.add(Engagement(organization_id=org.id, entity_id=pune.id, name="FY24", period_start=date(2024, 4, 1), period_end=date(2025, 3, 31)))
    db.add_all(engagements.values())
    db.flush()
    ho_finding, pune_finding, _ = _finding(db, ho, "ho"), _finding(db, pune, "pune"), _finding(db, other, "other")
    db.commit()
    headers = {"Authorization": f"Bearer {create_access_token(user.id, org.id)}"}

    group_id = engagements[group].id
    rows = client.get(f"/engagements/{group_id}/findings", headers=headers).json()
    assert {(r["id"], r["entity_id"]) for r in rows} == {(ho_finding.id, ho.id), (pune_finding.id, pune.id)}
    only_pune = client.get(f"/engagements/{group_id}/findings", headers=headers, params={"branch_entity_id": pune.id}).json()
    assert [r["id"] for r in only_pune] == [pune_finding.id]
    assert client.get(f"/engagements/{group_id}/findings/summary", headers=headers).json()["total"] == 2
    assert client.get(f"/engagements/{group_id}/findings/summary", headers=headers, params={"branch_entity_id": ho.id}).json()["total"] == 1
    # A branch's own queue is unchanged: only its findings.
    assert [r["id"] for r in client.get(f"/engagements/{engagements[pune].id}/findings", headers=headers).json()] == [pune_finding.id]
    db.close()
