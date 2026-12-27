import uuid
from datetime import date

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.audit.controls import ReviewPoint
from app.audit.evidence import EvidenceFile, EvidenceRequest
from app.audit.planning import EngagementMember
from app.audit.reconciliations import Reconciliation
from app.audit.workpapers import Workpaper
from app.clock import utcnow
from app.auth.security import create_access_token, hash_password
from app.db.models import AuditException, User
from app.main import app
from conftest import TestingSessionLocal, sign_up

client = TestClient(app)
PASSWORD = "Password123!"


def _register():
    response = sign_up(client, {"organization_name": f"Search Firm {uuid.uuid4().hex}", "email": f"{uuid.uuid4().hex[:8]}@example.com", "password": PASSWORD})
    assert response.status_code == 200, response.text
    with TestingSessionLocal() as db:
        user = db.scalar(select(User).where(User.email == response.json()["email"]))
        return {"Authorization": f"Bearer {response.json()['access_token']}"}, user.organization_id


def _user(org_id: int, role: str):
    with TestingSessionLocal() as db:
        user = User(organization_id=org_id, email=f"{uuid.uuid4().hex[:8]}@example.com", hashed_password=hash_password(PASSWORD), role=role)
        db.add(user)
        db.commit()
        return {"Authorization": f"Bearer {create_access_token(user.id, org_id)}"}, user.id


def _engagement(headers) -> tuple[int, int]:
    entity = client.post("/entities", headers=headers, json={"name": f"Client {uuid.uuid4().hex[:6]}", "materiality_threshold": "1000.00"}).json()["id"]
    response = client.post("/engagements", headers=headers, json={"entity_id": entity, "name": "FY25", "period_start": "2025-04-01", "period_end": "2026-03-31"})
    assert response.status_code == 201, response.text
    return response.json()["id"], entity


def _seed(org: int, engagement: int, entity: int, tag: str):
    with TestingSessionLocal() as db:
        db.add_all([
            EvidenceRequest(organization_id=org, engagement_id=engagement, title=f"{tag} bank statement", status="requested", published_at=utcnow()),
            EvidenceRequest(organization_id=org, engagement_id=engagement, title=f"{tag} draft ledger request", status="requested"),
            EvidenceFile(organization_id=org, engagement_id=engagement, name=f"{tag}-confirmation.pdf"),
            Workpaper(organization_id=org, engagement_id=engagement, entity_id=entity, workpaper_type="lead_schedule", name=f"{tag} lead schedule"),
            ReviewPoint(organization_id=org, engagement_id=engagement, title=f"Check {tag} cut-off"),
            Reconciliation(organization_id=org, engagement_id=engagement, entity_id=entity, kind=f"{tag}_gstr"),
            AuditException(
                engagement_id=engagement, entity_id=entity, period_start=date(2025, 4, 1), period_end=date(2026, 3, 31), rule_name="analytics_variance",
                rule_id="ANALYTICS-VARIANCE", rule_version="analytics-v1", severity="warning", message=f"Account {tag} Traders variance exceeds the configured threshold.",
            ),
        ])
        db.commit()


def test_search_needs_a_login_and_a_real_query():
    headers, _ = _register()
    engagement, _ = _engagement(headers)
    assert client.get(f"/engagements/{engagement}/search?q=bank").status_code == 401
    assert client.get(f"/engagements/{engagement}/search?q=b", headers=headers).status_code == 422
    assert client.get(f"/engagements/{engagement}/search?q=%20%20%20", headers=headers).json() == {"results": []}


def test_search_finds_each_kind_in_the_engagement():
    headers, org = _register()
    engagement, entity = _engagement(headers)
    _seed(org, engagement, entity, "Kotak")

    results = client.get(f"/engagements/{engagement}/search?q=kotak", headers=headers).json()["results"]

    assert sorted(r["kind"] for r in results) == ["evidence_file", "evidence_request", "evidence_request", "finding", "reconciliation", "review_point", "workpaper"]
    finding = next(r for r in results if r["kind"] == "finding")
    assert "Kotak Traders" in finding["title"] and finding["detail"].startswith("Finding F-")
    assert client.get(f"/engagements/{engagement}/search?q=nomatch", headers=headers).json() == {"results": []}


def test_search_does_not_cross_engagements_or_firms():
    headers, org = _register()
    mine, entity = _engagement(headers)
    other_in_firm, other_entity = _engagement(headers)
    _seed(org, other_in_firm, other_entity, "Kotak")
    foreign_headers, foreign_org = _register()
    foreign, foreign_entity = _engagement(foreign_headers)
    _seed(foreign_org, foreign, foreign_entity, "Kotak")

    assert client.get(f"/engagements/{mine}/search?q=kotak", headers=headers).json() == {"results": []}
    assert client.get(f"/engagements/{foreign}/search?q=kotak", headers=headers).status_code == 404


def test_search_treats_wildcards_literally_and_caps_each_kind():
    headers, org = _register()
    engagement, entity = _engagement(headers)
    with TestingSessionLocal() as db:
        db.add_all([ReviewPoint(organization_id=org, engagement_id=engagement, title=f"Follow up {i}") for i in range(8)] + [ReviewPoint(organization_id=org, engagement_id=engagement, title="100% sure")])
        db.commit()

    assert len(client.get(f"/engagements/{engagement}/search?q=follow", headers=headers).json()["results"]) == 5
    assert client.get(f"/engagements/{engagement}/search?q=%25%25", headers=headers).json() == {"results": []}  # '%%' is literal text, not "match everything"
    assert [r["title"] for r in client.get(f"/engagements/{engagement}/search?q=0%25%20s", headers=headers).json()["results"]] == ["100% sure"]


def test_a_client_finds_only_evidence_on_their_own_engagement():
    headers, org = _register()
    engagement, entity = _engagement(headers)
    other, other_entity = _engagement(headers)
    client_headers, client_id = _user(org, "client")
    with TestingSessionLocal() as db:
        db.add(EngagementMember(engagement_id=engagement, user_id=client_id, role="client"))
        db.add(EvidenceFile(organization_id=org, engagement_id=engagement, name="Kotak statement.pdf", created_by_user_id=client_id))
        db.commit()
    _seed(org, engagement, entity, "Kotak")
    _seed(org, other, other_entity, "Kotak")

    mine = client.get(f"/engagements/{engagement}/search?q=kotak", headers=client_headers).json()["results"]

    assert sorted(r["kind"] for r in mine) == ["evidence_file", "evidence_request"]  # the unsent draft and the firm's own file stay hidden
    assert "Kotak statement.pdf" in {r["title"] for r in mine}
    assert client.get(f"/engagements/{other}/search?q=kotak", headers=client_headers).status_code == 404
