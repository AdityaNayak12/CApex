"""AIS category-to-ledger mapping and counterparty resolution (AIS M2)."""

import uuid
from decimal import Decimal

from fastapi.testclient import TestClient

from ais_fixtures import PAGES, PAN, make_pdf
from app.ais import parties
from app.audit.planning import Engagement
from app.db.models import AuditActivity, LedgerAccount
from app.main import app
from conftest import TestingSessionLocal

client = TestClient(app)
PASSWORD = PAN.lower() + "01042001"
DELTA, BETA = "PAN:AABCD3333D", "TAN:LKNB12345C"


def _ledger(id, name, group, **tax):
    return {"id": id, "name": name, "group_name": group, "group_path": None, "tax_details": tax}


# --- pure rules ---------------------------------------------------------------------------------


def test_category_suggestions_follow_group_and_name_rules():
    ledgers = [
        _ledger(1, "Interest on FD", "Indirect Incomes"),
        _ledger(2, "Dividend Income", "Indirect Incomes"),
        _ledger(3, "Commission Received", "Indirect Incomes"),
        _ledger(4, "Interest Paid", "Indirect Expenses"),
    ]
    assert parties.suggest_ledgers("INTEREST", ledgers) == [1]
    assert parties.suggest_ledgers("DIVIDEND_SFT", ledgers) == [2]
    assert parties.suggest_ledgers("RECEIPT_TDS", ledgers) == [3]  # interest and dividend ledgers are excluded
    assert parties.suggest_ledgers("FOREIGN_REMIT", ledgers) == []
    assert parties.category_spec("NO-SUCH")["label"] == parties.category_spec("UNMAPPED")["label"]


def test_counterparties_group_active_party_rows_only():
    rows = [
        {"status": "Active", "category": "RECEIPT_TDS", "source_tan": "LKNB12345C", "source_pan": None, "source_name": "Beta", "reported_value": "100", "modified_value": None},
        {"status": "Active", "category": "RECEIPT_TDS", "source_tan": "LKNB12345C", "source_pan": None, "source_name": "Beta", "reported_value": "50", "modified_value": "40"},
        {"status": "Inactive", "category": "RECEIPT_TDS", "source_tan": "LKNB12345C", "source_pan": None, "source_name": "Beta", "reported_value": "999", "modified_value": None},
        {"status": "Active", "category": "INTEREST", "source_tan": "MUMA11111A", "source_pan": None, "source_name": "Bank", "reported_value": "7", "modified_value": None},
    ]
    assert parties.counterparties(rows) == {BETA: {"name": "Beta", "categories": ["RECEIPT_TDS"], "rows": 2, "amount": Decimal("140")}}
    assert len(parties.counterparty_id(BETA)) == 16 and "LKNB" not in parties.counterparty_id(BETA)


def test_resolution_order():
    ledgers = [
        _ledger(1, "Delta India", "Sundry Creditors", gstin="19AABCD3333D1Z3"),
        _ledger(2, "Delta Direct", "Sundry Creditors", pan="AABCD3333D"),
        _ledger(3, "BETA (OPC) FINCARE PRIVATE LIMITED", "Sundry Debtors"),
        _ledger(4, "Beta Fincare Commission", "Indirect Incomes"),  # not a party ledger
    ]
    assert parties.resolve(DELTA, "Delta", ledgers, {}) == {"ledger_id": 2, "method": "pan", "confirmed": True, "candidates": []}
    assert parties.resolve(DELTA, "Delta", ledgers[:1], {})["method"] == "gstin"
    twins = [ledgers[1], {**ledgers[1], "id": 9}]
    assert parties.resolve(DELTA, "Delta", twins, {}) == {"ledger_id": None, "method": None, "confirmed": False, "candidates": [{"ledger_id": 2, "score": None}, {"ledger_id": 9, "score": None}]}
    by_name = parties.resolve(BETA, "BETA (OPC) FINCARE PRIVATE LIMITED", ledgers, {})
    assert (by_name["ledger_id"], by_name["method"], by_name["confirmed"]) == (3, "name", False)
    assert 4 not in [c["ledger_id"] for c in by_name["candidates"]]
    assert parties.resolve(BETA, "anything", ledgers, {BETA: {"ledger_id": None, "method": "manual"}}) == {"ledger_id": None, "method": "manual", "confirmed": True, "candidates": []}


