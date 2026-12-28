import uuid
from datetime import date

from fastapi.testclient import TestClient

from app.audit.evidence import EvidenceRequest
from app.audit.planning import Engagement
from app.db.models import AuditActivity, AuditException, FinancialPeriod, ImportBatch, JournalEntry, JournalLine, LedgerAccount, TrialBalanceSnapshot
from app.main import app
from conftest import TestingSessionLocal, sign_up
from payroll_fixtures import challans_csv, ecr_statement_pdf, ecr_text, esi_challan_pdf, esi_history_pdf, esi_return_csv, pf_provisional_pdf, pf_receipt_pdf, register_csv

client = TestClient(app)
U1, U2 = "100000000001", "100000000002"


def _register():
    response = sign_up(client, {"organization_name": f"Firm {uuid.uuid4().hex}", "email": f"{uuid.uuid4().hex}@example.com", "password": "Password123!"})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _engagement(headers, start="2026-04-01", end="2027-03-31"):
    entity = client.post("/entities", headers=headers, json={"name": "Client", "materiality_threshold": "100"})
    assert entity.status_code == 201, entity.text
    engagement = client.post("/engagements", headers=headers, json={"entity_id": entity.json()["id"], "name": "FY27", "period_start": start, "period_end": end})
    assert engagement.status_code == 201, engagement.text
    return engagement.json()["id"]


REGISTER = register_csv([
    ("E1", "Asha", U1, "2026-04", 30000, 12000, 1440),
    ("E2", "Ravi", U2, "2026-04", 20000, 15000, 1800),
    ("E9", "Old Year", U2, "2026-03", 20000, 15000, 1800),  # outside the engagement period: ignored
])
ECR = ecr_text([(U1, "ASHA", 30000, 12000, 1440), (U2, "RAVI", 20000, 15000, 1800)])
CHALLANS = challans_csv([("2026-04", "1000000000001", "20/05/2026", 3240, 7115)])  # 6,480 contributions, 500 admin, 135 EDLI


