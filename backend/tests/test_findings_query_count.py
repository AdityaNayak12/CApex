from datetime import date
from decimal import Decimal

from sqlalchemy import event

from app.audit.evidence import EvidenceFile, EvidenceLink
from app.audit.planning import Engagement
from app.auth.security import create_access_token, hash_password
from app.db.models import AuditException, Entity, LedgerAccount, Organization, User

PERIOD = (date(2025, 4, 1), date(2026, 3, 31))


def _seed(db, count):
    org = Organization(name="Firm")
    db.add(org)
    db.flush()
    user = User(email="auditor@example.com", organization_id=org.id, role="preparer", hashed_password=hash_password("password-123"), email_verified=True)
    entity = Entity(organization_id=org.id, name="Client", materiality_threshold=Decimal("100"))
    db.add_all([user, entity])
    db.flush()
    engagement = Engagement(organization_id=org.id, entity_id=entity.id, name="FY25", period_start=PERIOD[0], period_end=PERIOD[1])
    account = LedgerAccount(entity_id=entity.id, name="Cash")
    db.add_all([engagement, account])
    db.flush()
    for i in range(count):
        finding = AuditException(
            entity_id=entity.id, engagement_id=None, period_start=PERIOD[0], period_end=PERIOD[1],
            rule_name="analytics_mapping", rule_id="ANALYTICS-MAPPING", rule_version="analytics-v1", severity="warning",
            message=f"mapping {i}", status="open", ledger_account_id=account.id if i == 0 else None,
        )
        evidence = EvidenceFile(organization_id=org.id, engagement_id=engagement.id, name=f"f{i}.pdf", created_by_user_id=user.id)
        db.add_all([finding, evidence])
        db.flush()
        db.add(EvidenceLink(organization_id=org.id, engagement_id=engagement.id, evidence_file_id=evidence.id,
                            target_type="exception", target_id=finding.id, created_by_user_id=user.id))
    db.commit()
    return engagement, {"Authorization": f"Bearer {create_access_token(user.id, org.id)}"}


def _list_with_query_count(count):
    from conftest import TestingSessionLocal, engine
    from fastapi.testclient import TestClient
    from app.main import app

    db = TestingSessionLocal()
    engagement, headers = _seed(db, count)
    queries = []

    def _count(conn, cursor, statement, *args):
        queries.append(statement)

    event.listen(engine, "before_cursor_execute", _count)
    try:
        response = TestClient(app).get(f"/engagements/{engagement.id}/findings", headers=headers)
    finally:
        event.remove(engine, "before_cursor_execute", _count)
    assert response.status_code == 200
    return response.json(), len(queries)


def test_findings_list_query_count_with_many_rows():
    rows, queries = _list_with_query_count(40)
    assert len(rows) == 40 and all(row["evidence_refs"] for row in rows)
    assert queries < 15  # legacy rows (no engagement_id) cost one lookup each before; now one per period
    assert {row["ledger_account_name"] for row in rows} == {"Cash", None}