# --- API ----------------------------------------------------------------------------------------


def _engagement_with_ais():
    response = client.post("/auth/register", json={"organization_name": f"Firm {uuid.uuid4().hex}", "email": f"{uuid.uuid4().hex}@example.com", "password": "Password123!"})
    headers = {"Authorization": f"Bearer {response.json()['access_token']}"}
    entity = client.post("/entities", headers=headers, json={"name": "AIS Client", "materiality_threshold": "1000.00", "pan": PAN}).json()
    engagement_id = client.post("/engagements", headers=headers, json={"entity_id": entity["id"], "name": "FY26", "period_start": "2025-04-01", "period_end": "2026-03-31"}).json()["id"]
    assert client.get(f"/engagements/{engagement_id}/ais/mappings", headers=headers).status_code == 404
    upload = client.post(f"/engagements/{engagement_id}/ais/sources", headers=headers, files={"file": ("ais.pdf", make_pdf(PAGES, password=PASSWORD), "application/pdf")}, data={"password": PASSWORD})
    assert upload.status_code == 201, upload.text
    with TestingSessionLocal() as db:
        entity_id = db.get(Engagement, engagement_id).entity_id
        ledgers = {
            "interest": LedgerAccount(entity_id=entity_id, name="Interest on FD", group_name="Indirect Incomes"),
            "commission": LedgerAccount(entity_id=entity_id, name="Commission Received", group_name="Indirect Incomes"),
            "delta": LedgerAccount(entity_id=entity_id, name="Delta India", group_name="Sundry Creditors", tax_details={"gstin": "19AABCD3333D1Z3"}),
            "beta": LedgerAccount(entity_id=entity_id, name="BETA (OPC) FINCARE PRIVATE LIMITED", group_name="Sundry Debtors"),
        }
        db.add_all(ledgers.values())
        db.commit()
        ids = {key: ledger.id for key, ledger in ledgers.items()}
    return headers, engagement_id, ids


def test_mappings_are_suggested_then_confirmed_and_logged():
    headers, engagement_id, ids = _engagement_with_ais()
    body = client.get(f"/engagements/{engagement_id}/ais/mappings", headers=headers).json()
    categories = {c["category"]: c for c in body["categories"]}
    assert (categories["INTEREST_SFT"]["status"], categories["INTEREST_SFT"]["ledger_account_ids"]) == ("suggested", [ids["interest"]])
    assert (categories["RECEIPT_TDS"]["ledger_account_ids"], categories["RECEIPT_TDS"]["ais_amount"]) == ([ids["commission"]], "1334567.00")
    assert (categories["GST_TURNOVER"]["status"], categories["GST_TURNOVER"]["ledger_account_ids"]) == ("info_only", [])
    assert {l["id"] for l in body["ledgers"]} == set(ids.values())

    put = client.put(f"/engagements/{engagement_id}/ais/mappings", headers=headers, json={"rationale": "Checked against the trial balance", "mappings": [
        {"category": "INTEREST_SFT", "ledger_account_ids": [ids["interest"]]},
        {"category": "DIVIDEND", "ledger_account_ids": []},
    ]})
    assert put.status_code == 200, put.text
    categories = {c["category"]: c for c in put.json()["categories"]}
    assert (categories["INTEREST_SFT"]["status"], categories["DIVIDEND"]["status"], categories["DIVIDEND"]["ledger_account_ids"]) == ("confirmed", "confirmed", [])
    assert categories["DIVIDEND"]["rationale"] == "Checked against the trial balance"
    with TestingSessionLocal() as db:
        actions = [a.action for a in db.query(AuditActivity).filter_by(engagement_id=engagement_id)]
    assert actions.count("ais.category_mapping.confirmed") == 2


