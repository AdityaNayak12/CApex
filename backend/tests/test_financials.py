import io
import json
import uuid
from datetime import date
from decimal import Decimal

ZERO = Decimal("0")

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook
from sqlalchemy import event

from app import build_process, jobs
from app.audit.planning import Engagement
from app.db.models import AccountMapping, User, FinancialPeriod, ImportBatch, LedgerAccount, TrialBalanceSnapshot
from app.financials import engine, formatpack, head_model
from app.ingestion import datasets
from app.jobs import runner
from app.jobs.models import BackgroundJob
from app.main import app
from app.routers import analytics as analytics_router, financials
from conftest import TestingSessionLocal, engine as db_engine, sign_up

client = TestClient(app)
PACK = formatpack.load("schedule_iii_div1")


def _reserved(name):
    return [{"name": name, "reserved_name": name}]


# name: (group path, prior closing or None, current opening, current closing); balances debit-positive.
LEDGERS = {
    "Share Capital": (_reserved("Capital Account"), -100000, -100000, -100000),
    "Profit & Loss A/c": (None, -12000, -20000, -20000),
    "Furniture": (_reserved("Fixed Assets"), 20000, 20000, 20000),
    "HDFC Bank": (_reserved("Bank Accounts"), 70000, 70000, 90000),
    "Customer X": ([{"name": "Sundry Debtors", "reserved_name": "Sundry Debtors"}, {"name": "Current Assets", "reserved_name": "Current Assets"}], 40000, 40000, 40000),
    "Acme Supplies": (_reserved("Sundry Creditors"), -10000, -10000, -30000),
    "Beta Traders": (_reserved("Sundry Creditors"), None, 0, 5000),
    "Sales": (_reserved("Sales Accounts"), -150000, 0, -200000),
    "Purchases": (_reserved("Purchase Accounts"), 100000, 0, 120000),
    "Salaries": (_reserved("Indirect Expenses"), 42000, 0, 60000),
    "Rent": (_reserved("Indirect Expenses"), None, 0, 15000),
}


def _register(role="preparer"):
    email = f"{uuid.uuid4().hex}@example.com"
    response = sign_up(client, {"organization_name": f"Firm {uuid.uuid4().hex}", "email": email, "password": "Password123!"})
    assert response.status_code == 200, response.text
    if role:
        _set_role(email, role)
    return {"Authorization": f"Bearer {response.json()['access_token']}", "X-Test-Email": email}


def _set_role(email, role):
    with TestingSessionLocal() as db:
        db.query(User).filter_by(email=email).one().role = role
        db.commit()


def _snapshot(batch, entity_id, account_id, start, end, opening, closing):
    movement = Decimal(closing - opening)
    return TrialBalanceSnapshot(import_batch_id=batch.id, entity_id=entity_id, ledger_account_id=account_id, period_start=start, period_end=end, opening_balance=Decimal(opening), total_debits=max(movement, Decimal(0)), total_credits=max(-movement, Decimal(0)), closing_balance=Decimal(closing))


def _setup(headers, constitution="company"):
    entity = client.post("/entities", headers=headers, json={"name": "Client Pvt Ltd", "materiality_threshold": "100", "constitution": constitution}).json()
    engagement_id = client.post("/engagements", headers=headers, json={"entity_id": entity["id"], "name": "FY25", "period_start": "2025-04-01", "period_end": "2026-03-31"}).json()["id"]
    with TestingSessionLocal() as db:
        engagement = db.get(Engagement, engagement_id)
        entity_id = engagement.entity_id
        current = db.query(FinancialPeriod).filter_by(entity_id=entity_id, period_start=date(2025, 4, 1)).one()
        prior = FinancialPeriod(entity_id=entity_id, period_start=date(2024, 4, 1), period_end=date(2025, 3, 31), source="tally")
        db.add(prior)
        db.flush()
        batches = {}
        for key, period, sha in (("current", current, "c" * 64), ("prior", prior, "p" * 64)):
            batches[key] = ImportBatch(entity_id=entity_id, financial_period_id=period.id, source="tally", source_family="tally", original_filename=f"{key}.xml", content_sha256=sha, status="ACTIVE", coverage_start=period.period_start, coverage_end=period.period_end)
            db.add(batches[key])
        accounts = {name: LedgerAccount(entity_id=entity_id, name=name, group_name=(path[0]["name"] if path else "Primary"), group_path=path) for name, (path, *_rest) in LEDGERS.items()}
        db.add_all(accounts.values())
        db.flush()
        for name, (_path, prior_closing, opening, closing) in LEDGERS.items():
            db.add(_snapshot(batches["current"], entity_id, accounts[name].id, date(2025, 4, 1), date(2026, 3, 31), opening, closing))
            if prior_closing is not None:
                prior_opening = prior_closing if prior_closing and name in {"Share Capital", "Profit & Loss A/c", "Furniture", "Customer X"} else 0
                db.add(_snapshot(batches["prior"], entity_id, accounts[name].id, date(2024, 4, 1), date(2025, 3, 31), prior_opening, prior_closing))
        # Last year's reviewed mapping carries forward.
        db.add(AccountMapping(entity_id=entity_id, ledger_account_id=accounts["Sales"].id, financial_year=2024, line_code="PL.IN.REV", line_item="Revenue from operations", statement_section="profit_loss", review_state="APPROVED"))
        db.commit()
        return engagement_id, {name: account.id for name, account in accounts.items()}


def _line(statement, code):
    for node in statement:
        for line in [*node["lines"], *(l for g in node["groups"] for l in g["lines"])]:
            if line["code"] == code:
                return line
    return None


def _top(statement, code):
    return next(node for node in statement if node["code"] == code)


def _note(statements, code):
    return next(note for note in statements["notes"] if note["code"] == code)


def _fill_disclosures(base, headers, ids):
    """Fill every disclosure the demo trial balance needs, checking ties and splits on the way."""
    forms = {form["code"]: form for form in client.get(f"{base}/disclosures", headers=headers).json()}
    assert forms["accounting_policies"]["source"] == "pack_default" and forms["share_capital"]["source"] == "none"
    checklist = {item["form"] for item in client.get(f"{base}/statements", headers=headers).json()["checklist"]}
    assert checklist == {"accounting_policies", "share_capital", "msme_parties", "ppe_movement", "related_parties", "contingencies", "regulatory_information", "ratio_inputs", "auditor_payments", "foreign_exchange"}

    confirm = lambda code, **body: client.post(f"{base}/disclosures/{code}/confirm", headers=headers, json=body)
    assert confirm("accounting_policies", status="confirmed", payload=forms["accounting_policies"]["payload"]).status_code == 200
    assert confirm("regulatory_information", status="confirmed", payload=REGULATORY_ALL_CLEAR).status_code == 200
    capital = {"authorised": [{"class_name": "Equity", "number": "20000", "face_value": "10"}], "issued": [{"class_name": "Equity", "number": "9000", "face_value": "10", "paid_up_per_share": "10"}], "eps_shares_basic": "10000"}
    over = {**capital, "holders_over_5": [{"name": "A Promoter", "class_name": "Equity", "number": "9500", "percent": "100"}]}
    assert "more than the 9000 issued" in client.put(f"{base}/disclosures/share_capital", headers=headers, json={"payload": over}).json()["detail"]
    assert client.put(f"{base}/disclosures/share_capital", headers=headers, json={"payload": capital}).json()["status"] == "draft"
    tie = {c["code"]: c for c in client.get(f"{base}/statements", headers=headers).json()["checks"]}["NOTES_TIE"]
    assert tie["status"] == "fail" and tie["detail"]["differences"][0]["difference"] == "-10000.00"
    capital["issued"][0]["number"] = "10000"
    assert confirm("share_capital", status="confirmed", payload=capital).json()["status"] == "confirmed"

    assert client.put(f"{base}/disclosures/msme_parties", headers=headers, json={"payload": {"parties": [{"ledger": 999999}]}}).status_code == 422
    assert confirm("msme_parties", status="confirmed", payload={"parties": [{"ledger": ids["Acme Supplies"]}], "principal_unpaid": "30000"}).status_code == 200
    assert confirm("ppe_movement", status="confirmed", payload={"assets": [{"asset_class": "Furniture", "kind": "tangible", "gross_opening": "25000", "dep_opening": "5000"}]}).status_code == 200
    assert confirm("related_parties", status="not_applicable").status_code == 422
    for code in ("related_parties", "contingencies", "auditor_payments", "foreign_exchange"):
        assert confirm(code, status="not_applicable", reason="None during the year").status_code == 200
    # No journals in this trial-balance-only import, so each party needs its oldest unpaid bill date.
    unaged = {c["code"]: c for c in client.get(f"{base}/statements", headers=headers).json()["checks"]}["AGEING_TIE"]
    assert {u["name"] for u in unaged["detail"]["unaged"]} == {"Customer X", "Acme Supplies"}
    parties = [{"ledger": ids["Customer X"], "disputed": True, "oldest_bill_date": "2025-12-15"}, {"ledger": ids["Acme Supplies"], "oldest_bill_date": "2024-01-10"}]
    assert client.put(f"{base}/disclosures/ageing_overrides", headers=headers, json={"payload": {"parties": parties}}).status_code == 200
    ratios = _note(client.get(f"{base}/statements", headers=headers).json(), "N.RATIOS")["ratios"]
    moved = [row["label"] for row in ratios if row["needs_reason"]]
    assert "Net profit ratio" in moved  # 5.33% last year to 2.50% this year
    assert confirm("ratio_inputs", status="confirmed", payload={"explanations": [{"ratio": label, "reason": "Margins fell on higher salaries"} for label in moved]}).status_code == 200

    statements = client.get(f"{base}/statements", headers=headers).json()
    payables = _note(statements, "N.TP")
    assert (payables["split"]["in_total"], payables["split"]["out_total"]) == ("30000.00", "0.00")
    assert _note(statements, "N.PPE")["tie"]["status"] == "pass"
    assert statements["note_refs"]["BS.CL.TP"] == payables["number"]
    assert statements["note_refs"]["BS.CA.CCE"] < statements["note_refs"]["BS.CA.STLA"]
    assert "N.LTB" not in {note["code"] for note in statements["notes"]}
    receivables = _note(statements, "N.TR")["ageing"]
    disputed = next(row for row in receivables["rows"] if row["category"] == "Disputed trade receivables – considered good")
    assert disputed["amounts"][1] == "40000.00" and receivables["total"] == "40000.00"
    payables = _note(statements, "N.TP")["ageing"]
    assert next(row for row in payables["rows"] if row["category"] == "MSME")["amounts"] == ["0.00", "0.00", "0.00", "30000.00", "0.00"]


