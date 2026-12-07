"""AIS runs (M4): books lines from mapped ledgers, matching, persistence, dispositions, findings, workpaper."""

import uuid
from datetime import date
from decimal import Decimal

from fastapi.testclient import TestClient

from ais_fixtures import PAGES, PAN, make_pdf
from app.ais import service
from app.audit.planning import Engagement
from app.db.models import FinancialPeriod, ImportBatch, JournalEntry, JournalLine, LedgerAccount
from app.main import app
from conftest import TestingSessionLocal, sign_up

client = TestClient(app)
PASSWORD = PAN.lower() + "01042001"


# --- pure ---------------------------------------------------------------------------------------


def test_book_lines_take_the_category_side_party_and_voucher_gst():
    entries = [
        # Purchase: Dr purchases 300, Dr input GST 54, Cr supplier 354 (debits positive, credits negative)
        {"id": 1, "posting_date": date(2025, 6, 1), "lines": [
            {"id": 11, "ledger_account_id": 1, "amount": Decimal("300")},
            {"id": 12, "ledger_account_id": 9, "amount": Decimal("54")},
            {"id": 13, "ledger_account_id": 5, "amount": Decimal("-354")},
        ]},
        # Credit note reverses part of a sale: it reduces the credit category
        {"id": 2, "posting_date": date(2025, 7, 1), "lines": [
            {"id": 21, "ledger_account_id": 2, "amount": Decimal("1000")},
            {"id": 22, "ledger_account_id": 6, "amount": Decimal("-1000")},
        ]},
        # Cash sale with no party ledger
        {"id": 3, "posting_date": date(2025, 8, 1), "lines": [
            {"id": 31, "ledger_account_id": 2, "amount": Decimal("-500")},
            {"id": 32, "ledger_account_id": 7, "amount": Decimal("500")},
        ]},
    ]
    lines = service.book_lines(entries, mappings={"PURCHASE_GST": [1], "RECEIPT_TDS": [2], "INTEREST": [2]}, party_ids={5, 6}, gst_ids={9})
    by = {(l["journal_line_id"], l["category"]): l for l in lines}
    assert (by[(11, "PURCHASE_GST")]["amount"], by[(11, "PURCHASE_GST")]["gst_amount"], by[(11, "PURCHASE_GST")]["key"]) == (Decimal("300"), Decimal("54.00"), 5)
    assert (by[(21, "RECEIPT_TDS")]["amount"], by[(21, "RECEIPT_TDS")]["key"]) == (Decimal("-1000"), 6)
    assert (by[(31, "RECEIPT_TDS")]["amount"], by[(31, "RECEIPT_TDS")]["key"]) == (Decimal("500"), None)
    assert by[(31, "INTEREST")]["key"] == service.CATEGORY_KEY  # a category-level line ignores the party
    assert len(lines) == 5


def test_ais_rows_key_by_confirmed_mapping_and_party():
    rows = [
        {"status": "Active", "category": "RECEIPT_TDS", "source_tan": "LKNB12345C", "source_pan": None, "source_name": "Beta", "txn_date": "2026-03-31", "reported_value": "100", "modified_value": None},
        {"status": "Active", "category": "INTEREST", "source_tan": "MUMA11111A", "source_pan": None, "source_name": "Bank", "txn_date": "2025-06-30", "reported_value": "7", "modified_value": None},
        {"status": "Active", "category": "REFUND", "source_tan": None, "source_pan": None, "source_name": None, "txn_date": "2026-02-16", "reported_value": "9", "modified_value": None},
        {"status": "Active", "category": "GST_TURNOVER", "source_tan": None, "source_pan": None, "source_name": None, "txn_date": None, "reported_value": "5", "modified_value": None},
        {"status": "Inactive", "category": "INTEREST", "source_tan": "MUMA11111A", "source_pan": None, "source_name": "Bank", "txn_date": "2025-06-30", "reported_value": "7", "modified_value": None},
    ]
    out = service.ais_rows(rows, confirmed={"RECEIPT_TDS", "INTEREST"}, keys={"TAN:LKNB12345C": 42})
    assert [(r["row_id"], r["category"], r["key"], r["source_key"]) for r in out] == [
        ("0", "RECEIPT_TDS", 42, service.parties.counterparty_id("TAN:LKNB12345C")),
        ("1", "INTEREST", service.CATEGORY_KEY, None),
        ("2", "REFUND", None, service.UNCONFIRMED_CATEGORY),
    ]
    assert out[0]["txn_date"] == date(2026, 3, 31)


