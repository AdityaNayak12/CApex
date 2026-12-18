import os
import sys
import uuid
from datetime import date

from fastapi.testclient import TestClient

from app.audit.planning import Engagement
from app.db.models import AuditActivity, FinancialPeriod, ImportBatch, JournalEntry, JournalLine, LedgerAccount, TrialBalanceSnapshot
from app.ingestion.tally_parser import parse_tally_xml
from app.main import app
from conftest import TestingSessionLocal, sign_up

client = TestClient(app)


def _register():
    response = sign_up(client, {"organization_name": f"Firm {uuid.uuid4().hex}", "email": f"{uuid.uuid4().hex}@example.com", "password": "Password123!"})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _engagement(headers):
    entity = client.post("/entities", headers=headers, json={"name": "Client", "materiality_threshold": "100"})
    assert entity.status_code == 201, entity.text
    engagement = client.post("/engagements", headers=headers, json={"entity_id": entity.json()["id"], "name": "FY25", "period_start": "2025-04-01", "period_end": "2026-03-31"})
    assert engagement.status_code == 201, engagement.text
    return engagement.json()["id"]


def _seed_books(engagement_id):
    """One contractor bill of 50,000 with 1,000 TDS, and one professional fee of 60,000 with no TDS."""
    with TestingSessionLocal() as db:
        engagement = db.get(Engagement, engagement_id)
        period = db.query(FinancialPeriod).filter_by(entity_id=engagement.entity_id, period_start=date(2025, 4, 1)).one()
        batch = ImportBatch(entity_id=engagement.entity_id, financial_period_id=period.id, source="tally", source_family="tally", original_filename="tally.xml", content_sha256="b" * 64, status="ACTIVE", coverage_start=date(2025, 4, 1), coverage_end=date(2026, 3, 31))
        creditors = [{"name": "Sundry Creditors", "reserved_name": "Sundry Creditors"}]
        accounts = {
            "contract": LedgerAccount(entity_id=engagement.entity_id, name="Contract Labour", group_name="Indirect Expenses", tax_details={"nature_of_payment": "Payment to Contractors"}),
            "legal": LedgerAccount(entity_id=engagement.entity_id, name="Legal Fees", group_name="Indirect Expenses", tax_details={"nature_of_payment": "Custom Legal Nature"}),
            "tds": LedgerAccount(entity_id=engagement.entity_id, name="TDS Payable", group_name="Duties & Taxes", tax_details={"tax_type": "TDS", "nature_of_payment": "Payment to Contractors"}),
            "acme": LedgerAccount(entity_id=engagement.entity_id, name="Acme Builders", group_name="Sundry Creditors", group_path=creditors, tax_details={"pan": "AAACA1234A", "deductee_type": "Company - Resident"}),
            "lawyer": LedgerAccount(entity_id=engagement.entity_id, name="R K Associates", group_name="Sundry Creditors", group_path=creditors, tax_details={"pan": "AAAFR1234K", "deductee_type": "Partnership Firm"}),
        }
        db.add_all([batch, *accounts.values()])
        db.flush()
        for number, (on, lines) in enumerate([
            (date(2025, 5, 10), [("contract", "50000", "debit"), ("tds", "-1000", "credit"), ("acme", "-49000", "credit")]),
            (date(2025, 7, 1), [("legal", "60000", "debit"), ("lawyer", "-60000", "credit")]),
        ], 1):
            entry = JournalEntry(import_batch_id=batch.id, entity_id=engagement.entity_id, source_document_id=f"V-{number}", posting_date=on)
            db.add(entry)
            db.flush()
            for row, (key, amount, side) in enumerate(lines, 1):
                db.add(JournalLine(journal_entry_id=entry.id, ledger_account_id=accounts[key].id, source_row_number=row, amount=amount, side=side))
        db.commit()
        return {key: account.id for key, account in accounts.items()}


CHALLANS = (
    "BSR Code,Date of Deposit,Challan Serial No,Section,Minor Head,TDS,Interest,Fee,Total\n"
    "0510308,05/06/2025,00011,94C,200,1000,0,0,1000\n"
).encode()