def test_pf_flow_is_scoped_idempotent_and_logged():
    headers = _register()
    engagement_id = _engagement(headers)
    base = f"/engagements/{engagement_id}/payroll/pf"
    register_url = f"/engagements/{engagement_id}/payroll/register"

    packs = client.get("/payroll/rule-packs", headers=headers).json()
    assert [(p["pack"], p["version"]) for p in packs] == [("esi", "2025-26.1"), ("esi", "2026-27.1"), ("pf", "2025-26.2"), ("pf", "2026-27.2")]
    assert not any(p["signed_off"] for p in packs)

    empty = client.post(base + "/runs", headers=headers, json={})
    assert empty.status_code == 422 and "payroll register or the ECR" in empty.text and "PF payable ledger" in empty.text
    upload = client.post(register_url, headers=headers, files={"files": ("register.csv", REGISTER, "text/csv")})
    assert upload.status_code == 201, upload.text
    again = client.post(register_url, headers=headers, files={"files": ("register.csv", REGISTER, "text/csv")})
    assert again.status_code == 200 and again.json()[0]["id"] == upload.json()[0]["id"]
    clash = client.post(register_url, headers=headers, files={"files": ("copy.csv", REGISTER + b"\n", "text/csv")})
    assert clash.status_code == 409 and "employee E1 for 2026-04 is already loaded from register.csv" in clash.text

    bad = client.post(base + "/returns", headers=headers, files={"file": ("ecr.txt", b"1#~#2", "text/plain")}, data={"wage_month": "2026-04"})
    assert bad.status_code == 422 and "11" in bad.text
    ecr = client.post(base + "/returns", headers=headers, files={"file": ("ecr.txt", ECR, "text/plain")}, data={"wage_month": "Apr-2026"})
    assert ecr.status_code == 201 and ecr.json()[0]["meta"] == {"wage_month": "2026-04"}
    assert client.post(base + "/challans", headers=headers, files={"files": ("challans.csv", CHALLANS, "text/csv")}).status_code == 201
    assert len(client.get(base + "/sources", headers=headers).json()) == 3

    run = client.post(base + "/runs", headers=headers, json={"as_of": "2027-03-31"})
    assert run.status_code == 201, run.text
    body = run.json()
    assert body["pack"]["version"] == "2026-27.2" and body["reconciled"] is False
    assert sorted(e["code"] for e in body["exceptions"]) == ["LATE_DEPOSIT", "WAGE_50PCT_ADDBACK"]
    assert [row["month"] for row in body["liabilities"]] == ["2026-04"]  # March 2026 is outside the period
    assert body["disallowances"] == []
    assert client.post(base + "/runs", headers=headers, json={"as_of": "2027-03-31"}).json()["id"] == body["id"]
    with TestingSessionLocal() as db:
        findings = db.query(AuditException).filter_by(engagement_id=engagement_id).all()
        requests = db.query(EvidenceRequest).filter_by(engagement_id=engagement_id).count()
    assert sorted(f.rule_id for f in findings) == ["PF-LATE_DEPOSIT", "PF-WAGE_50PCT_ADDBACK"]
    assert {f.severity for f in findings} == {"error", "warning"} and requests == 2

    for item in body["exceptions"]:
        patched = client.patch(f"{base}/exceptions/{item['id']}", headers=headers, json={"state": "accepted", "rationale": "Agreed with client"})
        assert patched.status_code == 200, patched.text
    rerun = client.get(f"{base}/runs/{body['id']}", headers=headers).json()
    assert rerun["reconciled"] is True and {g["status"] for g in rerun["gates"]} == {"passed", "waived"}
    assert len(client.get(base + "/runs", headers=headers).json()) == 1

    other = _register()
    assert client.get(base + "/sources", headers=other).status_code == 404
    source_id = upload.json()[0]["id"]
    assert client.delete(f"{base}/sources/{source_id}", headers=headers).status_code == 204
    with TestingSessionLocal() as db:
        actions = {row.action for row in db.query(AuditActivity).filter_by(engagement_id=engagement_id)}
    assert {"payroll.register.uploaded", "payroll.pf.return.uploaded", "payroll.pf.challan.uploaded", "payroll.pf.run.created", "payroll.pf.exception.dispositioned", "payroll.pf.source.deleted"} <= actions


def test_period_spanning_two_packs_is_rejected():
    headers = _register()
    engagement_id = _engagement(headers, start="2026-01-01", end="2026-12-31")
    client.post(f"/engagements/{engagement_id}/payroll/register", headers=headers, files={"files": ("r.csv", REGISTER, "text/csv")})
    response = client.post(f"/engagements/{engagement_id}/payroll/pf/runs", headers=headers, json={})
    assert response.status_code == 422 and "one financial year" in response.text


