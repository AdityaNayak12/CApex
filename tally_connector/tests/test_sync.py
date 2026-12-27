import datetime as dt
import hashlib
import os
import threading

import pytest

from tally_connector import __version__, sync
from tally_connector.spool import Spool
from tally_connector.sync import ItemResult, SyncRequest, SyncSummary, default_period, inspect_reply, run_sync
from tally_connector.tests import fake_tally as ft

GUID_A = "a64a1111-2222-3333-4444-555566667777"
GUID_B = "b77b0000-aaaa-bbbb-cccc-ddddeeeeffff"
START, END = dt.date(2025, 4, 1), dt.date(2026, 3, 31)
NO_SLEEP = lambda seconds: None  # noqa: E731


def _req(guid=GUID_A, entity_id=None):
    return SyncRequest(company_guid=guid, period_start=START, period_end=END, entity_id=entity_id)


@pytest.fixture
def env(fake_tally, fake_api, make_cfg):
    fake_tally.ledger_reply = ft.voucher_xml(3)
    cfg = make_cfg(fake_tally.port, ingest_base_url=fake_api.url, max_retries=2)
    logs = []

    def run(requests=None, token=None, cfg_=None, **kw):
        kw.setdefault("sleep", NO_SLEEP)
        return run_sync(cfg_ or cfg, token or fake_api.token, [_req()] if requests is None else requests,
                        logs.append, **kw)

    class Env:
        pass

    e = Env()
    e.tally, e.api, e.cfg, e.logs, e.run = fake_tally, fake_api, cfg, logs, run
    e.spool = Spool(cfg.spool_dir)
    e.ledger_requests = lambda: [b for b in fake_tally.bodies if "<ID>TCMasters</ID>" in b]
    return e


def _parts(env):
    return sorted(env.api.batches.items(), key=lambda kv: kv[1]["metadata"]["part_index"])


def test_happy_path_uploads_masters_then_vouchers(env):
    summary = env.run([_req(entity_id=1)])
    assert [(i.status, i.company_name) for i in summary.items] == [("uploaded", "ABC & Sons Pvt Ltd")]
    assert summary.items[0].import_batch_id == 2 and summary.exit_code == 0
    (key0, masters), (key1, vouchers) = _parts(env)
    upload_id = hashlib.sha256((key0 + key1).encode()).hexdigest()
    for index, (key, part) in enumerate(_parts(env)):
        assert hashlib.sha256(part["xml"]).hexdigest() == key
        assert part["metadata"] == {
            "company_guid": GUID_A, "company_name": "ABC & Sons Pvt Ltd", "report_type": "tally_sync_part",
            "period_start": "2025-04-01", "period_end": "2026-03-31", "connector_version": __version__,
            "idempotency_key": key, "entity_id": 1, "upload_id": upload_id, "part_index": index, "part_count": 2,
            "voucher_count": 3}
    assert b"<ALTVCHID>3</ALTVCHID>" in masters["xml"] and b"<VOUCHER " not in masters["xml"]
    assert vouchers["xml"].count(b"<VOUCHER ") == 3 and b"<ALTERID> 3</ALTERID>" in vouchers["xml"]
    assert env.spool.pending() == []
    assert not os.path.isdir(os.path.join(env.cfg.config_dir, "work")) or os.listdir(
        os.path.join(env.cfg.config_dir, "work")) == []


def test_metadata_omits_entity_when_not_given(env):
    env.run()
    assert "entity_id" not in next(iter(env.api.batches.values()))["metadata"]


def test_rerun_same_data_is_replay(env):
    env.run()
    again = env.run()
    assert again.items[0].status == "replay" and again.exit_code == 0
    assert len(env.api.batches) == 2


def test_empty_period_skips_without_upload(env):
    env.tally.ledger_reply = ft.voucher_xml(0)
    summary = env.run()
    assert summary.items[0].status == "skipped_empty" and summary.exit_code == 5
    assert env.api.uploads() == [] and env.spool.pending() == []