# --- API ----------------------------------------------------------------------------------------


def _setup():
    response = sign_up(client, {"organization_name": f"Firm {uuid.uuid4().hex}", "email": f"{uuid.uuid4().hex}@example.com", "password": "Password123!"})
    headers = {"Authorization": f"Bearer {response.json()['access_token']}"}
    entity = client.post("/entities", headers=headers, json={"name": "AIS Client", "materiality_threshold": "1000.00", "pan": PAN}).json()
    engagement_id = client.post("/engagements", headers=headers, json={"entity_id": entity["id"], "name": "FY26", "period_start": "2025-04-01", "period_end": "2026-03-31"}).json()["id"]
    upload = client.post(f"/engagements/{engagement_id}/ais/sources", headers=headers, files={"file": ("ais.pdf", make_pdf(PAGES, password=PASSWORD), "application/pdf")}, data={"password": PASSWORD})
    assert upload.status_code == 201, upload.text
    with TestingSessionLocal() as db:
        engagement = db.get(Engagement, engagement_id)
        entity_id = engagement.entity_id
        period = db.query(FinancialPeriod).filter_by(entity_id=entity_id, period_start=date(2025, 4, 1)).one()
        batch = ImportBatch(entity_id=entity_id, financial_period_id=period.id, source="tally", source_family="tally", original_filename="tally.xml", content_sha256=uuid.uuid4().hex * 2, status="ACTIVE", coverage_start=date(2025, 4, 1), coverage_end=date(2026, 3, 31))
        debtors = [{"name": "Sundry Debtors", "reserved_name": "Sundry Debtors"}, {"name": "Current Assets", "reserved_name": "Current Assets"}]
        creditors = [{"name": "Sundry Creditors", "reserved_name": "Sundry Creditors"}, {"name": "Current Liabilities", "reserved_name": "Current Liabilities"}]
        ledgers = {
            "commission": LedgerAccount(entity_id=entity_id, name="Commission Received", group_name="Indirect Incomes"),
            "interest": LedgerAccount(entity_id=entity_id, name="Interest on FD", group_name="Indirect Incomes"),
            "dividend": LedgerAccount(entity_id=entity_id, name="Dividend Income", group_name="Indirect Incomes"),
            "purchases": LedgerAccount(entity_id=entity_id, name="Purchases", group_name="Purchase Accounts"),
            "advtax": LedgerAccount(entity_id=entity_id, name="Advance Tax FY26", group_name="Loans & Advances (Asset)"),
            "cgst": LedgerAccount(entity_id=entity_id, name="Input CGST", group_name="Duties & Taxes"),
            "bank": LedgerAccount(entity_id=entity_id, name="Bank", group_name="Bank Accounts"),
            "beta": LedgerAccount(entity_id=entity_id, name="BETA (OPC) FINCARE PRIVATE LIMITED", group_name="Sundry Debtors", group_path=debtors),
            "gamma": LedgerAccount(entity_id=entity_id, name="Gamma Traders", group_name="Sundry Debtors", group_path=debtors),
            "delta": LedgerAccount(entity_id=entity_id, name="Delta India", group_name="Sundry Creditors", group_path=creditors, tax_details={"gstin": "19AABCD3333D1Z3"}),
        }
        db.add_all([batch, *ledgers.values()])
        db.flush()
        vouchers = [
            (date(2026, 3, 31), [("beta", "100000"), ("commission", "-100000")]),
            (date(2026, 4, 5), [("beta", "1234567"), ("commission", "-1234567")]),  # booked after year end, inside the cut-off window
            (date(2025, 11, 1), [("gamma", "25000"), ("commission", "-25000")]),  # not in AIS
            (date(2025, 12, 10), [("purchases", "300"), ("cgst", "69"), ("delta", "-369")]),  # AIS reports gross
            (date(2025, 12, 31), [("bank", "1200"), ("interest", "-1200")]),
            (date(2025, 8, 14), [("bank", "40"), ("dividend", "-40")]),
            (date(2025, 6, 15), [("advtax", "50000"), ("bank", "-50000")]),  # AIS shows 60,000 paid
        ]
        for number, (on, lines) in enumerate(vouchers, 1):
            entry = JournalEntry(import_batch_id=batch.id, entity_id=entity_id, source_document_id=f"V-{number}", posting_date=on)
            db.add(entry)
            db.flush()
            for row, (key, amount) in enumerate(lines, 1):
                db.add(JournalLine(journal_entry_id=entry.id, ledger_account_id=ledgers[key].id, source_row_number=row, amount=Decimal(amount), side="debit" if Decimal(amount) > 0 else "credit"))
        db.commit()
        ids = {key: ledger.id for key, ledger in ledgers.items()}
    mapped = client.put(f"/engagements/{engagement_id}/ais/mappings", headers=headers, json={"rationale": "Agreed to the trial balance", "mappings": [
        {"category": "RECEIPT_TDS", "ledger_account_ids": [ids["commission"]]},
        {"category": "PURCHASE_GST", "ledger_account_ids": [ids["purchases"]]},
        {"category": "INTEREST_SFT", "ledger_account_ids": [ids["interest"]]},
        {"category": "DIVIDEND", "ledger_account_ids": [ids["dividend"]]},
        {"category": "DIVIDEND_SFT", "ledger_account_ids": []},
        {"category": "TAX_PAID", "ledger_account_ids": [ids["advtax"]]},
    ]})
    assert mapped.status_code == 200, mapped.text
    return headers, engagement_id, ids