def test_esi_shares_the_register_and_keeps_its_own_returns_and_runs():
    headers = _register()
    engagement_id = _engagement(headers)
    root = f"/engagements/{engagement_id}/payroll"
    register = register_csv([
        ("E1", "Asha", U1, "2026-04", 18000, 9000, 1080, "1100000001", 135),
        ("E2", "Ravi", U2, "2026-04", 30000, 15000, 1800, "", 0),  # above Rs 21,000: not covered by ESI
    ])
    assert client.get(root + "/tax-schedule", headers=headers).status_code == 404
    upload = client.post(root + "/register", headers=headers, files={"files": ("register.csv", register, "text/csv")})
    assert upload.status_code == 201 and upload.json()[0]["scheme"] == "payroll"
    contribution = esi_return_csv([("1100000001", "Asha", 26, 18000, 0)])
    assert client.post(root + "/esi/returns", headers=headers, files={"file": ("mc.csv", contribution, "text/csv")}, data={"wage_month": "2026-04"}).status_code == 201
    challan = b"Month,Challan Number,Challan Date,Amount\n2026-04,ESIC-1,10/05/2026,720\n"
    assert client.post(root + "/esi/challans", headers=headers, files={"files": ("esi.csv", challan, "text/csv")}).status_code == 201
    assert [s["kind"] for s in client.get(root + "/esi/sources", headers=headers).json()] == ["register", "return", "challan"]
    assert [s["kind"] for s in client.get(root + "/pf/sources", headers=headers).json()] == ["register"]

    run = client.post(root + "/esi/runs", headers=headers, json={})
    assert run.status_code == 201, run.text
    body = run.json()
    assert body["scheme"] == "esi" and body["pack"]["id"] == "esi" and body["exceptions"] == [] and body["reconciled"] is True
    assert body["liabilities"][0]["due_total"] == "720"
    pf = client.post(root + "/pf/runs", headers=headers, json={})
    assert pf.status_code == 201 and pf.json()["scheme"] == "pf" and "NO_RETURN" in {e["code"] for e in pf.json()["exceptions"]}
    assert [r["id"] for r in client.get(root + "/esi/runs", headers=headers).json()] == [body["id"]]
    assert client.get(f"{root}/pf/runs/{body['id']}", headers=headers).status_code == 404
    assert client.get(root + "/pt/runs", headers=headers).status_code == 422
    tax = client.get(root + "/tax-schedule", headers=headers)
    assert tax.status_code == 200 and tax.json()["runs"] == {"pf": pf.json()["id"], "esi": body["id"]}
    assert [row["fund"] for row in tax.json()["totals"]] == ["Employees' State Insurance", "Provident Fund"]
    xlsx = client.get(root + "/tax-schedule?format=xlsx", headers=headers)
    assert xlsx.status_code == 200 and xlsx.headers["content-type"].startswith("application/vnd.openxmlformats")
    for kind in ("esi", "pf"):
        workpaper = client.post(f"/engagements/{engagement_id}/workpapers", headers=headers, json={"workpaper_type": f"{kind}_reconciliation"})
        assert workpaper.status_code == 201 and f"payroll_{kind}" in workpaper.text, workpaper.text

    assert client.delete(f"{root}/esi/sources/{upload.json()[0]['id']}", headers=headers).status_code == 204  # the shared register
    without = client.post(root + "/esi/runs", headers=headers, json={"as_of": "2027-04-30"})  # the contribution file is still there
    assert without.status_code == 201 and without.json()["summary"]["has_register"] is False and without.json()["exceptions"] == []
    with TestingSessionLocal() as db:
        actions = {row.action for row in db.query(AuditActivity).filter_by(engagement_id=engagement_id)}
    assert {"payroll.register.uploaded", "payroll.esi.return.uploaded", "payroll.esi.challan.uploaded", "payroll.esi.run.created", "payroll.esi.source.deleted"} <= actions


def _seed_payables(engagement_id):
    """PF Payable credited 6,400 for April (6,480 due), paid 6,480, closing 80 Cr; an ESIC Payable ledger with no entries."""
    with TestingSessionLocal() as db:
        engagement = db.get(Engagement, engagement_id)
        period = db.query(FinancialPeriod).filter_by(entity_id=engagement.entity_id, period_start=date(2026, 4, 1)).one()
        batch = ImportBatch(entity_id=engagement.entity_id, financial_period_id=period.id, source="tally", source_family="tally", original_filename="tally.xml", content_sha256="c" * 64,
                            status="ACTIVE", coverage_start=date(2026, 4, 1), coverage_end=date(2027, 3, 31))
        accounts = {
            "pf": LedgerAccount(entity_id=engagement.entity_id, name="PF Payable", group_name="Duties & Taxes"),
            "esi": LedgerAccount(entity_id=engagement.entity_id, name="ESIC Payable", group_name="Current Liabilities"),
            "salary": LedgerAccount(entity_id=engagement.entity_id, name="Salaries and PF Contribution", group_name="Indirect Expenses"),
            "bank": LedgerAccount(entity_id=engagement.entity_id, name="HDFC Bank", group_name="Bank Accounts"),
        }
        db.add_all([batch, *accounts.values()])
        db.flush()
        for number, (on, lines) in enumerate([
            (date(2026, 4, 30), [("salary", "6400", "debit"), ("pf", "-6400", "credit")]),
            (date(2026, 5, 20), [("pf", "6480", "debit"), ("bank", "-6480", "credit")]),
        ], 1):
            entry = JournalEntry(import_batch_id=batch.id, entity_id=engagement.entity_id, source_document_id=f"P-{number}", posting_date=on)
            db.add(entry)
            db.flush()
            for row, (key, amount, side) in enumerate(lines, 1):
                db.add(JournalLine(journal_entry_id=entry.id, ledger_account_id=accounts[key].id, source_row_number=row, amount=amount, side=side))
        db.add(TrialBalanceSnapshot(import_batch_id=batch.id, entity_id=engagement.entity_id, ledger_account_id=accounts["pf"].id, period_start=date(2026, 4, 1), period_end=date(2027, 3, 31),
                                    opening_balance=0, total_debits=6480, total_credits=6400, closing_balance=-80))
        db.commit()
        return {key: account.id for key, account in accounts.items()}