def test_tds_end_to_end_flow_is_scoped_logged_and_idempotent():
    headers = _register()
    engagement_id = _engagement(headers)
    ids = _seed_books(engagement_id)

    packs = client.get("/tds/rule-packs", headers=headers).json()
    assert packs[0]["version"] == "2025-26.2" and packs[0]["signed_off"] is False

    ledgers = {row["name"]: row for row in client.get(f"/engagements/{engagement_id}/tds/ledgers", headers=headers).json()}
    assert ledgers["Acme Builders"]["pan"] == "AAACA****A"
    assert ledgers["Contract Labour"]["nature_code"] == "CONTRACT_WORK"
    assert ledgers["Legal Fees"]["nature_code"] is None

    upload = client.post(f"/engagements/{engagement_id}/tds/challans", headers=headers, files={"files": ("challans.csv", CHALLANS, "text/csv")})
    assert upload.status_code == 201, upload.text
    again = client.post(f"/engagements/{engagement_id}/tds/challans", headers=headers, files={"files": ("challans.csv", CHALLANS, "text/csv")})
    assert again.status_code == 200 and again.json()[0]["id"] == upload.json()[0]["id"]

    first = client.post(f"/engagements/{engagement_id}/tds/runs", headers=headers, json={})
    assert first.status_code == 201, first.text
    codes = sorted(e["code"] for e in first.json()["exceptions"])
    assert codes == ["NEEDS_REVIEW"]  # Legal Fees carries an unmapped Tally nature

    mapped = client.put(f"/engagements/{engagement_id}/tds/nature-mappings", headers=headers, json={"ledger_account_id": ids["legal"], "nature_code": "PROFESSIONAL_FEES", "rationale": "Retainer for legal advice"})
    assert mapped.status_code == 200, mapped.text
    second = client.post(f"/engagements/{engagement_id}/tds/runs", headers=headers, json={})
    assert second.status_code == 201, second.text
    run = second.json()
    by_code = {e["code"]: e for e in run["exceptions"]}
    assert sorted(by_code) == ["NOT_DEDUCTED"]
    assert by_code["NOT_DEDUCTED"]["amount"] == "6000.00" and by_code["NOT_DEDUCTED"]["section"] == "194J(b)"
    assert run["pack"]["signed_off"] is False and run["summary"]["deposit_match_rate"] == 1.0
    assert run["summary"]["year_end_payable"]["missing_balance"] == ["TDS Payable"]  # these books carry no trial balance

    repeat = client.post(f"/engagements/{engagement_id}/tds/runs", headers=headers, json={})
    assert repeat.status_code == 200 and repeat.json()["id"] == run["id"]

    exception_id = by_code["NOT_DEDUCTED"]["id"]
    missing = client.patch(f"/engagements/{engagement_id}/tds/exceptions/{exception_id}", headers=headers, json={"state": "reviewed"})
    assert missing.status_code == 422
    done = client.patch(f"/engagements/{engagement_id}/tds/exceptions/{exception_id}", headers=headers, json={"state": "reviewed", "rationale": "Client to deduct and deposit"})
    assert done.status_code == 200 and done.json()["state"] == "reviewed"

    with TestingSessionLocal() as db:
        actions = {row.action for row in db.query(AuditActivity).filter_by(engagement_id=engagement_id)}
    assert {"tds.challans.uploaded", "tds.run.created", "tds.nature_mapping.confirmed", "tds.exception.dispositioned"} <= actions

    other = _register()
    assert client.get(f"/engagements/{engagement_id}/tds/runs", headers=other).status_code == 404
    assert client.get(f"/engagements/{engagement_id}/tds/runs/{run['id']}", headers=headers).status_code == 200


def test_bad_challan_file_is_rejected():
    headers = _register()
    engagement_id = _engagement(headers)
    response = client.post(f"/engagements/{engagement_id}/tds/challans", headers=headers, files={"files": ("c.csv", b"BSR Code,Section\n0510308,94C\n", "text/csv")})
    assert response.status_code == 422


