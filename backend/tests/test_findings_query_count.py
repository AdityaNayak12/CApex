from datetime import date
from decimal import Decimal

from sqlalchemy import event, select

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
            message=f"mapping {i}", status="PENDING" if i == 1 else "open", explanation="Why it matters", journal_refs=list(range(8)), ledger_account_id=account.id if i == 0 else None,
        )
        evidence = EvidenceFile(organization_id=org.id, engagement_id=engagement.id, name=f"f{i}.pdf", created_by_user_id=user.id)
        db.add_all([finding, evidence])
        db.flush()
        db.add(EvidenceLink(organization_id=org.id, engagement_id=engagement.id, evidence_file_id=evidence.id,
                            target_type="exception", target_id=finding.id, created_by_user_id=user.id))
    db.commit()
    return engagement, {"Authorization": f"Bearer {create_access_token(user.id, org.id)}"}


def _client(count):
    from conftest import TestingSessionLocal
    from fastapi.testclient import TestClient
    from app.main import app

    engagement, headers = _seed(TestingSessionLocal(), count)
    return TestClient(app), engagement.id, headers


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


def test_list_is_slim_and_detail_is_full():
    client, engagement_id, headers = _client(3)
    rows = client.get(f"/engagements/{engagement_id}/findings", headers=headers).json()
    assert not {"explanation", "suggested_action", "source_reference", "resolution_metadata", "account_refs"} & rows[0].keys()
    assert rows[0]["journal_refs"] == [0, 1, 2, 3, 4] and rows[0]["journal_ref_count"] == 8
    full = client.get(f"/engagements/{engagement_id}/findings/{rows[0]['id']}", headers=headers).json()
    assert full["explanation"] == "Why it matters" and full["journal_refs"] == list(range(8))


def test_summary_counts_every_finding_and_maps_legacy_status():
    client, engagement_id, headers = _client(5)
    summary = client.get(f"/engagements/{engagement_id}/findings/summary", headers=headers)
    assert summary.status_code == 200
    assert summary.json() == {"total": 5, "by_status": {"open": 5}, "by_severity": {"warning": 5}, "unassigned": 5, "unmapped_ledgers": 0}


def test_unassigned_counts_open_findings_with_nobody_on_them():
    from conftest import TestingSessionLocal

    client, engagement_id, headers = _client(6)
    with TestingSessionLocal() as db:
        engagement = db.get(Engagement, engagement_id)
        user = db.scalar(select(User).where(User.organization_id == engagement.organization_id))
        rows = db.scalars(select(AuditException).where(AuditException.entity_id == engagement.entity_id).order_by(AuditException.id)).all()
        # rows[1] keeps the old "PENDING" status and rows[0] stays open: both have nobody on them.
        rows[2].assignee_id = user.id  # open, but someone has it
        rows[3].status, rows[3].assignee_id = "assigned", user.id
        rows[4].status = "client_query"  # still open, nobody on it
        rows[5].status = "resolved"  # closed, so it needs nobody
        db.commit()
    summary = client.get(f"/engagements/{engagement_id}/findings/summary", headers=headers).json()
    assert summary["by_status"]["open"] == 3
    assert summary["unassigned"] == 3


def _mixed_findings():
    """Findings across severities, packs and accounts; returns client, engagement id, headers and the rows by message."""
    from conftest import TestingSessionLocal
    from fastapi.testclient import TestClient
    from app.main import app

    db = TestingSessionLocal()
    engagement, headers = _seed(db, 0)
    account = LedgerAccount(entity_id=engagement.entity_id, name="Petty Cash")
    db.add(account)
    db.flush()
    specs = [  # (message, rule_id, severity, account)
        ("dup entries", "FOR-NEAR-DUPLICATE", "error", None),
        ("abnormal balance", "normal_balance_check", "warning", account),
        ("gst mismatch", "SA-GST-1", "info", None),
        ("tds short", "tds_liability_check", "error", None),
        ("idle line", "manufacturing_wip_check", "debug", None),
        ("100% round amount", "FOR-ROUND", "warning", None),
    ]
    for message, rule, severity, acct in specs:  # tds-v1 rows are in scope without a scrutiny run
        db.add(AuditException(entity_id=engagement.entity_id, engagement_id=engagement.id, period_start=PERIOD[0], period_end=PERIOD[1],
                              rule_name=rule, rule_id=rule, rule_version="tds-v1", severity=severity, message=message, status="open",
                              ledger_account_id=acct.id if acct else None))
    db.commit()
    return TestClient(app), engagement.id, headers


def _messages(client, engagement_id, headers, **params):
    response = client.get(f"/engagements/{engagement_id}/findings", headers=headers, params=params)
    assert response.status_code == 200
    return [row["message"] for row in response.json()], response


def test_findings_filter_by_pack_and_severity_bucket():
    client, eid, headers = _mixed_findings()
    assert set(_messages(client, eid, headers, pack="Forensic")[0]) == {"dup entries", "100% round amount"}
    assert set(_messages(client, eid, headers, pack="Compliance")[0]) == {"gst mismatch", "tds short"}
    assert _messages(client, eid, headers, pack="Manufacturing")[0] == ["idle line"]
    assert _messages(client, eid, headers, pack="Core")[0] == ["abnormal balance"]
    assert set(_messages(client, eid, headers, severity_bucket="Critical")[0]) == {"dup entries", "tds short"}
    assert set(_messages(client, eid, headers, severity_bucket="High")[0]) == {"abnormal balance", "100% round amount"}
    assert _messages(client, eid, headers, severity_bucket="Medium")[0] == ["gst mismatch"]
    assert _messages(client, eid, headers, severity_bucket="Low")[0] == ["idle line"]


def test_findings_search_matches_message_rule_account_and_code():
    client, eid, headers = _mixed_findings()
    assert _messages(client, eid, headers, q="petty")[0] == ["abnormal balance"]  # ledger account name
    assert _messages(client, eid, headers, q="normal balance")[0] == ["abnormal balance"]  # rule code with underscores spaced
    assert _messages(client, eid, headers, q="sa-gst")[0] == ["gst mismatch"]
    assert _messages(client, eid, headers, q="100%")[0] == ["100% round amount"]  # % is literal, not a wildcard
    first_id = client.get(f"/engagements/{eid}/findings", headers=headers).json()[-1]["id"]
    assert _messages(client, eid, headers, q=f"F-{first_id:04d}")[0] == ["dup entries"]


def test_findings_sort_by_severity_then_newest_and_total_header():
    client, eid, headers = _mixed_findings()
    messages, response = _messages(client, eid, headers, sort="severity", limit=4)
    assert messages == ["tds short", "dup entries", "100% round amount", "abnormal balance"]
    assert response.headers["X-Total-Count"] == "6"
    assert _messages(client, eid, headers, sort="severity", limit=4, offset=4)[0] == ["gst mismatch", "idle line"]
