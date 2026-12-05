from fastapi.testclient import TestClient

from app.main import app
from test_financials import _register, _setup

client = TestClient(app)


def test_free_text_heads_resolve_to_pack_lines_or_are_refused():
    headers = _register("manager")
    engagement_id, ids = _setup(headers)  # a company: Schedule III pack
    url = f"/engagements/{engagement_id}/analytics/mappings"
    body = {"ledger_account_id": ids["Rent"], "statement_section": "balance_sheet", "line_item": " Other expenses ", "review_state": "APPROVED"}

    saved = client.post(url, headers=headers, json=body)
    assert saved.status_code == 201, saved.text
    # The code and the statement come from the pack, not from what the form sent.
    assert (saved.json()["line_code"], saved.json()["line_item"], saved.json()["statement_section"]) == ("PL.EX.OEX", "Other expenses", "profit_loss")

    refused = client.post(url, headers=headers, json={**body, "line_item": "Sundry creditors"})
    assert refused.status_code == 422 and "Financial statements mapping tab" in refused.json()["detail"]

    patched = client.patch(f"{url}/{saved.json()['id']}", headers=headers, json={"line_item": "Employee benefits expense"})
    assert patched.status_code == 200 and patched.json()["line_code"] == "PL.EX.EMP"
    assert client.patch(f"{url}/{saved.json()['id']}", headers=headers, json={"line_item": "Made up"}).status_code == 422
    # Reviewing without touching the head leaves the code alone.
    assert client.patch(f"{url}/{saved.json()['id']}", headers=headers, json={"review_state": "REJECTED"}).json()["line_code"] == "PL.EX.EMP"