def test_tally_ledger_tax_details_are_parsed_and_bad_pan_is_dropped():
    xml = b"""<ENVELOPE><BODY><DATA><COLLECTION>
      <GROUP NAME="Sundry Creditors" RESERVEDNAME="Sundry Creditors"><PARENT>&#4; Primary</PARENT></GROUP>
      <LEDGER NAME="Acme Builders"><PARENT>Sundry Creditors</PARENT><OPENINGBALANCE>0</OPENINGBALANCE>
        <INCOMETAXNUMBER>aaaca1234a</INCOMETAXNUMBER><ISTDSAPPLICABLE>Yes</ISTDSAPPLICABLE>
        <TDSDEDUCTEETYPE>Company - Resident</TDSDEDUCTEETYPE></LEDGER>
      <LEDGER NAME="Cash Vendor"><PARENT>Sundry Creditors</PARENT><OPENINGBALANCE>0</OPENINGBALANCE>
        <INCOMETAXNUMBER>PANNOTAVBL</INCOMETAXNUMBER></LEDGER>
      <LEDGER NAME="Contract Labour"><PARENT>Sundry Creditors</PARENT><OPENINGBALANCE>0</OPENINGBALANCE>
        <TDSAPPLICABLE>&#4; Payment to Contractors</TDSAPPLICABLE></LEDGER>
    </COLLECTION></DATA></BODY></ENVELOPE>"""
    parsed = parse_tally_xml(xml, fallback_entity_name="X", fallback_period_start=date(2025, 4, 1), fallback_period_end=date(2026, 3, 31), balance_sign="tally")
    details = {ledger["name"]: ledger.get("tax_details") for ledger in parsed["ledgers"]}
    assert details["Acme Builders"] == {"pan": "AAACA1234A", "is_tds_applicable": "Yes", "deductee_type": "Company - Resident"}
    assert details["Cash Vendor"] == {"pan_invalid": True}
    assert details["Contract Labour"] == {"nature_of_payment": "Payment to Contractors"}


def test_ledger_fetch_requests_tds_fields_in_server_and_connector():
    sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))
    from app.ingestion.tally_http import build_ledger_request
    from tally_connector.tally import build_ledger_request as client_build

    body = build_ledger_request("Co", date(2025, 4, 1), date(2026, 3, 31))
    for field in (b"IncomeTaxNumber", b"TDSDeducteeType", b"TDSApplicable", b"TaxType"):
        assert field in body
    assert body == client_build("Co", date(2025, 4, 1), date(2026, 3, 31))


def test_tds_migration_upgrade_and_downgrade(tmp_path):
    from sqlalchemy import create_engine, inspect
    from test_connector_tokens import _alembic

    db_path = tmp_path / "m.db"
    up = _alembic(db_path, "upgrade", "head")
    assert up.returncode == 0, up.stderr
    inspector = inspect(create_engine(f"sqlite:///{db_path}"))
    assert {"tds_sources", "tds_nature_mappings", "tds_runs", "tds_exceptions"} <= set(inspector.get_table_names())
    assert "tax_details" in {c["name"] for c in inspector.get_columns("ledger_accounts")}

    down = _alembic(db_path, "downgrade", "20261028_connector_tokens")
    assert down.returncode == 0, down.stderr
    inspector = inspect(create_engine(f"sqlite:///{db_path}"))
    assert not {"tds_sources", "tds_runs"} & set(inspector.get_table_names())
    assert "tax_details" not in {c["name"] for c in inspector.get_columns("ledger_accounts")}


