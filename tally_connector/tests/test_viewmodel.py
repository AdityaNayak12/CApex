import datetime as dt
import logging
import threading
import time

import pytest

from tally_connector.auth import get_store
from tally_connector.sync import ItemResult, SyncSummary
from tally_connector.tests import fake_tally as ft
from tally_connector.viewmodel import ConnectorVM

GUID_A = "a64a1111-2222-3333-4444-555566667777"
GUID_B = "b77b0000-aaaa-bbbb-cccc-ddddeeeeffff"
TODAY = dt.date(2026, 10, 27)


@pytest.fixture
def make_vm(fake_tally, fake_api, make_cfg):
    def build(paired=True, token=None, **kw):
        cfg = make_cfg(fake_tally.port, ingest_base_url=fake_api.url, max_retries=2)
        store = get_store(cfg.config_dir)
        if paired:
            store.save(token or fake_api.token)
        kw.setdefault("today", lambda: TODAY)
        kw.setdefault("open_url", lambda url: True)  # never a real browser
        vm = ConnectorVM(cfg, store, **kw)
        vm.store = store
        return vm
    return build


def _ready(vm, company=GUID_A, entity=1):
    assert vm.initialize()
    vm.select_company(company)
    if entity is not None:
        vm.select_entity(entity)
    return vm


@pytest.fixture
def logged(caplog):
    """What reaches connector.log."""
    caplog.set_level(logging.INFO, logger="tally_connector")
    return lambda: "\n".join(record.getMessage() for record in caplog.records)


# --- companies / entities ---

def test_company_list_populated(make_vm):
    vm = make_vm()
    assert vm.refresh_companies()
    assert [(c.name, c.guid) for c in vm.companies] == [("ABC & Sons Pvt Ltd", GUID_A), ("Zed Traders", GUID_B)]
    assert vm.selected_company is None


def test_single_company_is_auto_selected(make_vm, fake_tally):
    fake_tally.companies = ft.COMPANY_REPLY_TEMPLATE.format(companies=ft.COMPANY_B).encode()
    vm = make_vm()
    vm.refresh_companies()
    assert vm.selected_company == GUID_B


def test_tally_unreachable_is_shown_not_raised(make_vm, make_cfg, free_port):
    vm = make_vm()
    vm.cfg.tally_port = free_port
    assert vm.refresh_companies() is False
    assert vm.companies == []
    assert "Cannot reach Tally" in vm.notice


def test_unbound_company_requires_entity_pick(make_vm):
    vm = make_vm()
    vm.initialize()
    vm.select_company(GUID_A)
    assert vm.entity_locked is False and vm.selected_entity is None
    assert vm.select_entity(1) is True and vm.selected_entity == 1


def test_bound_company_locks_entity(make_vm, fake_api):
    fake_api.entities.append({"id": 2, "name": "Other", "tally_company_guid": None, "tally_company_name": None})
    fake_api.entities[0].update(tally_company_guid=GUID_A.upper(), tally_company_name="ABC")
    vm = make_vm()
    vm.initialize()
    vm.select_company(GUID_A)
    assert vm.entity_locked is True and vm.selected_entity == 1
    assert vm.select_entity(2) is False and vm.selected_entity == 1
    vm.select_company(GUID_B)  # not bound anywhere: lock releases, auto pick is dropped
    assert vm.entity_locked is False and vm.selected_entity is None


def test_refresh_entities_requires_pairing(make_vm):
    vm = make_vm(paired=False)
    assert vm.refresh_entities() is False
    assert vm.entities == []


# --- pairing / token handling ---

def test_pair_success_stores_token_and_masks_it(make_vm, fake_api, logged):
    vm = make_vm(paired=False)
    assert vm.token_present is False
    assert vm.pair(fake_api.token, fake_api.url) is True
    assert vm.token_present and vm.org_name == "Test Firm"
    assert vm.store.load() == fake_api.token
    assert fake_api.token not in vm.masked_token and vm.masked_token.endswith(fake_api.token[-4:])
    assert [e["id"] for e in vm.entities] == [1]
    text = vm.status_text() + vm.notice + logged() + repr(vm)
    assert fake_api.token not in text and "Test Firm" in text