def test_vouchers_without_ledger_lines_fail_without_upload(env):
    env.tally.ledger_reply = ft.voucher_xml(3).replace(
        b"<ALLLEDGERENTRIES.LIST><LEDGERNAME>Cash</LEDGERNAME><AMOUNT>-1.00</AMOUNT></ALLLEDGERENTRIES.LIST>", b"")
    summary = env.run()
    item = summary.items[0]
    assert item.status == "failed" and "3 vouchers without ledger lines" in item.message
    assert env.api.uploads() == [] and env.spool.pending() == []


def test_company_not_open_fails_without_pulling(env):
    summary = env.run([_req(guid="no-such-guid")])
    item = summary.items[0]
    assert item.status == "failed" and "not open in Tally" in item.message
    assert summary.exit_code == 2
    assert env.ledger_requests() == [] and env.api.uploads() == []


def test_one_company_failing_does_not_block_the_other(env):
    summary = env.run([_req(guid="missing"), _req(guid=GUID_B)])
    assert [i.status for i in summary.items] == ["failed", "uploaded"]
    assert summary.exit_code == 2
    assert {b["metadata"]["company_guid"] for b in env.api.batches.values()} == {GUID_B}
    assert next(iter(env.api.batches.values()))["metadata"]["company_name"] == "Zed Traders"


def test_tally_unreachable_fails_all_with_fix_text(env, free_port, make_cfg):
    cfg = make_cfg(free_port, ingest_base_url=env.api.url)
    summary = env.run([_req(), _req(guid=GUID_B)], cfg_=cfg)
    assert [i.status for i in summary.items] == ["failed", "failed"]
    assert summary.exit_code == 2
    assert "F1 (Help) > Settings > Connectivity" in summary.items[0].message
    assert env.api.uploads() == []


# --- Tally error replies (Task 4 review pointer) ---

LINEERROR = (b"<ENVELOPE><HEADER><VERSION>1</VERSION><STATUS>0</STATUS></HEADER><BODY><DATA>"
             b"<LINEERROR>Could not set 'SVCurrentCompany' to 'ABC'</LINEERROR></DATA></BODY></ENVELOPE>")


def test_lineerror_reply_is_failed_with_tally_text_not_empty(env):
    env.tally.ledger_reply = LINEERROR
    summary = env.run()
    item = summary.items[0]
    assert item.status == "failed" and summary.exit_code == 2
    assert "Could not set 'SVCurrentCompany' to 'ABC'" in item.message
    assert "<" not in item.message
    assert env.api.uploads() == []


def test_status_zero_reply_without_lineerror_is_failed(env):
    env.tally.ledger_reply = (b"<ENVELOPE><HEADER><VERSION>1</VERSION><STATUS>0</STATUS></HEADER>"
                              b"<BODY><DATA></DATA></BODY></ENVELOPE>")
    summary = env.run()
    assert summary.items[0].status == "failed" and "STATUS 0" in summary.items[0].message


def test_truncated_reply_is_failed_incomplete(env):
    env.tally.ledger_reply = ft.voucher_xml(3)[:-30]
    summary = env.run()
    assert summary.items[0].status == "failed" and summary.items[0].message.startswith("Tally reply was incomplete")
    assert summary.exit_code == 2 and env.api.uploads() == []


def test_utf16_well_formed_reply_uploads_and_trailing_whitespace_ok(env):
    env.tally.ledger_reply = ("\ufeff" + ft.voucher_xml(2).decode("utf-8") + "\r\n\r\n").encode("utf-16")
    summary = env.run()
    assert summary.items[0].status == "uploaded"


def test_utf16_truncated_reply_is_failed(env):
    env.tally.ledger_reply = ("\ufeff" + ft.voucher_xml(2).decode("utf-8")[:-20]).encode("utf-16")
    assert env.run().items[0].status == "failed"


def test_inspect_reply_finds_lineerror_split_across_chunks(tmp_path, monkeypatch):
    monkeypatch.setattr(sync, "READ_CHUNK_BYTES", 7)
    path = tmp_path / "r.xml"
    path.write_bytes(LINEERROR)
    assert "Could not set 'SVCurrentCompany'" in inspect_reply(str(path))


