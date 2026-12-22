import uuid
from datetime import date

from fastapi.testclient import TestClient

from app.audit.evidence import EvidenceRequest
from app.audit.planning import Engagement
from app.db.models import AuditActivity, AuditException, FinancialPeriod, ImportBatch, JournalEntry, JournalLine, LedgerAccount, TrialBalanceSnapshot
from app.main import app
from conftest import TestingSessionLocal, sign_up
from payroll_fixtures import challans_csv, ecr_text, esi_return_csv, register_csv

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

    assert client.post(base + "/runs", headers=headers, json={}).status_code == 422  # no register yet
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
    assert client.post(root + "/esi/runs", headers=headers, json={"as_of": "2027-04-30"}).status_code == 422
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
    assert [(row["name"], row["role"], row["mapping_source"]) for row in ledgers] == [("PF Payable", "pf_payable", "name"), ("ESIC Payable", "esi_payable", "name")]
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
    assert body["summary"]["books"] == {"ledgers": ["PF Payable"], "closing_payable": "80.00", "expected_payable": "0", "includes_charges": False}
    assert next(g for g in body["gates"] if g["key"] == "books")["status"] == "failed"
    esi = client.post(root + "/esi/runs", headers=headers, json={})
    assert esi.status_code == 201 and esi.json()["summary"]["books"] is None  # the ESIC ledger is mapped out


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