def test_books_tie_out_uses_named_or_mapped_payable_ledgers():
    headers = _register()
    engagement_id = _engagement(headers)
    ids = _seed_payables(engagement_id)
    root = f"/engagements/{engagement_id}/payroll"
    ledgers = client.get(root + "/ledgers", headers=headers).json()
    assert [(row["name"], row["role"], row["mapping_source"]) for row in ledgers] == [
        ("PF Payable", "pf_payable", "name"), ("ESIC Payable", "esi_payable", "name"), ("Salaries and PF Contribution", "salary", "name")]
    mapped = client.put(root + "/ledger-mappings", headers=headers, json={"ledger_account_id": ids["esi"], "role": "none", "rationale": "Closed ledger, not used"})
    assert mapped.status_code == 200 and mapped.json()["role"] == "none"
    assert {row["name"]: row["role"] for row in client.get(root + "/ledgers", headers=headers).json()}["ESIC Payable"] == "none"

    client.post(root + "/register", headers=headers, files={"files": ("register.csv", REGISTER, "text/csv")})
    client.post(root + "/pf/returns", headers=headers, files={"file": ("ecr.txt", ECR, "text/plain")}, data={"wage_month": "2026-04"})
    client.post(root + "/pf/challans", headers=headers, files={"files": ("challans.csv", CHALLANS, "text/csv")})
    run = client.post(root + "/pf/runs", headers=headers, json={})
    assert run.status_code == 201, run.text
    body = run.json()
    books = {e["code"]: e for e in body["exceptions"] if e["code"] in {"BOOKS_VS_RETURN", "YEAR_END_PAYABLE"}}
    assert (books["BOOKS_VS_RETURN"]["period"], books["BOOKS_VS_RETURN"]["amount"]) == ("2026-04", "80.00")
    assert books["YEAR_END_PAYABLE"]["amount"] == "80.00"
    tied = body["summary"]["books"]
    assert (tied["ledgers"], tied["basis"], tied["closing_payable"], tied["expected_payable"], tied["includes_charges"]) == (["PF Payable"], "vouchers", "80.00", "0", False)
    assert [(r["month"], r["salary"], r["credited"], r["paid"], r["challans"]) for r in tied["months"]] == [("2026-04", "6400.00", "6400.00", "0.00", "0"), ("2026-05", "0", "0.00", "6480.00", "6480.00")]
    assert "BOOKS_VS_CHALLANS" not in {e["code"] for e in body["exceptions"]}  # 6,480 of the 7,115 challan is contributions
    assert next(g for g in body["gates"] if g["key"] == "books")["status"] == "failed"
    esi = client.post(root + "/esi/runs", headers=headers, json={})
    assert esi.status_code == 201 and esi.json()["summary"]["books"] is None  # the ESIC ledger is mapped out
    assert "NO_PAYABLE_LEDGER" in {e["code"] for e in esi.json()["exceptions"]} and esi.json()["reconciled"] is False