def _by(run):
    return {(e["category"], e["party"]): e for e in run["exceptions"]}


def test_run_end_to_end():
    headers, engagement_id, ids = _setup()
    first = client.post(f"/engagements/{engagement_id}/ais/runs", headers=headers)
    assert first.status_code == 201, first.text
    run = first.json()
    assert "AABCD3333D" not in first.text  # PANs never leave the server
    exceptions = _by(run)
    assert exceptions[("DIVIDEND_SFT", "All ledgers mapped to the category")]["code"] == "NOT_IN_BOOKS"
    assert exceptions[("REFUND", "Category mapping not confirmed")]["code"] == "NEEDS_REVIEW"
    gst = exceptions[("PURCHASE_GST", "Delta India")]
    assert (gst["code"], gst["state"], gst["amount"]) == ("GST_COMPONENT", "resolved", "69.00")  # party resolved through the GSTIN
    assert exceptions[("RECEIPT_TDS", "Gamma Traders")]["code"] == "NOT_IN_AIS"
    unresolved = exceptions[("RECEIPT_TDS", "BETA (OPC) FINCARE PRIVATE LIMITED (party link not confirmed)")]
    assert (unresolved["code"], unresolved["amount"]) == ("NEEDS_REVIEW", "1334567.00")
    tax = exceptions[("TAX_PAID", "All ledgers mapped to the category")]
    assert (tax["code"], tax["amount"], tax["owner"]) == ("AMOUNT_DIFF", "10000.00", "staff")
    assert not any(e["category"] in {"INTEREST_SFT", "DIVIDEND"} for e in run["exceptions"])  # exact matches
    assert run["summary"]["INTEREST_SFT"]["matched_ais_value"] == "1200.00"
    assert all(e["lineage"]["ais_source_id"] == run["source_id"] for e in run["exceptions"])

    # Same inputs: the same run comes back.
    again = client.post(f"/engagements/{engagement_id}/ais/runs", headers=headers)
    assert (again.status_code, again.json()["id"]) == (200, run["id"])

    # A disposition carries to the next run while the difference is unchanged.
    patched = client.patch(f"/engagements/{engagement_id}/ais/exceptions/{tax['id']}", headers=headers, json={"state": "accepted", "rationale": "Challan for 10,000 booked to the director's account"})
    assert patched.status_code == 200 and patched.json()["state"] == "accepted"

    party = next(c for c in client.get(f"/engagements/{engagement_id}/ais/party-links", headers=headers).json()["counterparties"] if c["name"].startswith("BETA"))
    client.put(f"/engagements/{engagement_id}/ais/party-links", headers=headers, json={"rationale": "Same party", "links": [{"counterparty_id": party["counterparty_id"], "ledger_account_id": ids["beta"]}]})
    second = client.post(f"/engagements/{engagement_id}/ais/runs", headers=headers)
    assert second.status_code == 201
    run2 = second.json()
    exceptions = _by(run2)
    timing = exceptions[("RECEIPT_TDS", "BETA (OPC) FINCARE PRIVATE LIMITED")]
    assert (timing["code"], timing["rule_id"], timing["amount"]) == ("TIMING", "AIS-M004", "1234567.00")
    assert not any("not confirmed" in e["party"] and e["category"] == "RECEIPT_TDS" for e in run2["exceptions"])
    carried = exceptions[("TAX_PAID", "All ledgers mapped to the category")]
    assert carried["state"] == "accepted" and carried["rationale"].startswith(f"Carried from run {run['id']}: ")

    runs = client.get(f"/engagements/{engagement_id}/ais/runs", headers=headers).json()
    assert [r["id"] for r in runs] == [run2["id"], run["id"]] and "exceptions" not in runs[0]
    assert client.get(f"/engagements/{engagement_id}/ais/runs/{run['id']}", headers=headers).json()["id"] == run["id"]

    # The two differences a reviewer must see become findings, once.
    findings = sorted(f["rule_id"] for f in client.get(f"/engagements/{engagement_id}/findings", headers=headers).json())
    assert findings == ["AIS-AMOUNT_DIFF", "AIS-NOT_IN_BOOKS"]
    requested = sorted(r["title"].split(":")[0] for r in client.get(f"/engagements/{engagement_id}/evidence/requests", headers=headers).json())
    assert requested == ["AIS amount differs from the books", "Reported in AIS, not in the books"]

    workpaper = client.post(f"/engagements/{engagement_id}/workpapers", headers=headers, json={"workpaper_type": "ais_reconciliation"})
    assert workpaper.status_code == 201, workpaper.text