def test_draft_statements_end_to_end():
    headers = _register()
    engagement_id, ids = _setup(headers)
    base = f"/engagements/{engagement_id}/financials"

    rows = {row["name"]: row for row in client.get(f"{base}/mapping", headers=headers).json()["rows"]}
    assert (rows["Sales"]["suggested_code"], rows["Sales"]["suggestion_source"]) == ("PL.IN.REV", "carry_forward")
    assert (rows["Salaries"]["suggested_code"], rows["Salaries"]["suggestion_source"]) == ("PL.EX.EMP", "keyword")
    assert (rows["Profit & Loss A/c"]["suggested_code"], rows["Profit & Loss A/c"]["suggestion_source"]) == ("BS.SF.RS", "keyword")
    assert (rows["Customer X"]["suggested_code"], rows["Customer X"]["suggestion_source"]) == ("BS.CA.TR", "reserved_group")
    assert rows["Beta Traders"]["new_this_year"] is True

    draft = client.get(f"{base}/statements", headers=headers).json()
    assert draft["ready"] is False
    assert {c["code"]: c["status"] for c in draft["checks"]}["ALL_MAPPED"] == "fail"

    accepted = client.post(f"{base}/mapping/accept", headers=headers).json()["accepted"]
    assert {row["source"] for row in accepted} == {"carry_forward", "reserved_group", "keyword"}
    assert client.post(f"{base}/mapping/accept", headers=headers).json() == {"accepted": []}  # opening the page again changes nothing
    no_reason = client.put(f"{base}/mapping", headers=headers, json={"ledger_account_id": ids["Rent"], "line_code": "PL.EX.FIN"})
    assert no_reason.status_code == 422 and "reason" in no_reason.json()["detail"]
    assert client.put(f"{base}/mapping", headers=headers, json={"ledger_account_id": ids["Rent"], "line_code": "BS.XX"}).status_code == 422

    draft = client.get(f"{base}/statements", headers=headers).json()
    checks = {c["code"]: c["status"] for c in draft["checks"]}
    assert checks.pop("CASH_FLOW_TIE") == "pass"
    assert checks == {"TB_BALANCED": "pass", "BS_BALANCED": "pass", "ALL_MAPPED": "pass", "OPENING_CONTINUITY": "pass", "NOTES_TIE": "pass", "CHECKLIST": "fail", "AGEING_TIE": "fail", "RATIO_EXPLANATIONS": "fail", "ROUNDING_UNIT": "pass"}, draft["checks"]
    assert draft["profit"]["profit_for_the_year"] == "5000.00"
    assert draft["prior_profit"]["profit_for_the_year"] == "8000.00"
    assert _top(draft["balance_sheet"], "BS.AS")["current"] == "155000.00"
    assert _top(draft["balance_sheet"], "BS.EL")["current"] == "155000.00"
    assert _top(draft["balance_sheet"], "BS.AS")["prior"] == "130000.00"
    # Debit balance in a creditor is presented as an advance, not a negative payable.
    assert _line(draft["balance_sheet"], "BS.CL.TP")["current"] == "30000.00"
    assert _line(draft["balance_sheet"], "BS.CA.STLA")["current"] == "5000.00"
    assert [r["rule"] for r in draft["reclassifications"]] == ["DEBIT_CREDITORS"]
    assert _line(draft["balance_sheet"], "BS.SF.RS")["current"] == "25000.00"
    assert _line(draft["profit_and_loss"], "PL.EX.EMP")["current"] == "60000.00"

    unbalanced = client.post(f"{base}/adjustments", headers=headers, json={"kind": "agreed", "narration": "Bad", "lines": [{"line_code": "PL.EX.OEX", "debit": "2000"}, {"line_code": "BS.CL.STP", "credit": "1000"}]})
    assert unbalanced.status_code == 422
    proposed = client.post(f"{base}/adjustments", headers=headers, json={"kind": "proposed", "narration": "Audit fee provision", "lines": [{"line_code": "PL.EX.OEX", "debit": "2000"}, {"line_code": "BS.CL.STP", "credit": "2000"}]})
    assert proposed.status_code == 201, proposed.text
    assert client.get(f"{base}/statements", headers=headers).json()["profit"]["profit_for_the_year"] == "5000.00"
    assert client.get(f"{base}/statements", headers=headers, params={"include_proposed": True}).json()["profit"]["profit_for_the_year"] == "3000.00"
    assert client.patch(f"{base}/adjustments/{proposed.json()['id']}", headers=headers, json={"kind": "agreed"}).status_code == 403
    assert client.post(f"{base}/drafts", headers=headers).status_code == 403
    _set_role(headers["X-Test-Email"], "manager")
    agreed = client.patch(f"{base}/adjustments/{proposed.json()['id']}", headers=headers, json={"kind": "agreed"})
    assert agreed.status_code == 200 and agreed.json()["approved_by_user_id"] is not None

    _fill_disclosures(base, headers, ids)
    draft = client.get(f"{base}/statements", headers=headers).json()
    assert draft["ready"] is True, draft["checks"]
    assert draft["profit"]["profit_for_the_year"] == "3000.00"
    assert _line(draft["balance_sheet"], "BS.CL.STP")["current"] == "2000.00"
    assert _top(draft["balance_sheet"], "BS.EL")["current"] == _top(draft["balance_sheet"], "BS.AS")["current"] == "155000.00"

    first = client.post(f"{base}/drafts", headers=headers)
    assert first.status_code == 201 and first.json()["version"] == 1
    again = client.post(f"{base}/drafts", headers=headers)
    assert again.status_code == 200 and again.json()["id"] == first.json()["id"]
    xlsx = client.get(f"{base}/drafts/{first.json()['id']}", headers=headers, params={"format": "xlsx"})
    assert xlsx.status_code == 200 and xlsx.content[:2] == b"PK"
    book = load_workbook(io.BytesIO(xlsx.content))
    assert book.sheetnames[:4] == ["Balance Sheet", "Profit and Loss", "Cash Flow", "Note 1"]
    face = {row[0].strip().split(") ", 1)[-1]: row for row in book["Balance Sheet"].iter_rows(values_only=True) if row[0]}
    # With the MSME form filled the face shows trade payables in two parts, each pointing at the note.
    parts = [row for row in book["Balance Sheet"].iter_rows(values_only=True) if row[0] and row[0].strip().startswith("Total outstanding dues")]
    assert len(parts) == 2 and all(str(row[2]).startswith(f"='Note {row[1]}'!B") and "/" not in str(row[2]) for row in parts)
    assert face["Trade payables"][2] is None
    assert [row[0] for row in book["Balance Sheet"].iter_rows(values_only=True) if row[0] == "TOTAL"] == ["TOTAL", "TOTAL"]
    assert all(str(row[3]).startswith("=") for row in book["Balance Sheet"].iter_rows(values_only=True) if row[0] == "TOTAL")
    assert book["Balance Sheet"]["A2"].font.name == "Times New Roman" and "BALANCE SHEET AS AT 31ST MARCH 2026" in {c.value for row in book["Balance Sheet"].iter_rows(max_row=8) for c in row}
    pdf = client.get(f"{base}/drafts/{first.json()['id']}", headers=headers, params={"format": "pdf"})
    assert pdf.status_code == 200 and pdf.content[:5] == b"%PDF-"
    pypdf = pytest.importorskip("pypdf")
    text = "\n".join(page.extract_text() for page in pypdf.PdfReader(io.BytesIO(pdf.content)).pages)
    assert "Cash Flow Statement for the year ended 31 March 2026" in text
    assert "subject to approval and adoption by management" in text
    assert "Balance Sheet as at 31 March 2026" in text and "Note 4: Trade payables" in text
    # Notes head their columns with the date, as the face does: balances "As at", profit and loss lines "Year ended".
    flat = " ".join(text.split())
    assert "Current year" not in flat and flat.count("Year ended 31 March 2026") > 2 and flat.count("As at 31 March 2026") > 2
    assert "1,55,000.00" in text and "Draft v1" in text
    assert "Net profit ratio" in text and "Margins fell on higher salaries" in text
    assert client.get(f"{base}/statements", headers=headers, params={"format": "xlsx"}).content[:2] == b"PK"

    other = _register()
    assert client.get(f"{base}/statements", headers=other).status_code == 404


def test_release_is_blocked_while_checks_fail():
    headers = _register("manager")
    engagement_id, _ = _setup(headers)
    response = client.post(f"/engagements/{engagement_id}/financials/drafts", headers=headers)
    assert response.status_code == 409
    assert "Every ledger with a balance or movement has a reviewed mapping" in response.json()["detail"]["failing"]


@pytest.mark.parametrize("name,group,expected", [
    ("Designing Charges", "Indirect Expenses", ("PL.EX.OEX", "reserved_group")),
    ("ESI Contribution", "Indirect Expenses", ("PL.EX.EMP", "keyword")),
    ("TDS Receivable", "Current Assets", ("BS.CA.STLA", "keyword")),
    ("Suspense", "Suspense A/c", (None, "none")),
])
def test_suggestions_match_whole_words_and_groups(name, group, expected):
    assert engine.suggest_line({"name": name, "group_path": _reserved(group)}, PACK) == expected


@pytest.mark.parametrize("name,groups,expected", [  # groups closest first
    ("Lathe", ["Property, Plant & Equipment", "Non-Current Assets"], ("BS.NCA.PPE", "reserved_group")),  # captions, however spelt
    ("ICICI", ["Long term borrowings"], ("BS.NCL.LTB", "reserved_group")),
    ("DTL", ["Deferred Tax Liabilities"], ("BS.NCL.DTL", "reserved_group")),
    ("Basic Salary", ["Employee Cost", "Indirect Expenses"], ("PL.EX.EMP", "keyword")),  # a level above opens the keywords
    ("Lathe", ["Machinery", "Fixed Assets"], ("BS.NCA.PPE", "reserved_group")),
    ("HDFC", ["Bank", "Current Assets"], ("BS.CA.CCE", "reserved_group")),
    ("HDFC", ["Bank", "Secured Loans"], ("BS.NCL.LTB", "reserved_group")),  # the lender, not a bank balance
    ("HDFC", ["Bank Balances", "Current Assets"], (None, "none")),  # not known, and Current Assets is too broad to say
    ("Prepaid Rent", ["Current Assets"], ("BS.CA.OCA", "reserved_group")),
    ("Basic Salary", ["Payroll", "Expenses"], ("PL.EX.EMP", "keyword")),
    ("Salary Consultants", ["Expenses", "Sundry Creditors"], ("BS.CL.TP", "reserved_group")),  # creditors for expenses
])
def test_suggestions_read_every_group_level_of_a_trial_balance(name, groups, expected):
    assert engine.suggest_line({"name": name, "group_path": [{"name": group} for group in groups]}, PACK) == expected


@pytest.mark.parametrize("groups,code", [  # groups closest first
    (["Staff Advances", "LOANS AND ADVANCES", "CURRENT ASSETS", "ASSETS"], "BS.CA.STLA"),
    (["Loans & Advances", "Non Current Assets"], "BS.NCA.LTLA"),
    (["LOANS & ADVANCES (ASSETS)", "Assets"], None),  # long or short term is not said
    (["LONG TERM BORROWING", "Liability"], "BS.NCL.LTB"),
    (["RESERVE AND SURPLUS"], "BS.SF.RS"),
    (["Bank Charges", "FINANCE CHARGES", "EXPENSES"], "PL.EX.FIN"),
    (["Vehicle Finance"], None),  # the lender or its interest: one word with no side is no proof
    (["Vehicle Finance", "Liability"], None),
    (["MSME", "CURRENT LIABILITES AND PROVISIONS", "LIABILITIES"], None),  # a section heading, misspelt as clients do
    (["TDS PAYABLE", "Liability"], None),  # not trade payables
    (["RATES & TAX", "Expense"], None),  # not the tax expense
    (["Deferred Revenue Expenditure", "Assets"], None),  # not deferred tax
    (["Provision for Employee Benefits"], None),  # a provision, not the expense
    (["Long Term Provision for Employee Benefits"], None),
    (["Employee Benefits Payable"], None),
    (["Provision for Employee Benefits", "Expenses"], "PL.EX.EMP"),  # under expenses it is the expense
    (["Accruals & Provisions", "Current Liabilities"], None),  # accruals are other current liabilities
    (["Accrued Salaries", "PROVISIONS AND ACCRUALS", "Current Liabilities"], None),
    (["Bonus", "Provisions", "Provisions and Accruals", "Current Liabilities"], "BS.CL.STP"),  # a closer group settles it
    (["LOANS & ADVANCES A/C", "Current Assets"], "BS.CA.STLA"),
    (["Reserves & Surplus (P&L)"], "BS.SF.RS"),
    (["Raw Material Inventory", "Current Assets", "Assets"], "BS.CA.INV"),  # materials consumed cannot be under assets
    (["SUSPENSE"], None),
])
def test_a_group_worded_like_a_caption_takes_its_head(groups, code):
    path = [{"name": group} for group in groups]
    assert engine.suggest_line({"name": "Ledger 1", "group_path": path}, PACK) == ((code, "reserved_group") if code else (None, "none"))


@pytest.mark.parametrize("name,account_type,expected", [
    ("Kotak 4410", "Bank", ("BS.CA.CCE", "reserved_group")),
    ("Delivery Van", "Fixed Asset", ("BS.NCA.PPE", "reserved_group")),
    ("Late Fee Income", "Other Income", ("PL.IN.OI", "reserved_group")),
    ("Depreciation Expense", "Expense", ("PL.EX.DEP", "keyword")),
    ("Telephone Expense", "Expense", (None, "none")),
    ("Interest Income", "Income", (None, "none")),  # may share the type with sales
])
def test_suggestions_know_zoho_account_types(name, account_type, expected):
    assert engine.suggest_line({"name": name, "group_name": account_type}, PACK) == expected


def test_a_clients_own_group_in_tally_still_takes_the_group_above_it():
    path = [{"name": "Prepaid", "reserved_name": ""}, {"name": "Current Assets", "reserved_name": "Current Assets"}]
    assert engine.suggest_line({"name": "Insurance", "group_path": path}, PACK) == ("BS.CA.OCA", "reserved_group")


def test_drafts_compare_and_feed_the_workpapers():
    headers = _register("manager")
    engagement_id, ids = _setup(headers)
    base = f"/engagements/{engagement_id}/financials"
    assert client.post(f"/engagements/{engagement_id}/workpapers", headers=headers, json={"workpaper_type": "financial_statements_notes"}).json()["status"] == "missing_inputs"  # nothing released yet
    _map_all(base, headers)
    _fill_disclosures(base, headers, ids)
    first = client.post(f"{base}/drafts", headers=headers).json()
    client.post(f"{base}/adjustments", headers=headers, json={"kind": "agreed", "narration": "Audit fee provision", "lines": [{"line_code": "PL.EX.OEX", "debit": "2000"}, {"line_code": "BS.CL.STP", "credit": "2000"}]})
    second = client.post(f"{base}/drafts", headers=headers).json()
    assert second["version"] == 2

    diff = client.get(f"{base}/drafts/compare", headers=headers, params={"from": first["id"], "to": second["id"]}).json()
    assert {(line["code"], line["difference"]) for line in diff["lines"]} == {("PL.EX.OEX", "2000.00"), ("BS.CL.STP", "2000.00"), ("BS.SF.RS", "-2000.00")}
    assert (diff["profit"]["before"], diff["profit"]["after"], diff["same_figures"]) == ("5000.00", "3000.00", False)
    assert {"code": "N.STP", "title": "Short-term provisions", "changes": ["added"], "before": None, "after": "2000.00"} in diff["notes"]
    assert client.get(f"{base}/drafts/compare", headers=headers, params={"from": first["id"], "to": 999999}).status_code == 404

    workpapers = {kind: client.post(f"/engagements/{engagement_id}/workpapers", headers=headers, json={"workpaper_type": kind}).json() for kind in ("schedule_iii_profit_loss", "financial_statements_notes")}
    profit_loss = workpapers["schedule_iii_profit_loss"]
    assert profit_loss["source_references"]["source_references"]["fs_draft_version"] == 2
    expenses = next(node for node in profit_loss["payload"]["rows"] if node["code"] == "PL.EX")
    assert next(line for line in expenses["lines"] if line["code"] == "PL.EX.OEX")["current"] == "17000.00"
    assert any(note["code"] == "N.STP" for note in workpapers["financial_statements_notes"]["payload"]["rows"])


def test_engine_is_deterministic_and_flags_continuity_gaps():
    accounts = [{"id": 1, "name": "Cash"}, {"id": 2, "name": "Capital"}]
    snapshots = [
        {"ledger_account_id": 1, "opening_balance": "100", "total_debits": "0", "total_credits": "0", "closing_balance": "100"},
        {"ledger_account_id": 2, "opening_balance": "-100", "total_debits": "0", "total_credits": "0", "closing_balance": "-100"},
    ]
    prior = [{"ledger_account_id": 1, "closing_balance": "90"}, {"ledger_account_id": 2, "closing_balance": "-90"}]
    args = dict(accounts=accounts, snapshots=snapshots, prior_snapshots=prior, mappings={1: "BS.CA.CCE", 2: "BS.SF.SC"}, adjustments=[], pack=PACK)
    first, second = engine.build(**args), engine.build(**args)
    assert first["result_fingerprint"] == second["result_fingerprint"]
    assert first["input_fingerprint"] == second["input_fingerprint"]
    continuity = {c["code"]: c for c in first["checks"]}["OPENING_CONTINUITY"]
    assert continuity["status"] == "fail" and len(continuity["detail"]["differences"]) == 2


