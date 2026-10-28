import gzip
import hashlib
import json
import socket

import pytest

from tally_connector import __version__
from tally_connector.api import (ApiClient, ApiError, AuthError, PermanentApiError, TransientApiError, retry)


def _gz(tmp_path, xml=b"<ENVELOPE>data</ENVELOPE>"):
    path = tmp_path / "x.xml.gz"
    path.write_bytes(gzip.compress(xml))
    return str(path), hashlib.sha256(xml).hexdigest()


def _meta(key):
    return {"company_guid": "g1", "company_name": "Co", "report_type": "ledger_vouchers",
            "period_start": "2025-04-01", "period_end": "2026-03-31",
            "connector_version": __version__, "idempotency_key": key}


def _client(fake_api, token=None, **kw):
    return ApiClient(fake_api.url, token or fake_api.token, 5, **kw)


def test_exception_hierarchy():
    assert issubclass(AuthError, ApiError) and issubclass(PermanentApiError, ApiError)
    assert issubclass(TransientApiError, ApiError)
    assert TransientApiError(503, "x", "m", retry_after=3).retry_after == 3


def test_whoami_entities_and_headers(fake_api):
    client = _client(fake_api)
    assert client.whoami()["organization_name"] == "Test Firm"
    assert client.entities()[0]["id"] == 1
    sent = fake_api.requests[0]
    assert sent["authorization"] == "Bearer " + fake_api.token
    assert sent["user_agent"] == "TallyConnector/" + __version__
    assert fake_api.token not in repr(client)


def test_bind_company(fake_api):
    row = _client(fake_api).bind_company(1, "guid-1", "Synthetic Traders LLP")
    assert row["tally_company_guid"] == "guid-1"
    assert fake_api.requests[-1]["json"] == {"company_guid": "guid-1", "company_name": "Synthetic Traders LLP"}
    assert fake_api.requests[-1]["query"] == ""
    _client(fake_api).bind_company(1, "guid-2", "Other", rebind=True)
    assert fake_api.requests[-1]["query"] == "rebind=true"


def test_bind_conflict_is_permanent_with_server_code(fake_api):
    client = _client(fake_api)
    client.bind_company(1, "guid-1", "A")
    with pytest.raises(PermanentApiError) as info:
        client.bind_company(1, "guid-2", "B")
    assert info.value.status == 409 and info.value.code == "entity_bound_to_other_company"
    assert "another company" in info.value.message


def test_401_is_auth_error_with_server_message(fake_api):
    with pytest.raises(AuthError) as info:
        _client(fake_api, token="tcn_" + "z" * 43).whoami()
    assert info.value.status == 401 and info.value.code == "token_invalid"
    assert "Pair the connector again" in info.value.message


@pytest.mark.parametrize("code", ["token_owner_invalid", "scope_missing"])
def test_403_token_codes_are_auth_errors(fake_api, tmp_path, code):
    fake_api.script.append(("status", 403, {"detail": {"code": code, "message": "no"}}))
    path, key = _gz(tmp_path)
    with pytest.raises(AuthError):
        _client(fake_api).upload(path, _meta(key))


def test_multipart_body_parses_on_server_and_streams(fake_api, tmp_path):
    xml = b"<ENVELOPE>" + b"v" * 300000 + b"</ENVELOPE>"
    path, key = _gz(tmp_path, xml)
    reply = _client(fake_api).upload(path, _meta(key))
    assert reply == {"import_batch_id": 1, "entity_id": 1, "idempotent_replay": False,
                     "ledgers": 5, "vouchers": 7, "message": "ok"}
    sent = fake_api.uploads()[0]
    assert sent["content_type"].startswith("multipart/form-data; boundary=")
    assert sent["content_length"] == sent["body_length"]
    assert json.loads(sent["fields"]["metadata"]["data"])["idempotency_key"] == key
    assert sent["fields"]["file"]["filename"] == key + ".xml.gz"
    assert sent["fields"]["file"]["content_type"] == "application/gzip"
    assert gzip.decompress(sent["fields"]["file"]["data"]) == xml


def test_upload_replay_by_key(fake_api, tmp_path):
    path, key = _gz(tmp_path)
    client = _client(fake_api)
    assert client.upload(path, _meta(key))["idempotent_replay"] is False
    assert client.upload(path, _meta(key))["idempotent_replay"] is True
    assert len(fake_api.batches) == 1


def test_422_is_permanent_with_code_and_not_retried_by_client(fake_api, tmp_path):
    fake_api.script.append(("status", 422, {"detail": {"code": "company_not_mapped", "message": "Map it."}}))
    path, key = _gz(tmp_path)
    with pytest.raises(PermanentApiError) as info:
        _client(fake_api).upload(path, _meta(key))
    assert (info.value.status, info.value.code, info.value.message) == (422, "company_not_mapped", "Map it.")


def test_plain_string_detail_is_used_as_message(fake_api, tmp_path):
    fake_api.script.append(("status", 404, {"detail": "Entity not found."}))
    path, key = _gz(tmp_path)
    with pytest.raises(PermanentApiError) as info:
        _client(fake_api).upload(path, _meta(key))
    assert info.value.code == "http_404" and info.value.message == "Entity not found."


