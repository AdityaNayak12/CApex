import inspect
import re
from datetime import date
from decimal import Decimal
from pathlib import Path

from sqlalchemy import select

from app.audit.evidence import EvidenceRequest
from app.audit.next_steps import CATALOGUE, next_steps, request_documents
from app.audit.planning import Engagement
from app.auth.security import hash_password
from app.db.models import AuditException, Entity, Organization, User
from app.routers.ais import FINDING_CODES as AIS_CODES
from app.routers.payroll import FINDING_CODES as PAYROLL_CODES
from app.routers.tds import FINDING_CODES as TDS_CODES
from app.rules import forensics

RULES = Path(__file__).parents[1] / "app" / "rules"


def test_every_rule_that_raises_a_finding_has_a_next_step():
    core = {name for file in ("engine.py", "compliance.py", "manufacturing.py") for name in re.findall(r'rule_name="([^"]+)"', (RULES / file).read_text())}
    expected = core | {f"TDS-{code}" for code in TDS_CODES} | {f"AIS-{code}" for code in AIS_CODES} | {f"{scheme}-{code}" for scheme in ("PF", "ESI") for code in PAYROLL_CODES}
    assert len(core) >= 12
    assert sorted(expected - CATALOGUE.keys()) == []
    # Forensic rules store their own action on every finding: the helper that builds them does not accept one without it.
    assert inspect.signature(forensics._finding).parameters["action"].default is inspect.Parameter.empty


def _finding(engagement, rule, status="open", action=None, fingerprint=None):
    return AuditException(entity_id=engagement.entity_id, engagement_id=engagement.id, period_start=date(2025, 4, 1), period_end=date(2026, 3, 31),
                          rule_name=rule, severity="error", message=f"{rule} hit", status=status, suggested_action=action,
                          fingerprint=fingerprint or rule.ljust(64, "0")[:64])


def test_request_documents_skips_closed_findings_and_rules_without_documents(db_session_fixture):
    from conftest import TestingSessionLocal
    db = TestingSessionLocal()
    org = Organization(name="Firm NS")
    db.add(org)
    db.flush()
    user = User(email="ns@example.com", organization_id=org.id, role="preparer", hashed_password=hash_password("password-123"), email_verified=True)
    entity = Entity(organization_id=org.id, name="Client NS", materiality_threshold=Decimal("100"))
    db.add_all([user, entity])
    db.flush()
    engagement = Engagement(organization_id=org.id, entity_id=entity.id, name="FY25", period_start=date(2025, 4, 1), period_end=date(2026, 3, 31))
    db.add(engagement)
    db.flush()

    wanted = _finding(engagement, "debtor_credit_balance")
    resolved = _finding(engagement, "suspense_account_nonzero", status="resolved")
    auditor_only = _finding(engagement, "ANALYTICS-MAPPING")
    forensic = _finding(engagement, "FOR-MANUAL", action="Inspect approval.")
    db.add_all([wanted, resolved, auditor_only, forensic])
    created = request_documents(db, engagement, user, [wanted, resolved, auditor_only, forensic])
    assert [row.finding_fingerprint for row in created] == [wanted.fingerprint]
    assert created[0].title == "Debtor with a credit balance: Entity-wide"

    again = _finding(engagement, "debtor_credit_balance")  # the same finding from a re-run
    db.add(again)
    assert request_documents(db, engagement, user, [again]) == []
    assert len(db.scalars(select(EvidenceRequest).where(EvidenceRequest.engagement_id == engagement.id)).all()) == 1

    assert next_steps(forensic) == ("Inspect approval.", [])
    action, documents = next_steps(wanted)
    assert action.startswith("Confirm whether this is an advance from the customer") and "Balance confirmation from the customer" in documents
    db.rollback()
    db.close()
