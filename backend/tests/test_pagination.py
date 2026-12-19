from datetime import date
from decimal import Decimal

from fastapi.testclient import TestClient

from app.audit.planning import Engagement
from app.auth.security import create_access_token, hash_password
from app.db.models import AuditException, Entity, Organization, User
from app.main import app
from app.pagination import MAX_PAGE_SIZE
from conftest import TestingSessionLocal

client = TestClient(app)
START, END = date(2025, 4, 1), date(2026, 3, 31)


def _seed(count: int) -> tuple[dict[str, str], int, int]:
    db = TestingSessionLocal()
    org = Organization(name="Firm")
    db.add(org)
    db.flush()
    user = User(email="pager@example.com", organization_id=org.id, role="preparer", hashed_password=hash_password("password-1234"))
    entity = Entity(organization_id=org.id, name="Client", materiality_threshold=Decimal("100"))
    db.add_all([user, entity])
    db.flush()
    engagement = Engagement(organization_id=org.id, entity_id=entity.id, name="FY25", period_start=START, period_end=END)
    db.add(engagement)
    db.flush()
    db.add_all(AuditException(entity_id=entity.id, engagement_id=engagement.id, period_start=START, period_end=END,
                              rule_name="TDS-RATE", rule_id="TDS-RATE", rule_version="tds-v1", severity="warning", message=f"finding {i}",
                              status="open", fingerprint=f"{i:064d}")
               for i in range(count))
    db.commit()
    headers = {"Authorization": f"Bearer {create_access_token(user.id, org.id)}"}
    ids = (engagement.id, entity.id)
    db.close()
    return headers, *ids


def test_findings_are_paged_with_a_total():
    headers, engagement_id, _ = _seed(7)
    everything = client.get(f"/engagements/{engagement_id}/findings", headers=headers)
    assert everything.headers["X-Total-Count"] == "7" and len(everything.json()) == 7

    page = client.get(f"/engagements/{engagement_id}/findings?limit=3&offset=3", headers=headers)
    assert page.headers["X-Total-Count"] == "7"
    assert [row["id"] for row in page.json()] == [row["id"] for row in everything.json()][3:6]


def test_exceptions_are_paged_with_a_total():
    headers, _, entity_id = _seed(5)
    url = f"/entities/{entity_id}/exceptions?period_start={START}&period_end={END}"
    everything = client.get(url, headers=headers).json()
    page = client.get(url + "&limit=2&offset=4", headers=headers)
    assert page.headers["X-Total-Count"] == "5"
    assert [row["id"] for row in page.json()] == [row["id"] for row in everything][4:]


def test_page_size_is_capped():
    headers, engagement_id, _ = _seed(1)
    assert client.get(f"/engagements/{engagement_id}/findings?limit={MAX_PAGE_SIZE + 1}", headers=headers).status_code == 422
    assert client.get(f"/engagements/{engagement_id}/findings?offset=-1", headers=headers).status_code == 422


def test_browser_can_read_the_total_across_origins():
    res = client.get("/health", headers={"Origin": "http://localhost:5173"})
    assert "X-Total-Count" in res.headers["access-control-expose-headers"]


def test_json_responses_are_gzipped_when_the_client_accepts_it():
    headers, engagement_id, _ = _seed(40)
    big = client.get(f"/engagements/{engagement_id}/findings", headers={**headers, "Accept-Encoding": "gzip"})
    assert big.headers.get("content-encoding") == "gzip" and len(big.json()) == 40
    assert "content-encoding" not in client.get(f"/engagements/{engagement_id}/findings", headers={**headers, "Accept-Encoding": "identity"}).headers