def test_inspect_reply_accepts_well_formed(tmp_path):
    path = tmp_path / "r.xml"
    path.write_bytes(ft.voucher_xml(1) + b"\n  \n")
    assert inspect_reply(str(path)) is None
    path.write_bytes(b"")
    assert "incomplete" in inspect_reply(str(path))


# --- server side outcomes ---

def test_503_then_ok_retries_with_jittered_sleep(env):
    env.api.script += [("status", 503, {"detail": "busy"}), ("status", 503, {"detail": "busy"})]
    sleeps = []
    summary = env.run(sleep=sleeps.append)
    assert summary.items[0].status == "uploaded"
    assert len(sleeps) == 2 and all(0 <= s <= 2 for s in sleeps)
    assert len(env.api.batches) == 2


def test_429_retry_after_is_honoured(env):
    env.api.script.append(("status", 429, {"detail": {"code": "rate_limited", "message": "slow"}}, {"Retry-After": "4"}))
    sleeps = []
    assert env.run(sleep=sleeps.append).items[0].status == "uploaded"
    assert sleeps == [4]


def test_permanent_error_is_failed_dropped_and_not_retried(env):
    env.api.script.append(("status", 422, {"detail": {"code": "company_not_mapped", "message": "Pick an entity."}}))
    sleeps = []
    summary = env.run(sleep=sleeps.append)
    item = summary.items[0]
    assert item.status == "failed" and "Pick an entity." in item.message and "company_not_mapped" in item.message
    assert summary.exit_code == 1 and sleeps == []
    assert len(env.api.uploads()) == 1 and env.spool.pending() == []  # the vouchers part is dropped too


def test_persistent_503_is_spooled_exit_4(env):
    env.api.script += [("status", 503, {"detail": "down"})] * 3
    summary = env.run()
    assert summary.items[0].status == "spooled" and summary.exit_code == 4
    pending = env.spool.pending()
    assert len(pending) == 2 and pending[0].attempts == 1 and pending[0].last_error


def test_network_drop_mid_upload_spools_then_next_run_drains_ac6(env):
    env.api.script += [("drop_before",)] * 3
    first = env.run()
    assert first.items[0].status == "spooled" and first.exit_code == 4
    assert env.api.batches == {} and len(env.spool.pending()) == 2
    second = env.run([])  # drain only: one line for the two parts
    assert [i.status for i in second.items] == ["uploaded"] and second.exit_code == 0
    assert second.items[0].import_batch_id is not None
    assert len(env.api.batches) == 2 and env.spool.pending() == []


def test_response_lost_after_server_stored_batch_does_not_duplicate(env):
    env.api.script += [("drop_after",)] * 3
    assert env.run().items[0].status == "spooled"
    assert len(env.api.batches) == 1  # the masters part got there; its reply did not
    drained = env.run([])
    assert [i.status for i in drained.items] == ["uploaded"]
    assert len(env.api.batches) == 2 and env.spool.pending() == []


def test_drain_runs_before_new_pull_and_same_data_replays(env):
    env.api.script += [("drop_before",)] * 3
    env.run()
    again = env.run()  # drains the queued export, then pulls identical data
    assert [i.status for i in again.items] == ["uploaded", "replay"]
    assert again.items[0].message.startswith("(queued)")
    assert len(env.api.batches) == 2


# --- auth ---

def test_auth_error_on_fresh_upload_keeps_spool_exit_3(env):
    summary = env.run(token="tcn_" + "w" * 43)
    assert summary.exit_code == 3 and summary.items[-1].status == "failed"
    assert len(env.spool.pending()) == 2 and env.api.batches == {}


def test_auth_error_during_drain_keeps_spool_and_skips_pull(env):
    env.api.script += [("drop_before",)] * 3
    env.run()
    before = len(env.ledger_requests())
    summary = env.run(token="tcn_" + "w" * 43)
    assert summary.exit_code == 3
    assert len(env.spool.pending()) == 2
    assert len(env.ledger_requests()) == before  # stopped before touching Tally again