def test_pair_rejects_non_token_text(make_vm):
    vm = make_vm(paired=False)
    assert vm.pair("hunter2") is False
    assert vm.token_present is False and vm.store.load() is None
    assert "tcn_" in vm.notice and "hunter2" not in repr(vm)


def test_pair_with_rejected_token_sets_needs_repair(make_vm, fake_api, logged):
    vm = make_vm(paired=False)
    bad = "tcn_" + "z" * 43
    assert vm.pair(bad, fake_api.url) is False
    assert vm.needs_repair is True and vm.token_present is False
    assert vm.store.load() is None
    assert bad not in vm.notice + logged()


def test_initialize_with_revoked_stored_token_needs_repair(make_vm):
    vm = make_vm(token="tcn_" + "r" * 43)
    assert vm.initialize() is False
    assert vm.needs_repair is True and vm.token_present is False
    assert vm.store.load() is not None  # store untouched until the user re-pairs
    assert vm.can_sync()[0] is False


def test_clear_token_forgets_everything(make_vm):
    vm = make_vm()
    vm.initialize()
    vm.clear_token()
    assert vm.token_present is False and vm.org_name == "" and vm.entities == []
    assert vm.store.load() is None
    assert "Not paired" in vm.status_text()


def test_bad_ingest_url_is_reported(make_vm):
    vm = make_vm(paired=False)
    assert vm.pair("tcn_" + "a" * 43, "http://example.com") is False
    assert "HTTPS" in vm.notice


# --- can_sync ---

def test_can_sync_reasons_in_order(make_vm):
    vm = make_vm(paired=False)
    ok, reason = vm.can_sync()
    assert ok is False and "Pair" in reason
    vm = make_vm()
    vm.initialize()
    ok, reason = vm.can_sync()
    assert ok is False and "company" in reason.lower()
    vm.select_company(GUID_A)
    ok, reason = vm.can_sync()
    assert ok is False and "entity" in reason.lower()
    vm.select_entity(1)
    assert vm.can_sync() == (True, "")


def test_can_sync_blocks_entity_bound_to_other_company(make_vm, fake_api):
    fake_api.entities[0].update(tally_company_guid=GUID_B, tally_company_name="Zed Traders")
    vm = make_vm()
    vm.initialize()
    vm.select_company(GUID_A)
    vm.select_entity(1)  # not locked for A, but entity belongs to B
    ok, reason = vm.can_sync()
    assert ok is False and "already bound" in reason


def test_start_sync_when_blocked_logs_reason_and_does_not_run(make_vm, logged):
    vm = make_vm(paired=False)
    calls = []
    assert vm.start_sync(calls.append) is False
    vm.wait(2)
    assert calls == [] and vm.busy is False
    assert "Pair" in logged()


# --- period ---

def test_fy_choices_and_default(make_vm):
    vm = make_vm(paired=False)
    assert vm.fy_choices == ["FY 2026-27", "FY 2025-26", "FY 2024-25", "FY 2023-24", "FY 2022-23", "FY 2021-22"]
    assert vm.period_label == "FY 2025-26"  # the last full year, not the one in progress
    assert vm.period_range() == (dt.date(2025, 4, 1), dt.date(2026, 3, 31))
    vm.set_period("FY 2023-24")
    assert vm.period_range() == (dt.date(2023, 4, 1), dt.date(2024, 3, 31))
    vm.set_period("no such year")
    assert vm.period_label == "FY 2023-24"


# --- sync ---

def test_sync_uploads_and_reports(make_vm, fake_tally, fake_api, logged):
    fake_tally.ledger_reply = ft.voucher_xml(2)
    vm = _ready(make_vm())
    done = []
    assert vm.start_sync(done.append) is True
    assert vm.busy is True
    vm.wait(15)
    assert vm.busy is False and len(done) == 1 and isinstance(done[0], SyncSummary)
    assert done[0].items[0].status == "uploaded" and len(fake_api.uploads()) == 2
    assert "pulling 2025-04-01 to 2026-03-31" in logged() and fake_api.token not in logged()
    assert vm.notice.startswith("Sync finished. 7 vouchers") and vm.needs_repair is False