def test_5xx_and_429_are_transient_with_retry_after(fake_api, tmp_path):
    path, key = _gz(tmp_path)
    fake_api.script.append(("status", 503, {"detail": "down"}))
    with pytest.raises(TransientApiError) as info:
        _client(fake_api).upload(path, _meta(key))
    assert info.value.status == 503 and info.value.retry_after is None
    fake_api.script.append(("status", 429, {"detail": {"code": "rate_limited", "message": "slow"}}, {"Retry-After": "7"}))
    with pytest.raises(TransientApiError) as info:
        _client(fake_api).upload(path, _meta(key))
    assert info.value.code == "rate_limited" and info.value.retry_after == 7.0


def test_socket_closed_mid_request_is_transient(fake_api, tmp_path):
    fake_api.script.append(("drop_before",))
    path, key = _gz(tmp_path)
    with pytest.raises(TransientApiError) as info:
        _client(fake_api).upload(path, _meta(key))
    assert info.value.code == "network_error"
    assert fake_api.batches == {}


def test_connection_refused_is_transient():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    with pytest.raises(TransientApiError) as info:
        ApiClient("http://127.0.0.1:{}".format(port), "tcn_x", 2).whoami()
    assert info.value.code == "network_error"


# --- retry ---

class _Boom:
    def __init__(self, failures, exc):
        self.failures, self.exc, self.calls = failures, exc, 0

    def __call__(self):
        self.calls += 1
        if self.calls <= self.failures:
            raise self.exc
        return "ok"


def test_retry_schedule_uses_full_jitter_and_cap():
    sleeps = []
    fn = _Boom(5, TransientApiError(503, "x", "m"))
    assert retry(fn, 6, base=1.0, cap=10.0, sleep=sleeps.append, rand=lambda: 0.5) == "ok"
    assert sleeps == [0.5 * 1, 0.5 * 2, 0.5 * 4, 0.5 * 8, 0.5 * 10]
    assert fn.calls == 6


def test_retry_gives_up_after_max_retries():
    sleeps = []
    fn = _Boom(99, TransientApiError(503, "x", "m"))
    with pytest.raises(TransientApiError):
        retry(fn, 2, sleep=sleeps.append, rand=lambda: 1.0)
    assert fn.calls == 3 and sleeps == [1.0, 2.0]


def test_retry_honours_retry_after_over_jitter():
    sleeps = []
    fn = _Boom(1, TransientApiError(429, "rate_limited", "m", retry_after=7))
    assert retry(fn, 3, sleep=sleeps.append, rand=lambda: 0.99) == "ok"
    assert sleeps == [7]


@pytest.mark.parametrize("exc", [PermanentApiError(422, "c", "m"), AuthError(401, "c", "m"), ValueError("x")])
def test_retry_never_retries_other_errors(exc):
    sleeps = []
    fn = _Boom(5, exc)
    with pytest.raises(type(exc)):
        retry(fn, 5, sleep=sleeps.append)
    assert fn.calls == 1 and sleeps == []


# --- retry: cancellation ---

def test_retry_stops_without_sleeping_when_should_stop_already_set():
    sleeps = []
    fn = _Boom(99, TransientApiError(503, "x", "m"))
    with pytest.raises(TransientApiError):
        retry(fn, 5, sleep=sleeps.append, should_stop=lambda: True)
    assert fn.calls == 1 and sleeps == []


def test_retry_stops_after_sleep_when_should_stop_set_during_backoff():
    stop = []
    sleeps = []

    def sleep(delay):
        sleeps.append(delay)
        stop.append(True)  # e.g. Cancel pressed while waiting

    fn = _Boom(99, TransientApiError(503, "x", "m"))
    with pytest.raises(TransientApiError):
        retry(fn, 5, sleep=sleep, rand=lambda: 1.0, should_stop=lambda: bool(stop))
    assert fn.calls == 1 and len(sleeps) == 1


# --- redirects ---

def test_redirect_is_refused_and_target_never_contacted(fake_api, tmp_path):
    from tally_connector.tests.fake_api import FakeApi
    target = FakeApi()
    try:
        fake_api.script.append(("status", 307, {}, {"Location": target.url + "/connector/uploads"}))
        path, key = _gz(tmp_path)
        with pytest.raises(PermanentApiError) as info:
            _client(fake_api).upload(path, _meta(key))
        assert info.value.code == "redirect_refused" and info.value.status == 307
        assert "server URL" in info.value.message
        assert target.requests == [] and fake_api.token not in info.value.message
    finally:
        target.stop()


def test_redirect_on_get_is_refused_too(fake_api):
    import http.server
    import threading

    class Redirect(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            self.send_response(302)
            self.send_header("Location", fake_api.url + "/connector/whoami")
            self.send_header("Content-Length", "0")
            self.end_headers()

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Redirect)
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
    try:
        client = ApiClient("http://127.0.0.1:{}".format(server.server_address[1]), fake_api.token, 5)
        with pytest.raises(PermanentApiError) as info:
            client.whoami()
        assert info.value.code == "redirect_refused"
        assert fake_api.requests == []
    finally:
        server.shutdown()
        server.server_close()