def test_statement_upload_drives_gates_and_waiver():
    from tds_fixtures import statement_26q

    headers = _register()
    engagement_id = _engagement(headers)
    ids = _seed_books(engagement_id)
    client.put(f"/engagements/{engagement_id}/tds/nature-mappings", headers=headers, json={"ledger_account_id": ids["legal"], "nature_code": "PROFESSIONAL_FEES", "rationale": "Retainer for legal advice"})
    assert client.post(f"/engagements/{engagement_id}/tds/challans", headers=headers, files={"files": ("c.csv", CHALLANS, "text/csv")}).status_code == 201

    no_date = client.post(f"/engagements/{engagement_id}/tds/statements", headers=headers, files={"file": ("q1.txt", statement_26q(), "text/plain")})
    assert no_date.status_code == 422
    bad = client.post(f"/engagements/{engagement_id}/tds/statements", headers=headers, data={"filed_on": "2025-07-20"}, files={"file": ("q1.txt", b"not a statement", "text/plain")})
    assert bad.status_code == 422

    q1 = statement_26q(challans=[("1", "0510308", "00011", "05062025", "1000.00", "0.00")], deductees=[("1", "AAACA1234A", "Acme Builders", "94C", "1000.00", "50000.00", "10052025", "10052025")])
    up = client.post(f"/engagements/{engagement_id}/tds/statements", headers=headers, data={"filed_on": "2025-07-20"}, files={"file": ("q1.txt", q1, "text/plain")})
    assert up.status_code == 201, up.text
    assert up.json()["meta"]["quarter"] == "Q1" and up.json()["row_count"] == 1

    run = client.post(f"/engagements/{engagement_id}/tds/runs", headers=headers, json={}).json()
    gates = {g["key"]: g["status"] for g in run["gates"]}
    assert gates["books_vs_statements"] == "passed" and gates["statements_vs_challans"] == "passed"
    assert gates["defaults_disallowance"] == "passed"
    assert run["reconciled"] is True  # the open NOT_DEDUCTED for 194J(b) carries a disallowance row
    assert run["summary"]["disallowances"][0]["disallowance"] == "18000"  # 30% of 60,000

    q1_missing = statement_26q(challans=[("1", "0510308", "00011", "05062025", "1000.00", "0.00")])
    client.post(f"/engagements/{engagement_id}/tds/statements", headers=headers, data={"filed_on": "2025-07-20"}, files={"file": ("q1-rev.txt", q1_missing, "text/plain")})  # revised Q1 replaces the first
    rerun = client.post(f"/engagements/{engagement_id}/tds/runs", headers=headers, json={}).json()
    not_reported = next(e for e in rerun["exceptions"] if e["code"] == "NOT_REPORTED")
    assert {g["key"]: g["status"] for g in rerun["gates"]}["books_vs_statements"] == "failed"
    client.patch(f"/engagements/{engagement_id}/tds/exceptions/{not_reported['id']}", headers=headers, json={"state": "accepted", "rationale": "Correction statement filed for Q1"})
    after = client.get(f"/engagements/{engagement_id}/tds/runs/{rerun['id']}", headers=headers).json()
    assert {g["key"]: g["status"] for g in after["gates"]}["books_vs_statements"] == "waived"


def test_clause34_export_findings_and_workpaper():
    import io

    from openpyxl import load_workbook
    from tds_fixtures import statement_26q

    headers = _register()
    engagement_id = _engagement(headers)
    ids = _seed_books(engagement_id)
    client.put(f"/engagements/{engagement_id}/tds/nature-mappings", headers=headers, json={"ledger_account_id": ids["legal"], "nature_code": "PROFESSIONAL_FEES", "rationale": "Retainer"})
    client.post(f"/engagements/{engagement_id}/tds/challans", headers=headers, files={"files": ("c.csv", CHALLANS, "text/csv")})
    q1 = statement_26q(challans=[("1", "0510308", "00011", "05062025", "1000.00", "0.00")], deductees=[("1", "AAACA1234A", "Acme Builders", "94C", "1000.00", "50000.00", "10052025", "10052025")])
    client.post(f"/engagements/{engagement_id}/tds/statements", headers=headers, data={"filed_on": "2025-08-04"}, files={"file": ("q1.txt", q1, "text/plain")})
    run = client.post(f"/engagements/{engagement_id}/tds/runs", headers=headers, json={}).json()

    schedule = client.get(f"/engagements/{engagement_id}/tds/runs/{run['id']}/clause34", headers=headers).json()
    rows = {r["section"]: r for r in schedule["clause_34a"]}
    assert rows["194C"]["tan"] == "MUMA12345B"
    assert (rows["194C"]["col_4"], rows["194C"]["col_6"], rows["194C"]["col_7"]) == ("50000.00", "50000.00", "1000.00")
    assert (rows["194J(b)"]["col_5"], rows["194J(b)"]["col_6"], rows["194J(b)"]["col_10"]) == ("60000.00", "0.00", "0.00")
    assert schedule["clause_34b"][0]["all_transactions_reported"] is True and schedule["clause_34b"][0]["filed_on"] == "2025-08-04"
    assert schedule["clause_34c"][0]["interest_payable_201_1a"] == "540.00"  # 6000 x 1% x 9 months (Jul..Mar)
    assert schedule["clause_21b"][0]["disallowance"] == "18000"

    xlsx = client.get(f"/engagements/{engagement_id}/tds/runs/{run['id']}/clause34?format=xlsx", headers=headers)
    assert xlsx.status_code == 200
    book = load_workbook(io.BytesIO(xlsx.content))
    assert book.sheetnames[:4] == ["34(a)", "34(b)", "34(c)", "21(b)"]

    codes = sorted(f["rule_id"] for f in client.get(f"/engagements/{engagement_id}/findings", headers=headers).json())
    assert codes == ["TDS-LATE_FILING", "TDS-NOT_DEDUCTED"]
    client.put(f"/engagements/{engagement_id}/tds/nature-mappings", headers=headers, json={"ledger_account_id": ids["contract"], "nature_code": "CONTRACT_WORK", "rationale": "Confirm Tally nature"})
    client.post(f"/engagements/{engagement_id}/tds/runs", headers=headers, json={})
    assert len(client.get(f"/engagements/{engagement_id}/findings", headers=headers).json()) == 2  # re-run does not duplicate
    titles = sorted(r["title"] for r in client.get(f"/engagements/{engagement_id}/evidence/requests", headers=headers).json())
    assert [t.split(":")[0] for t in titles] == ["TDS not deducted", "TDS return filed late"]  # one client request per finding, not per run

    workpaper = client.post(f"/engagements/{engagement_id}/workpapers", headers=headers, json={"workpaper_type": "tds_clause34"})
    assert workpaper.status_code == 201, workpaper.text


