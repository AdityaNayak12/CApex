"""Where document requests go: the firm's official email and the client's contact details."""

from test_client_checklist import _firm, client


def test_firm_email_and_client_contact_for_document_requests():
    headers, client_headers, engagement, _ = _firm()
    assert client.get("/org/settings", headers=headers).json()["email"] is None
    saved = client.patch("/org/settings", headers=headers, json={"email": " Audit@Firm.example "})
    assert saved.status_code == 200 and saved.json()["email"] == "audit@firm.example"
    assert client.patch("/org/settings", headers=headers, json={"email": "not-an-email"}).status_code == 422
    assert client.get("/org/settings", headers=client_headers).status_code == 403

    entity = client.get(f"/engagements/{engagement}", headers=headers).json()["entity_id"]
    updated = client.patch(f"/entities/{entity}", headers=headers, json={"contact_name": " Ravi ", "contact_email": "Ravi@Client.example", "contact_phone": "98200 12345"}).json()
    assert (updated["contact_name"], updated["contact_email"], updated["contact_phone"]) == ("Ravi", "ravi@client.example", "+919820012345")
    assert client.patch(f"/entities/{entity}", headers=headers, json={"contact_phone": "+44 20 7946 0958"}).json()["contact_phone"] == "+442079460958"
    assert client.patch(f"/entities/{entity}", headers=headers, json={"contact_phone": "12345"}).status_code == 422
    assert client.patch(f"/entities/{entity}", headers=headers, json={"contact_email": "nope"}).status_code == 422
    assert client.patch(f"/entities/{entity}", headers=headers, json={"contact_phone": None}).json()["contact_phone"] is None
