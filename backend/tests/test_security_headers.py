from fastapi.testclient import TestClient

from app.main import api_docs_urls, app

client = TestClient(app)


def test_api_responses_carry_security_headers():
    res = client.get("/health")
    assert res.headers["X-Content-Type-Options"] == "nosniff"
    assert res.headers["X-Frame-Options"] == "DENY"
    assert res.headers["Referrer-Policy"] == "no-referrer"
    assert "Strict-Transport-Security" not in res.headers


def test_hsts_only_over_https():
    res = TestClient(app, base_url="https://testserver").get("/health")
    assert res.headers["Strict-Transport-Security"].startswith("max-age=31536000")


def test_error_responses_carry_headers_too():
    assert client.get("/engagements").headers["X-Frame-Options"] == "DENY"


def test_unknown_host_is_rejected():
    assert TestClient(app, base_url="http://evil.example.com").get("/health").status_code == 400


def test_api_docs_off_by_default(monkeypatch):
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(path).status_code == 404
    monkeypatch.setenv("ENABLE_API_DOCS", "1")
    assert api_docs_urls() == {}