def test_form26as_upload_requires_as_of_and_feeds_run():
    from tds_fixtures import FORM26AS_TEXT

    headers = _register()
    engagement_id = _engagement(headers)
    _seed_books(engagement_id)
    url = f"/engagements/{engagement_id}/tds/form26as"
    assert client.post(url, headers=headers, files={"files": ("26as.txt", FORM26AS_TEXT, "text/plain")}).status_code == 422
    up = client.post(url, headers=headers, data={"as_of": "2025-12-01"}, files={"files": ("26as.txt", FORM26AS_TEXT, "text/plain")})
    assert up.status_code == 201, up.text
    assert up.json()[0]["row_count"] == 2 and up.json()[0]["meta"]["as_of"] == "2025-12-01"
    run = client.post(f"/engagements/{engagement_id}/tds/runs", headers=headers, json={}).json()
    assert "CREDIT_NOT_IN_BOOKS" in {e["code"] for e in run["exceptions"]}  # the books have no TDS receivable
    assert run["summary"]["receivable"]["form26as"] == "10000.00"


def test_engagement_spanning_two_packs_is_rejected_and_2025_act_schedule_is_provisional():
    headers = _register()
    entity = client.post("/entities", headers=headers, json={"name": "Odd Year Co", "materiality_threshold": "100"}).json()
    span = client.post("/engagements", headers=headers, json={"entity_id": entity["id"], "name": "Long period", "period_start": "2025-04-01", "period_end": "2026-06-30"}).json()
    response = client.post(f"/engagements/{span['id']}/tds/runs", headers=headers, json={})
    assert response.status_code == 422 and "one financial year" in response.json()["detail"]

    fy27 = client.post("/engagements", headers=headers, json={"entity_id": entity["id"], "name": "FY27", "period_start": "2026-04-01", "period_end": "2027-03-31"}).json()
    run = client.post(f"/engagements/{fy27['id']}/tds/runs", headers=headers, json={})
    assert run.status_code == 201, run.text
    assert run.json()["pack"]["version"] == "2026-27.1"
    schedule = client.get(f"/engagements/{fy27['id']}/tds/runs/{run.json()['id']}/clause34", headers=headers).json()
    assert any("Provisional" in note for note in schedule["notes"])