def test_auth_error_stops_remaining_companies(env):
    summary = env.run([_req(), _req(guid=GUID_B)], token="tcn_" + "w" * 43)
    assert summary.exit_code == 3
    assert len(env.ledger_requests()) == 1


# --- logging / cancel / misc ---

def test_logs_never_contain_token_or_xml(env):
    secret = env.api.token
    env.api.script.append(("status", 422, {"detail": {"code": "invalid_metadata", "message": "bad " + secret}}))
    summary = env.run()
    text = "\n".join(env.logs) + summary.items[0].message
    assert secret not in text
    assert "<ENVELOPE" not in text and "VOUCHER" not in text
    assert any("bytes" in line for line in env.logs)


def test_cancel_before_start_fails_items_without_work(env):
    event = threading.Event()
    event.set()
    summary = env.run(cancel=event)
    assert summary.items[0].status == "failed" and "Cancelled" in summary.items[0].message
    assert env.ledger_requests() == [] and env.api.uploads() == []


def test_bad_ingest_url_fails_cleanly(env, make_cfg):
    cfg = make_cfg(env.tally.port, ingest_base_url="http://example.com")
    summary = env.run(cfg_=cfg)
    assert summary.items[0].status == "failed" and "HTTPS" in summary.items[0].message
    assert summary.exit_code == 1


def test_company_without_guid_is_failed(env):
    env.tally.companies = ft.COMPANY_REPLY_TEMPLATE.format(
        companies='<COMPANY NAME="No Guid Co"><BOOKSFROM TYPE="Date">20230401</BOOKSFROM></COMPANY>').encode()
    summary = env.run([_req(guid="No Guid Co")])
    assert summary.items[0].status == "failed" and "GUID" in summary.items[0].message


@pytest.mark.parametrize("items,code", [
    ([], 0),
    ([("uploaded", None)], 0),
    ([("replay", None)], 0),
    ([("uploaded", None), ("skipped_empty", None)], 0),
    ([("skipped_empty", None)], 5),
    ([("spooled", None)], 4),
    ([("uploaded", None), ("spooled", None)], 4),
    ([("failed", "other")], 1),
    ([("failed", "tally"), ("uploaded", None)], 2),
    ([("failed", "other"), ("spooled", None)], 1),
    ([("failed", "tally"), ("failed", "auth")], 3),
])
def test_exit_code_table(items, code):
    summary = SyncSummary([ItemResult("c", status, "m", error_kind=kind) for status, kind in items])
    assert summary.exit_code == code


def test_default_period_is_last_completed_indian_fy():
    assert default_period(dt.date(2026, 10, 27)) == (dt.date(2025, 4, 1), dt.date(2026, 3, 31))
    assert default_period(dt.date(2026, 4, 1)) == (dt.date(2025, 4, 1), dt.date(2026, 3, 31))
    assert default_period(dt.date(2026, 3, 31)) == (dt.date(2024, 4, 1), dt.date(2025, 3, 31))


def test_cancel_during_backoff_stops_retrying_and_keeps_export(env):
    event = threading.Event()
    sleeps = []

    def cancelling_sleep(delay):
        sleeps.append(delay)
        event.set()

    busy = {"detail": {"code": "busy", "message": "try later"}}
    env.api.script.extend([("status", 503, busy, {"Retry-After": "30"})] * 5)
    cfg = env.cfg
    cfg.max_retries = 5
    summary = env.run(cancel=event, sleep=cancelling_sleep)
    assert len(env.api.uploads()) == 1 and sleeps == [30.0]
    assert summary.items[0].status == "spooled" and "Cancelled" in summary.items[0].message
    assert len(env.spool.pending()) == 2


# --- spool robustness (final review I2) ---