def test_start_sync_passes_selected_request(make_vm):
    seen = {}

    def runner(cfg, token, requests, log, **kw):
        seen.update(token=token, requests=requests, kw=kw)
        return SyncSummary([ItemResult("c", "uploaded", "m")])

    vm = _ready(make_vm(sync_runner=runner))
    vm.set_period("FY 2024-25")
    vm.start_sync()
    vm.wait(5)
    request = seen["requests"][0]
    assert (request.company_guid, request.entity_id) == (GUID_A, 1)
    assert (request.period_start, request.period_end) == (dt.date(2024, 4, 1), dt.date(2025, 3, 31))
    assert seen["kw"]["cancel"] is vm.cancel_event
    assert callable(seen["kw"]["sleep"]) and seen["kw"]["api_factory"] is vm._api_factory


def test_second_start_while_busy_is_refused(make_vm):
    gate = threading.Event()

    def runner(cfg, token, requests, log, **kw):
        gate.wait(5)
        return SyncSummary()

    vm = _ready(make_vm(sync_runner=runner))
    assert vm.start_sync() is True
    ok, reason = vm.can_sync()
    assert ok is False and "running" in reason
    assert vm.start_sync() is False
    gate.set()
    vm.wait(5)
    assert vm.busy is False


def test_auth_error_during_sync_sets_needs_repair(make_vm, fake_tally, fake_api):
    fake_tally.ledger_reply = ft.voucher_xml(2)
    fake_api.script.append(("status", 401, {"detail": {"code": "token_invalid", "message": "revoked"}}))
    vm = _ready(make_vm())
    vm.start_sync()
    vm.wait(15)
    assert vm.needs_repair is True and vm.token_present is False
    assert vm.can_sync()[0] is False
    assert vm.last_summary.exit_code == 3


def test_token_revoked_before_a_sync_stops_it_before_tally_is_read(make_vm, fake_api):
    ran, opened, done = [], [], []
    vm = _ready(make_vm(sync_runner=lambda *a, **kw: ran.append(1), open_url=opened.append))
    fake_api.token = "tcn_" + "n" * 43
    vm.start_sync(done.append)
    vm.wait(15)
    assert vm.needs_repair is True and vm.busy is False
    assert ran == [] and opened == [] and done == [None]


# --- the web page that shows the sync ---

def _announced(fake_api):
    return [r["json"] for r in fake_api.requests if r["path"] == "/connector/syncs"]


def test_sync_opens_the_web_page_and_reports_until_it_is_done(make_vm, fake_tally, fake_api):
    fake_tally.ledger_reply = ft.voucher_xml(2)
    opened = []
    vm = _ready(make_vm(open_url=lambda url: opened.append(url) or True))
    vm.start_sync()
    vm.wait(15)
    assert opened == [fake_api.web_url]
    assert _announced(fake_api) == [{"entity_id": 1, "period_start": "2025-04-01", "period_end": "2026-03-31"}]
    last = fake_api.reports[-1]
    assert (last["status"], last["percent"], last["job_id"]) == ("succeeded", 100, "job-1")
    assert "7 vouchers" in last["message"]


def test_error_inside_tally_is_reported_to_the_web_page(make_vm, fake_api, free_port):
    vm = _ready(make_vm())
    vm.cfg.tally_port = free_port  # Tally was closed after the company was picked
    vm.start_sync()
    vm.wait(15)
    last = fake_api.reports[-1]
    assert last["status"] == "failed" and last["message"] == vm.last_summary.items[0].message


def test_crash_during_a_sync_is_reported_to_the_web_page(make_vm, fake_api):
    def runner(*args, **kw):
        raise RuntimeError("boom " + fake_api.token)

    vm = _ready(make_vm(sync_runner=runner))
    vm.start_sync()
    vm.wait(15)
    last = fake_api.reports[-1]
    assert last["status"] == "failed" and "boom" in last["message"] and fake_api.token not in last["message"]


@pytest.mark.parametrize("url", [None, "file:///C:/Windows/System32/calc.exe", "ms-settings:", "calc.exe"])
def test_only_a_web_address_is_opened(make_vm, fake_api, url):
    fake_api.web_url = url
    opened = []
    vm = _ready(make_vm(sync_runner=lambda *a, **kw: SyncSummary([ItemResult("c", "uploaded", "m")]),
                        open_url=opened.append))
    vm.start_sync()
    vm.wait(15)
    assert opened == [] and fake_api.reports[-1]["status"] == "succeeded"