def test_mapping_rejects_unknown_category_or_foreign_ledger():
    headers, engagement_id, ids = _engagement_with_ais()
    _, other_engagement, other_ids = _engagement_with_ais()
    for mappings, code in (
        ([{"category": "GST_TURNOVER", "ledger_account_ids": []}], 422),
        ([{"category": "BOGUS", "ledger_account_ids": []}], 422),
        ([{"category": "INTEREST", "ledger_account_ids": [other_ids["interest"]]}], 404),
    ):
        response = client.put(f"/engagements/{engagement_id}/ais/mappings", headers=headers, json={"rationale": "test", "mappings": mappings})
        assert response.status_code == code, response.text


def test_party_links_resolve_mask_and_confirm():
    headers, engagement_id, ids = _engagement_with_ais()
    response = client.get(f"/engagements/{engagement_id}/ais/party-links", headers=headers)
    assert response.status_code == 200
    assert "AABCD3333D" not in response.text  # PANs only travel masked
    parties_by_name = {c["name"]: c for c in response.json()["counterparties"]}
    delta, beta = parties_by_name["DELTA (INDIA) LIMITED"], parties_by_name["BETA (OPC) FINCARE PRIVATE LIMITED"]
    assert (delta["id_masked"], delta["ledger_id"], delta["method"], delta["confirmed"], delta["ledger_name"]) == ("AABCD****D", ids["delta"], "gstin", True, "Delta India")
    assert (beta["id_type"], beta["id_masked"], beta["ledger_id"], beta["method"], beta["confirmed"]) == ("TAN", "LKNB12345C", ids["beta"], "name", False)
    assert beta["candidates"][0] == {"ledger_id": ids["beta"], "score": 1.0, "name": "BETA (OPC) FINCARE PRIVATE LIMITED"}

    put = client.put(f"/engagements/{engagement_id}/ais/party-links", headers=headers, json={"rationale": "Same party per agreement", "links": [{"counterparty_id": beta["counterparty_id"], "ledger_account_id": ids["beta"]}]})
    assert put.status_code == 200, put.text
    beta = {c["name"]: c for c in put.json()["counterparties"]}["BETA (OPC) FINCARE PRIVATE LIMITED"]
    assert (beta["method"], beta["confirmed"]) == ("manual", True)
    # Confirmed as "no ledger in the books" is a confirmed answer too.
    put = client.put(f"/engagements/{engagement_id}/ais/party-links", headers=headers, json={"rationale": "Not our customer", "links": [{"counterparty_id": beta["counterparty_id"], "ledger_account_id": None}]})
    beta = {c["name"]: c for c in put.json()["counterparties"]}["BETA (OPC) FINCARE PRIVATE LIMITED"]
    assert (beta["ledger_id"], beta["confirmed"]) == (None, True)
    with TestingSessionLocal() as db:
        assert [a.action for a in db.query(AuditActivity).filter_by(engagement_id=engagement_id, action="ais.party_link.confirmed")] == ["ais.party_link.confirmed"] * 2

    missing = client.put(f"/engagements/{engagement_id}/ais/party-links", headers=headers, json={"rationale": "test", "links": [{"counterparty_id": "0" * 16, "ledger_account_id": None}]})
    assert missing.status_code == 404


def test_ais_mappings_migration_upgrade_and_downgrade(tmp_path):
    from sqlalchemy import create_engine, inspect
    from test_connector_tokens import _alembic

    db_path = tmp_path / "m.db"
    assert _alembic(db_path, "upgrade", "head").returncode == 0
    assert {"ais_category_mappings", "ais_party_links"} <= set(inspect(create_engine(f"sqlite:///{db_path}")).get_table_names())
    assert _alembic(db_path, "downgrade", "20261207_ais_sources").returncode == 0
    assert not {"ais_category_mappings", "ais_party_links"} & set(inspect(create_engine(f"sqlite:///{db_path}")).get_table_names())