def test_real_tally_shape_no_flags_and_empty_tags_are_not_deductees():
    """Shape seen on a real TallyPrime export: every ledger carries ISTDSAPPLICABLE=No, TAXTYPE=Others and empty TDS tags."""
    xml = b"""<ENVELOPE><BODY><DATA><COLLECTION>
      <GROUP NAME="Indirect Expenses" RESERVEDNAME="Indirect Expenses"><PARENT>&#4; Primary</PARENT></GROUP>
      <LEDGER NAME="Office Expenses"><PARENT>Indirect Expenses</PARENT><OPENINGBALANCE>0</OPENINGBALANCE>
        <INCOMETAXNUMBER/><ISTDSAPPLICABLE>No</ISTDSAPPLICABLE><TAXTYPE>Others</TAXTYPE><TDSAPPLICABLE/><TDSRATENAME/>
        <TDSDEDUCTEETYPE/><TDSDEDUCTEEISSPECIALRATE>No</TDSDEDUCTEEISSPECIALRATE><TDSDEDUCTEESPECIALRATE>0</TDSDEDUCTEESPECIALRATE></LEDGER>
      <LEDGER NAME="Contract Labour"><PARENT>Indirect Expenses</PARENT><OPENINGBALANCE>0</OPENINGBALANCE>
        <TDSAPPLICABLE>&#4; Any</TDSAPPLICABLE><TDSRATENAME>Payment to Contractors</TDSRATENAME></LEDGER>
    </COLLECTION></DATA></BODY></ENVELOPE>"""
    parsed = parse_tally_xml(xml, fallback_entity_name="X", fallback_period_start=date(2025, 4, 1), fallback_period_end=date(2026, 3, 31), balance_sign="tally")
    details = {ledger["name"]: ledger.get("tax_details") for ledger in parsed["ledgers"]}
    assert "nature_of_payment" not in details["Office Expenses"]
    assert details["Contract Labour"]["nature_of_payment"] == "Payment to Contractors"  # TDSRATENAME wins

    headers = _register()
    engagement_id = _engagement(headers)
    _seed_books(engagement_id)
    with TestingSessionLocal() as db:
        engagement = db.get(Engagement, engagement_id)
        db.add(LedgerAccount(entity_id=engagement.entity_id, name="Office Expenses", group_name="Indirect Expenses", tax_details=details["Office Expenses"]))
        db.commit()
    ledgers = {row["name"]: row for row in client.get(f"/engagements/{engagement_id}/tds/ledgers", headers=headers).json()}
    assert "Office Expenses" not in ledgers
    assert ledgers["Acme Builders"]["role"] == "party"


FORM26AS_CSV_HEADER = "TAN of Deductor,Name of Deductor,Section,Transaction Date,Status of Booking,Amount Paid / Credited,Tax Deducted,TDS Deposited\n"
FORM26AS_ACME = "MUMA11111A,ACME BUYERS PRIVATE LIMITED,194C,15-May-2025,F,500000,10000,10000\n"
FORM26AS_GLOBEX = "DELG22222B,GLOBEX LTD,194J,20-Jun-2025,U,100000,2000,2000\n"


def test_challans_upload_many_files_at_once_including_receipt_pdfs():
    from tds_fixtures import challan_receipt_pdf

    headers = _register()
    engagement_id = _engagement(headers)
    _seed_books(engagement_id)
    url = f"/engagements/{engagement_id}/tds/challans"
    july = challan_receipt_pdf(serial="00012", deposited="07-Jul-2025", section="94J", tax="6,000")
    files = [("files", ("challans.csv", CHALLANS, "text/csv")), ("files", ("july.pdf", july, "application/pdf")), ("files", ("july-copy.pdf", july, "application/pdf"))]
    up = client.post(url, headers=headers, files=files)
    assert up.status_code == 201, up.text
    assert [s["original_filename"] for s in up.json()] == ["challans.csv", "july.pdf"]  # the identical copy is loaded once
    assert up.json()[1]["rows"] == [{"cin": "05103080707202500012", "bsr_code": "0510308", "challan_serial": "00012", "deposit_date": "2025-07-07", "section_code": "94J", "tax_amount": "6000", "interest": "0", "fee": "0", "source_row_number": 1}]
    assert client.post(url, headers=headers, files=files).status_code == 200  # nothing new

    run = client.post(f"/engagements/{engagement_id}/tds/runs", headers=headers, json={}).json()
    assert run["summary"]["challan_total"] == "7000"