def test_sync_runs_against_a_server_without_the_progress_page(make_vm, fake_tally, fake_api, monkeypatch):
    from tally_connector.api import ApiClient, PermanentApiError

    def too_old(self, *args):
        raise PermanentApiError(404, "http_404", "Not Found")

    monkeypatch.setattr(ApiClient, "start_sync", too_old)
    fake_tally.ledger_reply = ft.voucher_xml(2)
    vm = _ready(make_vm())
    vm.start_sync()
    vm.wait(15)
    assert vm.last_summary.items[0].status == "uploaded" and fake_api.reports == []


def test_worker_exception_is_shown_and_clears_busy(make_vm):
    def runner(*args, **kw):
        raise RuntimeError("boom")

    vm = _ready(make_vm(sync_runner=runner))
    vm.start_sync()
    vm.wait(5)
    assert vm.busy is False
    assert vm.notice == "Sync failed. Unexpected error: RuntimeError: boom"


# --- log / cancel ---

def test_log_and_notice_redact_token(make_vm, fake_api, logged):
    vm = _ready(make_vm())
    vm._notify("server said " + fake_api.token + " and tcn_" + "q" * 30)
    for text in (vm.notice, logged()):
        assert fake_api.token not in text and "q" * 30 not in text
        assert "tcn_****" in text


def test_notice_lasts_until_the_next_action(make_vm):
    vm = make_vm(paired=False)
    vm._notify("first")
    vm._notify("second")
    assert vm.notice == "first\nsecond"
    vm.background(lambda: None)
    vm.wait(5)
    assert vm.notice == ""


def test_notice_says_where_to_follow_a_running_sync(make_vm, fake_api):
    for opens, expected in ((True, "Your browser shows the progress."), (False, fake_api.web_url)):
        gate, reached = threading.Event(), threading.Event()

        def runner(*args, **kw):
            reached.set()
            gate.wait(5)
            return SyncSummary([ItemResult("c", "failed", "Tally closed.")])

        vm = _ready(make_vm(sync_runner=runner, open_url=lambda url, opens=opens: opens))
        vm.start_sync()
        assert reached.wait(5)
        assert expected in vm.notice and "Keep this window and Tally open" in vm.notice
        gate.set()
        vm.wait(5)
        assert vm.notice == "Sync failed. Tally closed."


def test_cancel_sets_event_and_new_sync_clears_it(make_vm):
    states = []

    def runner(cfg, token, requests, log, cancel=None, **kw):
        states.append(cancel.is_set())
        return SyncSummary()

    vm = _ready(make_vm(sync_runner=runner))
    assert vm.cancel_event.is_set() is False
    vm.cancel()
    assert vm.cancel_event.is_set() is True
    vm.start_sync()
    vm.wait(5)
    assert states == [False]


def test_cancel_interrupts_retry_backoff(make_vm, fake_tally, fake_api, logged):
    fake_tally.ledger_reply = ft.voucher_xml(2)
    busy = {"detail": {"code": "busy", "message": "try later"}}
    fake_api.script.extend([("status", 503, busy, {"Retry-After": "30"})] * 5)
    vm = _ready(make_vm())
    vm.cfg.max_retries = 5
    vm.start_sync()
    deadline = time.time() + 10
    while "retrying in" not in logged() and time.time() < deadline:
        time.sleep(0.02)
    assert "retrying in 30.0s" in logged()
    started = time.time()
    vm.cancel()
    vm.wait(5)
    assert vm.busy is False and time.time() - started < 3
    assert vm.last_summary.items[0].status == "spooled"


def test_background_runs_fn_and_guards_busy(make_vm):
    vm = make_vm(paired=False)
    gate = threading.Event()
    ran = []
    assert vm.background(lambda: (gate.wait(5), ran.append(1))) is True
    assert vm.busy is True and vm.background(lambda: ran.append(2)) is False
    gate.set()
    vm.wait(5)
    assert ran == [1] and vm.busy is False
    vm.background(lambda: 1 / 0)
    vm.wait(5)
    assert vm.busy is False and "ZeroDivisionError" in vm.notice
