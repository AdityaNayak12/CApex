import threading
import time

from tally_connector.api import AuthError, TransientApiError
from tally_connector.report import MESSAGE_CHARS, SyncReport
from tally_connector.sync import FAILED, REPLAY, SKIPPED_EMPTY, SPOOLED, UPLOADED, ItemResult, SyncSummary


class Api:
    def __init__(self, fail=None):
        self.sent, self.fail, self.got = [], fail, threading.Event()

    def report_sync(self, sync_id, state):
        if self.fail:
            raise self.fail
        self.sent.append(dict(state, sync_id=sync_id))
        self.got.set()


def _wait_for(check, timeout=5.0):
    deadline = time.time() + timeout
    while not check() and time.time() < deadline:
        time.sleep(0.01)
    assert check()


def test_updates_are_sent_and_the_import_job_is_kept():
    api = Api()
    report = SyncReport(api, "s1", min_gap_s=0.0)
    report.update(12.7, "Reading vouchers")
    _wait_for(lambda: api.sent)
    assert api.sent[-1] == {"sync_id": "s1", "status": "running", "percent": 12, "message": "Reading vouchers",
                            "job_id": None}
    report.update(75, "Importing", "job-9")
    report.update(75, "Still importing")
    report.finish(True, "Done")
    assert api.sent[-1] == {"sync_id": "s1", "status": "succeeded", "percent": 100, "message": "Done", "job_id": "job-9"}


def test_a_silent_step_still_reports():
    api = Api()
    report = SyncReport(api, "s1", beat_s=0.02, min_gap_s=0.0)
    _wait_for(lambda: len(api.sent) >= 3)
    report.finish(False, "x")


def test_failure_keeps_the_percent_and_nothing_follows_it():
    api = Api()
    report = SyncReport(api, "s1", beat_s=0.02, min_gap_s=0.0)
    report.update(30, "Reading")
    report.finish(False, "Tally closed. tcn_" + "k" * 40 + " " + "x" * 5000)
    count = len(api.sent)
    time.sleep(0.1)
    assert len(api.sent) == count
    last = api.sent[-1]
    assert (last["status"], last["percent"]) == ("failed", 30)
    assert "k" * 40 not in last["message"] and len(last["message"]) == MESSAGE_CHARS


def test_a_failing_server_never_reaches_the_sync(monkeypatch):
    monkeypatch.setattr("tally_connector.api.random.random", lambda: 0.0)
    for error in (TransientApiError(0, "network_error", "down"), AuthError(401, "token_invalid", "no"), OSError("x")):
        report = SyncReport(Api(fail=error), "s1", min_gap_s=0.0)
        report.update(5, "Reading")
        report.finish(False, "end")


def test_without_a_server_side_sync_everything_is_a_no_op():
    report = SyncReport()
    report.update(5, "Reading")
    report.finish(True, "end")


def test_outcome_is_the_synced_companys_plus_refused_queued_exports():
    def items(*pairs):
        return SyncSummary([ItemResult(name, status, message) for name, status, message in pairs])

    assert items(("A", UPLOADED, "ok")).outcome() == (True, "ok")
    assert items(("A", REPLAY, "again")).outcome() == (True, "again")
    for status in (FAILED, SPOOLED, SKIPPED_EMPTY):
        assert items(("A", status, "why")).outcome() == (False, "why")
    assert items(("Old", FAILED, "refused"), ("Old2", UPLOADED, "fine"), ("A", UPLOADED, "ok")).outcome() == (
        True, "ok\nOld: refused")
    assert SyncSummary().outcome()[0] is False