def _queue(env, name, xml, age):
    """Put a ready export straight into the spool; older `age` sorts first."""
    import gzip
    gz = os.path.join(env.cfg.config_dir, name + ".gz")
    os.makedirs(env.cfg.config_dir, exist_ok=True)
    with open(gz, "wb") as handle:
        handle.write(gzip.compress(xml))
    meta = {"company_guid": GUID_A, "company_name": name, "report_type": "ledger_vouchers",
            "period_start": "2025-04-01", "period_end": "2026-03-31", "connector_version": __version__,
            "idempotency_key": hashlib.sha256(xml).hexdigest()}
    item = env.spool.add(gz, meta)
    stamp = 1_700_000_000 - age
    os.utime(item.meta_path, (stamp, stamp))
    return item


def test_drain_continues_past_unreadable_spool_item(env, monkeypatch):
    from tally_connector import api as api_module
    bad = _queue(env, "Bad Co", b"<ENVELOPE>bad</ENVELOPE>", age=100)
    good = _queue(env, "Good Co", b"<ENVELOPE>good</ENVELOPE>", age=50)
    real_open = open

    def fake_open(path, *args, **kwargs):
        if str(path) == bad.gz_path:
            raise PermissionError(13, "locked by another process")
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr(api_module, "open", fake_open, raising=False)
    summary = env.run([])
    assert [(i.company_name, i.status) for i in summary.items] == [("Bad Co", "failed"), ("Good Co", "uploaded")]
    assert summary.items[0].error_kind == "other" and "stays queued" in summary.items[0].message
    assert summary.exit_code == 1
    remaining = env.spool.pending()
    assert [r.key for r in remaining] == [bad.key] and remaining[0].attempts == 1 and remaining[0].last_error
    assert good.key in env.api.batches


def test_drain_survives_unexpected_exception_in_one_item(env, monkeypatch):
    first = _queue(env, "First", b"<ENVELOPE>one</ENVELOPE>", age=100)
    _queue(env, "Second", b"<ENVELOPE>two</ENVELOPE>", age=50)
    real_upload = env.api  # noqa: F841
    from tally_connector.api import ApiClient
    original = ApiClient.upload

    def flaky(self, gz_path, metadata):
        if metadata["company_name"] == "First":
            raise RuntimeError("boom")
        return original(self, gz_path, metadata)

    monkeypatch.setattr(ApiClient, "upload", flaky)
    summary = env.run([])
    assert [(i.company_name, i.status) for i in summary.items] == [("First", "failed"), ("Second", "uploaded")]
    assert [p.key for p in env.spool.pending()] == [first.key]


def test_network_failure_opens_circuit_breaker_for_rest_of_run(env):
    for index in range(3):
        _queue(env, "Co{}".format(index), "<ENVELOPE>{}</ENVELOPE>".format(index).encode(), age=100 - index)
    env.api.script += [("drop_before",)] * 20
    summary = env.run([])
    # max_retries=2 -> 3 attempts on the first item only; the other two are never tried
    assert len(env.api.uploads()) == 3
    assert [i.status for i in summary.items] == ["spooled"] and summary.exit_code == 4
    assert len(env.spool.pending()) == 3 and env.api.batches == {}


def test_circuit_breaker_also_skips_fresh_pull_upload(env):
    env.api.script += [("drop_before",)] * 20
    summary = env.run([_req(), _req(guid=GUID_B)])
    assert len(env.api.uploads()) == 3  # first company burns the retries, second is not attempted
    assert [i.status for i in summary.items] == ["spooled", "spooled"] and summary.exit_code == 4
    assert len(env.spool.pending()) == 4  # two parts each; the identical chunks are queued per upload


def test_503_does_not_open_circuit_breaker(env):
    for index in range(2):
        _queue(env, "Co{}".format(index), "<ENVELOPE>{}</ENVELOPE>".format(index).encode(), age=100 - index)
    env.api.script += [("status", 503, {"detail": "down"})] * 3
    summary = env.run([])
    assert [i.status for i in summary.items] == ["spooled", "uploaded"]


def _distinct_vouchers(count: int) -> bytes:
    one = ft.voucher_xml(1)[len(ft.VOUCHER_HEAD):-len(ft.VOUCHER_TAIL)]
    return ft.VOUCHER_HEAD + b"".join(one.replace(b"xxxxxx", b"%06d" % i, 1) for i in range(count)) + ft.VOUCHER_TAIL