def test_challan_upload_is_all_or_nothing_and_names_the_bad_file():
    from tds_fixtures import challan_receipt_pdf

    headers = _register()
    engagement_id = _engagement(headers)
    url = f"/engagements/{engagement_id}/tds/challans"
    bad = client.post(url, headers=headers, files=[("files", ("good.csv", CHALLANS, "text/csv")), ("files", ("scan.pdf", b"%PDF-1.4 not really", "application/pdf"))])
    assert bad.status_code == 422 and bad.json()["detail"].startswith("scan.pdf: ")
    demand = client.post(url, headers=headers, files=[("files", ("demand.pdf", challan_receipt_pdf(minor_head="400"), "application/pdf"))])
    assert demand.status_code == 422 and "minor head 200" in demand.json()["detail"]
    assert client.get(url, headers=headers).json() == []

    # The same challan as a CSV row and as a receipt PDF is caught, in one upload or across uploads.
    same = challan_receipt_pdf()  # BSR 0510308, 05-Jun-2025, serial 00011, as in CHALLANS
    together = client.post(url, headers=headers, files=[("files", ("c.csv", CHALLANS, "text/csv")), ("files", ("june.pdf", same, "application/pdf"))])
    assert together.status_code == 409 and together.json()["detail"] == "june.pdf: challan 05103080506202500011 is already loaded from c.csv"
    assert client.post(url, headers=headers, files={"files": ("c.csv", CHALLANS, "text/csv")}).status_code == 201
    assert client.post(url, headers=headers, files={"files": ("june.pdf", same, "application/pdf")}).status_code == 409


def test_form26as_pdf_upload_with_and_without_password():
    from tds_fixtures import form26as_pdf

    headers = _register()
    engagement_id = _engagement(headers)
    _seed_books(engagement_id)
    url = f"/engagements/{engagement_id}/tds/form26as"
    locked = form26as_pdf(password="01042010")
    no_password = client.post(url, headers=headers, data={"as_of": "2025-12-01"}, files={"files": ("26as.pdf", locked, "application/pdf")})
    assert no_password.status_code == 422 and "password-protected" in no_password.json()["detail"]
    wrong = client.post(url, headers=headers, data={"as_of": "2025-12-01", "password": "31122000"}, files={"files": ("26as.pdf", locked, "application/pdf")})
    assert wrong.status_code == 422 and "did not open" in wrong.json()["detail"]
    up = client.post(url, headers=headers, data={"as_of": "2025-12-01", "password": "01042010"}, files={"files": ("26as.pdf", locked, "application/pdf")})
    assert up.status_code == 201, up.text
    rows = up.json()[0]["rows"]
    assert [(r["deductor_name"], r["tan"], r["section"], r["status"]) for r in rows] == [("ACME BUYERS PRIVATE LIMITED", "MUMA11111A", "194C", "F"), ("GLOBEX LTD", "DELG22222B", "194J", "U")]
    # The unlocked PDF holds the same entries as the text file: caught as an overlap for the same download date.
    from tds_fixtures import FORM26AS_TEXT
    dup = client.post(url, headers=headers, data={"as_of": "2025-12-01"}, files={"files": ("26as.txt", FORM26AS_TEXT, "text/plain")})
    assert dup.status_code == 409


def test_form26as_parts_of_one_download_are_read_together_and_later_download_supersedes():
    from tds_fixtures import FORM26AS_TEXT

    headers = _register()
    engagement_id = _engagement(headers)
    _seed_books(engagement_id)
    url = f"/engagements/{engagement_id}/tds/form26as"
    parts = [("files", ("part1.csv", (FORM26AS_CSV_HEADER + FORM26AS_ACME).encode(), "text/csv")), ("files", ("part2.csv", (FORM26AS_CSV_HEADER + FORM26AS_GLOBEX).encode(), "text/csv"))]
    assert client.post(url, headers=headers, data={"as_of": "2025-12-01"}, files=parts).status_code == 201
    receivable = client.post(f"/engagements/{engagement_id}/tds/runs", headers=headers, json={}).json()["summary"]["receivable"]
    assert float(receivable["form26as"]) == 10000 and float(receivable["not_final"]) == 2000  # Globex (status U) came from part2

    # The text file of the same download repeats part1's lines: refused rather than counted twice.
    dup = client.post(url, headers=headers, data={"as_of": "2025-12-01"}, files={"files": ("26as.txt", FORM26AS_TEXT, "text/plain")})
    assert dup.status_code == 409 and dup.json()["detail"].startswith("26as.txt: its entries are already loaded from part")

    same_bytes = client.post(url, headers=headers, data={"as_of": "2026-01-15"}, files={"files": ("jan.csv", (FORM26AS_CSV_HEADER + FORM26AS_ACME).encode(), "text/csv")})
    assert same_bytes.status_code == 409 and "already loaded as part1.csv with a different date" in same_bytes.json()["detail"]
    later = client.post(url, headers=headers, data={"as_of": "2026-01-15"}, files={"files": ("jan.csv", (FORM26AS_CSV_HEADER + FORM26AS_ACME + "\n").encode(), "text/csv")})
    assert later.status_code == 201, later.text
    receivable = client.post(f"/engagements/{engagement_id}/tds/runs", headers=headers, json={}).json()["summary"]["receivable"]
    assert float(receivable["form26as"]) == 10000 and float(receivable["not_final"]) == 0  # part1 and part2 superseded