def test_pack_rejects_unknown_line_codes():
    data = json.loads((formatpack.PACK_DIR / "schedule_iii_div1.json").read_text())
    data["group_rules"]["Sundry Debtors"] = "BS.CA.NOPE"
    with pytest.raises(formatpack.FormatPackError):
        formatpack._build(json.dumps(data).encode())


def test_disclosures_carry_forward_to_next_year():
    headers = _register("manager")
    engagement_id, _ = _setup(headers)
    base = f"/engagements/{engagement_id}/financials"
    policies = next(f for f in client.get(f"{base}/disclosures", headers=headers).json() if f["code"] == "accounting_policies")
    assert client.post(f"{base}/disclosures/accounting_policies/confirm", headers=headers, json={"status": "confirmed", "payload": policies["payload"]}).status_code == 200
    engagement = client.get(f"/engagements/{engagement_id}", headers=headers).json()
    nxt = client.post("/engagements", headers=headers, json={"entity_id": engagement["entity_id"], "name": "Next year", "period_start": "2026-04-01", "period_end": "2027-03-31"})
    assert nxt.status_code in (200, 201), nxt.text
    forms = {f["code"]: f for f in client.get(f"/engagements/{nxt.json()['id']}/financials/disclosures", headers=headers).json()}
    assert (forms["accounting_policies"]["status"], forms["accounting_policies"]["source"]) == ("missing", "carried_forward")
    assert forms["accounting_policies"]["payload"] == policies["payload"]
    # Editing a confirmed form sends it back to draft.
    saved = client.put(f"{base}/disclosures/accounting_policies", headers=headers, json={"payload": policies["payload"]})
    assert saved.json()["status"] == "draft"


def test_pack_rejects_lines_outside_notes():
    data = json.loads((formatpack.PACK_DIR / "schedule_iii_div1.json").read_text())
    data["notes"] = [note for note in data["notes"] if note["code"] != "N.TR"]
    with pytest.raises(formatpack.FormatPackError, match="BS.CA.TR"):
        formatpack._build(json.dumps(data).encode())
    data = json.loads((formatpack.PACK_DIR / "schedule_iii_div1.json").read_text())
    data["notes"][1]["tie"] = "no_such_tie"
    with pytest.raises(formatpack.FormatPackError):
        formatpack._build(json.dumps(data).encode())
    data = json.loads((formatpack.PACK_DIR / "schedule_iii_div1.json").read_text())
    data["notes"][2], data["notes"][3] = data["notes"][3], data["notes"][2]
    with pytest.raises(formatpack.FormatPackError, match="order"):
        formatpack._build(json.dumps(data).encode())


def test_bulk_mapping_saves_the_ledgers_that_have_no_suggestion():
    headers = _register()
    engagement_id, ids = _setup(headers)
    base = f"/engagements/{engagement_id}/financials"
    with TestingSessionLocal() as db:
        entity_id = db.get(Engagement, engagement_id).entity_id
        batch_id = db.query(ImportBatch).filter_by(entity_id=entity_id, original_filename="current.xml").one().id
        # 60 ledgers matched on their name and 60 with no match at all.
        extra = [LedgerAccount(entity_id=entity_id, name=f"{label} {n}", group_name=group) for label, group in (("Salaries", "Indirect Expenses"), ("Zzz", "Primary")) for n in range(60)]
        db.add_all(extra)
        db.flush()
        batch = db.get(ImportBatch, batch_id)
        db.add_all(_snapshot(batch, entity_id, account.id, date(2025, 4, 1), date(2026, 3, 31), 0, 0) for account in extra)
        db.commit()
    client.post(f"{base}/mapping/accept", headers=headers)

    def left():
        return [row for row in client.get(f"{base}/mapping", headers=headers).json()["rows"] if not row["line_code"]]

    open_rows = left()
    assert {row["suggestion_source"] for row in open_rows} == {"none"} and len(open_rows) == 60
    bulk = lambda mappings, who=headers: client.put(f"{base}/mapping/bulk", headers=who, json={"mappings": mappings})
    everything = [{"ledger_account_id": row["ledger_account_id"], "line_code": "PL.EX.OEX"} for row in open_rows]

    # One bad row saves nothing.
    assert bulk([*everything, {"ledger_account_id": ids["Salaries"], "line_code": "BS.XX"}]).status_code == 422
    assert bulk([*everything, {"ledger_account_id": ids["Salaries"], "line_code": "PL.EX.FIN"}]).status_code == 422  # no reason
    assert bulk([*everything, {"ledger_account_id": 999999, "line_code": "PL.EX.OEX"}]).status_code == 404
    assert bulk([]).status_code == 422
    assert bulk(everything, _register()).status_code == 404  # another firm
    assert len(left()) == 60

    saved = bulk(everything)
    assert saved.status_code == 200, saved.text
    assert saved.json() == {"saved": 60} and left() == []
    _set_role(headers["X-Test-Email"], "client")
    assert bulk(everything[:1]).status_code == 403


def test_accepting_suggestions_does_not_query_per_ledger():
    """A client with 12,900 ledgers waited over three minutes: five queries for each one."""
    def accept(extra):
        headers = _register()
        engagement_id, ids = _setup(headers)
        base = f"/engagements/{engagement_id}/financials"
        with TestingSessionLocal() as db:
            entity_id = db.get(Engagement, engagement_id).entity_id
            batch = db.query(ImportBatch).filter_by(entity_id=entity_id, original_filename="current.xml").one()
            creditors = [LedgerAccount(entity_id=entity_id, name=f"Creditor {n}", group_name="Sundry Creditors", group_path=_reserved("Sundry Creditors")) for n in range(extra)]
            db.add_all(creditors)
            db.flush()
            db.add_all(_snapshot(batch, entity_id, account.id, date(2025, 4, 1), date(2026, 3, 31), 0, 0) for account in creditors)
            # A row not reviewed yet is updated, not added a second time; one for every engagement is left alone.
            db.add(AccountMapping(entity_id=entity_id, ledger_account_id=ids["Furniture"], engagement_id=engagement_id, financial_year=2025, review_state="PENDING"))
            db.add(AccountMapping(entity_id=entity_id, ledger_account_id=ids["HDFC Bank"], financial_year=2025, review_state="PENDING"))
            db.commit()
        queries = []
        count = lambda *args: queries.append(args[2])
        event.listen(db_engine, "before_cursor_execute", count)
        try:
            response = client.post(f"{base}/mapping/accept", headers=headers)
        finally:
            event.remove(db_engine, "before_cursor_execute", count)
        assert response.status_code == 200, response.text
        with TestingSessionLocal() as db:
            saved = db.query(AccountMapping).filter_by(entity_id=entity_id, engagement_id=engagement_id, financial_year=2025).all()
            shared = db.query(AccountMapping).filter_by(entity_id=entity_id, engagement_id=None, financial_year=2025).one()
            assert shared.review_state == "PENDING" and shared.line_code is None
            assert {row.review_state for row in saved} == {"APPROVED"} and {ids["Furniture"], ids["HDFC Bank"]} <= {row.ledger_account_id for row in saved}
            assert sorted(row.ledger_account_id for row in saved) == sorted(row["ledger_account_id"] for row in response.json()["accepted"])
        # Postgres sends the inserts in batches; SQLite sends them one by one, so there only the rest is counted.
        return len(saved), len([q for q in queries if db_engine.dialect.name != "sqlite" or not q.startswith("INSERT")])

    few, few_queries = accept(0)
    many, many_queries = accept(300)
    assert many == few + 300
    assert many_queries == few_queries


def test_bulk_mapping_keeps_the_last_head_when_a_ledger_is_sent_twice():
    headers = _register()
    engagement_id, ids = _setup(headers)
    twice = [{"ledger_account_id": ids["Rent"], "line_code": code, "reason": "Lease"} for code in ("PL.EX.FIN", "PL.EX.OEX")]
    saved = client.put(f"/engagements/{engagement_id}/financials/mapping/bulk", headers=headers, json={"mappings": twice})
    assert saved.status_code == 200, saved.text
    with TestingSessionLocal() as db:
        assert db.query(AccountMapping).filter_by(ledger_account_id=ids["Rent"]).one().line_code == "PL.EX.OEX"


def _map_all(base, headers):
    client.post(f"{base}/mapping/accept", headers=headers)
    for row in client.get(f"{base}/mapping", headers=headers).json()["rows"]:
        if not row["line_code"] and row["suggested_code"]:
            assert client.put(f"{base}/mapping", headers=headers, json={"ledger_account_id": row["ledger_account_id"], "line_code": row["suggested_code"]}).status_code == 200


def test_statements_are_reused_until_any_input_changes(monkeypatch):
    headers = _register("manager")
    engagement_id, ids = _setup(headers)
    base = f"/engagements/{engagement_id}/financials"
    _map_all(base, headers)
    builds = []
    real_build = engine.build
    monkeypatch.setattr(engine, "build", lambda **kwargs: builds.append(1) or real_build(**kwargs))

    def fetch(etag="", **params):
        return client.get(f"{base}/statements", headers={**headers, "If-None-Match": etag}, params=params)

    first = fetch()
    assert "adjusted_trial_balance" not in first.json()
    assert fetch().json() == first.json()
    assert client.get(f"{base}/statements", headers={**headers, "Accept-Encoding": "identity"}).json() == first.json()
    unchanged = fetch(first.headers["ETag"])
    assert (unchanged.status_code, unchanged.content) == (304, b"")
    assert len(builds) == 1

    def edit(model, **values):
        with TestingSessionLocal() as db:
            row = db.query(model).filter_by(id=ids["Rent"]).one() if model is LedgerAccount else db.get(model, engagement_id)
            for key, value in values.items():
                setattr(row, key, value)
            db.commit()

    adjustment = {"kind": "proposed", "narration": "Accrue rent", "lines": [{"ledger_account_id": ids["Rent"], "debit": "10", "credit": "0"}, {"ledger_account_id": ids["Acme Supplies"], "debit": "0", "credit": "10"}]}
    changes = {
        "mapping": lambda: client.put(f"{base}/mapping", headers=headers, json={"ledger_account_id": ids["Rent"], "line_code": "PL.EX.FIN", "reason": "Lease interest"}),
        "adjustment": lambda: client.post(f"{base}/adjustments", headers=headers, json=adjustment),
        "adjustment kind": lambda: client.patch(f"{base}/adjustments/{client.get(f'{base}/adjustments', headers=headers).json()[0]['id']}", headers=headers, json={"kind": "agreed"}),
        "disclosure": lambda: client.put(f"{base}/disclosures/general", headers=headers, json={"payload": {"rounding_unit": "thousands"}}),
        "reclassification": lambda: client.post(f"{base}/reclass-overrides", headers=headers, json={"rule": "DEBIT_CREDITORS", "ledger_account_id": ids["Beta Traders"], "reason": "Netted by agreement"}),
        "ledger group": lambda: edit(LedgerAccount, group_path=_reserved("Direct Expenses")),
        "period": lambda: edit(Engagement, period_end=date(2026, 3, 30)),
    }
    etag = first.headers["ETag"]
    for number, (name, change) in enumerate(changes.items(), start=2):
        result = change()
        assert result is None or result.status_code in (200, 201), (name, result.text)
        response = fetch(etag)
        assert response.status_code == 200 and response.headers["ETag"] != etag, name
        assert len(builds) == number, name
        etag = response.headers["ETag"]
    assert fetch(etag, include_proposed=True).status_code == 200  # another view of the same inputs


def test_the_first_page_opened_after_an_import_resolves_the_year_once(monkeypatch):
    headers = _register("manager")
    engagement_id, _ids = _setup(headers)
    resolved = []
    real = datasets.resolve_active_dataset
    monkeypatch.setattr(datasets, "resolve_active_dataset", lambda *args, **kwargs: resolved.append(1) or real(*args, **kwargs))
    monkeypatch.setattr(build_process, "in_child", True)  # as statements and analytics build in production
    monkeypatch.setattr(analytics_router, "_BOOKS", None)
    for page in ("financials/mapping", "financials/statements", "analytics"):
        assert client.get(f"/engagements/{engagement_id}/{page}", headers=headers).status_code == 200
    assert len(resolved) == 1


def test_the_build_process_keeps_the_books_until_they_change(monkeypatch):
    headers = _register("manager")
    engagement_id, ids = _setup(headers)
    base = f"/engagements/{engagement_id}/financials"
    _map_all(base, headers)
    monkeypatch.setattr(build_process, "in_child", True)
    monkeypatch.setattr(analytics_router, "_BOOKS", None)
    loads = []
    real_load = analytics_router._load_books
    monkeypatch.setattr(analytics_router, "_load_books", lambda db, engagement, with_lines: loads.append(with_lines) or real_load(db, engagement, with_lines))

    def finance_costs():
        line = _line(client.get(f"{base}/statements", headers=headers).json()["profit_and_loss"], "PL.EX.FIN")
        return line and line["current"]

    assert finance_costs() is None
    assert client.put(f"{base}/mapping", headers=headers, json={"ledger_account_id": ids["Rent"], "line_code": "PL.EX.FIN", "reason": "Lease interest"}).status_code == 200
    assert finance_costs() == "15000.00"  # the new mapping, on the books already loaded
    assert client.get(f"/engagements/{engagement_id}/analytics", headers=headers).status_code == 200
    assert loads == [True]

    with TestingSessionLocal() as db:
        db.get(LedgerAccount, ids["Rent"]).name = "Rent and rates"
        db.commit()
    assert client.get(f"{base}/statements", headers=headers).status_code == 200
    assert loads == [True, True]