def test_a_ledger_the_names_miss_can_be_found_and_mapped():
    headers = _register()
    engagement_id = _engagement(headers)
    ids = _seed_payables(engagement_id)
    root = f"/engagements/{engagement_id}/payroll"
    found = client.get(root + "/ledgers", headers=headers, params={"search": "hdfc"}).json()
    assert [(row["ledger_account_id"], row["role"], row["mapping_source"]) for row in found] == [(ids["bank"], "none", None)]
    assert client.get(root + "/ledgers", headers=headers, params={"search": "PF Payable"}).json() == []  # already on the list
    assert client.get(root + "/ledgers", headers=headers, params={"search": "%"}).json() == []  # not a wildcard
    assert client.get(root + "/ledgers", headers=_register(), params={"search": "hdfc"}).status_code == 404
    client.put(root + "/ledger-mappings", headers=headers, json={"ledger_account_id": ids["bank"], "role": "pf_payable", "rationale": "Carries the PF dues"})
    assert "HDFC Bank" in {row["name"] for row in client.get(root + "/ledgers", headers=headers).json() if row["role"] == "pf_payable"}


def test_same_ecr_loads_for_two_wage_months():
    headers = _register()
    engagement_id = _engagement(headers)
    base = f"/engagements/{engagement_id}/payroll/pf"
    april = client.post(base + "/returns", headers=headers, files={"file": ("ecr.txt", ECR, "text/plain")}, data={"wage_month": "2026-04"})
    may = client.post(base + "/returns", headers=headers, files={"file": ("ecr.txt", ECR, "text/plain")}, data={"wage_month": "2026-05"})
    again = client.post(base + "/returns", headers=headers, files={"file": ("ecr.txt", ECR, "text/plain")}, data={"wage_month": "2026-05"})
    assert (april.status_code, may.status_code, again.status_code) == (201, 201, 200), may.text
    assert april.json()[0]["id"] != may.json()[0]["id"] == again.json()[0]["id"]
    months = sorted(s["meta"]["wage_month"] for s in client.get(base + "/sources", headers=headers).json() if s["kind"] == "return")
    assert months == ["2026-04", "2026-05"]


def _pdf(root, headers, path, content, name="file.pdf", **data):
    field = "file" if path.endswith("returns") else "files"
    return client.post(root + path, headers=headers, files={field: (name, content, "application/pdf")}, data=data)


def test_portal_pdfs_run_without_a_register():
    headers = _register()
    engagement_id = _engagement(headers)
    root = f"/engagements/{engagement_id}/payroll"
    statement = ecr_statement_pdf([(U2, "RAVI", 20000, 15000, 1800)])
    wrong = _pdf(root, headers, "/pf/returns", statement, wage_month="2026-04")
    assert wrong.status_code == 422 and "is for 2026-05, not 2026-04" in wrong.text
    no_month = client.post(root + "/pf/returns", headers=headers, files={"file": ("ecr.txt", ECR, "text/plain")})
    assert no_month.status_code == 422 and "Set the wage month" in no_month.text
    loaded = _pdf(root, headers, "/pf/returns", statement)
    assert loaded.status_code == 201 and loaded.json()[0]["meta"] == {"wage_month": "2026-05"}, loaded.text
    assert _pdf(root, headers, "/pf/returns", statement).status_code == 200
    assert _pdf(root, headers, "/esi/challans", pf_receipt_pdf()).status_code == 422

    assert _pdf(root, headers, "/pf/challans", pf_provisional_pdf()).status_code == 201
    unpaid = client.post(root + "/pf/runs", headers=headers, json={}).json()
    assert [e["code"] for e in unpaid["exceptions"]] == ["NOT_DEPOSITED"]
    assert _pdf(root, headers, "/pf/challans", pf_receipt_pdf()).status_code == 201  # the same TRRN, now paid
    clash = _pdf(root, headers, "/pf/challans", pf_receipt_pdf(paid_on="16-JUN-2026"))
    assert clash.status_code == 409 and "challan 1000000000003 is already loaded" in clash.text
    paid = client.post(root + "/pf/runs", headers=headers, json={}).json()
    assert paid["exceptions"] == [] and paid["reconciled"] is True and paid["liabilities"][0]["paid_on"] == "2026-06-15"

    history = esi_history_pdf([("1100000001", "ASHA K", 31, 18000, 135, "-")])
    assert _pdf(root, headers, "/esi/returns", history).json()[0]["meta"] == {"wage_month": "2026-05"}
    assert _pdf(root, headers, "/esi/challans", esi_challan_pdf()).status_code == 201
    esi = client.post(root + "/esi/runs", headers=headers, json={}).json()
    assert esi["exceptions"] == [] and esi["liabilities"][0]["due_total"] == "720"


