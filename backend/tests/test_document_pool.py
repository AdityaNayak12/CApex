"""Documents added by hand after scrutiny: drafts, and items from the shared standard pool."""

from test_client_checklist import _firm, _requests, client


def test_documents_added_by_hand_can_wait_as_drafts_and_come_from_the_pool():
    headers, client_headers, engagement, _ = _firm()
    base = f"/engagements/{engagement}/evidence"
    draft = client.post(f"{base}/requests", headers=headers, json={"title": "Insurance policy", "draft": True}).json()
    assert draft["published_at"] is None and _requests(engagement, client_headers) == {}

    pool = {item["code"]: item for item in client.get(f"{base}/pool", headers=headers).json()}
    assert not pool["gst_returns"]["on_list"]  # offered even though the entity has no GSTIN
    added = client.post(f"{base}/requests", headers=headers, json={"title": "x", "pool_code": "gst_returns", "draft": True})
    assert added.status_code == 201 and added.json()["checklist_key"] == "std:gst_returns" and added.json()["title"] == "GST registrations and returns"
    assert client.get(f"{base}/pool", headers=headers).json()[[i["code"] for i in pool.values()].index("gst_returns")]["on_list"]
    assert client.post(f"{base}/requests", headers=headers, json={"title": "x", "pool_code": "gst_returns"}).status_code == 409
    assert client.post(f"{base}/requests", headers=headers, json={"title": "x", "pool_code": "nope"}).status_code == 404

    # Removed, then added again: the same request comes back, so the list never holds it twice.
    gst_returns = added.json()["id"]
    client.post(f"{base}/requests/{gst_returns}/transition", headers=headers, json={"status": "not_applicable", "note": "Removed from the documents required list"})
    again = client.post(f"{base}/requests", headers=headers, json={"title": "x", "pool_code": "gst_returns"}).json()
    assert again["id"] == gst_returns and again["status"] == "requested"
    assert client.get(f"{base}/pool", headers=client_headers).status_code == 403