def test_statements_built_while_an_input_changed_are_not_kept(monkeypatch):
    """Adding then deleting an adjustment brings the old stamp back, so a build that saw it must not be stored under that stamp."""
    headers = _register("manager")
    engagement_id, ids = _setup(headers)
    base = f"/engagements/{engagement_id}/financials"
    _map_all(base, headers)
    real_build = engine.build

    def build_during_an_edit(**kwargs):
        with TestingSessionLocal() as db:
            db.get(LedgerAccount, ids["Rent"]).name = "Rent and rates"
            db.commit()
        return real_build(**kwargs)

    monkeypatch.setattr(engine, "build", build_during_an_edit)
    raced = client.get(f"{base}/statements", headers=headers)
    assert raced.status_code == 200
    assert raced.headers["Cache-Control"] == "no-store" and "ETag" not in raced.headers


def test_constitution_picks_the_format_pack():
    headers = _register()
    engagement_id, _ = _setup(headers, constitution=None)
    base = f"/engagements/{engagement_id}/financials"
    blocked = client.get(f"{base}/mapping", headers=headers)
    assert blocked.status_code == 409 and blocked.json()["detail"]["code"] == "constitution_required"
    entity_id = client.get(f"/engagements/{engagement_id}", headers=headers).json()["entity_id"]
    assert client.patch(f"/entities/{entity_id}", headers=headers, json={"constitution": "llp"}).status_code == 200
    assert client.get(f"{base}/mapping", headers=headers).json()["pack"] == "icai_llp"
    assert client.patch(f"/entities/{entity_id}", headers=headers, json={"constitution": "society"}).status_code == 422
    assert client.patch(f"/entities/{entity_id}", headers=headers, json={"constitution": "partnership"}).json()["constitution"] == "partnership"
    assert client.get(f"{base}/mapping", headers=headers).json()["pack"] == "icai_nce_2024"


def test_llp_format_presents_partners_funds_and_shares_profit():
    from app.financials import pdf
    pypdf = pytest.importorskip("pypdf")
    llp = formatpack.load("icai_llp")
    accounts = [{"id": 1, "name": "Bank"}, {"id": 2, "name": "Asha contribution"}, {"id": 3, "name": "Ravi contribution"}, {"id": 4, "name": "Fees"}, {"id": 5, "name": "Rent"}]
    snapshots = [{"ledger_account_id": i, "closing_balance": b} for i, b in ((1, "150"), (2, "-60"), (3, "-40"), (4, "-80"), (5, "30"))]
    partners = {"partners": {"status": "confirmed", "payload": {"owners": [{"name": "Asha", "capital_ledger": 2, "share": "50"}, {"name": "Ravi", "capital_ledger": 3, "share": "50"}]}, "reason": None},
                "general": {"status": "draft", "payload": {"signatories": [{"name": "Asha", "designation": "Designated partner", "id_number": "DPIN 01234567"}]}, "reason": None}}
    statements = engine.build(accounts=accounts, snapshots=snapshots, prior_snapshots=None, mappings={1: "BS.CA.CCE", 2: "BS.OF.CAP", 3: "BS.OF.CAP", 4: "PL.IN.REV", 5: "PL.EX.OEX"}, adjustments=[], pack=llp, disclosures=partners)
    contribution = _line(engine.jsonable(statements["balance_sheet"]), "BS.OF.CAP")
    assert (contribution["label"], contribution["current"]) == ("Partners' contribution", "150.00")  # 100 contributed + 50 profit
    owners = next(n for n in statements["notes"] if n["code"] == "N.OF")
    assert [(r["name"], r["profit_share"]) for r in owners["allocation"]] == [("Asha", Decimal("25")), ("Ravi", Decimal("25"))] and owners["tie"]["status"] == "pass"
    assert statements["cash_flow"]["required"] is False
    text = "\n".join(p.extract_text() for p in pypdf.PdfReader(io.BytesIO(pdf.to_pdf(engine.jsonable(statements), {"entity": "Rao Advisors LLP", "constitution": "llp", "period_end": "2026-03-31"}, llp.forms))).pages)
    assert "Partners' funds" in text and "For and on behalf of the designated partners" in text and "DPIN 01234567" in text


def test_partnership_profit_is_shared_by_ratio():
    headers = _register("manager")
    engagement_id, ids = _setup(headers, constitution="partnership")
    base = f"/engagements/{engagement_id}/financials"
    rows = {row["name"]: row for row in client.get(f"{base}/mapping", headers=headers).json()["rows"]}
    assert rows["Share Capital"]["suggested_code"] == "BS.OF.CAP"
    assert rows["Profit & Loss A/c"]["suggested_code"] == "BS.OF.CAP"
    assert engine.suggest_line({"name": "Interest on Capital - Ravi", "group_path": _reserved("Indirect Expenses")}, formatpack.load("icai_nce_2024")) == ("PL.EX.PREM", "keyword")
    _map_all(base, headers)

    owners = [{"name": "Ravi", "capital_ledger": ids["Share Capital"], "share": "60"}, {"name": "Meena", "capital_ledger": ids["Profit & Loss A/c"], "share": "30"}]
    bad = client.put(f"{base}/disclosures/partners", headers=headers, json={"payload": {"owners": owners}})
    assert bad.status_code == 422 and "not 100%" in bad.json()["detail"]
    owners[1]["share"] = "40"
    assert client.put(f"{base}/disclosures/partners", headers=headers, json={"payload": {"owners": owners}}).status_code == 200

    statements = client.get(f"{base}/statements", headers=headers).json()
    assert statements["pack"]["pack"] == "icai_nce_2024"
    assert _line(statements["balance_sheet"], "BS.OF.CAP")["current"] == "125000.00"
    owners_note = _note(statements, "N.OF")
    assert [(r["name"], r["profit_share"], r["closing"]) for r in owners_note["allocation"]] == [("Ravi", "3000.00", "103000.00"), ("Meena", "2000.00", "22000.00")]
    assert owners_note["tie"]["status"] == "pass"
    checks = {c["code"]: c["status"] for c in statements["checks"]}
    assert checks["BS_BALANCED"] == checks["NOTES_TIE"] == checks["OPENING_CONTINUITY"] == "pass"

    # An owner's ledger left off the form leaves part of the capital unexplained.
    assert client.put(f"{base}/disclosures/partners", headers=headers, json={"payload": {"owners": [{**owners[0], "share": "100"}]}}).status_code == 200
    tie = {c["code"]: c for c in client.get(f"{base}/statements", headers=headers).json()["checks"]}["NOTES_TIE"]
    assert tie["status"] == "fail" and tie["detail"]["differences"][0]["difference"] == "-20000.00"


def test_rounding_keeps_the_balance_sheet_footing():
    headers = _register("manager")
    engagement_id, _ = _setup(headers)
    base = f"/engagements/{engagement_id}/financials"
    _map_all(base, headers)
    assert client.get(f"{base}/statements", headers=headers).json()["rounding"] is None
    client.put(f"{base}/disclosures/general", headers=headers, json={"payload": {"rounding_unit": "lakhs"}})
    statements = client.get(f"{base}/statements", headers=headers).json()
    rounded = statements["rounding"]
    assert rounded["unit"] == "lakhs"
    assert _top(rounded["balance_sheet"], "BS.AS")["current"] == _top(rounded["balance_sheet"], "BS.EL")["current"] == "1.55"
    assert _top(rounded["balance_sheet"], "BS.AS")["prior"] == _top(rounded["balance_sheet"], "BS.EL")["prior"] == "1.30"
    assert {c["code"]: c["status"] for c in statements["checks"]}["ROUNDING_UNIT"] == "pass"
    client.put(f"{base}/disclosures/general", headers=headers, json={"payload": {"rounding_unit": "crores"}})
    check = {c["code"]: c for c in client.get(f"{base}/statements", headers=headers).json()["checks"]}["ROUNDING_UNIT"]
    assert check["status"] == "fail" and "crores" not in check["detail"]["allowed"]


def test_rounding_difference_goes_to_the_plug_line():
    pack = formatpack.load("schedule_iii_div1")
    # Three assets of 0.004 lakh each round to zero; the 1,200 capital rounds to 0.01: plug takes -0.01.
    current = {"totals": {"BS.CA.CCE": Decimal("400"), "BS.CA.TR": Decimal("400"), "BS.CA.OCA": Decimal("400"), "BS.SF.SC": Decimal("-1200")}, "lines": {}}
    rounded = engine._rounded(current, None, pack, "lakhs")
    assert _top(engine.jsonable(rounded["balance_sheet"]), "BS.AS")["current"] == _top(engine.jsonable(rounded["balance_sheet"]), "BS.EL")["current"] == "0.00"
    assert rounded["plug"]["current"] == Decimal("-0.01")


REGULATORY_ALL_CLEAR = {
    "assets_realisable": "yes",
    "title_deeds_in_company_name": "yes", "ppe_revalued": "no", "revaluation_by_registered_valuer": "not applicable",
    "benami_proceedings": "no", "borrowings_on_current_assets": "not applicable", "wilful_defaulter": "no",
    "charges_pending": "no", "layers_complied": "not applicable", "scheme_of_arrangement": "not applicable",
    "funds_routed_through_intermediaries": "no", "undisclosed_income": "no", "csr_applicable": "no", "crypto_held": "no",
}


def test_regulatory_answers_may_be_drafted_partly_but_confirm_needs_them_all():
    headers = _register("manager")
    engagement_id, _ = _setup(headers)
    base = f"/engagements/{engagement_id}/financials"
    assert client.put(f"{base}/disclosures/regulatory_information", headers=headers, json={"payload": {"crypto_held": "no"}}).status_code == 200
    unanswered = client.post(f"{base}/disclosures/regulatory_information/confirm", headers=headers, json={"status": "confirmed"})
    assert unanswered.status_code == 422 and "Answer 'Are any proceedings pending against the company for holding benami property?'" in unanswered.json()["detail"]
    gaps = {**REGULATORY_ALL_CLEAR, "title_deeds_in_company_name": "no", "csr_applicable": "yes", "csr_required": "500000", "csr_spent": "300000",
            "quarterly_returns": [{"quarter": "Q2", "bank": "SBI", "amount_per_books": "100", "amount_per_return": "90"}]}
    detail = client.post(f"{base}/disclosures/regulatory_information/confirm", headers=headers, json={"status": "confirmed", "payload": gaps}).json()["detail"]
    assert "title deeds are not in the company's name" in detail and "CSR shortfall" in detail and "quarterly return for Q2" in detail
    # Types are still checked on a draft.
    assert client.put(f"{base}/disclosures/regulatory_information", headers=headers, json={"payload": {"crypto_held": "maybe"}}).status_code == 422


def test_cwip_ageing_must_add_up_to_the_face():
    accounts = [{"id": 1, "name": "Factory building WIP"}, {"id": 2, "name": "Capital"}]
    snapshots = [{"ledger_account_id": 1, "closing_balance": "900"}, {"ledger_account_id": 2, "closing_balance": "-900"}]
    ageing = lambda amount: {"cwip_ageing": {"status": "draft", "payload": {"projects": [{"kind": "Capital work-in-progress", "project": "Plant 2", "status": "In progress", "less_than_1": "600", "years_1_2": amount}]}, "reason": None}}
    build = lambda inputs: {c["code"]: c for c in engine.build(accounts=accounts, snapshots=snapshots, prior_snapshots=None, mappings={1: "BS.NCA.CWIP", 2: "BS.SF.SC"}, adjustments=[], pack=PACK, disclosures=inputs)["checks"]}["NOTES_TIE"]
    assert build(ageing("300"))["status"] == "pass"
    short = build(ageing("200"))
    assert short["status"] == "fail" and short["detail"]["differences"][0]["difference"] == Decimal("-100")


def test_fifo_ageing_uses_latest_invoices_then_the_opening_balance():
    from datetime import date
    from app.financials.ageing import age
    buckets = PACK.data["ageing"]["receivables"]["buckets"]
    invoices = {1: [(None, date(2026, 3, 1), Decimal("300")), (None, date(2025, 6, 1), Decimal("500")), (None, date(2025, 12, 1), Decimal("400"))]}
    ledgers = [{"key": "ledger:1", "name": "A", "amount": Decimal("1000")}, {"key": "ledger:2", "name": "B", "amount": Decimal("-50")}, {"key": "ledger:3", "name": "C", "amount": Decimal("200")}]
    result = age("receivables", buckets, ledgers, invoices, {}, as_of=date(2026, 3, 31), opening_date=date(2025, 3, 31), has_journals=True)
    good = result["rows"][0]["amounts"]
    # A: 300 (March) + 400 (December) under 6 months, 300 of June's 500 in 6-12 months. C has no invoices: all brought forward.
    assert good == [ZERO, Decimal("700"), Decimal("500"), ZERO, ZERO, ZERO]
    assert result["credit_balances"] == Decimal("-50") and result["total"] == Decimal("1150")
    assert result["brought_forward_note"] and not result["unaged"]
    tb_only = age("receivables", buckets, ledgers, {}, {}, as_of=date(2026, 3, 31), opening_date=date(2025, 3, 31), has_journals=False)
    assert [u["name"] for u in tb_only["unaged"]] == ["A", "C"]


def test_ageing_note_splits_a_control_account_by_customer():
    from datetime import date
    accounts = [{"id": 1, "name": "Debtors control"}, {"id": 2, "name": "Capital"}]
    snapshots = [{"ledger_account_id": 1, "closing_balance": "60"}, {"ledger_account_id": 2, "closing_balance": "-60"}]
    line = lambda customer, when, side, amount: {"ledger_account_id": 1, "posting_date": when, "side": side, "amount": amount, "customer": customer, "supplier": None, "due_date": None}
    lines = [line("A", date(2025, 4, 10), "debit", "100"), line("B", date(2026, 3, 10), "debit", "100"), line("B", date(2026, 3, 28), "credit", "140")]

    def ageing():
        built = engine.build(accounts=accounts, snapshots=snapshots, prior_snapshots=None, mappings={1: "BS.CA.TR", 2: "BS.SF.SC"}, adjustments=[], pack=PACK, journals=lines, period=(date(2025, 4, 1), date(2026, 3, 31)))
        return next(note["ageing"] for note in built["notes"] if note["ageing"])

    by_voucher = ageing()
    # A's 100 is 6 months to 1 year old, though B's bills are newer. B is 40 in advance, shown apart, so the table ties to the face line.
    assert by_voucher["rows"][0]["amounts"] == [ZERO, ZERO, Decimal("100"), ZERO, ZERO, ZERO]
    assert (by_voucher["credit_balances"], by_voucher["total"], by_voucher["unidentified"], by_voucher["dated_from"]) == (Decimal("-40"), Decimal("60"), ZERO, "voucher date")
    lines[0]["due_date"] = date(2026, 1, 10)
    by_due_date = ageing()
    assert by_due_date["rows"][0]["amounts"][1] == Decimal("100") and by_due_date["dated_from"].startswith("due date")


