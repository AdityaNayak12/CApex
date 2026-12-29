import io
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import openpyxl
import pytest
from sqlalchemy import func, select

from app.db.models import BalanceCheckpoint, ImportBatch
from app.ingestion.baseline import BaselineValidationError, normalize_balance_checkpoint_xlsx
from app.ingestion.trial_balance import TrialBalanceFormatError, detect_trial_balance_mapping, compare_to_books, read_trial_balance_xlsx

from tests.test_baseline_ingestion import _stage, baseline_session  # noqa: F401  (fixture)


def _xlsx(rows, merge=()):
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    for row in rows:
        sheet.append(row)
    for cells in merge:
        sheet.merge_cells(cells)
    out = io.BytesIO()
    workbook.save(out)
    return out.getvalue()


def _tally_layout(ledgers):
    """Tally's Excel export: title rows, 'Particulars' with the period, merged 'Closing Balance' over Debit/Credit."""
    rows = [
        ["Baseline Test Entity"],
        ["Trial Balance"],
        ["Particulars", "Baseline Test Entity\n1-Apr-24 to 31-Mar-25", None],
        [None, "Closing Balance", None],
        [None, "Debit", "Credit"],
        *ledgers,
        ["Grand Total", 100, 100],
    ]
    return _xlsx(rows, merge=("B4:C4",))


def test_reads_tally_stacked_header_with_debit_credit_columns():
    rows, layout = read_trial_balance_xlsx(_tally_layout([
        ["Current Assets", 100, None],
        ["Cash", 100, None],
        ["Capital", None, 60],
        ["Revenue", None, 40],
    ]))
    assert layout == {"header_row": 3, "has_opening": False, "has_closing": True, "has_code": False, "has_group": False}
    assert [(r.name, r.closing) for r in rows] == [
        ("Current Assets", Decimal("100.00")),
        ("Cash", Decimal("100.00")),
        ("Capital", Decimal("-60.00")),
        ("Revenue", Decimal("-40.00")),
    ]


def test_reads_single_header_with_dr_cr_text_and_opening():
    rows, layout = read_trial_balance_xlsx(_xlsx([
        ["Ledger Code", "Particulars", "Opening Balance", "Debit", "Credit", "Closing Balance"],
        ["1000", "Cash", "50.00 Dr", 70, 20, "1,00.00 Dr"],
        ["2000", "Capital", "(50.00)", 0, 10, "60.00 Cr"],
    ]))
    assert layout["has_opening"] and layout["has_closing"] and layout["has_code"]
    assert [(r.code, r.opening, r.closing) for r in rows] == [
        ("1000", Decimal("50.00"), Decimal("100.00")),
        ("2000", Decimal("-50.00"), Decimal("-60.00")),
    ]


def test_plain_debit_credit_sheet_is_a_closing_trial_balance():
    rows, layout = read_trial_balance_xlsx(_xlsx([["Account Name", "Debit", "Credit"], ["Cash", 10, None], ["Sales", None, 10]]))
    assert layout["has_closing"] and not layout["has_opening"]
    assert [r.closing for r in rows] == [Decimal("10.00"), Decimal("-10.00")]


def test_sheet_without_ledger_column_is_rejected():
    with pytest.raises(TrialBalanceFormatError, match="No trial balance header"):
        read_trial_balance_xlsx(_xlsx([["Foo", "Bar"], [1, 2]]))


def test_compare_flags_differences_and_missing_ledgers_only():
    accounts = [SimpleNamespace(id=i, name=n, external_code=None) for i, n in [(1, "Cash"), (2, "Capital"), (3, "Revenue"), (4, "Rent")]]
    rows, _ = read_trial_balance_xlsx(_xlsx([
        ["Particulars", "Closing Balance"],
        ["Current Assets", 100],      # group row: no ledger, listed as unmatched without a finding
        ["cash ", 100],               # agrees (name match ignores case and spacing)
        ["Capital", -55],             # differs by 5
        ["Revenue", "40.50 Cr"],      # within the ₹1 tolerance
        ["Suspense", 7],              # not in the books
    ]))
    report = compare_to_books(rows, accounts, {1: Decimal("100"), 2: Decimal("-60"), 3: Decimal("-40"), 4: Decimal("12")})
    status = {line["name"]: line["status"] for line in report["lines"]}
    assert status == {
        "Cash": "agrees", "Capital": "differs", "Revenue": "agrees", "Rent": "missing_in_client_tb",
        "Current Assets": "not_in_books", "Suspense": "not_in_books",
    }
    capital = next(line for line in report["lines"] if line["name"] == "Capital")
    assert capital["difference"] == Decimal("5.00")


def test_trial_balance_export_becomes_the_opening_baseline(baseline_session):  # noqa: F811
    session, entity_id = baseline_session
    contents = _tally_layout([
        ["Current Assets", 100, None],
        ["Cash", 100, None],
        ["Capital", None, 100],
    ])
    batch = _stage(session, entity_id, contents)
    report = normalize_balance_checkpoint_xlsx(contents, entity_id, session, import_batch_id=batch.id)

    assert report["baseline_coverage"]["complete"] is True
    checkpoints = {c.ledger_account.name: c for c in session.scalars(select(BalanceCheckpoint).where(BalanceCheckpoint.import_batch_id == batch.id))}
    assert {n: c.balance for n, c in checkpoints.items()} == {"Cash": Decimal("100.00"), "Capital": Decimal("-100.00"), "Revenue": Decimal("0.00")}
    assert {c.balance_date for c in checkpoints.values()} == {date(2025, 3, 31)}
    layout = session.get(ImportBatch, batch.id).source_metadata["trial_balance_layout"]
    assert layout["assumed_zero_accounts"] == ["Revenue"]


def test_unbalanced_trial_balance_names_the_rows_it_could_not_match(baseline_session):  # noqa: F811
    session, entity_id = baseline_session
    contents = _tally_layout([["Cash", 100, None], ["Capital", None, 60], ["Reserves", None, 40]])
    batch = _stage(session, entity_id, contents)
    with pytest.raises(BaselineValidationError, match="Rows not matched to a ledger in the books: Reserves"):
        normalize_balance_checkpoint_xlsx(contents, entity_id, session, import_batch_id=batch.id)


def test_missing_balance_column_is_reported(baseline_session):  # noqa: F811
    session, entity_id = baseline_session
    contents = _tally_layout([["Cash", 100, None], ["Capital", None, 100]])
    batch = _stage(session, entity_id, contents)
    with pytest.raises(BaselineValidationError, match="no opening balance column"):
        normalize_balance_checkpoint_xlsx(contents, entity_id, session, import_batch_id=batch.id, balance_column="opening")


