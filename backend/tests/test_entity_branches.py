"""Multi-branch phase 1: a group entity with branches under it."""

import uuid

from fastapi.testclient import TestClient

from app.main import app
from conftest import sign_up

client = TestClient(app)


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