def test_unbilled_parties_go_to_their_own_column_and_row():
    from datetime import date
    from app.financials.ageing import age
    buckets = PACK.data["ageing"]["payables"]["buckets"]
    ledgers = [{"key": "ledger:1", "name": "Accrued freight", "amount": Decimal("120")}, {"key": "ledger:2", "name": "Supplier", "amount": Decimal("80")}]
    result = age("payables", buckets, ledgers, {2: [(None, date(2026, 2, 1), Decimal("80"))]}, {1: {"unbilled": True}}, as_of=date(2026, 3, 31), opening_date=date(2025, 3, 31), has_journals=True)
    assert result["buckets"][0] == "Unbilled" and len(result["buckets"]) == 5
    rows = {row["category"]: row for row in result["rows"]}
    assert rows["Unbilled dues"]["amounts"] == [Decimal("120"), ZERO, ZERO, ZERO, ZERO] and rows["Others"]["amounts"][1] == Decimal("80")
    assert result["total"] == Decimal("200") and not result["unaged"]
    # Unbilled needs no voucher history, so it is not listed as un-aged when none was imported.
    no_journals = age("payables", buckets, ledgers[:1], {}, {1: {"unbilled": True}}, as_of=date(2026, 3, 31), opening_date=date(2025, 3, 31), has_journals=False)
    assert not no_journals["unaged"] and no_journals["total"] == Decimal("120")


def test_current_maturity_moves_to_other_current_liabilities_and_can_be_switched_off():
    accounts = [{"id": 1, "name": "HDFC Term Loan"}, {"id": 2, "name": "Cash"}]
    snapshots = [{"ledger_account_id": 1, "closing_balance": "-100000"}, {"ledger_account_id": 2, "closing_balance": "100000"}]
    args = dict(accounts=accounts, snapshots=snapshots, prior_snapshots=None, mappings={1: "BS.NCL.LTB", 2: "BS.CA.CCE"}, adjustments=[], pack=PACK)
    loans = lambda due: {"borrowings": {"status": "confirmed", "payload": {"loans": [{"ledger": 1, "secured": True, "current_maturity": due}]}, "reason": None}}
    moved = engine.build(**args, disclosures=loans("30000"))
    assert (_line(engine.jsonable(moved["balance_sheet"]), "BS.NCL.LTB")["current"], _line(engine.jsonable(moved["balance_sheet"]), "BS.CL.OCL")["current"]) == ("70000.00", "30000.00")
    assert {c["code"]: c["status"] for c in moved["checks"]}["CURRENT_MATURITY"] == "pass"
    off = engine.build(**args, disclosures=loans("30000"), reclass_overrides=[{"rule": "CURRENT_MATURITY", "ledger_account_id": 1, "reason": "Repayment rescheduled"}])
    assert _line(engine.jsonable(off["balance_sheet"]), "BS.NCL.LTB")["current"] == "100000.00"
    assert off["reclassifications"][0]["switched_off"] is True
    too_much = engine.build(**args, disclosures=loans("150000"))
    assert {c["code"]: c["status"] for c in too_much["checks"]}["CURRENT_MATURITY"] == "fail"


def test_comparatives_must_match_last_years_release_or_be_marked():
    accounts = [{"id": 1, "name": "Cash"}, {"id": 2, "name": "Capital"}, {"id": 3, "name": "Deposit"}]
    last_year = [{"ledger_account_id": 1, "closing_balance": "60"}, {"ledger_account_id": 3, "closing_balance": "40"}, {"ledger_account_id": 2, "closing_balance": "-100"}]
    mappings = {1: "BS.CA.CCE", 2: "BS.SF.SC", 3: "BS.CA.OCA"}
    release = engine.jsonable(engine.build(accounts=accounts, snapshots=last_year, prior_snapshots=None, mappings=mappings, adjustments=[], pack=PACK))
    this_year = dict(accounts=accounts, snapshots=last_year, prior_snapshots=last_year, adjustments=[], pack=PACK, prior_release=release)
    same = {c["code"]: c for c in engine.build(mappings=mappings, **this_year)["checks"]}["COMPARATIVES"]
    assert same["status"] == "pass" and same["detail"]["differences"] == []
    regrouped = {**mappings, 3: "BS.NCA.LTLA"}
    moved = {c["code"]: c for c in engine.build(mappings=regrouped, **this_year)["checks"]}["COMPARATIVES"]
    assert moved["status"] == "fail" and {d["code"] for d in moved["detail"]["differences"]} == {"BS.CA.OCA", "BS.NCA.LTLA"}
    marks = [{"line_code": code, "kind": "regrouping", "reason": "Security deposit is long-term"} for code in ("BS.CA.OCA", "BS.NCA.LTLA")]
    general = {"general": {"status": "draft", "payload": {"comparative_marks": marks}, "reason": None}}
    marked = {c["code"]: c for c in engine.build(mappings=regrouped, disclosures=general, **this_year)["checks"]}["COMPARATIVES"]
    assert marked["status"] == "pass"


def test_cash_flow_follows_the_indirect_method_and_ties_to_cash():
    names = ["Cash", "Plant", "Debtors", "Creditors", "Term loan", "Capital", "P&L A/c", "Sales", "Purchases", "Depreciation", "Interest", "Tax", "Bank interest"]
    accounts = [{"id": i, "name": n} for i, n in enumerate(names, start=1)]
    codes = ["BS.CA.CCE", "BS.NCA.PPE", "BS.CA.TR", "BS.CL.TP", "BS.NCL.LTB", "BS.SF.SC", "BS.SF.RS", "PL.IN.REV", "PL.EX.PUR", "PL.EX.DEP", "PL.EX.FIN", "PL.BT.TAX", "PL.IN.OI"]
    mappings = {i: code for i, code in enumerate(codes, start=1)}
    snap = lambda values: [{"ledger_account_id": i, "closing_balance": str(v)} for i, v in enumerate(values, start=1) if v is not None]
    last_year = snap([100, 500, 200, -150, -300, -300, -50])
    this_year = snap([130, 600, 250, -180, -250, -300, -50, -1000, 700, 50, 30, 40, -20])
    inputs = {"cash_flow_inputs": {"status": "draft", "payload": {"interest_dividend_income": "20"}, "reason": None},
              "ppe_movement": {"status": "draft", "payload": {"assets": [{"asset_class": "Plant", "kind": "tangible", "gross_opening": "500", "additions": "150", "dep_for_year": "50"}]}, "reason": None}}
    result = engine.build(accounts=accounts, snapshots=this_year, prior_snapshots=last_year, mappings=mappings, adjustments=[], pack=PACK, disclosures=inputs)
    flow = result["cash_flow"]
    sections = {s["code"]: s for s in flow["sections"]}
    rows = lambda code: {r["label"]: r["amount"] for r in sections[code]["rows"]}
    # Profit 200 before tax 240; debtors up 50, creditors up 30; tax 40 paid.
    assert rows("operating")["Profit before tax"] == Decimal("240") and sections["operating"]["total"] == Decimal("240")
    assert rows("investing") == {"Purchase of property, plant and equipment and intangible assets": Decimal("-150"), "Interest and dividends received": Decimal("20")}
    assert sections["financing"]["total"] == Decimal("-80")  # loan repaid 50, interest paid 30
    assert (flow["net_change"], flow["opening_cash"], flow["closing_cash"], flow["difference"]) == (Decimal("30"), Decimal("100"), Decimal("130"), ZERO)
    assert flow["required"] is True and {c["code"]: c["status"] for c in result["checks"]}["CASH_FLOW_TIE"] == "pass"
    # Without last year's trial balance the opening balances are the base; firms do not need one by default.
    first_year = [{"ledger_account_id": i, "opening_balance": str(v), "closing_balance": c["closing_balance"]} for (i, v), c in zip(enumerate([100, 500, 200, -150, -300, -300, -50, 0, 0, 0, 0, 0, 0], start=1), this_year)]
    opening_based = engine.build(accounts=accounts, snapshots=first_year, prior_snapshots=None, mappings=mappings, adjustments=[], pack=PACK, disclosures=inputs)["cash_flow"]
    assert (opening_based["basis"], opening_based["net_change"], opening_based["difference"]) == ("opening_balances", Decimal("30"), ZERO)
    nce = formatpack.load("icai_nce_2024")
    firm = engine.build(accounts=[{"id": 1, "name": "Cash"}, {"id": 2, "name": "Capital"}], snapshots=snap([10, -10]), prior_snapshots=None, mappings={1: "BS.CA.CCE", 2: "BS.OF.CAP"}, adjustments=[], pack=nce)
    assert firm["cash_flow"]["required"] is False and "CASH_FLOW_TIE" not in {c["code"] for c in firm["checks"]}


def test_reclassification_switch_off_needs_a_reason():
    headers = _register("manager")
    engagement_id, ids = _setup(headers)
    base = f"/engagements/{engagement_id}/financials"
    _map_all(base, headers)
    body = {"rule": "DEBIT_CREDITORS", "ledger_account_id": ids["Beta Traders"], "reason": "x"}
    assert client.post(f"{base}/reclass-overrides", headers=headers, json=body).status_code == 422
    assert client.post(f"{base}/reclass-overrides", headers=headers, json={**body, "rule": "NOPE", "reason": "Netted by agreement"}).status_code == 422
    created = client.post(f"{base}/reclass-overrides", headers=headers, json={**body, "reason": "Netted by agreement"})
    assert created.status_code == 201
    statements = client.get(f"{base}/statements", headers=headers).json()
    assert _line(statements["balance_sheet"], "BS.CL.TP")["current"] == "25000.00"
    assert statements["reclassifications"][0]["switched_off"] is True
    assert client.delete(f"{base}/reclass-overrides/{created.json()['id']}", headers=headers).status_code == 204
    assert _line(client.get(f"{base}/statements", headers=headers).json()["balance_sheet"], "BS.CL.TP")["current"] == "30000.00"


def test_pdf_rounds_notes_to_the_face_and_fills_signatures():
    pypdf = pytest.importorskip("pypdf")
    from app.financials import pdf
    accounts = [{"id": 1, "name": "Cash"}, {"id": 2, "name": "Petty cash"}, {"id": 3, "name": "Capital"}]
    snapshots = [{"ledger_account_id": 1, "closing_balance": "1400"}, {"ledger_account_id": 2, "closing_balance": "1400"}, {"ledger_account_id": 3, "closing_balance": "-2800"}]
    general = {"general": {"status": "draft", "payload": {"rounding_unit": "thousands", "auditor_firm": "R & Co", "membership_no": "123456", "signatories": [{"name": "Asha Rao", "designation": "Director", "id_number": "DIN 00012345"}]}, "reason": None}}
    statements = engine.jsonable(engine.build(accounts=accounts, snapshots=snapshots, prior_snapshots=None, mappings={1: "BS.CA.CCE", 2: "BS.CA.CCE", 3: "BS.SF.SC"}, adjustments=[], pack=PACK, disclosures=general))
    text = "\n".join(page.extract_text() for page in pypdf.PdfReader(io.BytesIO(pdf.to_pdf(statements, {"entity": "Rao Industries Pvt Ltd", "constitution": "company", "period_end": "2026-03-31"}, PACK.forms))).pages)
    # 1.40 + 1.40 thousand shows as 2.80 on the face: each ledger rounds to 1.40, so no rounding row is needed.
    assert "Rs. thousands" in text and "2.80" in text and "Rounding difference" not in text
    assert "For R & Co" in text and "Membership No. 123456" in text and "Asha Rao" in text and "Board of Directors" in text
    # 1,333 + 1,333 + 1,334 is 4.00 thousand on the face but 3.99 by ledger: the note shows the 0.01.
    # Other current assets has no sub-heads, so the note lists each ledger.
    accounts.append({"id": 4, "name": "Bank"})
    snapshots = [{"ledger_account_id": 1, "closing_balance": "1333"}, {"ledger_account_id": 2, "closing_balance": "1333"}, {"ledger_account_id": 4, "closing_balance": "1334"}, {"ledger_account_id": 3, "closing_balance": "-4000"}]
    statements = engine.jsonable(engine.build(accounts=accounts, snapshots=snapshots, prior_snapshots=None, mappings={1: "BS.CA.OCA", 2: "BS.CA.OCA", 3: "BS.SF.SC", 4: "BS.CA.OCA"}, adjustments=[], pack=PACK, disclosures=general))
    text = "\n".join(page.extract_text() for page in pypdf.PdfReader(io.BytesIO(pdf.to_pdf(statements, {"entity": "Rao Industries Pvt Ltd", "constitution": "company", "period_end": "2026-03-31"}, PACK.forms))).pages)
    assert "Rounding difference\n0.01" in text


def test_pdf_face_shows_cin_dated_columns_and_the_trade_payables_split():
    pypdf = pytest.importorskip("pypdf")
    from app.financials import pdf
    accounts = [{"id": 1, "name": "Bank"}, {"id": 2, "name": "Capital"}, {"id": 3, "name": "Micro Supplies"}, {"id": 4, "name": "Big Supplier"}]
    snapshots = [{"ledger_account_id": 1, "closing_balance": "100000"}, {"ledger_account_id": 2, "closing_balance": "-60000"}, {"ledger_account_id": 3, "closing_balance": "-15000"}, {"ledger_account_id": 4, "closing_balance": "-25000"}]
    disclosures = {
        "general": {"status": "draft", "payload": {"cin": "U51909DL2023PTC409599", "registered_office": "A-8, South Extension, Delhi"}, "reason": None},
        "msme_parties": {"status": "draft", "payload": {"parties": [{"ledger": 3}]}, "reason": None},
    }
    statements = engine.jsonable(engine.build(accounts=accounts, snapshots=snapshots, prior_snapshots=None, mappings={1: "BS.CA.CCE", 2: "BS.SF.SC", 3: "BS.CL.TP", 4: "BS.CL.TP"}, adjustments=[], pack=PACK, disclosures=disclosures))
    text = "\n".join(page.extract_text() for page in pypdf.PdfReader(io.BytesIO(pdf.to_pdf(statements, {"entity": "Karan Smartex Pvt Ltd", "constitution": "company", "period_end": "2026-03-31"}, PACK.forms))).pages)
    assert "CIN: U51909DL2023PTC409599" in text and "Regd. office: A-8, South Extension, Delhi" in text and "As at 31 March 2026" in " ".join(text.split())  # the column heading wraps
    assert "Total outstanding dues of micro and small enterprises" in text and "15,000.00" in text and "25,000.00" in text