def test_source_delete_is_scoped_logged_and_changes_the_next_run():
    headers = _register()
    engagement_id = _engagement(headers)
    _seed_books(engagement_id)
    source_id = client.post(f"/engagements/{engagement_id}/tds/challans", headers=headers, files={"files": ("c.csv", CHALLANS, "text/csv")}).json()[0]["id"]
    before = client.post(f"/engagements/{engagement_id}/tds/runs", headers=headers, json={}).json()

    other = _register()
    other_engagement = _engagement(other)
    assert client.delete(f"/engagements/{other_engagement}/tds/sources/{source_id}", headers=other).status_code == 404
    assert client.delete(f"/engagements/{engagement_id}/tds/sources/{source_id}", headers=headers).status_code == 204
    assert client.get(f"/engagements/{engagement_id}/tds/challans", headers=headers).json() == []
    assert client.delete(f"/engagements/{engagement_id}/tds/sources/{source_id}", headers=headers).status_code == 404

    after = client.post(f"/engagements/{engagement_id}/tds/runs", headers=headers, json={}).json()
    assert after["id"] != before["id"] and after["summary"]["challan_total"] == "0"
    assert client.get(f"/engagements/{engagement_id}/tds/runs/{before['id']}", headers=headers).json()["summary"]["challan_total"] == before["summary"]["challan_total"]
    with TestingSessionLocal() as db:
        deleted = db.query(AuditActivity).filter_by(engagement_id=engagement_id, action="tds.source.deleted").one()
    assert deleted.object_id == source_id


def test_year_end_tds_payable_is_checked_against_challans_paid_in_april():
    headers = _register()
    engagement_id = _engagement(headers)
    ids = _seed_books(engagement_id)
    with TestingSessionLocal() as db:
        batch = db.query(ImportBatch).filter_by(original_filename="tally.xml", entity_id=db.get(Engagement, engagement_id).entity_id).one()
        # TDS Payable closes at 1,500 Cr in the trial balance: 500 opening + 1,000 deducted in May.
        db.add(TrialBalanceSnapshot(import_batch_id=batch.id, entity_id=batch.entity_id, ledger_account_id=ids["tds"], period_start=date(2025, 4, 1), period_end=date(2026, 3, 31),
                                    opening_balance=-500, total_debits=0, total_credits=1000, closing_balance=-1500))
        db.commit()
    challans = CHALLANS + b"0510308,25/04/2026,00012,94C,200,1200,0,0,1200\n"
    assert client.post(f"/engagements/{engagement_id}/tds/challans", headers=headers, files={"files": ("challans.csv", challans, "text/csv")}).status_code == 201
    run = client.post(f"/engagements/{engagement_id}/tds/runs", headers=headers, json={})
    assert run.status_code == 201, run.text
    summary = run.json()["summary"]["year_end_payable"]
    assert (summary["payable"], summary["challans"], summary["difference"], summary["to"]) == ("1500.00", "1200", "300.00", "2026-04-30")
    mismatch = [e for e in run.json()["exceptions"] if e["code"] == "PAYABLE_MISMATCH"]
    assert len(mismatch) == 1 and mismatch[0]["amount"] == "300.00"