def test_client_trial_balance_route_raises_findings_for_differences(db_session_fixture, monkeypatch):
    from conftest import TestingSessionLocal
    from fastapi.testclient import TestClient

    import app.routers.analytics as analytics_router
    from app.audit.planning import Engagement
    from app.auth.security import create_access_token, hash_password
    from app.db.models import AuditException, Entity, FinancialPeriod, LedgerAccount, Organization, TrialBalanceSnapshot, User
    from app.main import app

    db = TestingSessionLocal()
    organization = Organization(name="TB firm")
    db.add(organization)
    db.flush()
    user = User(organization_id=organization.id, email="tb@example.com", hashed_password=hash_password("password-123"), email_verified=True, role="manager")
    entity = Entity(organization_id=organization.id, name="TB client", materiality_threshold=Decimal("100"))
    db.add_all([user, entity])
    db.flush()
    engagement = Engagement(organization_id=organization.id, entity_id=entity.id, name="FY25", period_start=date(2025, 4, 1), period_end=date(2026, 3, 31))
    cash = LedgerAccount(entity_id=entity.id, external_code="1100", name="Cash")
    capital = LedgerAccount(entity_id=entity.id, external_code="2100", name="Capital")
    db.add_all([engagement, cash, capital])
    db.flush()
    period = FinancialPeriod(entity_id=entity.id, period_start=date(2025, 4, 1), period_end=date(2026, 3, 31), source="gl_upload")
    db.add(period)
    db.flush()
    batch = ImportBatch(entity_id=entity.id, financial_period_id=period.id, source="gl_upload", original_filename="gl.xlsx", content_sha256="b" * 64, status="ACTIVE")
    db.add(batch)
    db.flush()
    for account, closing in ((cash, Decimal("120")), (capital, Decimal("-120"))):
        db.add(TrialBalanceSnapshot(import_batch_id=batch.id, entity_id=entity.id, ledger_account_id=account.id, period_start=date(2025, 4, 1),
                                    period_end=date(2026, 3, 31), opening_balance=0, total_debits=0, total_credits=0, closing_balance=closing))
    db.commit()
    monkeypatch.setattr(analytics_router, "dataset_summary", lambda *_args: {"active_batch_ids": [batch.id], "baseline_batch_ids": [], "financial_year": 2025})

    client = TestClient(app)
    headers = {"Authorization": f"Bearer {create_access_token(user.id, organization.id)}"}
    contents = _xlsx([["Particulars", "Closing Balance"], ["Cash", 120], ["Capital", -100], ["Suspense", -20]])

    def post(contents=contents, filename="tb.xlsx"):
        return client.post(f"/engagements/{engagement.id}/analytics/client-trial-balance", headers=headers,
                           files={"file": (filename, contents, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")})

    response = post()
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["counts"] == {"agrees": 1, "differs": 1, "not_in_books": 1}
    assert body["finding_count"] == 1
    findings = db.scalars(select(AuditException).where(AuditException.engagement_id == engagement.id)).all()
    assert [(f.rule_id, f.ledger_account_id) for f in findings] == [("ANALYTICS-TB-AGREEMENT", capital.id)]
    assert "shows -100.00, the books show -120.00 (difference 20.00)" in findings[0].message

    assert post().json()["finding_count"] == 1  # same file again: no duplicate finding
    assert db.scalar(select(func.count()).select_from(AuditException).where(AuditException.engagement_id == engagement.id)) == 1

    def queue():
        listed = client.get(f"/engagements/{engagement.id}/findings", headers=headers).json()
        assert client.get(f"/engagements/{engagement.id}/findings/summary", headers=headers).json()["total"] == len(listed)
        return {(f["id"], f["ledger_account_name"], f["status"]) for f in listed}

    first_id = findings[0].id
    assert queue() == {(first_id, "Capital", "open")}

    # A revised file keeps the difference that is still there and adds the new one.
    revised = _xlsx([["Particulars", "Closing Balance"], ["Cash", 90], ["Capital", -100]])
    assert post(revised, "tb-v2.xlsx").json()["finding_count"] == 2
    listed = queue()
    assert {(name, state) for _, name, state in listed} == {("Capital", "open"), ("Cash", "open")}
    assert (first_id, "Capital", "open") in listed

    # Once the client's file agrees, untouched differences go; one an auditor worked on stays.
    updated = client.patch(f"/engagements/{engagement.id}/findings/{first_id}", headers=headers, json={"status": "investigating"})
    assert updated.status_code == 200, updated.text
    agreed = _xlsx([["Particulars", "Closing Balance"], ["Cash", 120], ["Capital", -120]])
    assert post(agreed, "tb-v3.xlsx").json()["finding_count"] == 0
    assert queue() == {(first_id, "Capital", "investigating")}
    db.close()


def _stage_tb(session, entity_id, contents, filename="trial-balance.xlsx"):
    from app.ingestion.batches import stage_import_batch

    return stage_import_batch(
        session,
        entity_id=entity_id,
        period_start=date(2025, 4, 1),
        period_end=date(2026, 3, 31),
        source="trial_balance",
        source_family="trial_balance",
        original_filename=filename,
        contents=contents,
        uploaded_by_user_id=None,
        kind="balance_checkpoint",
        coverage_start=date(2025, 4, 1),
        coverage_end=date(2026, 3, 31),
    )


def _csv(rows):
    return "\n".join(",".join(str(cell) for cell in row) for row in rows).encode()


def test_trial_balance_alone_becomes_the_years_dataset(baseline_session):  # noqa: F811
    from app.ingestion.datasets import resolve_active_dataset
    from app.ingestion.trial_balance import normalize_trial_balance

    session, entity_id = baseline_session
    contents = _tally_layout([["Current Assets", 100, None], ["Cash", 100, None], ["Capital", None, 60], ["Revenue", None, 40]])
    batch = _stage_tb(session, entity_id, contents)
    report = normalize_trial_balance(session, batch, contents)

    assert batch.status == "ACTIVE"
    assert report["imported_rows"] == 3 and report["skipped_rows"] == [{"row": 6, "name": "Current Assets"}]
    dataset = resolve_active_dataset(session, entity_id, 2025)
    assert dataset["source_family"] == "trial_balance"
    assert dataset["active_batch_ids"] == [batch.id]
    assert dataset["closing_balances"] == {"1000": "100.00", "2000": "-60.00", "3000": "-40.00"}
    assert dataset["readiness"] == "READY_WITH_WARNINGS"  # no opening column: opening taken as zero
    assert dataset["gaps"] == []


def test_group_column_creates_missing_ledgers_and_skips_group_subtotals(baseline_session):  # noqa: F811
    from app.db.models import LedgerAccount, TrialBalanceSnapshot
    from app.ingestion.trial_balance import normalize_trial_balance

    session, entity_id = baseline_session
    contents = _csv([
        ["Particulars", "Under", "Opening Balance", "Closing Balance"],
        ["Cash", "Cash-in-Hand", "50", "100"],
        ["Bank Accounts", "Current Assets", "0", "20 Dr"],
        ["HDFC Bank", "Bank Accounts", "0", "20 Dr"],
        ["Capital", "Capital Account", "-50", "60 Cr"],
        ["Revenue", "Sales Accounts", "", "(60)"],
    ])
    batch = _stage_tb(session, entity_id, contents, "tb.csv")
    report = normalize_trial_balance(session, batch, contents)

    assert report["created_accounts"] == ["HDFC Bank"]
    assert report["skipped_rows"] == [{"row": 3, "name": "Bank Accounts"}]
    hdfc = session.scalar(select(LedgerAccount).where(LedgerAccount.name == "HDFC Bank"))
    assert hdfc.group_name == "Bank Accounts"
    cash = session.scalar(select(LedgerAccount).where(LedgerAccount.name == "Cash"))
    assert cash.group_name == "Cash-in-Hand"  # a blank in the chart is filled
    snapshot = session.scalar(select(TrialBalanceSnapshot).where(TrialBalanceSnapshot.ledger_account_id == cash.id))
    assert (snapshot.opening_balance, snapshot.total_debits, snapshot.closing_balance) == (Decimal("50.00"), Decimal("50.00"), Decimal("100.00"))


def test_section_headings_are_groups_and_day_totals_are_skipped(baseline_session):  # noqa: F811
    from app.db.models import LedgerAccount
    from app.ingestion.trial_balance import normalize_trial_balance

    session, entity_id = baseline_session
    rule = ["_" * 40]
    contents = _xlsx([
        rule,
        ["Unit : Sample Hotel"],
        rule,
        [],
        ["Acc. #", "A/c Name", "Opening Balance", "Debit", "Credit", "Change", "Closing Balance"],
        rule,
        ["Assets"],
        ["BANK ACCOUNTS"],
        ["BANK01", "Sample Bank CA", 100, 50, 0, 50, 150],
        ["CASH01", "Cash at Front Office", 20, 0, 10, -10, 10],
        [" "],
        rule,
        [None, "Sub Group Day Total", 120, 50, 10, 40, 160],
        ["Liability"],
        ["SUNDRY CREDITORS"],
        ["CRED01", "SUNDRY CREDITORS", -120, 0, 40, -40, -160],
        [None, "Sub Group Day Total", -120, 0, 40, -40, -160],
        [None, "LiabilityDay Total", -120, 0, 40, -40, -160],
        rule,
        [None, "Grand Day Total", 0, 50, 50, 0, 0],
    ])
    batch = _stage_tb(session, entity_id, contents)
    report = normalize_trial_balance(session, batch, contents)

    assert report["created_accounts"] == ["Cash at Front Office", "SUNDRY CREDITORS", "Sample Bank CA"]
    assert report["skipped_rows"] == []
    groups = {account.name: (account.external_code, account.group_name) for account in session.scalars(select(LedgerAccount).where(LedgerAccount.entity_id == entity_id, LedgerAccount.external_code.in_(["BANK01", "CASH01", "CRED01"])))}
    assert groups == {
        "Sample Bank CA": ("BANK01", "BANK ACCOUNTS"),
        "Cash at Front Office": ("CASH01", "BANK ACCOUNTS"),
        "SUNDRY CREDITORS": ("CRED01", "SUNDRY CREDITORS"),  # a coded ledger named like its group is kept
    }


def _broker_sheet(*closing_headers):
    """A broker back office's export: headers with no spaces, and group headings in both the code and the name column."""
    return _xlsx([
        ["SAMPLE BROKERS LTD"],
        ["Trial Balance From 01/04/2025 To 31/03/2026"],
        ["Exchange ALL Segment ALL"],
        [],
        ["AccountID", "AccountName", "OpenDebit", "OpenCredit", "Debit", "Credit", *closing_headers],
        ["Current Assets"],
        [None, "Cash and Cash Equivalents"],
        [None, "Bank Accounts"],
        ["AAXIS", "AXIS BANK", 1.18, 0, 100, 50, 51.18, 0],
        ["Current Liabilities"],
        [None, "Client Balances"],
        [],
        ["C001", "CLIENT ONE", 0, 1.18, 50, 100, 0, 51.18],
    ])


def test_headers_written_without_spaces_are_read():
    assert detect_trial_balance_mapping(_broker_sheet("CloseDebit", "CloseCredit"), "tb.xlsx").model_dump() == {
        "header_row": 5, "name": 1, "code": 0, "groups": [],
        "opening": {"dr": 2, "cr": 3}, "closing": {"dr": 6, "cr": 7}, "movement": {"dr": 4, "cr": 5},
    }


def test_movement_is_not_taken_as_the_closing_balance_when_that_column_is_unknown():
    mapping = detect_trial_balance_mapping(_broker_sheet("NetDebit", "NetCredit"), "tb.xlsx")
    assert (mapping.closing, mapping.movement) == ({}, {"dr": 4, "cr": 5})


def test_headings_in_the_name_column_are_groups():
    rows, _layout = read_trial_balance_xlsx(_broker_sheet("CloseDebit", "CloseCredit"))
    assert [(r.code, r.name, r.group, r.side, r.opening, r.closing) for r in rows] == [
        ("AAXIS", "AXIS BANK", "Bank Accounts", "debit", Decimal("1.18"), Decimal("51.18")),
        ("C001", "CLIENT ONE", "Client Balances", "credit", Decimal("-1.18"), Decimal("-51.18")),
    ]


def test_a_name_alone_is_a_ledger_when_the_code_column_is_empty():
    rows, _layout = read_trial_balance_xlsx(_xlsx([["Code", "Ledger", "Closing Balance"], [None, "Dormant", None], [None, "Cash", 10]]))
    assert [(r.name, r.group) for r in rows] == [("Dormant", None), ("Cash", None)]


def test_a_header_read_as_a_figure_names_the_header_row(baseline_session):  # noqa: F811
    from app.ingestion.trial_balance import TrialBalanceMapping, preview_trial_balance

    session, entity_id = baseline_session
    mapping = TrialBalanceMapping(header_row=1, name=1, code=0, closing={"dr": 6, "cr": 7})
    shown = preview_trial_balance(session, entity_id, _broker_sheet("CloseDebit", "CloseCredit"), "tb.xlsx", mapping)
    assert shown["error"] == "Row 5: 'CloseDebit' is not an amount. If it is a column heading, row 5 is the header row."


def test_working_columns_beside_the_table_do_not_hide_group_headings():
    rows, _layout = read_trial_balance_xlsx(_xlsx([
        ["Acc. #", "A/c Name", "Opening Balance", "Debit", "Credit", "Change", "Closing Balance"],
        ["Assets", None, None, None, None, None, None, None, "Trial used in B/s", None, "Difference"],
        ["BANK ACCOUNTS"],
        ["BANK01", "Sample Bank", 100, 0, 0, 0, 100, None, 100, None, 0],
        [None, None, None, None, None, None, None, None, 0, None, 0],
        ["SUNDRY CREDITORS", None, None, None, None, None, None, None, 0, None, 0],
        ["CRED01", "Sample Supplier", -100, 0, 0, 0, -100, None, -100, None, 0],
    ]))
    assert {row.name: row.group for row in rows} == {"Sample Bank": "BANK ACCOUNTS", "Sample Supplier": "SUNDRY CREDITORS"}


def test_a_ledgers_side_comes_from_its_heading_then_from_the_section_above_it():
    rows, _layout = read_trial_balance_xlsx(_xlsx([
        ["Acc. #", "A/c Name", "Closing Balance"],
        ["UNPLACED"], ["X1", "Before any section", 5],
        ["Assets"],
        ["CASH IN HAND"], ["C1", "Till", 10],
        ["ADVANCES (LIABILITY)"], ["D1", "Customer advance", -20],
        ["Equity & Liabilities"],
        ["SHARE CAPITAL"], ["S1", "Equity shares", -100],
        ["STATUTORY LIABILITY"], ["W1", "Welfare fund", -30],
        ["Income"],
        ["SERVICE FEES"], ["R1", "Fees", -50],
        ["Expense"],
        ["OFFICE COSTS"], ["A1", "Printing", 7],
        ["Suspense A/c"], ["U1", "Unposted", 3],
    ]))
    assert {row.name: row.side for row in rows} == {
        "Before any section": None,
        "Till": "debit",
        "Customer advance": "credit",  # its own heading says liability, though the sheet files it under Assets
        "Equity shares": "credit",
        "Welfare fund": "credit",
        "Fees": "credit",
        "Printing": "debit",
        "Unposted": "any",
    }


def test_a_ledgers_side_comes_from_the_deepest_level_of_a_hierarchy_that_says():
    rows, _layout = read_trial_balance_xlsx(_xlsx([
        ["Main Category", "Category 2", "Category 3", "Ledger Name", "Closing Balance"],
        ["LIABILITIES", "Sundry Creditors", "Sundry Creditors (MSME)", "Supplier", 40],
        ["ASSETS", "TAXES", "GST", "GST input", 30],
        ["ASSETS", "CURRENT LIABILITIES", "OTHERS", "Contra", -10],
        ["SUSPENSE", "SUSPENSE", "SUSPENSE", "Unknown", 1],
    ]))
    assert {row.name: row.side for row in rows} == {"Supplier": "credit", "GST input": "debit", "Contra": "credit", "Unknown": None}


def test_importing_again_fills_a_side_an_earlier_import_left_blank(baseline_session):  # noqa: F811
    from app.db.models import LedgerAccount
    from app.ingestion.trial_balance import normalize_trial_balance

    session, entity_id = baseline_session
    for title in ("first copy", "saved again"):
        contents = _csv([[title], ["Particulars", "Group", "Closing Balance"], ["Welfare fund", "Statutory Liability", "-100"], ["Till", "Cash-in-hand", "100"]])
        normalize_trial_balance(session, _stage_tb(session, entity_id, contents, "tb.csv"), contents)
        fund = session.scalar(select(LedgerAccount).where(LedgerAccount.name == "Welfare fund"))
        assert fund.normal_balance == "credit"
        fund.normal_balance = None
        session.flush()


@pytest.mark.parametrize("other_source", [False, True])
def test_revised_trial_balance_corrects_groups_only_when_the_chart_came_from_one(baseline_session, other_source):  # noqa: F811
    from app.db.models import LedgerAccount
    from app.ingestion.trial_balance import normalize_trial_balance

    session, entity_id = baseline_session
    if other_source:
        _stage(session, entity_id, b"books from another source")
    for group in ("Bank Accounts", "Sundry Creditors"):
        contents = _csv([["Particulars", "Group", "Closing Balance"], ["Supplier", group, "-100"], ["Till", "Cash-in-hand", "100"]])
        normalize_trial_balance(session, _stage_tb(session, entity_id, contents, "tb.csv"), contents)

    supplier = session.scalar(select(LedgerAccount).where(LedgerAccount.name == "Supplier"))
    expected = ("Bank Accounts", "debit") if other_source else ("Sundry Creditors", "credit")
    assert (supplier.group_name, supplier.normal_balance) == expected
    assert supplier.group_path == [{"name": expected[0]}]


def test_group_hierarchy_columns_and_glued_balance_headers(baseline_session):  # noqa: F811
    from app.db.models import LedgerAccount
    from app.ingestion.trial_balance import normalize_trial_balance

    session, entity_id = baseline_session
    header = ["Main Catagory", "Main Catagory 1", "Main Catagory 2", "Ledger", "OpbalDebit", "OpbalCredit", "Debit", "Credit", "ClosingDebit", "ClosingCredit", "ClosingBalance"]
    rows = [
        header,
        ["ASSETS", "CURRENT ASSETS", "BANK BALANCES", "Axis Bank", 100, 0, 900, 850, 150, 0, 150],
        ["INCOME", "FREIGHT INWARD", "FREIGHT INWARD", "FREIGHT INWARD", 0, 0, 0, 50, 0, 50, -50],
        ["LIABILITIES", "CREDITORS", "", "Ever Green  Clothing", 0, 0, 0, 0, 0, 0, 0],
        ["LIABILITIES", "CREDITORS", "", "Ever Green Clothing", 0, 100, 0, 0, 0, 100, -100],
        [None, None, None, None, 100, 100, 900, 900, 150, 150, 0],
    ]
    contents = _xlsx(rows)
    batch = _stage_tb(session, entity_id, contents)
    report = normalize_trial_balance(session, batch, contents)

    assert report["created_accounts"] == ["Axis Bank", "Ever Green Clothing", "FREIGHT INWARD"]
    assert report["skipped_rows"] == [{"row": 4, "name": "Ever Green  Clothing"}]  # a nil copy of a name
    accounts = {a.name: a.group_name for a in session.scalars(select(LedgerAccount).where(LedgerAccount.entity_id == entity_id, LedgerAccount.name.in_(["Axis Bank", "FREIGHT INWARD", "Ever Green Clothing"])))}
    assert accounts == {"Axis Bank": "BANK BALANCES", "FREIGHT INWARD": "FREIGHT INWARD", "Ever Green Clothing": "CREDITORS"}
    paths = {a.name: [level["name"] for level in a.group_path] for a in session.scalars(select(LedgerAccount).where(LedgerAccount.entity_id == entity_id, LedgerAccount.name.in_(accounts)))}
    assert paths == {"Axis Bank": ["BANK BALANCES", "CURRENT ASSETS", "ASSETS"], "FREIGHT INWARD": ["FREIGHT INWARD", "INCOME"], "Ever Green Clothing": ["CREDITORS", "LIABILITIES"]}

    ungrouped = _xlsx([header, ["ASSETS", "CURRENT ASSETS", "BANK BALANCES", "Axis Bank", 100, 0, 0, 0, 100, 0, 100], [None, None, None, "Audit Fee", 0, 100, 0, 0, 0, 100, -100]])
    report = normalize_trial_balance(session, _stage_tb(session, entity_id, ungrouped, "second.xlsx"), ungrouped)
    assert report["left_out"] == "Rows not imported that carry a balance: Audit Fee (row 3). A ledger among them needs a Group."


def test_unbalanced_trial_balance_imports_and_names_the_skipped_rows(baseline_session):  # noqa: F811
    from app.ingestion.trial_balance import normalize_trial_balance

    session, entity_id = baseline_session
    contents = _csv([
        ["Particulars", "Closing Balance"],
        ["Cash", "100"],
        ["Capital", "-60"],
        ["Loan from Director", "-40"],  # not in the chart and no Group column
    ])
    batch = _stage_tb(session, entity_id, contents, "tb.csv")
    report = normalize_trial_balance(session, batch, contents)
    assert (batch.status, report["readiness"], report["imported_rows"]) == ("ACTIVE", "READY_WITH_WARNINGS", 2)
    assert report["warnings"][0] == (
        "Debits and credits differ by 40.00 in the closing balances. Rows not imported that carry a balance: Loan from Director (row 4). "
        "A ledger among them needs a Group. Scrutiny raises the difference as a finding."
    )


def test_revised_trial_balance_supersedes_the_last_one(baseline_session):  # noqa: F811
    from app.ingestion.trial_balance import normalize_trial_balance

    session, entity_id = baseline_session
    first_bytes = _csv([["Particulars", "Closing Balance"], ["Cash", "100"], ["Capital", "-100"]])
    first = _stage_tb(session, entity_id, first_bytes, "tb.csv")
    normalize_trial_balance(session, first, first_bytes)
    second_bytes = _csv([["Particulars", "Closing Balance"], ["Cash", "90"], ["Capital", "-90"]])
    second = _stage_tb(session, entity_id, second_bytes, "tb.csv")
    normalize_trial_balance(session, second, second_bytes)

    assert (first.status, second.status) == ("SUPERSEDED", "ACTIVE")


def test_upload_trial_balance_route_feeds_engagement_analytics(db_session_fixture):
    from conftest import TestingSessionLocal
    from fastapi.testclient import TestClient

    from app.audit.planning import Engagement
    from app.auth.security import create_access_token, hash_password
    from app.db.models import Entity, Organization, User
    from app.main import app

    db = TestingSessionLocal()
    organization = Organization(name="TB-only firm")
    db.add(organization)
    db.flush()
    user = User(organization_id=organization.id, email="tb-only@example.com", hashed_password=hash_password("password-123"), email_verified=True, role="manager")
    entity = Entity(organization_id=organization.id, name="TB-only client", materiality_threshold=Decimal("100"))
    db.add_all([user, entity])
    db.flush()
    engagement = Engagement(organization_id=organization.id, entity_id=entity.id, name="FY25", period_start=date(2025, 4, 1), period_end=date(2026, 3, 31))
    db.add(engagement)
    db.commit()
    client = TestClient(app)
    headers = {"Authorization": f"Bearer {create_access_token(user.id, organization.id)}"}

    def post(rows, filename="tb.csv"):
        return client.post(
            f"/entities/{entity.id}/upload-trial-balance",
            headers=headers,
            data={"target_period_start": "2025-04-01", "target_period_end": "2026-03-31"},
            files={"file": (filename, io.BytesIO(_csv(rows)), "text/csv")},
        )

    rows = [
        ["Particulars", "Group", "Opening Balance", "Closing Balance"],
        ["Cash", "Cash-in-Hand", "50", "120"],
        ["Capital", "Capital Account", "-50", "-50"],
        ["Sales", "Sales Accounts", "0", "-70"],
    ]
    response = post(rows)
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["status"], body["source_family"], body["readiness"]) == ("ACTIVE", "trial_balance", "READY")
    assert post(rows).json()["import_batch_id"] == body["import_batch_id"]  # the same file again is a no-op

    analytics = client.get(f"/engagements/{engagement.id}/analytics", headers=headers)
    assert analytics.status_code == 200, analytics.text
    rollforward = {row["account_name"]: (row["opening_balance"], row["closing_balance"]) for row in analytics.json()["rollforward"]}
    assert rollforward == {"Cash": (50.0, 120.0), "Capital": (-50.0, -50.0), "Sales": (0.0, -70.0)}

    unbalanced = post([["Particulars", "Group", "Closing Balance"], ["Cash", "Cash-in-Hand", "120"]])
    assert unbalanced.status_code == 200 and unbalanced.json()["readiness"] == "READY_WITH_WARNINGS"
    assert post(rows, "tb.pdf").status_code == 400


def test_scrutiny_runs_on_a_trial_balance_alone(db_session_fixture):
    from conftest import TestingSessionLocal
    from fastapi.testclient import TestClient

    from app.auth.security import create_access_token, hash_password
    from app.db.models import Entity, Organization, User
    from app.main import app

    db = TestingSessionLocal()
    organization = Organization(name="TB scrutiny firm")
    db.add(organization)
    db.flush()
    user = User(organization_id=organization.id, email="tb-scrutiny@example.com", hashed_password=hash_password("password-123"), email_verified=True, role="manager")
    entity = Entity(organization_id=organization.id, name="TB scrutiny client", materiality_threshold=Decimal("100"))
    db.add_all([user, entity])
    db.commit()
    client = TestClient(app)
    headers = {"Authorization": f"Bearer {create_access_token(user.id, organization.id)}"}
    period = {"period_start": "2025-04-01", "period_end": "2026-03-31"}

    rows = [
        ["Particulars", "Group", "Opening Balance", "Closing Balance"],
        ["Cash", "Cash-in-Hand", "500", "-500"],
        ["Ram Traders", "Sundry Creditors", "-500", "1000"],
        ["Capital", "Capital Account", "0", "-500"],
    ]
    upload = client.post(
        f"/entities/{entity.id}/upload-trial-balance",
        headers=headers,
        data={"target_period_start": period["period_start"], "target_period_end": period["period_end"]},
        files={"file": ("tb.csv", io.BytesIO(_csv(rows)), "text/csv")},
    )
    assert upload.status_code == 200, upload.text

    readiness = client.get(f"/entities/{entity.id}/dataset-readiness", params=period, headers=headers)
    assert readiness.status_code == 200, readiness.text
    assert readiness.json()["readiness"] in {"READY", "READY_WITH_WARNINGS"}
    assert any("vouchers" in warning for warning in readiness.json()["warnings"])

    run = client.post(f"/entities/{entity.id}/scrutiny-run", params=period, headers=headers)
    assert run.status_code == 200, run.text
    findings = client.get(f"/entities/{entity.id}/exceptions", params=period, headers=headers)
    assert findings.status_code == 200, findings.text
    items = findings.json()
    rules = {item["rule_name"] for item in (items["items"] if isinstance(items, dict) else items)}
    assert {"negative_cash_balance", "creditor_debit_balance"} <= rules


def test_scrutiny_runs_on_a_half_year_trial_balance(db_session_fixture):
    from conftest import TestingSessionLocal
    from fastapi.testclient import TestClient

    from app.auth.security import create_access_token, hash_password
    from app.db.models import Entity, Organization, User
    from app.main import app

    db = TestingSessionLocal()
    organization = Organization(name="Half-year TB firm")
    db.add(organization)
    db.flush()
    user = User(organization_id=organization.id, email="tb-half@example.com", hashed_password=hash_password("password-123"), email_verified=True, role="manager")
    entity = Entity(organization_id=organization.id, name="Half-year TB client", materiality_threshold=Decimal("100"))
    db.add_all([user, entity])
    db.commit()
    client = TestClient(app)
    headers = {"Authorization": f"Bearer {create_access_token(user.id, organization.id)}"}
    period = {"period_start": "2026-04-01", "period_end": "2026-09-30"}

    rows = [
        ["Particulars", "Group", "Opening Balance", "Closing Balance"],
        ["Cash", "Cash-in-Hand", "500", "-500"],
        ["Capital", "Capital Account", "-500", "500"],
    ]
    upload = client.post(
        f"/entities/{entity.id}/upload-trial-balance",
        headers=headers,
        data={"target_period_start": period["period_start"], "target_period_end": period["period_end"]},
        files={"file": ("tb.csv", io.BytesIO(_csv(rows)), "text/csv")},
    )
    assert upload.status_code == 200, upload.text

    readiness = client.get(f"/entities/{entity.id}/dataset-readiness", params=period, headers=headers).json()
    assert readiness["readiness"] == "READY_WITH_WARNINGS"
    assert any("2026-04-01 to 2026-09-30" in warning for warning in readiness["warnings"])
    run = client.post(f"/entities/{entity.id}/scrutiny-run", params=period, headers=headers)
    assert run.status_code == 200, run.text
    assert run.json()["exceptions_count"] >= 1  # negative cash


def test_trial_balance_conflicts_with_books_for_the_same_year(baseline_session):  # noqa: F811
    from app.ingestion.batches import BatchConflictError
    from app.ingestion.trial_balance import normalize_trial_balance

    from tests.test_baseline_ingestion import _valid_bytes

    session, entity_id = baseline_session
    # One build: openpyxl stamps the save time, so two builds can differ across a second boundary.
    workbook = _valid_bytes()
    books = _stage(session, entity_id, workbook)
    normalize_balance_checkpoint_xlsx(workbook, entity_id, session, import_batch_id=books.id)
    assert books.status == "ACTIVE"
    contents = _csv([["Particulars", "Closing Balance"], ["Cash", "100"], ["Capital", "-100"]])
    batch = _stage_tb(session, entity_id, contents, "tb.csv")
    with pytest.raises(BatchConflictError, match="source family conflict"):
        normalize_trial_balance(session, batch, contents)


# Headers the reader does not know: 'Head of A/c' and 'Net 31.03.2026'.
_ODD_ROWS = [["Odd Traders", "", ""], ["Head of A/c", "Sits in", "Net 31.03.2026"], ["Cash", "Current Assets", 100], ["Capital", "Capital Account", -60], ["Revenue", "Sales Accounts", -40]]
_ODD_MAPPING = {"header_row": 2, "name": 0, "groups": [1], "closing": {"net": 2}}


def test_mapping_reads_a_sheet_whose_headers_are_unknown(baseline_session):  # noqa: F811
    from app.db.models import TrialBalanceSnapshot
    from app.ingestion.trial_balance import TrialBalanceMapping, normalize_trial_balance, preview_trial_balance

    session, entity_id = baseline_session
    contents = _csv(_ODD_ROWS)
    blind = preview_trial_balance(session, entity_id, contents, "tb.csv")
    assert (blind["origin"], blind["mapping"], blind["check"]) == ("none", None, None)
    assert blind["rows"][1] == ["Head of A/c", "Sits in", "Net 31.03.2026"] and "No trial balance header" in blind["error"]

    mapping = TrialBalanceMapping.model_validate(_ODD_MAPPING)
    shown = preview_trial_balance(session, entity_id, contents, "tb.csv", mapping)
    assert shown["origin"] == "chosen" and shown["error"] is None
    assert (shown["check"]["ledgers"], shown["check"]["debit"], shown["check"]["credit"]) == (3, "100.00", "100.00")
    assert session.scalar(select(func.count(TrialBalanceSnapshot.id))) == 0  # a preview writes nothing

    batch = _stage_tb(session, entity_id, contents, "tb.csv")
    assert normalize_trial_balance(session, batch, contents, mapping)["imported_rows"] == 3

    # Next year's file: one more title row and another date in the header, same columns.
    later = _csv([["Odd Traders", "", ""], ["Trial Balance", "", ""], ["Head of A/c", "Sits in", "Net 31.03.2027"], *_ODD_ROWS[2:]])
    again = preview_trial_balance(session, entity_id, later, "tb.csv")
    assert (again["origin"], again["mapping"]["header_row"], again["error"]) == ("saved", 3, None)


def test_preview_shows_totals_beside_the_balance_warning(baseline_session):  # noqa: F811
    from app.ingestion.trial_balance import preview_trial_balance

    session, entity_id = baseline_session
    shown = preview_trial_balance(session, entity_id, _csv([["Particulars", "Group", "Debit", "Credit"], ["Cash", "Current Assets", 100, ""], ["Capital", "Capital Account", "", 60]]), "tb.csv")
    assert shown["origin"] == "detected" and shown["mapping"]["closing"] == {"dr": 2, "cr": 3}
    assert (shown["check"]["debit"], shown["check"]["credit"]) == ("100.00", "60.00")
    assert (shown["warning"], shown["error"]) == ("Debits and credits differ by 40.00 in the closing balances.", None)


@pytest.mark.parametrize("change", [{"closing": {"dr": 2}}, {"closing": {"dr": 2, "cr": 2}}, {"closing": {}}, {"name": 2}, {"name": -1}, {"header_row": 0}])
def test_mapping_rejects_choices_that_cannot_be_read(change):
    from app.ingestion.trial_balance import TrialBalanceMapping

    with pytest.raises(ValueError):
        TrialBalanceMapping.model_validate({**_ODD_MAPPING, **change})


def test_preview_and_mapped_upload_routes(db_session_fixture):
    import json

    from conftest import TestingSessionLocal
    from fastapi.testclient import TestClient

    from app.auth.security import create_access_token, hash_password
    from app.db.models import Entity, Organization, User
    from app.main import app

    db = TestingSessionLocal()
    organization, stranger = Organization(name="Mapping firm"), Organization(name="Other firm")
    db.add_all([organization, stranger])
    db.flush()
    user = User(organization_id=organization.id, email="mapping@example.com", hashed_password=hash_password("password-123"), email_verified=True, role="manager")
    entity = Entity(organization_id=organization.id, name="Odd Traders", materiality_threshold=Decimal("100"))
    other = Entity(organization_id=stranger.id, name="Not yours", materiality_threshold=Decimal("100"))
    db.add_all([user, entity, other])
    db.commit()
    client = TestClient(app)
    headers = {"Authorization": f"Bearer {create_access_token(user.id, organization.id)}"}

    def post(path, mapping=None, entity_id=entity.id):
        data = {"target_period_start": "2025-04-01", "target_period_end": "2026-03-31"} | ({"mapping": json.dumps(mapping)} if mapping else {})
        return client.post(f"/entities/{entity_id}/{path}", headers=headers, data=data, files={"file": ("tb.csv", io.BytesIO(_csv(_ODD_ROWS)), "text/csv")})

    assert post("upload-trial-balance/preview", entity_id=other.id).status_code == 404
    assert post("upload-trial-balance/preview").json()["origin"] == "none"
    refused = post("upload-trial-balance/preview", {**_ODD_MAPPING, "closing": {"dr": 2}})
    assert refused.status_code == 422 and "both a debit and a credit column" in refused.json()["detail"]
    assert post("upload-trial-balance/preview", _ODD_MAPPING).json()["check"]["new_ledgers"] == 3

    assert post("upload-trial-balance").status_code == 422  # headers alone cannot be read; the failed batch is retried below
    assert post("upload-trial-balance", _ODD_MAPPING).status_code == 200
    assert post("upload-trial-balance", _ODD_MAPPING).json()["message"] == "Trial balance already imported"
    # The same bytes read another way must not be reported as imported.
    assert post("upload-trial-balance", {**_ODD_MAPPING, "groups": []}).status_code == 409
    db.close()


def test_debits_and_credits_during_the_year_are_imported(baseline_session):  # noqa: F811
    from app.audit.analytics import build_account_rollforward
    from app.db.models import LedgerAccount, TrialBalanceSnapshot
    from app.ingestion.datasets import resolve_active_dataset
    from app.ingestion.trial_balance import normalize_trial_balance

    session, entity_id = baseline_session
    contents = _csv([
        ["Particulars", "Group", "Opening Balance", "Debit", "Credit", "Change", "Closing Balance"],
        ["Cash", "Cash-in-hand", "50", "900", "850", "50", "100"],
        ["Capital", "Capital Account", "-50", "0", "20", "-20", "-70"],
        ["Clearing", "Sundry Creditors", "0", "6670", "6670", "0", "0"],
        ["Clearing ", "Sundry Creditors", "0", "0", "0", "0", "0"],
        ["Plant", "Fixed Assets", "0", "7", "7", "0", "0"],
        ["Plant ", "Fixed Assets", "10", "1", "1", "0", "10"],
        ["Loan", "Secured Loans", "-10", "0", "0", "0", "-10"],
        ["Revenue", "Sales Accounts", "0", "5", "99", "-30", "-30"],
    ])
    batch = _stage_tb(session, entity_id, contents, "tb.csv")
    report = normalize_trial_balance(session, batch, contents)

    turnover = {name: (debits, credits) for name, debits, credits in session.execute(
        select(LedgerAccount.name, TrialBalanceSnapshot.total_debits, TrialBalanceSnapshot.total_credits).join(LedgerAccount.snapshots)
    )}
    assert turnover == {"Cash": (900, 850), "Capital": (0, 20), "Clearing": (6670, 6670), "Plant": (8, 8), "Loan": (0, 0), "Revenue": (0, 30)}
    assert report["warnings"] == ["Opening plus debits less credits does not give the closing balance for 1 ledger(s), so their net change is used instead: Revenue."]

    dataset = resolve_active_dataset(session, entity_id, financial_year=2025)
    rows = {row.account_code: row for row in build_account_rollforward(dataset)}
    cash = rows["1000"]
    assert (cash.total_debits, cash.total_credits, cash.period_movement, cash.identity_variance) == (900, 850, 50, 0)


def test_plain_debit_and_credit_stay_the_closing_balance():
    contents = _csv([["Particulars", "Debit", "Credit"], ["Cash", "100", ""], ["Capital", "", "100"]])
    mapping = detect_trial_balance_mapping(contents, "tb.csv")
    assert (mapping.closing, mapping.movement) == ({"dr": 1, "cr": 2}, {})


def test_tally_transactions_columns_are_the_movement():
    mapping = detect_trial_balance_mapping(_xlsx([
        ["Particulars", "Opening Balance", None, "Transactions", None, "Closing Balance", None],
        [None, "Debit", "Credit", "Debit", "Credit", "Debit", "Credit"],
        ["Cash", 50, None, 900, 850, 100, None],
    ]), "tb.xlsx")
    assert mapping.movement == {"dr": 3, "cr": 4}


def test_columns_saved_before_movement_was_read_still_find_it(baseline_session):  # noqa: F811
    from app.ingestion.trial_balance import normalize_trial_balance, preview_trial_balance

    session, entity_id = baseline_session
    contents = _csv([["Particulars", "Opening Balance", "Debit", "Credit", "Closing Balance"], ["Cash", "0", "9", "4", "5"], ["Capital", "0", "4", "9", "-5"]])
    batch = _stage_tb(session, entity_id, contents, "tb.csv")
    normalize_trial_balance(session, batch, contents, detect_trial_balance_mapping(contents, "tb.csv"))
    old = {key: value for key, value in batch.source_metadata["mapping"].items() if key != "movement"}
    batch.source_metadata = {**batch.source_metadata, "mapping": old}
    session.flush()

    preview = preview_trial_balance(session, entity_id, contents, "tb.csv")
    assert (preview["origin"], preview["mapping"]["movement"]) == ("saved", {"dr": 2, "cr": 3})


CODED = ["Account Code", "Particulars", "Under", "Closing Balance"]
RENT_1, RENT_2 = ["5001", "Rent", "Indirect Expenses", "100"], ["5002", "Rent", "Indirect Expenses", "50"]
CASH_1, CASH_2 = ["1000", "Cash", "Cash-in-Hand", "100"], ["1005", "Cash", "Cash-in-Hand", "50"]


def _capital(amount):
    return ["2000", "Capital", "Capital Account", amount]


def _import_coded(session, entity_id, rows, header=CODED):
    """Import the rows; return each ledger the batch holds as (code, name, closing)."""
    from app.db.models import LedgerAccount, TrialBalanceSnapshot
    from app.ingestion.trial_balance import normalize_trial_balance, preview_trial_balance

    contents = _csv([header, *rows])
    preview = preview_trial_balance(session, entity_id, contents, "tb.csv")
    batch = _stage_tb(session, entity_id, contents, "tb.csv")
    report = normalize_trial_balance(session, batch, contents)
    assert preview["error"] is None and preview["check"]["ledgers"] == report["imported_rows"]
    held = session.execute(
        select(LedgerAccount.external_code, LedgerAccount.name, TrialBalanceSnapshot.closing_balance)
        .join(TrialBalanceSnapshot, TrialBalanceSnapshot.ledger_account_id == LedgerAccount.id)
        .where(TrialBalanceSnapshot.import_batch_id == batch.id)
    )
    return {(code, name, int(closing)) for code, name, closing in held}, report


@pytest.mark.parametrize(
    "rows, expected",
    [
        ([RENT_1, RENT_2, _capital("-150")], {("5001", "Rent", 100), ("5002", "Rent (5002)", 50), ("2000", "Capital", -150)}),
        # The books hold Cash as 1000, so 1005 is another ledger, in whichever order the sheet lists them.
        ([CASH_1, CASH_2, _capital("-150")], {("1000", "Cash", 100), ("1005", "Cash (1005)", 50), ("2000", "Capital", -150)}),
        ([CASH_2, CASH_1, _capital("-150")], {("1000", "Cash", 100), ("1005", "Cash (1005)", 50), ("2000", "Capital", -150)}),
        ([CASH_2, _capital("-50")], {("1005", "Cash (1005)", 50), ("2000", "Capital", -50)}),
        # A nil ledger with a code of its own is not a copy of its namesake.
        ([RENT_1, ["5002", "Rent", "Indirect Expenses", "0"], _capital("-100")], {("5001", "Rent", 100), ("5002", "Rent (5002)", 0), ("2000", "Capital", -100)}),
        # One code is one ledger, whatever the client now calls it.
        ([["1000", "Cash at Head Office", "Cash-in-Hand", "100"], _capital("-100")], {("1000", "Cash", 100), ("2000", "Capital", -100)}),
    ],
)
def test_account_code_decides_the_ledger_before_its_name(baseline_session, rows, expected):  # noqa: F811
    session, entity_id = baseline_session
    assert _import_coded(session, entity_id, rows)[0] == expected


def test_ledgers_sharing_a_name_keep_their_ledgers_in_a_revised_file(baseline_session):  # noqa: F811
    session, entity_id = baseline_session
    _import_coded(session, entity_id, [RENT_1, RENT_2, _capital("-150")])
    held, report = _import_coded(session, entity_id, [["5002", "Rent", "Indirect Expenses", "70"], RENT_1, _capital("-170")])
    assert held == {("5001", "Rent", 100), ("5002", "Rent (5002)", 70), ("2000", "Capital", -170)}
    assert report["created_accounts"] == []


@pytest.mark.parametrize("second_name", ["Rent", "Rent Branch"])
def test_one_account_code_on_two_rows_is_reported_before_the_import(baseline_session, second_name):  # noqa: F811
    from app.ingestion.trial_balance import normalize_trial_balance, preview_trial_balance

    session, entity_id = baseline_session
    contents = _csv([CODED, RENT_1, ["5001", second_name, "Indirect Expenses", "50"], _capital("-150")])
    message = "Rows 2 and 3 both have account code '5001'."
    assert preview_trial_balance(session, entity_id, contents, "tb.csv")["error"] == message
    with pytest.raises(TrialBalanceFormatError, match=message):
        normalize_trial_balance(session, _stage_tb(session, entity_id, contents, "tb.csv"), contents)


def test_same_name_without_a_code_to_tell_them_apart_is_rejected(baseline_session):  # noqa: F811
    from app.ingestion.trial_balance import preview_trial_balance

    session, entity_id = baseline_session
    contents = _csv([CODED, RENT_1, ["", "Rent", "Indirect Expenses", "50"], _capital("-150")])
    assert preview_trial_balance(session, entity_id, contents, "tb.csv")["error"] == "Rows 2 and 3 are both ledger 'Rent'."


@pytest.mark.parametrize(
    "codes",
    [
        [f"0f0f0f0f-1111-2222-3333-444455556666-0000000{n}" for n in (1, 2, 3)],  # Tally keeps its GUID as the code
        ["0000001000", "0000002000", "0000003000"],  # the same accounts, padded with zeros
    ],
)
def test_books_numbered_differently_still_match_by_name(baseline_session, codes):  # noqa: F811
    from app.db.models import LedgerAccount

    session, entity_id = baseline_session
    for account, code in zip(session.scalars(select(LedgerAccount).order_by(LedgerAccount.id)), codes):
        account.external_code = code
    session.commit()
    revenue = ["3000", "Revenue", "Sales Accounts", "-60"]
    held, report = _import_coded(session, entity_id, [CASH_1, RENT_1, _capital("-140"), revenue])
    assert held == {(codes[0], "Cash", 100), ("5001", "Rent", 100), (codes[1], "Capital", -140), (codes[2], "Revenue", -60)}
    assert report["created_accounts"] == ["Rent"]
    # Rent is now known by code. That must not turn the others into new ledgers when the file is revised.
    held, report = _import_coded(session, entity_id, [CASH_1, RENT_1, _capital("-150"), ["3000", "Revenue", "Sales Accounts", "-50"]])
    assert held == {(codes[0], "Cash", 100), ("5001", "Rent", 100), (codes[1], "Capital", -150), (codes[2], "Revenue", -50)}
    assert report["created_accounts"] == []


def test_tally_ledgers_stay_matched_when_most_codes_are_known(baseline_session):  # noqa: F811
    from app.db.models import LedgerAccount

    session, entity_id = baseline_session
    cash = session.scalar(select(LedgerAccount).where(LedgerAccount.name == "Cash"))
    cash.external_code = guid = "0f0f0f0f-1111-2222-3333-444455556666-00000001"
    session.commit()
    held, _ = _import_coded(session, entity_id, [CASH_1, _capital("-40"), ["3000", "Revenue", "Sales Accounts", "-60"]])
    assert held == {(guid, "Cash", 100), ("2000", "Capital", -40), ("3000", "Revenue", -60)}


def test_a_name_match_against_another_code_is_a_warning(baseline_session):  # noqa: F811
    session, entity_id = baseline_session
    held, report = _import_coded(session, entity_id, [CASH_2, ["7000", "Loan", "Unsecured Loans", "-50"]])
    assert held == {("1000", "Cash", 50), ("7000", "Loan", -50)}
    assert "Matched by name although the account code differs from the books: Cash (1005 in the file, 1000 in the books)." in report["warnings"]


@pytest.mark.parametrize("label", ["Account ID", "Ledger ID", "G/L Account", "GL Account", "G/L Code"])
def test_account_id_headers_are_read_as_the_code(label):
    from app.ingestion.trial_balance import read_trial_balance

    rows, layout = read_trial_balance(_csv([[label, "Particulars", "Closing Balance"], ["5001", "Rent", "100"]]), "tb.csv")
    assert layout["has_code"] and rows[0].code == "5001" and rows[0].name == "Rent"


def test_comparison_keeps_ledgers_sharing_a_name_apart():
    accounts = [SimpleNamespace(id=1, name="Cash", external_code="1000"), SimpleNamespace(id=2, name="Capital", external_code="2000")]
    rows, _ = read_trial_balance_xlsx(_xlsx([
        ["Account Code", "Particulars", "Closing Balance"], ["1005", "Cash", 50], ["1006", "Cash", 50], ["1000", "Cash", 100], ["2000", "Capital", -200],
    ]))
    report = compare_to_books(rows, accounts, {1: Decimal("100"), 2: Decimal("-200")})
    assert [(line["name"], line["status"]) for line in report["lines"]] == [
        ("Capital", "agrees"), ("Cash", "agrees"), ("Cash (1005)", "not_in_books"), ("Cash (1006)", "not_in_books"),
    ]


def test_opening_baseline_does_not_give_a_ledger_its_namesakes_balance(baseline_session):  # noqa: F811
    session, entity_id = baseline_session
    contents = _xlsx([["Account Code", "Particulars", "Closing Balance"], ["1005", "Cash", 100], ["2000", "Capital", -100]])
    batch = _stage(session, entity_id, contents)
    with pytest.raises(BaselineValidationError, match="Rows not matched to a ledger in the books: Cash"):
        normalize_balance_checkpoint_xlsx(contents, entity_id, session, import_batch_id=batch.id)


MOVED = ["Account Code", "Particulars", "Under", "Opening Balance", "Debit During Year", "Credit During Year", "Closing Balance"]


def test_a_nil_ledger_keeps_its_own_debits_and_credits(baseline_session):  # noqa: F811
    from app.db.models import LedgerAccount, TrialBalanceSnapshot

    session, entity_id = baseline_session
    _import_coded(session, entity_id, [
        ["5001", "Rent", "Indirect Expenses", "0", "100", "0", "100"],
        ["5002", "Rent", "Indirect Expenses", "0", "70", "70", "0"],
        ["2000", "Capital", "Capital Account", "0", "0", "100", "-100"],
    ], MOVED)
    moved = session.execute(
        select(LedgerAccount.name, TrialBalanceSnapshot.total_debits, TrialBalanceSnapshot.total_credits)
        .join(TrialBalanceSnapshot, TrialBalanceSnapshot.ledger_account_id == LedgerAccount.id).where(LedgerAccount.external_code.like("500%"))
    )
    assert {(name, int(debits), int(credits)) for name, debits, credits in moved} == {("Rent", 100, 0), ("Rent (5002)", 70, 70)}


@pytest.mark.parametrize("moved, error", [("0", None), ("70", "Rows 2 and 4 are both ledger 'Rent'.")])
def test_a_nil_row_without_a_code_is_dropped_only_when_it_carries_nothing(baseline_session, moved, error):  # noqa: F811
    from app.ingestion.trial_balance import preview_trial_balance

    session, entity_id = baseline_session
    preview = preview_trial_balance(session, entity_id, _csv([
        MOVED,
        ["5001", "Rent", "Indirect Expenses", "0", "100", "0", "100"],
        ["5002", "Rent", "Indirect Expenses", "0", "50", "0", "50"],
        ["", "Rent", "Indirect Expenses", "0", moved, moved, "0"],
        ["2000", "Capital", "Capital Account", "0", "0", "150", "-150"],
    ]), "tb.csv")
    assert preview["error"] == error


def test_ac_name_and_ac_code_headers_are_recognised():
    mapping = detect_trial_balance_mapping(_csv([["AcGroup1", "AcCode", "AcName", "ClosingDebit", "ClosingCredit"], ["Assets", "1.1", "Cash", 100, 0]]), "tb.csv")
    assert (mapping.name, mapping.code, mapping.groups, mapping.closing) == (2, 1, [0], {"dr": 3, "cr": 4})


def _workbook(**sheets):
    """Sheets by name; one whose name starts with 'Hidden' is hidden. The first is the one Excel opens on."""
    workbook = openpyxl.Workbook()
    workbook.remove(workbook.active)
    for name, rows in sheets.items():
        sheet = workbook.create_sheet(name)
        sheet.sheet_state = "hidden" if name.startswith("Hidden") else "visible"
        for row in rows:
            sheet.append(row)
    out = io.BytesIO()
    workbook.save(out)
    return out.getvalue()


_WORKING = [["Ledger", "Group", "Debit", "Credit"], ["Cash", "Current Assets", 100, 0], ["Capital", "Capital Account", 0, 60]]
_BALANCED = [["AcGroup1", "AcGroup2", "AcCode", "AcName", "ClosingDebit", "ClosingCredit"], ["ASSETS", "Current Assets", "1.1", "Cash", 100, 0], ["LIABILITIES", "Capital Account", "2.1", "Capital", 0, 100]]


def test_a_workbook_with_several_sheets_is_read_only_from_the_chosen_one(baseline_session):  # noqa: F811
    from app.ingestion.trial_balance import normalize_trial_balance, preview_trial_balance

    session, entity_id = baseline_session
    contents = _workbook(Working=_WORKING, HiddenFinal=_BALANCED, Notes=[])
    asked = preview_trial_balance(session, entity_id, contents, "tb.xlsx")
    assert asked["sheets"] == [{"name": "Working", "hidden": False}, {"name": "HiddenFinal", "hidden": True}, {"name": "Notes", "hidden": False}]
    assert (asked["sheet"], asked["rows"], asked["check"], asked["error"]) == (None, [], None, None)

    assert "differ by 40.00" in preview_trial_balance(session, entity_id, contents, "tb.xlsx", sheet="Working")["warning"]
    shown = preview_trial_balance(session, entity_id, contents, "tb.xlsx", sheet="HiddenFinal")
    assert (shown["sheet"], shown["error"], shown["check"]["ledgers"], shown["mapping"]["groups"]) == ("HiddenFinal", None, 2, [0, 1])
    with pytest.raises(TrialBalanceFormatError, match="is empty"):
        preview_trial_balance(session, entity_id, contents, "tb.xlsx", sheet="Notes")
    with pytest.raises(TrialBalanceFormatError, match="no sheet named 'Final'"):
        preview_trial_balance(session, entity_id, contents, "tb.xlsx", sheet="Final")

    batch = _stage_tb(session, entity_id, contents)
    with pytest.raises(TrialBalanceFormatError, match="Choose the sheet to read. This workbook has: Working, HiddenFinal, Notes"):
        normalize_trial_balance(session, batch, contents)
    assert normalize_trial_balance(session, batch, contents, sheet="HiddenFinal")["imported_rows"] == 2
    assert batch.source_metadata["sheet"] == "HiddenFinal"


def test_a_workbook_with_one_sheet_is_read_without_asking(baseline_session):  # noqa: F811
    from app.ingestion.trial_balance import preview_trial_balance

    session, entity_id = baseline_session
    shown = preview_trial_balance(session, entity_id, _workbook(Only=_BALANCED), "tb.xlsx")
    assert (shown["sheet"], shown["error"], shown["check"]["ledgers"]) == ("Only", None, 2)
    csv_shown = preview_trial_balance(session, entity_id, _csv(_BALANCED), "tb.csv")
    assert (csv_shown["sheets"], csv_shown["sheet"], csv_shown["check"]["ledgers"]) == ([], None, 2)


def test_upload_route_reads_the_named_sheet_and_refuses_another_for_the_same_file(db_session_fixture):
    from conftest import TestingSessionLocal
    from fastapi.testclient import TestClient

    from app.auth.security import create_access_token, hash_password
    from app.db.models import Entity, Organization, User
    from app.main import app

    db = TestingSessionLocal()
    organization = Organization(name="Sheet firm")
    db.add(organization)
    db.flush()
    user = User(organization_id=organization.id, email="sheets@example.com", hashed_password=hash_password("password-123"), email_verified=True, role="manager")
    entity = Entity(organization_id=organization.id, name="Two Sheet Traders", materiality_threshold=Decimal("100"))
    db.add_all([user, entity])
    db.commit()
    client = TestClient(app)
    headers = {"Authorization": f"Bearer {create_access_token(user.id, organization.id)}"}
    contents = _workbook(Final=_BALANCED, Copy=_BALANCED)

    def post(path, sheet=None):
        data = {"target_period_start": "2025-04-01", "target_period_end": "2026-03-31"} | ({"sheet": sheet} if sheet else {})
        return client.post(f"/entities/{entity.id}/{path}", headers=headers, data=data, files={"file": ("tb.xlsx", io.BytesIO(contents), "application/octet-stream")})

    assert [item["name"] for item in post("upload-trial-balance/preview").json()["sheets"]] == ["Final", "Copy"]
    assert post("upload-trial-balance/preview", "Copy").json()["sheet"] == "Copy"
    refused = post("upload-trial-balance")
    assert refused.status_code == 422 and "Choose the sheet to read" in refused.json()["detail"]
    assert post("upload-trial-balance", "Final").status_code == 200
    assert post("upload-trial-balance", "Final").json()["message"] == "Trial balance already imported"
    assert post("upload-trial-balance", "Copy").status_code == 409

    # An import from before sheets were asked for read the sheet the workbook opens on.
    batch = db.scalar(select(ImportBatch).where(ImportBatch.entity_id == entity.id))
    batch.source_metadata = {key: value for key, value in batch.source_metadata.items() if key != "sheet"}
    db.commit()
    assert post("upload-trial-balance", "Final").status_code == 200
    assert post("upload-trial-balance", "Copy").status_code == 409
    db.close()


@pytest.mark.parametrize("materiality", ["100", "1000000"])
def test_scrutiny_raises_an_unbalanced_trial_balance_whatever_the_materiality(db_session_fixture, materiality):
    from conftest import TestingSessionLocal
    from fastapi.testclient import TestClient

    from app.auth.security import create_access_token, hash_password
    from app.db.models import AuditException, Entity, Organization, User
    from app.main import app

    db = TestingSessionLocal()
    organization = Organization(name="Unbalanced firm")
    db.add(organization)
    db.flush()
    user = User(organization_id=organization.id, email="unbalanced@example.com", hashed_password=hash_password("password-123"), email_verified=True, role="manager")
    entity = Entity(organization_id=organization.id, name="Unbalanced client", materiality_threshold=Decimal(materiality))
    db.add_all([user, entity])
    db.commit()
    client = TestClient(app)
    headers = {"Authorization": f"Bearer {create_access_token(user.id, organization.id)}"}
    period = {"period_start": "2025-04-01", "period_end": "2026-03-31"}

    def findings(rows):
        upload = client.post(
            f"/entities/{entity.id}/upload-trial-balance",
            headers=headers,
            data={"target_period_start": period["period_start"], "target_period_end": period["period_end"]},
            files={"file": ("tb.csv", io.BytesIO(_csv([["Particulars", "Group", "Opening Balance", "Closing Balance"], *rows])), "text/csv")},
        )
        assert upload.status_code == 200, upload.text
        run = client.post(f"/entities/{entity.id}/scrutiny-run", params=period, headers=headers)
        assert run.status_code == 200, run.text
        found = db.scalars(select(AuditException).where(AuditException.scrutiny_run_id == run.json()["scrutiny_run_id"], AuditException.rule_name == "trial_balance_balances"))
        return [(item.message, item.explanation) for item in found]

    # Opening stock is missing, and the audit fee has no group.
    cash, capital = ["Cash", "Cash-in-Hand", "500", "400"], ["Capital", "Capital Account", "-900", "-900"]
    assert findings([cash, capital, ["Audit Fee", "", "0", "100"]]) == [(
        "Trial balance does not balance: net variance of 500.00 across 2 accounts.",
        "Opening balances: credits are higher by 400.00. Closing balances: credits are higher by 500.00. "
        "Rows not imported that carry a balance: Audit Fee (row 4). A ledger among them needs a Group.",
    )]
    # Only the opening balances differ.
    assert findings([cash, ["Capital", "Capital Account", "-900", "-400"]]) == [(
        "Opening balances do not balance: net variance of 400.00 across 2 accounts.",
        "Opening balances: credits are higher by 400.00. Closing balances: debits and credits agree.",
    )]
    # Paise of rounding are not a finding, and nor is a trial balance that agrees.
    assert findings([cash, ["Capital", "Capital Account", "-500", "-400.50"]]) == []
    db.close()