def test_cash_flow_keeps_a_current_maturity_in_financing():
    accounts = [{"id": 1, "name": "HDFC Term Loan"}, {"id": 2, "name": "Cash"}, {"id": 3, "name": "Capital"}]
    snapshots = [{"ledger_account_id": 1, "closing_balance": "-100000"}, {"ledger_account_id": 2, "closing_balance": "100000"}, {"ledger_account_id": 3, "closing_balance": "0"}]
    args = dict(accounts=accounts, snapshots=snapshots, prior_snapshots=snapshots, mappings={1: "BS.NCL.LTB", 2: "BS.CA.CCE", 3: "BS.SF.SC"}, adjustments=[], pack=PACK)
    loans = {"borrowings": {"status": "confirmed", "payload": {"loans": [{"ledger": 1, "secured": True, "current_maturity": "30000"}]}, "reason": None}}
    flow = engine.build(**args, disclosures=loans)["cash_flow"]
    # Nothing moved in cash terms, so moving 30,000 to other current liabilities must not show up as working capital.
    assert flow["difference"] == ZERO and not any(r["amount"] for s in flow["sections"] for r in s["rows"])


def test_board_opinion_on_realisation_is_required_and_a_no_needs_details():
    assert PACK.forms["regulatory_information"]["fields"][0]["name"] == "assets_realisable"
    from app.financials.disclosures import _regulatory_gaps
    assert _regulatory_gaps({"assets_realisable": "yes"}) == []
    assert "Say which assets are worth less than stated" in _regulatory_gaps({"assets_realisable": "no"})[0]
    assert _regulatory_gaps({"assets_realisable": "no", "assets_shortfall": "Debtors X, 2 lakh"}) == []


def test_xlsx_notes_and_cash_flow_use_the_same_unit_as_the_face():
    from openpyxl import load_workbook
    from app.financials import render
    accounts = [{"id": 1, "name": "Bank"}, {"id": 2, "name": "Capital"}]
    snapshots = [{"ledger_account_id": 1, "closing_balance": "5000000"}, {"ledger_account_id": 2, "closing_balance": "-5000000"}]
    general = {"general": {"status": "draft", "payload": {"rounding_unit": "lakhs"}, "reason": None}}
    statements = engine.build(accounts=accounts, snapshots=snapshots, prior_snapshots=None, mappings={1: "BS.CA.CCE", 2: "BS.SF.SC"}, adjustments=[], pack=PACK, disclosures=general)
    book = load_workbook(io.BytesIO(render.to_xlsx(statements, {"entity": "Rao Pvt Ltd", "period_end": "2026-03-31"}, PACK.forms)))
    note = next(sheet for sheet in book.worksheets if sheet.title.startswith("Note") and any(c.value == "  Balances with banks" for row in sheet.iter_rows() for c in row))
    # 5,000,000 rupees is 50 lakhs; whole numbers read back as ints.
    assert [c.value for row in note.iter_rows() for c in row if isinstance(c.value, (int, float))] == [50]
    assert any("in lakhs" in str(c.value) for row in note.iter_rows() for c in row)


def test_net_deferred_tax_sits_on_the_side_its_sign_says():
    accounts = [{"id": 1, "name": "Deferred tax"}, {"id": 2, "name": "Capital"}]
    build = lambda code, balance: engine.build(accounts=accounts, snapshots=[{"ledger_account_id": 1, "closing_balance": balance}, {"ledger_account_id": 2, "closing_balance": str(-int(balance))}], prior_snapshots=None, mappings={1: code, 2: "BS.SF.SC"}, adjustments=[], pack=PACK)
    asset = build("BS.NCL.DTL", "700")
    assert [r["rule"] for r in asset["reclassifications"]] == ["DTL_DEBIT"] and _line(asset["balance_sheet"], "BS.NCA.DTA")["current"] == Decimal("700")
    liability = build("BS.NCA.DTA", "-700")
    assert [r["rule"] for r in liability["reclassifications"]] == ["DTA_CREDIT"] and _line(liability["balance_sheet"], "BS.NCL.DTL")["current"] == Decimal("700")


def test_ratios_use_average_balances_and_flag_large_changes():
    from app.financials.ratios import compute
    ratios = PACK.data["ratios"]
    accounts = [{"id": i, "name": n} for i, n in enumerate(["Debtors", "Bank", "Creditors", "Capital", "Sales", "Purchases", "Interest"], start=1)]
    mappings = {1: "BS.CA.TR", 2: "BS.CA.CCE", 3: "BS.CL.TP", 4: "BS.SF.SC", 5: "PL.IN.REV", 6: "PL.EX.PUR", 7: "PL.EX.FIN"}
    prior = [{"ledger_account_id": i, "closing_balance": b} for i, b in ((1, "100"), (2, "100"), (3, "-50"), (4, "-120"), (5, "-500"), (6, "450"), (7, "20"))]
    current = [{"ledger_account_id": i, "closing_balance": b} for i, b in ((1, "300"), (2, "100"), (3, "-100"), (4, "-120"), (5, "-800"), (6, "700"), (7, "20"))]
    statements = engine.build(accounts=accounts, snapshots=current, prior_snapshots=prior, mappings=mappings, adjustments=[], pack=PACK)
    rows = {row["code"]: row for row in compute(ratios, statements, {"principal_repaid": "40", "credit_sales_percent": "50"})}
    # Current ratio 400 / 100; last year 200 / 50.
    assert (rows["CURRENT"]["current"], rows["CURRENT"]["prior"], rows["CURRENT"]["needs_reason"]) == (Decimal("4.00"), Decimal("4.00"), False)
    # Credit sales 400 over average receivables (300 + 100) / 2; last year 250 over closing 100.
    assert rows["RECEIVABLES_TURNOVER"]["current"] == Decimal("2.00") and rows["RECEIVABLES_TURNOVER"]["prior_note"]
    assert rows["RECEIVABLES_TURNOVER"]["change_percent"] == Decimal("-20.00") and not rows["RECEIVABLES_TURNOVER"]["needs_reason"]
    # DSCR: (profit 80 + interest 20) / (interest 20 + principal 40); last year has no principal input.
    assert rows["DSCR"]["current"] == Decimal("1.67")
    assert (rows["DSCR"]["prior"], rows["DSCR"]["prior_note"]) == (None, "needs principal_repaid_prior")
    # Net profit ratio 80/800 = 10% against 30/500 = 6%: a 66.67% change needs a reason.
    assert rows["NET_PROFIT"]["change_percent"] == Decimal("66.67") and rows["NET_PROFIT"]["needs_reason"]
    assert rows["ROI"]["current"] is None and rows["ROI"]["note"] == "not applicable: base is zero"


def _note_line(statements, code):
    return next(line for note in statements["notes"] for line in note["lines"] if line["code"] == code)


def test_notes_split_lines_into_schedule_iii_sub_heads():
    from app.financials.notes import display_rows
    accounts = [
        {"id": 1, "name": "SBI Current A/c", "group_path": _reserved("Bank Accounts")},
        {"id": 2, "name": "Cash", "group_path": _reserved("Cash-in-hand")},
        {"id": 3, "name": "Petty cash"},
        {"id": 4, "name": "Fixed deposit 101"},
        {"id": 5, "name": "Share Capital"},
        {"id": 6, "name": "Acme Traders", "group_path": _reserved("Sundry Creditors")},
        {"id": 7, "name": "Rent"},
        {"id": 8, "name": "Telephone"},
        {"id": 9, "name": "Courier"},
        {"id": 10, "name": "Sales"},
    ]
    balances = {1: "50000", 2: "3000", 3: "2000", 4: "10000", 5: "-90000", 6: "4000", 7: "12000", 8: "500", 9: "300", 10: "-1800"}
    snapshots = [{"ledger_account_id": i, "closing_balance": amount} for i, amount in balances.items()]
    mappings = {1: "BS.CA.CCE", 2: "BS.CA.CCE", 3: "BS.CA.CCE", 4: "BS.CA.CCE", 5: "BS.SF.SC", 6: "BS.CL.TP", 7: "PL.EX.OEX", 8: "PL.EX.OEX", 9: "PL.EX.OEX", 10: "PL.IN.REV"}
    args = dict(accounts=accounts, snapshots=snapshots, prior_snapshots=None, mappings=mappings, adjustments=[], pack=PACK)
    statements = engine.build(**args)
    cash = _note_line(statements, "BS.CA.CCE")
    # Tally group, then ledger name; anything unmatched is itemised under "Others" so its nature shows.
    assert [(h["label"], h["amount"]) for h in cash["sub_heads"]] == [("Balances with banks", Decimal("50000")), ("Cash on hand", Decimal("5000")), ("Others", Decimal("10000"))]
    assert display_rows(cash) == [("Balances with banks", Decimal("50000"), None, "banks"), ("Cash on hand", Decimal("5000"), None, "cash"), ("Fixed deposit 101", Decimal("10000"), None, None)]
    # A debit creditor reclassified to loans and advances lands under advances to suppliers.
    assert [h["label"] for h in _note_line(statements, "BS.CA.STLA")["sub_heads"]] == ["Advances to suppliers"]
    # Rent is a prescribed head; telephone and courier are under 1 lakh (1% of revenue is less), so they are clubbed.
    assert [r[:2] for r in display_rows(_note_line(statements, "PL.EX.OEX"))] == [("Rent", Decimal("12000")), ("Miscellaneous expenses", Decimal("800"))]
    # A reviewer moves the deposit into balances with banks.
    override = {"note_classification": {"status": "draft", "payload": {"ledgers": [{"ledger": 4, "sub_head": "Cash and cash equivalents: Balances with banks"}]}, "reason": None}}
    cash = _note_line(engine.build(**args, disclosures=override), "BS.CA.CCE")
    assert [(h["label"], h["amount"]) for h in cash["sub_heads"]] == [("Balances with banks", Decimal("60000")), ("Cash on hand", Decimal("5000"))]


def test_reserves_note_shows_each_reserve_and_the_surplus_movement():
    accounts = [{"id": 1, "name": "Securities Premium"}, {"id": 2, "name": "General Reserve"}, {"id": 3, "name": "Profit & Loss A/c"}, {"id": 4, "name": "Bank"}, {"id": 5, "name": "Sales"}, {"id": 6, "name": "Share Capital"}]
    snapshots = [
        {"ledger_account_id": 1, "opening_balance": "-50000", "closing_balance": "-50000"},
        {"ledger_account_id": 2, "opening_balance": "-10000", "closing_balance": "-15000"},
        {"ledger_account_id": 3, "opening_balance": "-20000", "closing_balance": "-15000"},
        {"ledger_account_id": 4, "opening_balance": "180000", "closing_balance": "210000"},
        {"ledger_account_id": 5, "opening_balance": "0", "closing_balance": "-30000"},
        {"ledger_account_id": 6, "opening_balance": "-100000", "closing_balance": "-100000"},
    ]
    mappings = {1: "BS.SF.RS", 2: "BS.SF.RS", 3: "BS.SF.RS", 4: "BS.CA.CCE", 5: "PL.IN.REV", 6: "BS.SF.SC"}
    statements = engine.build(accounts=accounts, snapshots=snapshots, prior_snapshots=None, mappings=mappings, adjustments=[], pack=PACK)
    note = next(n for n in statements["notes"] if n["code"] == "N.RS")
    # 5,000 moved from surplus to general reserve; the year's profit of 30,000 goes to surplus.
    assert [(r["label"], r["opening"], r["profit"], r["other"], r["closing"]) for r in note["movement"]] == [
        ("Securities premium", Decimal("50000"), ZERO, ZERO, Decimal("50000")),
        ("Other reserves", Decimal("10000"), ZERO, Decimal("5000"), Decimal("15000")),
        ("Surplus in the statement of profit and loss", Decimal("20000"), Decimal("30000"), Decimal("-5000"), Decimal("45000")),
    ]
    assert next(c for c in statements["checks"] if c["code"] == "BS_BALANCED")["status"] == "pass"


def test_pack_rejects_a_sub_head_rule_for_an_unknown_head():
    data = json.loads((formatpack.PACK_DIR / "schedule_iii_div1.json").read_text())
    data["sub_heads"]["BS.CA.CCE"]["rules"].append({"head": "nope", "contains": ["x"]})
    with pytest.raises(formatpack.FormatPackError, match="bad rule"):
        formatpack._build(json.dumps(data).encode())


def _taxed_company(disclosures=None, prior=True):
    accounts = [{"id": i, "name": n} for i, n in [(1, "Bank"), (2, "Share Capital"), (3, "Sales"), (4, "Rent"), (5, "Income Tax Expense"), (6, "Deferred tax expense"), (7, "Deferred tax liability")]]
    snapshots = [{"ledger_account_id": i, "closing_balance": c} for i, c in [(1, "93000"), (2, "-50000"), (3, "-100000"), (4, "40000"), (5, "15000"), (6, "2000"), (7, "-2000")]]
    mappings = {1: "BS.CA.CCE", 2: "BS.SF.SC", 3: "PL.IN.REV", 4: "PL.EX.OEX", 5: "PL.BT.TAX", 6: "PL.BT.TAX", 7: "BS.NCL.DTL"}
    return engine.build(accounts=accounts, snapshots=snapshots, prior_snapshots=snapshots if prior else None, mappings=mappings, adjustments=[], pack=PACK, disclosures=disclosures or {})