def _chunk_ranges(env):
    import re
    return [tuple(int(n) for n in re.findall(r"\$AlterID &[gl]t;=? (\d+)", body))
            for body in env.tally.bodies if "<ID>TCChunk</ID>" in body]


def test_year_goes_up_in_alterid_chunks_and_imports_after_the_last(env, monkeypatch):
    monkeypatch.setattr(sync, "CHUNK_VOUCHERS", 4)
    env.tally.ledger_reply = _distinct_vouchers(10)
    summary = env.run([_req(entity_id=1)])
    assert [i.status for i in summary.items] == ["uploaded"] and summary.items[0].import_batch_id is not None
    assert _chunk_ranges(env) == [(0, 4), (4, 8), (8, 10)]
    metas = [b["metadata"] for _, b in _parts(env)]
    assert [m["part_index"] for m in metas] == [0, 1, 2, 3]
    assert {m["part_count"] for m in metas} == {4} and {m["voucher_count"] for m in metas} == {10}
    assert {m["report_type"] for m in metas} == {"tally_sync_part"} and len({m["upload_id"] for m in metas}) == 1
    assert [b["xml"].count(b"<VOUCHER ") for _, b in _parts(env)] == [0, 4, 4, 2]
    assert env.spool.pending() == [] and os.listdir(os.path.join(env.cfg.config_dir, "work")) == []


def test_chunk_over_the_part_size_is_halved(env, monkeypatch):
    monkeypatch.setattr(sync, "PART_XML_BYTES", 3000)
    env.tally.ledger_reply = _distinct_vouchers(4)
    summary = env.run()
    assert summary.items[0].status == "uploaded"
    assert _chunk_ranges(env) == [(0, 4), (0, 2), (2, 4)]
    assert [b["xml"].count(b"<VOUCHER ") for _, b in _parts(env)] == [0, 2, 2]


def test_chunk_missing_a_voucher_is_pulled_again(env):
    env.tally.chunk_drops = 1
    summary = env.run()
    assert summary.items[0].status == "uploaded"
    assert len(_chunk_ranges(env)) == 2 and any("pulling again" in line for line in env.logs)


def test_vouchers_changed_during_pull_restarts_once_then_fails(env):
    env.tally.altered_during_pull = True
    assert env.run().items[0].status == "uploaded"  # second pull is clean
    assert len(env.ledger_requests()) == 2

    env.tally.chunk_drops = 4  # every chunk short, twice per pull, two pulls
    summary = env.run()
    item = summary.items[0]
    assert item.status == "failed" and item.error_kind == "tally" and "being edited" in item.message
    assert summary.exit_code == 2


def test_vouchers_dated_outside_the_year_are_logged_and_sent(env):
    env.tally.ledger_reply = ft.voucher_xml(2).replace(b"20250402", b"20270101", 1)
    assert env.run().items[0].status == "uploaded"
    assert any("1 of 2 vouchers are dated outside the year" in line for line in env.logs)


def test_census_with_no_voucher_in_the_year_fails_without_upload(env):
    env.tally.ledger_reply = ft.voucher_xml(2).replace(b"20250402", b"20270101")
    summary = env.run()
    assert summary.items[0].status == "failed" and "none dated 2025-04-01 to 2026-03-31" in summary.items[0].message
    assert env.api.uploads() == []


def test_tally_answering_for_another_company_fails(env, monkeypatch):
    monkeypatch.setattr(sync, "verify_company_loaded", lambda cfg, guid: sync.Company("ABC & Sons Pvt Ltd", GUID_B))
    summary = env.run()
    assert summary.items[0].status == "failed" and "Close the other companies" in summary.items[0].message
    assert env.api.uploads() == []


# --- connector 0.4: the server imports in the background and the connector polls ---

def _polls(env):
    return [r for r in env.api.requests if r["path"].startswith("/connector/jobs/")]


