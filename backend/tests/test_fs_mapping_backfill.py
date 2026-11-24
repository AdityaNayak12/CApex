import importlib.util
from pathlib import Path

from app.db.models import AccountMapping, Entity, LedgerAccount, Organization
from conftest import TestingSessionLocal

MIGRATION = Path(__file__).parents[1] / "alembic" / "versions" / "20261125_fs_mapping_line_codes.py"


def test_backfill_fills_exact_label_matches_only():
    spec = importlib.util.spec_from_file_location("fs_mapping_line_codes", MIGRATION)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    with TestingSessionLocal() as db:
        org = Organization(name="Firm")
        db.add(org)
        db.flush()
        company = Entity(organization_id=org.id, name="A Pvt Ltd", materiality_threshold=100, constitution="company")
        no_constitution = Entity(organization_id=org.id, name="B", materiality_threshold=100)
        db.add_all([company, no_constitution])
        db.flush()
        cases = [  # entity, line_item, expected line_code
            (company, "Trade payables", "BS.CL.TP"),
            (company, " Revenue from operations ", "PL.IN.REV"),
            (company, "trade payables", None),  # not an exact label
            (company, "Sundry creditors", None),  # free text stays unmapped
            (no_constitution, "Trade payables", None),  # no pack to match against
        ]
        rows = []
        for n, (entity, line_item, _) in enumerate(cases):
            account = LedgerAccount(entity_id=entity.id, name=f"L{n}")
            db.add(account)
            db.flush()
            rows.append(AccountMapping(entity_id=entity.id, ledger_account_id=account.id, financial_year=2025, line_item=line_item, review_state="APPROVED"))
        reviewed = AccountMapping(entity_id=company.id, ledger_account_id=rows[0].ledger_account_id, financial_year=2024, line_item="Trade payables", line_code="BS.CL.OCL", review_state="APPROVED")
        db.add_all([*rows, reviewed])
        db.commit()

        migration._backfill(db.connection())
        db.commit()
        db.expire_all()
        assert [row.line_code for row in rows] == [expected for *_, expected in cases]
        assert reviewed.line_code == "BS.CL.OCL"  # an existing code is never overwritten
        assert all(row.review_state == "APPROVED" for row in rows)