def test_eps_from_weighted_shares_with_diluted_falling_back_to_basic():
    assert _taxed_company()["eps"] == {"basic": None, "diluted": None, "basic_prior": None, "diluted_prior": None}
    shares = {"share_capital": {"status": "draft", "payload": {"eps_shares_basic": "5000", "eps_shares_diluted": "6000", "eps_shares_basic_prior": "4000"}, "reason": None}}
    # Profit 43,000 both years.
    assert _taxed_company(shares)["eps"] == {"basic": Decimal("8.60"), "diluted": Decimal("7.17"), "basic_prior": Decimal("10.75"), "diluted_prior": Decimal("10.75")}


def test_pdf_profit_and_loss_follows_schedule_iii_with_tax_split_and_eps():
    pypdf = pytest.importorskip("pypdf")
    from app.financials import pdf
    shares = {"share_capital": {"status": "draft", "payload": {"eps_shares_basic": "5000"}, "reason": None}}
    statements = engine.jsonable(_taxed_company(shares, prior=False))
    text = "\n".join(page.extract_text() for page in pypdf.PdfReader(io.BytesIO(pdf.to_pdf(statements, {"entity": "Rao Pvt Ltd", "constitution": "company", "period_end": "2026-03-31"}, PACK.forms))).pages)
    face = text[text.index("Statement of Profit and Loss"):text.index("accompanying notes", text.index("Statement of Profit and Loss"))]
    order = ["III. Total income", "IV. Expenses", "V. Profit before exceptional", "IX. Profit before tax", "X. Tax expense", "(1) Current tax\n15,000.00", "(2) Deferred tax\n2,000.00", "XI. Profit (Loss) for the period (IX - X)\n43,000.00", "(1) Basic\n8.60"]
    positions = [face.index(item) for item in order]
    assert positions == sorted(positions)


def test_faces_show_every_schedule_iii_item_with_nil_as_a_dash():
    pypdf = pytest.importorskip("pypdf")
    from app.financials import pdf, render
    statements = _taxed_company(prior=False)
    text = "\n".join(page.extract_text() for page in pypdf.PdfReader(io.BytesIO(pdf.to_pdf(engine.jsonable(statements), {"entity": "Rao Pvt Ltd", "constitution": "company", "period_end": "2026-03-31"}, PACK.forms))).pages)
    # Nothing is mapped to these lines, yet Schedule III prints them, nil as a dash.
    for item in ["I. EQUITY AND LIABILITIES", "(1) Shareholders' funds", "(a) Share capital", "(c) Money received against share warrants\n-", "(2) Share application money pending allotment\n-",
                 "(a) Long-term borrowings\n-", "(b) Inventories\n-", "Cost of materials consumed\n-", "XII. Profit/(loss) from discontinuing operations\n-", "XV. Profit (Loss) for the period (XI + XIV)\n43,000.00"]:
        assert item in text, item
    book = load_workbook(io.BytesIO(render.to_xlsx(statements, {"entity": "Rao Pvt Ltd", "period_end": "2026-03-31"}, PACK.forms)))
    labels = {str(row[0].value).strip(): row for row in book["Balance Sheet"].iter_rows() if row[0].value}
    assert labels["(a) Long-term borrowings"][2].value == 0 and "2. Share application money pending allotment" in labels and "1. Shareholders' funds" in labels
    assert "(b) Inventories" in labels and "Share application money pending allotment" not in {k[4:] for k in labels if k.startswith("(")}
    pl = {str(row[0].value).strip(): row for row in book["Profit and Loss"].iter_rows() if row[0].value}
    assert pl["Cost of materials consumed"][2].value == 0 and pl["XV. Profit (Loss) for the period (XI + XIV)"][2].value.startswith("=C")


def test_xlsx_tax_parts_link_to_the_tax_note():
    from app.financials import render
    book = load_workbook(io.BytesIO(render.to_xlsx(_taxed_company(prior=False), {"entity": "Rao Pvt Ltd", "period_end": "2026-03-31"}, PACK.forms)))
    sheet = book["Profit and Loss"]
    rows = {str(row[0].value).strip(): row for row in sheet.iter_rows() if row[0].value}
    assert rows["(1) Current tax"][2].value.startswith("='Note ") and rows["(2) Deferred tax"][2].value.startswith("='Note ")
    assert "SUM(" in rows["XI. Profit (Loss) for the period (IX - X)"][2].value


def test_pack_rejects_eps_without_its_share_fields():
    data = json.loads((formatpack.PACK_DIR / "schedule_iii_div1.json").read_text())
    data["eps"]["basic"] = "missing_field"
    with pytest.raises(formatpack.FormatPackError, match="eps needs"):
        formatpack._build(json.dumps(data).encode())


def test_small_expenses_are_clubbed_and_the_auditor_breakdown_ties_to_its_sub_head():
    from app.financials.notes import display_rows
    # Revenue 2 crore: the threshold is 1% (2 lakh), above the 1 lakh floor.
    accounts = [{"id": i, "name": n} for i, n in [(1, "Bank"), (2, "Share Capital"), (3, "Sales"), (4, "Travelling"), (5, "Printing"), (6, "Audit fees"), (7, "Advertisement")]]
    current = {1: "9500000", 2: "-1000000", 3: "-20000000", 4: "250000", 5: "150000", 6: "100000", 7: "11000000"}
    prior = {**current, 5: "300000", 7: "10850000"}
    snapshot = lambda balances: [{"ledger_account_id": i, "closing_balance": c} for i, c in balances.items()]
    mappings = {1: "BS.CA.CCE", 2: "BS.SF.SC", 3: "PL.IN.REV", 4: "PL.EX.OEX", 5: "PL.EX.OEX", 6: "PL.EX.OEX", 7: "PL.EX.OEX"}
    args = dict(accounts=accounts, snapshots=snapshot(current), prior_snapshots=snapshot(prior), mappings=mappings, adjustments=[], pack=PACK)
    statements = engine.build(**args)
    rows = [r[:3] for r in display_rows(_note_line(statements, "PL.EX.OEX"))]
    # Travelling is over 2 lakh; printing is only over it last year, which is enough to show it on its own.
    assert rows == [("Payments to the auditor", Decimal("100000"), Decimal("100000")), ("Travelling", Decimal("250000"), Decimal("250000")),
                    ("Printing", Decimal("150000"), Decimal("300000")), ("Advertisement", Decimal("11000000"), Decimal("10850000"))]
    auditor = lambda fee: {"auditor_payments": {"status": "draft", "payload": {"as_auditor": fee, "taxation": "25000"}, "reason": None}}
    tie = lambda fee: next(n for n in engine.build(**args, disclosures=auditor(fee))["notes"] if n["code"] == "N.OEX")["tie"]
    assert tie("75000")["status"] == "pass" and tie("70000")["difference"] == Decimal("-5000")


def test_small_items_below_the_floor_are_clubbed_under_the_head():
    from app.financials.notes import display_rows
    accounts = [{"id": i, "name": n} for i, n in [(1, "Bank"), (2, "Share Capital"), (3, "Sales"), (4, "Telephone"), (5, "Courier"), (6, "Consultancy")]]
    balances = {1: "0", 2: "-1000", 3: "-500000", 4: "500", 5: "300", 6: "499200"}
    statements = engine.build(accounts=accounts, snapshots=[{"ledger_account_id": i, "closing_balance": c} for i, c in balances.items()], prior_snapshots=None,
                              mappings={1: "BS.CA.CCE", 2: "BS.SF.SC", 3: "PL.IN.REV", 4: "PL.EX.OEX", 5: "PL.EX.OEX", 6: "PL.EX.OEX"}, adjustments=[], pack=PACK)
    # 1% of 5 lakh is 5,000, so the 1 lakh floor applies: only consultancy shows on its own.
    assert [r[:2] for r in display_rows(_note_line(statements, "PL.EX.OEX"))] == [("Consultancy", Decimal("499200")), ("Miscellaneous expenses", Decimal("800"))]


def test_pack_rejects_clubbing_without_materiality_and_a_tie_to_an_unknown_sub_head():
    data = json.loads((formatpack.PACK_DIR / "schedule_iii_div1.json").read_text())
    del data["materiality"]
    with pytest.raises(formatpack.FormatPackError, match="club small items"):
        formatpack._build(json.dumps(data).encode())
    data = json.loads((formatpack.PACK_DIR / "schedule_iii_div1.json").read_text())
    next(n for n in data["notes"] if n["code"] == "N.OEX")["tie_head"] = "nope"
    with pytest.raises(formatpack.FormatPackError, match="unknown sub-head"):
        formatpack._build(json.dumps(data).encode())


def test_pdf_ageing_amounts_fit_their_columns():
    from reportlab.pdfbase.pdfmetrics import stringWidth
    from reportlab.platypus import Table

    from app.financials.pdf import _note, _Units

    buckets = ["Unbilled", "Less than 6 months", "6 months – 1 year", "1–2 years", "2–3 years", "More than 3 years"]
    for amounts, total in ((["0", "2950898.41", "628194.04", "0", "0", "0"], "3579092.45"), (["0", "-12345678901.12", "0", "0", "0", "1"], "-12345678900.12")):
        note = {"number": 5, "title": "Trade receivables", "lines": [], "ageing": {"as_of": "2026-03-31", "buckets": buckets, "rows": [{"category": "Undisputed – considered good", "amounts": amounts, "total": total}]}}
        parts = _note(note, {}, _Units(None), False, {}, {}, ("2026", "2025"))
        table = next(p for p in [*parts[0]._content, *parts[1:]] if isinstance(p, Table) and len(p._argW) == 8)
        assert abs(sum(table._argW) - 170 * 72 / 25.4) < 0.01
        for col, text in enumerate(table._cellvalues[1][1:], start=1):
            style = table._cellStyles[1][col]
            assert stringWidth(text, style.fontname, style.fontsize) + style.leftPadding + style.rightPadding <= table._argW[col] + 0.01, text


class _FakeModelReply:
    ok = True

    def __init__(self, label):
        self.label = label

    def raise_for_status(self):
        pass

    def json(self):
        return {"choices": [{"message": {"content": json.dumps(self.label)}}]}


def _fake_model(monkeypatch, answers):
    """The model service: `answers` gives a ledger's label, or one per order of the heads. Records what was asked."""
    asked = []

    def post(url, json, timeout):
        name = json["messages"][1]["content"].split("\n")[0].removeprefix("Ledger: ")
        asked.append((name, json["response_format"]["schema"]["enum"]))
        label = answers[name]
        return _FakeModelReply(label if isinstance(label, str) else label[json["id_slot"]])

    monkeypatch.setenv("HEAD_MODEL_URL", "http://model.test:8080/")
    monkeypatch.setattr(head_model.requests, "get", lambda url, timeout: _FakeModelReply(None))
    monkeypatch.setattr(head_model.requests, "post", post)
    return asked


def _regroup(ledgers, groups):
    with TestingSessionLocal() as db:
        for name, path in groups.items():
            account = db.get(LedgerAccount, ledgers[name])
            account.group_path = [{"name": group} for group in path] or None
            account.group_name = path[0] if path else None
        db.commit()


def _suggest_heads(headers, engagement_id, monkeypatch):
    """Start a run over the API and do its work here, as the thread would."""
    monkeypatch.setattr(jobs, "start_thread", lambda job_id: None)
    started = client.post(f"/engagements/{engagement_id}/financials/mapping/suggest", headers=headers)
    assert started.status_code == 202, started.text
    with TestingSessionLocal() as db:
        job = db.get(BackgroundJob, started.json()["job_id"])
        result = runner._execute(db, job)
        job.status = "succeeded"
        db.commit()
    return result


def test_the_model_maps_only_ledgers_no_rule_covers(monkeypatch):
    headers = _register()
    engagement_id, ledgers = _setup(headers)
    base = f"/engagements/{engagement_id}/financials"
    _regroup(ledgers, {"Beta Traders": ["PTEB", "Expense"], "Acme Supplies": ["OFCD A1", "Liability"], "Customer X": ["Room Dept"], "Furniture": []})
    asked = _fake_model(monkeypatch, {
        "Beta Traders": "Employee benefits expense",
        "Acme Supplies": ["Long-term borrowings", "Other current liabilities"],  # the answer changes with the order of the heads
        "Customer X": "Trade payables",  # a debit balance and no group to explain a liability
        "Furniture": "Property, Plant and Equipment",
    })
    before = {r["name"]: r for r in client.get(f"{base}/mapping", headers=headers).json()["rows"]}
    blank = {name for name, row in before.items() if row["suggestion_source"] == "none"}
    assert blank == {"Beta Traders", "Acme Supplies", "Customer X", "Furniture"}

    assert client.get(f"{base}/mapping/suggest", headers=headers).json() == {"available": True, "status_url": None}
    assert _suggest_heads(headers, engagement_id, monkeypatch) == {"mapped": 2, "unsure": 2, "left": 0}
    assert {name for name, _heads in asked} == blank
    offered = {name: heads for name, heads in asked}
    assert "Employee benefits expense" in offered["Beta Traders"] and "Trade payables" not in offered["Beta Traders"]  # its group is an expense
    assert len(offered["Furniture"]) == len(PACK.line_items)

    after = {r["name"]: r for r in client.get(f"{base}/mapping", headers=headers).json()["rows"]}
    assert {name: (after[name]["suggested_code"], after[name]["suggestion_source"], after[name]["line_code"]) for name in blank} == {
        "Beta Traders": ("PL.EX.EMP", "model", "PL.EX.EMP"), "Furniture": ("BS.NCA.PPE", "model", "BS.NCA.PPE"),
        "Acme Supplies": (None, "model_unsure", None), "Customer X": (None, "model_unsure", None),
    }
    assert all(after[name] == before[name] for name in set(before) - blank)

    # Answered ledgers are not asked again, one that moved to another group is.
    asked.clear()
    assert _suggest_heads(headers, engagement_id, monkeypatch) == {"mapped": 0, "unsure": 0, "left": 0}
    _regroup(ledgers, {"Acme Supplies": ["Stores Dept"]})
    assert {r["name"] for r in client.get(f"{base}/mapping", headers=headers).json()["rows"] if r["suggestion_source"] == "none"} == {"Acme Supplies"}
    _suggest_heads(headers, engagement_id, monkeypatch)
    assert {name for name, _heads in asked} == {"Acme Supplies"}


