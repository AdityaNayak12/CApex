import io
import uuid
from decimal import Decimal
from types import SimpleNamespace

from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import select

from app.audit.checklist import build_checklist, checklist_items
from app.audit.evidence import EvidenceRequest
from app.audit.planning import Engagement, EngagementMember
from app.auth.security import create_access_token, hash_password
from app.db.models import User
from app.main import app
from conftest import TestingSessionLocal, sign_up

client = TestClient(app)
PASSWORD = "Password123!"


def _ledger(name, group, closing=0, debits=0, credits=0, tax_details=None):
    account = SimpleNamespace(name=name, group_name=group, group_path=None, tax_details=tax_details)
    return SimpleNamespace(ledger_account=account, closing_balance=Decimal(closing), total_debits=Decimal(debits), total_credits=Decimal(credits))


def _entity(**kwargs):
    return SimpleNamespace(gstin=kwargs.get("gstin"), constitution=kwargs.get("constitution"))


def test_standard_items_follow_the_entity_and_its_ledgers():
    bare = {item.key for item in checklist_items(_entity(), [], None)}
    assert "std:form_26as" in bare and "std:prior_year_itr" in bare
    assert {"std:bank_statements", "std:balance_confirmations"} <= bare
    assert not bare & {"std:gst_returns", "std:tds_returns", "std:pf_esi", "std:loans", "std:partnership_deed", "std:stock", "std:msme"}

    snapshots = [_ledger("TDS Payable", "Duties & Taxes", -500), _ledger("Closing Stock", "Stock-in-hand", 900), _ledger("Acme", "Sundry Creditors", -10), _ledger("SBI Term Loan", "Secured Loans", -100), _ledger("ESIC Payable", "Duties & Taxes", -40)]
    keys = {item.key for item in checklist_items(_entity(gstin="27AAAAA0000A1Z5", constitution="Partnership"), snapshots, None)}
    assert {"std:gst_returns", "std:tds_returns", "std:pf_esi", "std:loans", "std:partnership_deed", "std:stock", "std:msme"} <= keys
    assert "std:company_records" not in keys


def test_ledger_items_cover_banks_loans_additions_and_material_parties():
    snapshots = [
        _ledger("HDFC Current", "Bank Accounts", 1000, 5000, 4000),
        _ledger("Dormant Bank", "Bank Accounts"),  # no balance, no movement: nothing to ask
        _ledger("SBI Term Loan", "Secured Loans", -50000),
        _ledger("Loan from Director", "Unsecured Loans", -20000),
        _ledger("Plant", "Fixed Assets", 80000, 30000),
        _ledger("Furniture", "Fixed Assets", 10000),  # no additions this year
        _ledger("Office Rent", "Indirect Expenses", 12000, 12000),
        _ledger("Big Debtor", "Sundry Debtors", 9000),
        _ledger("Small Debtor", "Sundry Debtors", 100),  # below materiality
    ]
    items = {item.key: item for item in checklist_items(_entity(), snapshots, Decimal("1000"))}
    ledger = sorted(key for key in items if key.startswith("ledger:"))
    assert ledger == [
        "ledger:asset:Plant", "ledger:bank:HDFC Current", "ledger:debtor:Big Debtor",
        "ledger:loan:Loan from Director", "ledger:loan:SBI Term Loan", "ledger:rent:Office Rent",
    ]
    assert "Lender's PAN" in items["ledger:loan:Loan from Director"].description
    assert "Sanction letter" in items["ledger:loan:SBI Term Loan"].description
    assert "₹1,000.00 Dr" in items["ledger:bank:HDFC Current"].description


def test_balance_confirmations_are_capped_to_the_largest_parties():
    snapshots = [_ledger(f"Creditor {n:02d}", "Sundry Creditors", -(n + 1) * 1000) for n in range(30)]
    keys = [item.key for item in checklist_items(_entity(), snapshots, None) if item.key.startswith("ledger:creditor:")]
    assert len(keys) == 20 and keys[0] == "ledger:creditor:Creditor 29"


def _firm():
    response = sign_up(client, {"organization_name": f"Checklist Firm {uuid.uuid4().hex}", "email": f"{uuid.uuid4().hex[:8]}@example.com", "password": PASSWORD})
    assert response.status_code == 200, response.text
    headers = {"Authorization": f"Bearer {response.json()['access_token']}"}
    entity = client.post("/entities", headers=headers, json={"name": f"Client {uuid.uuid4().hex[:6]}", "materiality_threshold": "1000.00"}).json()["id"]
    engagement = client.post("/engagements", headers=headers, json={"entity_id": entity, "name": "FY25", "period_start": "2025-04-01", "period_end": "2026-03-31"}).json()["id"]
    with TestingSessionLocal() as db:
        actor = db.scalar(select(User).where(User.email == response.json()["email"]))
        member = User(organization_id=actor.organization_id, email=f"{uuid.uuid4().hex[:8]}@example.com", hashed_password=hash_password(PASSWORD), role="client")
        db.add(member)
        db.flush()
        db.add(EngagementMember(engagement_id=engagement, user_id=member.id, role="client"))
        db.commit()
        client_headers = {"Authorization": f"Bearer {create_access_token(member.id, actor.organization_id)}"}
        return headers, client_headers, engagement, actor.id