def test_run_needs_an_ais_and_rejects_foreign_exception():
    response = sign_up(client, {"organization_name": f"Firm {uuid.uuid4().hex}", "email": f"{uuid.uuid4().hex}@example.com", "password": "Password123!"})
    headers = {"Authorization": f"Bearer {response.json()['access_token']}"}
    entity = client.post("/entities", headers=headers, json={"name": "Empty", "materiality_threshold": "1000.00", "pan": PAN}).json()
    engagement_id = client.post("/engagements", headers=headers, json={"entity_id": entity["id"], "name": "FY26", "period_start": "2025-04-01", "period_end": "2026-03-31"}).json()["id"]
    assert client.post(f"/engagements/{engagement_id}/ais/runs", headers=headers).status_code == 404
    assert client.patch(f"/engagements/{engagement_id}/ais/exceptions/999999", headers=headers, json={"state": "reviewed", "rationale": "test"}).status_code == 404


def test_ais_runs_migration_upgrade_and_downgrade(tmp_path):
    from sqlalchemy import create_engine, inspect
    from test_connector_tokens import _alembic

    db_path = tmp_path / "m.db"
    assert _alembic(db_path, "upgrade", "head").returncode == 0
    assert {"ais_runs", "ais_exceptions"} <= set(inspect(create_engine(f"sqlite:///{db_path}")).get_table_names())
    assert _alembic(db_path, "downgrade", "20261208_ais_mappings").returncode == 0
    assert not {"ais_runs", "ais_exceptions"} & set(inspect(create_engine(f"sqlite:///{db_path}")).get_table_names())