def test_payroll_is_built_from_the_imported_books():
    headers = _register()
    engagement_id = _engagement(headers)
    ids = _seed_payables(engagement_id)
    root = f"/engagements/{engagement_id}/payroll"
    run = client.post(root + "/pf/runs", headers=headers, json={})
    assert run.status_code == 201, run.text
    body = run.json()
    [april] = body["liabilities"]
    assert (april["month"], april["source"], april["due_total"], april["employee_share_estimated"]) == ("2026-04", "books", "6400.00", True)
    assert sorted(e["code"] for e in body["exceptions"]) == ["BOOKS_VS_CHALLANS", "NOT_DEPOSITED", "NO_RETURN", "YEAR_END_PAYABLE"]
    assert client.post(root + "/esi/runs", headers=headers, json={}).status_code == 422  # salaries are booked, but the ESIC ledger has no entries
    schedule = client.get(root + "/tax-schedule", headers=headers).json()
    assert any("no return is loaded for 2026-04" in note for note in schedule["notes"]), schedule["notes"]
    mapped = client.put(root + "/ledger-mappings", headers=headers, json={"ledger_account_id": ids["salary"], "role": "pf_expense", "rationale": "Only the employer contribution"})
    assert mapped.status_code == 200, mapped.text


def test_payroll_from_a_trial_balance_with_turnover():
    headers = _register()
    engagement_id = _engagement(headers)
    with TestingSessionLocal() as db:
        engagement = db.get(Engagement, engagement_id)
        period = db.query(FinancialPeriod).filter_by(entity_id=engagement.entity_id, period_start=date(2026, 4, 1)).one()
        batch = ImportBatch(entity_id=engagement.entity_id, financial_period_id=period.id, source="trial_balance", source_family="trial_balance", original_filename="tb.xlsx", content_sha256="e" * 64,
                            status="ACTIVE", coverage_start=date(2026, 4, 1), coverage_end=date(2027, 3, 31))
        db.add(batch)
        db.flush()
        for name, group, opening, debits, credits in (("EPF PAYABLE", "STATUTORY LIABILITY", -4000, 8175, 8350), ("PROVIDENT FUND", "STAFF COST", 0, 4750, 0), ("BASIC SALARY", "PAYROLL EXPENSES", 0, 40000, 0)):
            account = LedgerAccount(entity_id=engagement.entity_id, name=name, group_name=group)
            db.add(account)
            db.flush()
            db.add(TrialBalanceSnapshot(import_batch_id=batch.id, entity_id=engagement.entity_id, ledger_account_id=account.id, period_start=date(2026, 4, 1), period_end=date(2027, 3, 31),
                                        opening_balance=opening, total_debits=debits, total_credits=credits, closing_balance=opening + debits - credits))
        db.commit()
    run = client.post(f"/engagements/{engagement_id}/payroll/pf/runs", headers=headers, json={})
    assert run.status_code == 201, run.text
    body = run.json()
    assert [(e["code"], e["period"]) for e in body["exceptions"]] == [("NO_RETURN", "year"), ("BOOKS_VS_CHALLANS", "year")]
    total = body["summary"]["books"]["total"]
    assert (total["salary"], total["credited"], total["employee_share"], total["employer_share"], total["paid"]) == ("40000.00", "8350.00", "3600.00", "4750.00", "8175.00")