def _build(engagement_id, actor_id, snapshots):
    with TestingSessionLocal() as db:
        engagement = db.get(Engagement, engagement_id)
        result = build_checklist(db, engagement, db.get(User, actor_id), checklist_items(_entity(), snapshots, None))
        db.commit()
        return result


def _requests(engagement, headers):
    return {r["checklist_key"]: r for r in client.get(f"/engagements/{engagement}/evidence/requests", headers=headers).json()}


def test_drafts_are_hidden_from_the_client_until_sent_and_not_to_be_received_needs_a_reason():
    headers, client_headers, engagement, actor = _firm()
    assert _build(engagement, actor, [_ledger("HDFC", "Bank Accounts", 10)])["created"] > 0
    drafts = _requests(engagement, headers)
    assert drafts["ledger:bank:HDFC"]["source"] == "Ledger" and drafts["std:form_26as"]["source"] == "Standard"
    assert _requests(engagement, client_headers) == {}
    hidden = drafts["std:prior_year_fs"]["id"]
    assert client.get(f"/engagements/{engagement}/evidence/requests/{hidden}", headers=client_headers).status_code == 404
    assert client.post(f"/engagements/{engagement}/evidence/requests/{hidden}/upload", headers=client_headers,
                       files={"file": ("fs.pdf", b"%PDF-1.4\n%%EOF\n", "application/pdf")}).status_code == 404

    na = drafts["std:related_parties"]["id"]
    url = f"/engagements/{engagement}/evidence/requests/{na}/transition"
    assert client.post(url, headers=headers, json={"status": "not_applicable"}).status_code == 422
    assert client.post(url, headers=client_headers, json={"status": "not_applicable", "note": "none"}).status_code == 404  # client cannot see the draft
    marked = client.post(url, headers=headers, json={"status": "not_applicable", "note": "No related parties"}).json()
    assert marked["status"] == "not_applicable" and marked["na_reason"] == "No related parties"

    sent = client.post(f"/engagements/{engagement}/evidence/requests/send", headers=headers, json={}).json()
    assert na not in {r["id"] for r in sent} and len(sent) == len(drafts) - 1
    visible = _requests(engagement, client_headers)
    assert "std:related_parties" not in visible and visible["ledger:bank:HDFC"]["published_at"]
    # One notification for the batch; nothing about the drafts or the not-to-be-received decision.
    assert [n["action"] for n in client.get("/notifications", headers=client_headers).json()["items"]] == ["evidence.requests_sent"]

    reopened = client.post(url, headers=headers, json={"status": "requested"}).json()
    assert reopened["status"] == "requested" and reopened["na_reason"] is None


def test_rebuild_skips_known_items_and_drops_only_untouched_drafts():
    headers, _, engagement, actor = _firm()
    _build(engagement, actor, [_ledger("HDFC", "Bank Accounts", 10), _ledger("ICICI", "Bank Accounts", 10)])
    first = _requests(engagement, headers)
    client.post(f"/engagements/{engagement}/evidence/requests/send", headers=headers, json={"request_ids": [first["ledger:bank:ICICI"]["id"]]})

    result = _build(engagement, actor, [])  # both bank ledgers gone
    after = _requests(engagement, headers)
    assert result == {"created": 0, "removed": 1}
    assert "ledger:bank:HDFC" not in after  # an unsent, untouched draft goes
    assert after["ledger:bank:ICICI"]["id"] == first["ledger:bank:ICICI"]["id"]  # the client has seen this one: it stays
    assert after["std:form_26as"]["id"] == first["std:form_26as"]["id"]


def test_checklist_exports_as_a_spreadsheet():
    headers, client_headers, engagement, actor = _firm()
    _build(engagement, actor, [_ledger("HDFC", "Bank Accounts", 10)])
    response = client.get(f"/engagements/{engagement}/evidence/checklist.xlsx", headers=headers)
    assert response.status_code == 200
    sheet = load_workbook(io.BytesIO(response.content)).active
    rows = [row for row in sheet.iter_rows(min_row=5, values_only=True)]
    assert rows[0][1] == "Standard" and rows[-1][1] == "Ledger" and rows[-1][4] == "Yet to be received"
    assert client.get(f"/engagements/{engagement}/evidence/checklist.xlsx", headers=client_headers).status_code == 403


def test_requests_raised_by_hand_reach_the_client_at_once():
    headers, client_headers, engagement, _ = _firm()
    made = client.post(f"/engagements/{engagement}/evidence/requests", headers=headers, json={"title": "Insurance policy"}).json()
    assert made["source"] == "Other" and made["published_at"]
    with TestingSessionLocal() as db:
        assert db.get(EvidenceRequest, made["id"]).published_at is not None
    assert [r["title"] for r in client.get(f"/engagements/{engagement}/evidence/requests", headers=client_headers).json()] == ["Insurance policy"]