def test_import_job_is_polled_until_it_succeeds(env):
    env.api.job_script = [{"status": "queued", "result": None, "error": None},
                          {"status": "running", "result": None, "error": None}]
    slept = []
    summary = env.run([_req(entity_id=1)], sleep=slept.append)
    assert [i.status for i in summary.items] == ["uploaded"] and summary.items[0].import_batch_id == 2
    assert summary.items[0].message.startswith("7 vouchers, 5 ledgers")
    assert len(_polls(env)) == 3 and slept == [sync.IMPORT_POLL_S] * 2
    assert env.spool.pending() == [] and summary.exit_code == 0


def test_import_refused_by_the_server_fails_and_drops_the_part(env):
    env.api.job_script = [{"status": "failed", "result": None, "error": {"status_code": 422, "detail": {
        "code": "rollforward_mismatch", "message": "3 ledgers do not roll forward."}}}]
    summary = env.run([_req(entity_id=1)])
    assert summary.items[0].status == "failed" and summary.exit_code == 1
    assert "3 ledgers do not roll forward. (rollforward_mismatch)" in summary.items[0].message
    assert env.spool.pending() == []


def test_import_cut_off_by_a_server_restart_keeps_the_last_part_for_the_next_sync(env):
    env.api.job_script = [{"status": "failed", "result": None, "error": {"status_code": 503, "detail": {
        "code": "import_interrupted", "message": "The server restarted during the import. Sync again."}}}]
    summary = env.run([_req(entity_id=1)])
    assert summary.items[0].status == "spooled" and summary.exit_code == 4
    [kept] = env.spool.pending()
    assert kept.metadata["part_index"] == 1
    again = env.run([])  # drain: the last part goes again, which starts the import again
    assert [i.status for i in again.items] == ["replay"] and env.spool.pending() == []


def test_import_still_running_after_the_wait_keeps_the_last_part(env, monkeypatch):
    monkeypatch.setattr(sync, "IMPORT_WAIT_S", 2 * sync.IMPORT_POLL_S)
    env.api.job_script = [{"status": "running", "result": None, "error": None}] * 2
    summary = env.run([_req(entity_id=1)])
    assert summary.items[0].status == "spooled" and "still importing" in summary.items[0].message
    assert len(env.spool.pending()) == 1


def test_cancel_while_the_server_imports_keeps_the_last_part(env):
    cancel = threading.Event()
    env.api.job_script = [{"status": "running", "result": None, "error": None}]
    summary = env.run([_req(entity_id=1)], cancel=cancel, sleep=lambda seconds: cancel.set())
    assert summary.items[0].status == "spooled" and "Cancelled" in summary.items[0].message
    assert len(env.spool.pending()) == 1


# --- progress for the web page ---

def test_progress_only_moves_forward_and_ends_with_the_import_job(env, monkeypatch):
    monkeypatch.setattr(sync, "CHUNK_VOUCHERS", 1)
    seen = []
    env.run([_req(entity_id=1)], progress=lambda percent, message, job_id=None: seen.append((percent, message, job_id)))
    percents = [percent for percent, _, _ in seen]
    assert percents == sorted(percents) and percents[-1] == sync.UPLOADED_PERCENT
    messages = [message for _, message, _ in seen]
    assert "Reading vouchers from Tally (2 of 3)" in messages and "Uploading (4 of 4)" in messages
    assert [job_id for _, _, job_id in seen if job_id] == ["job-1"]


def test_a_queued_exports_import_is_not_reported_as_this_syncs(env):
    env.api.script.extend([("status", 503, {"detail": "busy"})] * 3)
    env.run([_req(entity_id=1)])
    assert len(env.spool.pending()) == 2
    env.tally.ledger_reply = ft.voucher_xml(4)  # a new pull, so this sync has an import of its own
    seen = []
    env.run([_req(entity_id=1)], progress=lambda percent, message, job_id=None: seen.append((message, job_id)))
    assert seen[0][0] == "Sending an export saved from an earlier sync"
    assert [job_id for _, job_id in seen if job_id] == ["job-2"]