def test_the_model_is_told_what_the_books_say_about_a_ledger(monkeypatch):
    headers = _register()
    engagement_id, ledgers = _setup(headers)
    _regroup(ledgers, {"Beta Traders": ["Loans & Advances", "Assets"], "Acme Supplies": ["Loans & Advances", "Assets"], "Furniture": []})
    _fake_model(monkeypatch, {name: "Short-term loans and advances" for name in ("Beta Traders", "Acme Supplies", "Furniture")})
    post, questions = head_model.requests.post, {}

    def keep(url, json, timeout):
        text = json["messages"][1]["content"]
        questions[text.split("\n")[0].removeprefix("Ledger: ")] = text
        return post(url, json=json, timeout=timeout)

    monkeypatch.setattr(head_model.requests, "post", keep)
    _suggest_heads(headers, engagement_id, monkeypatch)
    assert "Other ledgers in the same group: Acme Supplies\n" in questions["Beta Traders"]
    assert "close to the head Short-term loans and advances or Long-term loans and advances." in questions["Beta Traders"]
    assert "same group" not in questions["Furniture"]  # ledgers without a group are not a group


def test_the_model_is_not_asked_about_suspense(monkeypatch):
    headers = _register()
    engagement_id, ledgers = _setup(headers)
    _regroup(ledgers, {"Beta Traders": ["SUSPENSE"], "Furniture": ["Stores Dept"]})
    asked = _fake_model(monkeypatch, {"Furniture": "Property, Plant and Equipment"})
    assert _suggest_heads(headers, engagement_id, monkeypatch) == {"mapped": 1, "unsure": 1, "left": 0}
    assert {name for name, _heads in asked} == {"Furniture"}


def test_a_new_question_asks_again_but_keeps_the_mark_on_mapped_ledgers(monkeypatch):
    headers = _register()
    engagement_id, ledgers = _setup(headers)
    url = f"/engagements/{engagement_id}/financials/mapping"
    _regroup(ledgers, {"Beta Traders": ["PTEB", "Expense"], "Acme Supplies": ["OFCD A1", "Liability"]})
    asked = _fake_model(monkeypatch, {"Beta Traders": "Employee benefits expense", "Acme Supplies": ["Long-term borrowings", "Other current liabilities"]})
    _suggest_heads(headers, engagement_id, monkeypatch)
    asked.clear()
    monkeypatch.setattr(head_model, "QUESTION", head_model.QUESTION + 1)
    sources = {r["name"]: r["suggestion_source"] for r in client.get(url, headers=headers).json()["rows"]}
    assert (sources["Beta Traders"], sources["Acme Supplies"]) == ("model", "none")
    _suggest_heads(headers, engagement_id, monkeypatch)
    assert {name for name, _heads in asked} == {"Acme Supplies"}


def _heads(engagement_id):
    with TestingSessionLocal() as db:
        return {row.ledger_account_id: (row.line_code, row.mapping_source) for row in db.query(AccountMapping).filter_by(engagement_id=engagement_id)}


def test_the_models_heads_are_marked_and_never_replace_one_saved_by_hand(monkeypatch):
    headers = _register()
    engagement_id, ledgers = _setup(headers)
    base = f"/engagements/{engagement_id}/financials"
    beta, furniture = ledgers["Beta Traders"], ledgers["Furniture"]
    _regroup(ledgers, {"Beta Traders": ["PTEB", "Expense"], "Furniture": ["Stores Dept"]})
    _fake_model(monkeypatch, {"Beta Traders": "Employee benefits expense", "Furniture": "Property, Plant and Equipment"})
    ask = head_model.suggest

    def saved_by_hand_meanwhile(pack, ledger):
        client.put(f"{base}/mapping", headers=headers, json={"ledger_account_id": furniture, "line_code": "BS.CA.INV"})
        return ask(pack, ledger)

    monkeypatch.setattr(head_model, "suggest", saved_by_hand_meanwhile)
    assert _suggest_heads(headers, engagement_id, monkeypatch)["mapped"] == 1
    assert (_heads(engagement_id)[beta], _heads(engagement_id)[furniture]) == (("PL.EX.EMP", "model"), ("BS.CA.INV", "manual"))

    # The model is no authority: another head needs no reason, and it is not undone when the page opens again.
    assert client.put(f"{base}/mapping", headers=headers, json={"ledger_account_id": beta, "line_code": "PL.EX.OEX"}).status_code == 200
    assert _heads(engagement_id)[beta] == ("PL.EX.OEX", "manual")
    client.post(f"{base}/mapping/accept", headers=headers)
    assert _heads(engagement_id)[beta] == ("PL.EX.OEX", "manual")


def test_heads_the_model_gave_before_it_stopped_are_mapped(monkeypatch):
    headers = _register()
    engagement_id, ledgers = _setup(headers)
    _regroup(ledgers, {"Beta Traders": ["PTEB", "Expense"], "Furniture": ["Stores Dept"]})
    _fake_model(monkeypatch, {"Beta Traders": "Employee benefits expense", "Furniture": "Property, Plant and Equipment"})
    monkeypatch.setattr(financials, "SUGGEST_BATCH", 1)
    ask, answered = head_model.suggest, []

    def stops_after_one(pack, ledger):
        if answered:
            raise head_model.HeadModelUnavailable("The suggestion model stopped answering.")
        answered.append(ledger["id"])
        return ask(pack, ledger)

    monkeypatch.setattr(head_model, "suggest", stops_after_one)
    with pytest.raises(HTTPException) as stopped:
        _suggest_heads(headers, engagement_id, monkeypatch)
    assert stopped.value.status_code == 503
    assert [ledger for ledger, (_code, source) in _heads(engagement_id).items() if source == "model"] == answered

    # A head the model gave for another year of the client is mapped on opening the page, without asking again.
    with TestingSessionLocal() as db:
        db.query(AccountMapping).filter_by(engagement_id=engagement_id).delete()
        db.commit()
    accepted = client.post(f"/engagements/{engagement_id}/financials/mapping/accept", headers=headers).json()["accepted"]
    assert [row["ledger_account_id"] for row in accepted if row["source"] == "model"] == answered


def test_the_models_heads_are_mapped_while_it_still_works(monkeypatch):
    headers = _register()
    engagement_id, ledgers = _setup(headers)
    _regroup(ledgers, {"Beta Traders": ["PTEB", "Expense"], "Furniture": ["Stores Dept"]})
    _fake_model(monkeypatch, {"Beta Traders": "Employee benefits expense", "Furniture": "Property, Plant and Equipment"})
    monkeypatch.setattr(financials, "SUGGEST_BATCH", 1)
    ask, mapped_before = head_model.suggest, []

    def suggest(pack, ledger):
        mapped_before.append(sum(source == "model" for _code, source in _heads(engagement_id).values()))
        return ask(pack, ledger)

    monkeypatch.setattr(head_model, "suggest", suggest)
    assert _suggest_heads(headers, engagement_id, monkeypatch) == {"mapped": 2, "unsure": 0, "left": 0}
    assert mapped_before == [0, 1]


def test_a_rejected_head_is_not_mapped_again_by_itself(monkeypatch):
    headers = _register()
    engagement_id, ledgers = _setup(headers)
    _regroup(ledgers, {"Customer X": ["Stores Dept"]})
    client.put(f"/engagements/{engagement_id}/financials/mapping", headers=headers, json={"ledger_account_id": ledgers["Customer X"], "line_code": "BS.CA.INV"})
    url = f"/engagements/{engagement_id}/financials/mapping/accept"
    client.post(url, headers=headers)
    with TestingSessionLocal() as db:
        db.query(AccountMapping).filter_by(engagement_id=engagement_id, ledger_account_id=ledgers["Customer X"]).update({"review_state": "REJECTED"})
        db.commit()
    assert client.post(url, headers=headers).json() == {"accepted": []}
    _fake_model(monkeypatch, {"Customer X": "Trade receivables"})
    assert _suggest_heads(headers, engagement_id, monkeypatch) == {"mapped": 0, "unsure": 0, "left": 0}
    assert client.post(url, headers=headers).json() == {"accepted": []}
    with TestingSessionLocal() as db:
        assert db.query(AccountMapping).filter_by(engagement_id=engagement_id, ledger_account_id=ledgers["Customer X"]).one().review_state == "REJECTED"

def test_head_suggestions_need_the_model_a_writer_and_the_right_firm(monkeypatch):
    headers = _register()
    engagement_id, ledgers = _setup(headers)
    url = f"/engagements/{engagement_id}/financials/mapping/suggest"
    monkeypatch.delenv("HEAD_MODEL_URL", raising=False)
    assert client.get(url, headers=headers).json() == {"available": False, "status_url": None}
    assert client.post(url, headers=headers).status_code == 503

    _regroup(ledgers, {"Beta Traders": ["PTEB", "Expense"]})
    _fake_model(monkeypatch, {"Beta Traders": "Employee benefits expense"})
    monkeypatch.setattr(jobs, "start_thread", lambda job_id: None)
    other = _register()
    assert (client.get(url, headers=other).status_code, client.post(url, headers=other).status_code) == (404, 404)
    first = client.post(url, headers=headers).json()
    assert client.post(url, headers=headers).json()["status_url"] == first["status_url"] == client.get(url, headers=headers).json()["status_url"]  # one run at a time

    # The service stops part way: the run fails with a message the page can show.
    monkeypatch.setattr(head_model.requests, "post", lambda *args, **kwargs: (_ for _ in ()).throw(head_model.requests.ConnectionError()))
    with TestingSessionLocal() as db, pytest.raises(HTTPException) as stopped:
        runner._execute(db, db.get(BackgroundJob, first["job_id"]))
    assert stopped.value.status_code == 503 and "stopped answering" in stopped.value.detail
    _set_role(headers["X-Test-Email"], "client")
    assert client.post(url, headers=headers).status_code in (403, 404)


def test_an_uploaded_gl_dump_ages_payables_by_vendor_on_both_reports():
    headers = _register()
    entity = client.post("/entities", headers=headers, json={"name": "Control account client", "materiality_threshold": "100", "constitution": "company"}).json()
    engagement_id = client.post("/engagements", headers=headers, json={"entity_id": entity["id"], "name": "FY25", "period_start": "2025-04-01", "period_end": "2026-03-31"}).json()["id"]
    xlsx = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

    def workbook(rows):
        book, content = Workbook(), io.BytesIO()
        for row in rows:
            book.active.append(row)
        book.save(content)
        return content.getvalue()

    opening = date(2025, 3, 31)
    baseline = [("Account Code", "Balance Date", "Signed Balance", "Currency"), ("2100", opening, -30, "INR"), ("1000", opening, 30, "INR"), ("5000", opening, 0, "INR")]
    rows = [
        ("Document Number", "G/L Account", "Account Name", "Posting Date", "Amount in local currency", "Vendor", "Net due date"),
        ("1", "2100", "Creditors control", date(2025, 4, 10), -100, "Vendor A", date(2025, 5, 10)),
        ("1", "5000", "Purchases", date(2025, 4, 10), 100, None, None),
        ("2", "2100", "Creditors control", date(2026, 3, 10), -100, "Vendor B", date(2026, 3, 25)),
        ("2", "5000", "Purchases", date(2026, 3, 10), 100, None, None),
        ("3", "2100", "Creditors control", date(2026, 3, 28), 100, "Vendor B", None),
        ("3", "1000", "Bank", date(2026, 3, 28), -100, None, None),
    ]
    period = {"target_period_start": "2025-04-01", "target_period_end": "2026-03-31"}
    uploaded = client.post(f"/entities/{entity['id']}/upload-xlsx/confirm", headers=headers, data={**period, "column_mapping": "{}"}, files={"file": ("dump.xlsx", workbook(rows), xlsx)})
    assert uploaded.status_code == 200, uploaded.text
    based = client.post(f"/entities/{entity['id']}/upload-xlsx/baseline", headers=headers, data={**period, "expected_currency": "INR", "expected_balance_date": "2025-03-31"}, files={"file": ("opening.xlsx", workbook(baseline), xlsx)})
    assert based.status_code == 200, based.text
    with TestingSessionLocal() as db:
        ids = {account.external_code: account.id for account in db.query(LedgerAccount).filter_by(entity_id=entity["id"])}
    codes = {"2100": "BS.CL.TP", "5000": "PL.EX.PUR", "1000": "BS.CA.CCE"}
    mapped = client.put(f"/engagements/{engagement_id}/financials/mapping/bulk", headers=headers, json={"mappings": [{"ledger_account_id": ids[code], "line_code": line} for code, line in codes.items()]})
    assert mapped.status_code == 200, mapped.text

    ageing = client.get(f"/engagements/{engagement_id}/analytics", headers=headers).json()["payables_ageing"]
    aged = {row["account"]: (Decimal(row["amount"]), row["aged_from"], row["bucket"]) for row in ageing["rows"]}
    assert aged.pop("Vendor A") == (100, "2025-05-10", "151-365")
    # The baseline gives one opening figure for all vendors, so its 30 is aged by ledger and shown apart.
    assert list(aged) == ["Party not identified"] and Decimal(ageing["unidentified"]) == 30 and Decimal(ageing["total"]) == 130
    statements = client.get(f"/engagements/{engagement_id}/financials/statements", headers=headers).json()
    note = next(note["ageing"] for note in statements["notes"] if note["ageing"])
    assert (note["total"], note["unidentified"], Decimal(note["credit_balances"])) == ("130.00", "30.00", 0) and note["dated_from"].startswith("due date")
    for kind in ("xlsx", "pdf"):
        assert client.get(f"/engagements/{engagement_id}/financials/statements?format={kind}", headers=headers).status_code == 200
