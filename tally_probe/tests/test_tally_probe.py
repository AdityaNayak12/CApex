import datetime as dt
import http.server
import json
import os
import re
import socket
import sys
import threading
import time
import xml.etree.ElementTree as ET
import zipfile
from xml.sax.saxutils import escape

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import tally_probe  # noqa: E402

COMPANY = "ABC & Sons Pvt Ltd"
GUID = "guid-abc"
TODAY = dt.date.today()
BOOKS_FROM = dt.date(TODAY.year - 2, 4, 1)
TYPE_CYCLE = ["Sales", "Purchase", "Journal", "Payment", "GST Sales", "Credit Note"]
PARENTS = {"Sales": "Primary", "Purchase": "Primary", "Journal": "Primary", "Payment": "Primary",
           "Credit Note": "Primary", "GST Sales": "Sales"}
GST_BASE = {"Sales", "Purchase", "Debit Note", "Credit Note"}


def _vouchers():
    rows, day = [], BOOKS_FROM
    while day < TODAY:
        if day.weekday() < 5:
            n = len(rows)
            rows.append({"guid": "v{}".format(n), "date": day, "type": TYPE_CYCLE[n % len(TYPE_CYCLE)],
                         "alter_id": n + 1, "narration": "Paid ₹ 100" if n % 3 == 0 else "Paid"})
        day += dt.timedelta(days=1)
    return rows


VOUCHERS = _vouchers()


def _date(value):
    value = value.strip()
    return dt.datetime.strptime(value, "%Y%m%d" if value.isdigit() else "%d-%b-%Y").date()


class FakeTally(http.server.BaseHTTPRequestHandler):
    """Answers the probe's TDL collections from a synthetic company, with switchable faults."""
    broken = set()          # date-filter variants that return nothing unless the window ends on the 31st
    stuck = False           # only the company list answers
    stall_after = None      # request id: stall every company request from the first one with this id on
    stall_once = None       # request id: stall that request once, then answer normally
    balances_follow = True
    balances_need_31 = False  # balances ignore a to-date that is not a 31st
    alter_upper_ignored = False
    identity_name = None    # Company filter answers with this name instead
    slim_drops_lines = False
    stall_seconds = 3.0
    bodies = []
    stalled = []

    def log_message(self, *args):
        pass

    def do_GET(self):
        self._reply(b"<RESPONSE>TallyPrime Server is Running</RESPONSE>")

    def do_POST(self):
        raw = self.rfile.read(int(self.headers["Content-Length"]))
        charset = self.headers["Content-Type"].split("charset=")[-1]
        body = raw.decode(charset)
        FakeTally.bodies.append(body)
        root = ET.fromstring(body)
        request_id = root.findtext("HEADER/ID")
        sv = {e.tag: (e.text or "") for e in root.find("BODY/DESC/STATICVARIABLES")}
        if "SVCURRENTCOMPANY" in sv:
            stall = FakeTally.stuck or (FakeTally.stall_after and (
                request_id == FakeTally.stall_after or FakeTally.stall_after in FakeTally.stalled))
            if FakeTally.stall_once == request_id and request_id not in FakeTally.stalled:
                stall = True
            if stall:
                FakeTally.stalled.append(request_id)
                time.sleep(FakeTally.stall_seconds)
                return
        systems = {e.get("NAME"): e.text or "" for e in root.iter("SYSTEM")}
        parts = []
        for coll in root.iter("COLLECTION"):
            kind = coll.findtext("TYPE")
            if not kind:
                continue
            names = [n.strip() for n in (coll.findtext("FILTER") or "").split(",") if n.strip()]
            parts.append(self.objects(kind, coll.findtext("FETCH") or "", [systems[n] for n in names], sv))
        text = ('<ENVELOPE><BODY><DESC><CMPINFO><VOUCHER>0</VOUCHER><COMPANY>0</COMPANY></CMPINFO></DESC>'
                "<DATA><COLLECTION>{}</COLLECTION></DATA></BODY></ENVELOPE>").format("".join(parts))
        if charset.lower().startswith("utf-16"):
            self._reply(text.encode("utf-16"))
        else:
            self._reply(text.replace("₹", "?").encode("utf-8"))

    def objects(self, kind, fetch, formulas, sv):
        if kind == "Company":
            filtered = any("##SVCurrentCompany" in f for f in formulas)
            name = FakeTally.identity_name if filtered and FakeTally.identity_name else COMPANY
            return ('<COMPANY NAME="{}"><GUID>{}</GUID><BOOKSFROM>{}</BOOKSFROM><STARTINGFROM>{}</STARTINGFROM>'
                    "<ALTVCHID>{}</ALTVCHID><ALTMSTID>40</ALTMSTID></COMPANY>").format(
                escape(name or COMPANY), GUID if not FakeTally.identity_name else "guid-other",
                BOOKS_FROM.strftime("%Y%m%d"), BOOKS_FROM.strftime("%Y%m%d"), len(VOUCHERS))
        if kind == "Group":
            return "".join('<GROUP NAME="{}"><PARENT/></GROUP>'.format(g) for g in ("Capital Account", "Sales Accounts"))
        if kind == "Ledger":
            upto = _date(sv["SVTODATE"]) if "SVTODATE" in sv else TODAY
            since = _date(sv["SVFROMDATE"]) if "SVFROMDATE" in sv else BOOKS_FROM
            if FakeTally.balances_need_31 and upto.day != 31:
                upto = TODAY
            follow = FakeTally.balances_follow
            moved = sum(1 for v in VOUCHERS if v["date"] <= upto) if follow else 7
            before = sum(1 for v in VOUCHERS if v["date"] < since) if follow else 0
            return "".join('<LEDGER NAME="{}"><OPENINGBALANCE>{}</OPENINGBALANCE><CLOSINGBALANCE>{}</CLOSINGBALANCE>'
                           "</LEDGER>".format(n, sign * before, sign * moved) for n, sign in (("Cash", -100),
                                                                                         ("Sales", 100)))
        if kind == "VoucherType":
            return "".join('<VOUCHERTYPE NAME="{}"><PARENT>{}</PARENT></VOUCHERTYPE>'.format(n, p)
                           for n, p in PARENTS.items())
        if kind == "Bills":
            return '<BILL NAME="INV-1"><PARENT>Debtor</PARENT><CLOSINGBALANCE>10</CLOSINGBALANCE></BILL>'
        if kind == "Voucher":
            return "".join(self.voucher(v, fetch) for v in VOUCHERS if self.keep(v, formulas, sv))
        raise AssertionError(kind)

    def keep(self, voucher, formulas, sv):
        for formula in formulas:
            if "$$IsBetween" in formula or "##SVFromDate" in formula:
                variant = "isbetween" if "$$IsBetween" in formula else "longdates"
                start, end = _date(sv["SVFROMDATE"]), _date(sv["SVTODATE"])
            elif "$$Date:" in formula:
                dates = [_date(d) for d in re.findall(r'\$\$Date:"([^"]+)"', formula)]
                nosv = "" if "SVTODATE" in sv else "_nosv"
                if len(dates) == 1:  # split: one bound per filter
                    variant, bound = "split" + nosv, dates[0]
                    if variant in FakeTally.broken and bound.day != 31 and "<=" in formula:
                        return False
                    if not (voucher["date"] >= bound if ">=" in formula else voucher["date"] <= bound):
                        return False
                    continue
                variant = ("parens" if formula.startswith("(") else "literals") + nosv
                start, end = dates
            elif "$$IsSales" in formula:
                base, name = voucher["type"], voucher["type"]
                while base not in GST_BASE and PARENTS.get(base, "Primary") != "Primary":
                    base = PARENTS[base]
                if base not in GST_BASE:
                    return False
                continue
            elif "$AlterID" in formula:
                op, bound = re.search(r"(>|<=)\s*(\d+)", formula).groups()
                if op == ">" and voucher["alter_id"] <= int(bound):
                    return False
                if op == "<=" and voucher["alter_id"] > int(bound) and not FakeTally.alter_upper_ignored:
                    return False
                continue
            else:
                raise AssertionError(formula)
            if variant in FakeTally.broken and end.day != 31:
                return False
            if not start <= voucher["date"] <= end:
                return False
        return True

    def voucher(self, v, fetch):
        out = ['<VOUCHER VCHTYPE="{}"><GUID>{}</GUID><DATE>{}</DATE><VOUCHERTYPENAME>{}</VOUCHERTYPENAME>'
               "<ALTERID>{}</ALTERID><NARRATION>{}</NARRATION><ISCANCELLED>{}</ISCANCELLED>"
               "<ISOPTIONAL>No</ISOPTIONAL>".format(v["type"], v["guid"], v["date"].strftime("%Y%m%d"), v["type"],
                                                    v["alter_id"], v["narration"],
                                                    "Yes" if v["alter_id"] % 7 == 0 else "No")]
        if "AllLedgerEntries" in fetch:
            lines = [("Cash", "-100.00"), ("Sales", "100.00")]
            full = "AllLedgerEntries.*" in fetch
            if FakeTally.slim_drops_lines and not full:
                lines = lines[:1]
            for ledger, amount in lines:
                out.append("<ALLLEDGERENTRIES.LIST><LEDGERNAME>{}</LEDGERNAME><AMOUNT>{}</AMOUNT>{}"
                           "</ALLLEDGERENTRIES.LIST>".format(ledger, amount, "<GSTCLASS>&#4; Not Applicable</GSTCLASS>"
                                                             if full else ""))
        out.append("</VOUCHER>")
        return "".join(out)

    def _reply(self, payload):
        self.send_response(200)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


@pytest.fixture(autouse=True)
def fast_limits(monkeypatch):
    monkeypatch.setattr(tally_probe, "LIMITS", {"canary": 1.5, "masters": 1.5, "window": 1.5, "month": 1.5})
    monkeypatch.setattr(tally_probe, "RECOVERY", {"poll": 0.05, "max": 1.0})
    monkeypatch.setattr(tally_probe, "BUDGET", {"target": 600.0, "hard": 1200.0})


@pytest.fixture
def fake_tally():
    for attr, value in (("broken", set()), ("stuck", False), ("stall_after", None), ("stall_once", None),
                        ("balances_follow", True), ("balances_need_31", False), ("alter_upper_ignored", False),
                        ("identity_name", None), ("slim_drops_lines", False),
                        ("bodies", []), ("stalled", []), ("stall_seconds", 3.0)):
        setattr(FakeTally, attr, value)
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakeTally)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server.server_address[1]
    server.shutdown()


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def run_probe(port, out, *extra):
    args = tally_probe.parse_args(["--host", "127.0.0.1", "--port", str(port), "--out", str(out), "--yes",
                                   "--company", COMPANY, *extra])
    return tally_probe.run(args)


def read_zip(zip_path, suffix):
    with zipfile.ZipFile(zip_path) as archive:
        names = [n for n in archive.namelist() if n.endswith(suffix)]
        return archive.read(names[0]) if names else None


def verdicts(zip_path):
    return {v["id"]: v for v in json.loads(read_zip(zip_path, "verdict.json"))["verdicts"]}


def statuses(zip_path):
    return {k: v["status"] for k, v in verdicts(zip_path).items()}


# --- end to end -----------------------------------------------------------------

def test_healthy_tally_answers_every_question(fake_tally, tmp_path):
    zip_path = run_probe(fake_tally, tmp_path)
    assert statuses(zip_path) == {"Q0": "PASS", "Q1": "PASS", "Q2": "PASS", "Q3": "PASS", "Q4": "PASS",
                                  "Q5": "PASS", "Q6": "PASS", "Q7": "INFO", "Q8": "PASS", "Q9": "PASS",
                                  "Q10": "PASS", "Q11": "PASS", "Q12": "INFO"}
    v = verdicts(zip_path)
    assert "'split' filter is exact" in v["Q2"]["summary"]
    assert "only with UTF-16" in v["Q9"]["summary"]
    assert v["Q4"]["data"]["identity_in_masters"] is True
    assert v["Q4"]["data"]["not_31st_ignored"] is False
    assert v["Q4"]["data"]["opening_differ"] > 0 and "Opening balances follow" in v["Q4"]["summary"]
    assert v["Q12"]["data"]["cancelled"] > 0
    assert v["Q7"]["data"]["month_vouchers"] > 0
    results = read_zip(zip_path, "RESULTS.txt").decode("utf-8")
    assert "Q2   PASS" in results and "STOPPED" not in results


def test_every_request_is_read_only_and_no_voucher_request_is_unfiltered(fake_tally, tmp_path):
    run_probe(fake_tally, tmp_path)
    for body in FakeTally.bodies:
        tally_probe.assert_read_only(body)
        ET.fromstring(body)
        if "<TYPE>Voucher</TYPE>" in body:
            assert "<FILTER>" in body, "a voucher request without a filter would pull the whole company"
    assert not any("List of Accounts" in b or "<TYPE>Data</TYPE>" in b for b in FakeTally.bodies)


AND_VARIANTS = {"literals", "literals_nosv", "isbetween", "longdates"}


def test_month_end_bug_picks_the_variant_that_works(fake_tally, tmp_path):
    FakeTally.broken = set(AND_VARIANTS)  # what real Tally did in 0.2, 0.3 and 0.6
    v = verdicts(run_probe(fake_tally, tmp_path))
    assert v["Q2"]["status"] == "PASS" and "'split'" in v["Q2"]["summary"]
    assert v["Q2"]["data"]["variants"]["split_nosv"] == "all windows correct"
    # The broken variants pass the 31-day reference month, then miss the windows ending on the 15th/28th/30th.
    assert any("got 0" in p for p in v["Q2"]["data"]["variants"]["literals"])
    assert v["Q5"]["status"] == "PASS" and v["Q6"]["status"] == "PASS"


def test_static_dates_bug_picks_a_nosv_variant(fake_tally, tmp_path):
    FakeTally.broken = {"split", "literals", "isbetween", "longdates"}
    v = verdicts(run_probe(fake_tally, tmp_path))
    assert v["Q2"]["status"] == "PASS" and "'split_nosv'" in v["Q2"]["summary"]
    assert v["Q2"]["data"]["variants"]["literals_nosv"] == "all windows correct"
    assert v["Q3"]["status"] == "PASS" and v["Q5"]["status"] == "PASS"


def test_no_variant_exact_fails_q2(fake_tally, tmp_path):
    FakeTally.broken = set(tally_probe.FILTER_VARIANTS)
    v = verdicts(run_probe(fake_tally, tmp_path))
    assert v["Q2"]["status"] == "FAIL"


def test_stuck_tally_stops_within_the_canary_limit_and_still_zips(fake_tally, tmp_path):
    FakeTally.stuck = True
    started = time.monotonic()
    zip_path = run_probe(fake_tally, tmp_path)
    assert time.monotonic() - started < 10
    s = statuses(zip_path)
    assert s["Q0"] == "FAIL" and all(s[q] == "NOT RUN" for q in s if q != "Q0")
    results = read_zip(zip_path, "RESULTS.txt").decode("utf-8")
    assert "STOPPED" in results and "Look at the Tally window" in results


def test_a_slow_request_waits_for_tally_then_carries_on(fake_tally, tmp_path):
    FakeTally.stall_once = "ProbeBalances"
    FakeTally.stall_seconds = 2.0
    zip_path = run_probe(fake_tally, tmp_path)
    manifest = json.loads(read_zip(zip_path, "manifest.json"))
    assert manifest["recoveries"] and manifest["recoveries"][0]["after"] == "q4_balances_early"
    assert manifest["recoveries"][0]["seconds"] is not None
    s = statuses(zip_path)
    assert s["Q4"] == "FAIL" and s["Q5"] == "PASS"


def test_tally_that_never_recovers_stops_the_run(fake_tally, tmp_path):
    FakeTally.stall_after = "ProbeBalances"
    zip_path = run_probe(fake_tally, tmp_path)
    manifest = json.loads(read_zip(zip_path, "manifest.json"))
    assert "did not recover" in manifest["stopped"]
    s = statuses(zip_path)
    assert s["Q2"] == "PASS" and s["Q5"] == "NOT RUN"


def test_balances_that_need_a_31st_still_pass_q4(fake_tally, tmp_path):
    FakeTally.balances_need_31 = True
    v = verdicts(run_probe(fake_tally, tmp_path))
    assert v["Q4"]["status"] == "PASS"
    assert v["Q4"]["data"]["not_31st_ignored"] is True and "was ignored" in v["Q4"]["summary"]


def test_alter_range_that_ignores_the_upper_bound_fails_q11(fake_tally, tmp_path):
    FakeTally.alter_upper_ignored = True
    v = verdicts(run_probe(fake_tally, tmp_path))
    assert v["Q11"]["status"] == "FAIL" and "outside the range" in v["Q11"]["summary"]


def test_balances_that_ignore_dates_fail_q4(fake_tally, tmp_path):
    FakeTally.balances_follow = False
    v = verdicts(run_probe(fake_tally, tmp_path))
    assert v["Q4"]["status"] == "FAIL" and "derive" in v["Q4"]["summary"]


def test_wrong_company_stops_after_q1(fake_tally, tmp_path):
    FakeTally.identity_name = "Other Co"
    s = statuses(run_probe(fake_tally, tmp_path))
    assert s["Q1"] == "FAIL" and s["Q2"] == "NOT RUN"


def test_slim_fetch_missing_lines_fails_q5(fake_tally, tmp_path):
    FakeTally.slim_drops_lines = True
    assert statuses(run_probe(fake_tally, tmp_path))["Q5"] == "FAIL"


def test_no_raw_leaves_tally_replies_out(fake_tally, tmp_path):
    zip_path = run_probe(fake_tally, tmp_path, "--no-raw")
    with zipfile.ZipFile(zip_path) as archive:
        assert not [n for n in archive.namelist() if "/responses/" in n]
        assert [n for n in archive.namelist() if n.endswith("RESULTS.txt")]


def test_raw_replies_kept_but_not_the_sizing_month(fake_tally, tmp_path):
    zip_path = run_probe(fake_tally, tmp_path)
    with zipfile.ZipFile(zip_path) as archive:
        names = archive.namelist()
    assert any(n.endswith("responses/q4_masters.xml") for n in names)
    assert not any("responses/q7_month" in n for n in names)


def test_time_budget_marks_requests_not_run(fake_tally, tmp_path, monkeypatch):
    monkeypatch.setattr(tally_probe, "BUDGET", {"target": 0.0, "hard": 0.0})
    zip_path = run_probe(fake_tally, tmp_path)
    manifest = json.loads(read_zip(zip_path, "manifest.json"))
    assert any(e.get("status") == "not run (time budget)" for e in manifest["requests"])


def test_unreachable_tally_gives_exact_fix(tmp_path):
    with pytest.raises(tally_probe.ProbeError, match="Settings > Connectivity"):
        tally_probe.open_session("127.0.0.1", free_port(), str(tmp_path))


# --- units ----------------------------------------------------------------------

def test_write_requests_are_refused():
    for bad in ("<ENVELOPE><HEADER><TALLYREQUEST>Import</TALLYREQUEST></HEADER></ENVELOPE>",
                '<ENVELOPE><HEADER><TALLYREQUEST>Export</TALLYREQUEST></HEADER><VOUCHER ACTION="Delete"/></ENVELOPE>'):
        with pytest.raises(tally_probe.ProbeError):
            tally_probe.assert_read_only(bad)


def test_complete_months_stay_inside_the_books():
    months = tally_probe.complete_months(dt.date(2025, 4, 10), dt.date(2025, 8, 3))
    assert months == [(dt.date(2025, 7, 1), dt.date(2025, 7, 31)), (dt.date(2025, 6, 1), dt.date(2025, 6, 30)),
                      (dt.date(2025, 5, 1), dt.date(2025, 5, 31))]


def test_date_filter_variants():
    start, end = dt.date(2025, 6, 1), dt.date(2025, 6, 30)
    assert tally_probe.date_filter("isbetween", start, end)[:2] == ("20250601", "20250630")
    assert tally_probe.date_filter("split_nosv", start, end) == (
        None, None, ['$Date &gt;= $$Date:"1-Jun-2025"', '$Date &lt;= $$Date:"30-Jun-2025"'])
    assert "SVTODATE" not in tally_probe.voucher_request("C", "split_nosv", start, end, "Date")
    assert tally_probe.date_filter("longdates", start, end)[:2] == ("1-Jun-2025", "30-Jun-2025")
    assert '$$Date:"30-Jun-2025"' in tally_probe.date_filter("literals", start, end)[2][0]


def test_connector_fetch_matches_the_connector_request():
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
    from tally_connector.tally import build_ledger_request
    body = build_ledger_request("X", dt.date(2025, 4, 1), dt.date(2026, 3, 31)).decode("utf-8")
    for fetch in (tally_probe.CONNECTOR_VOUCHER_FETCH, tally_probe.LEDGER_FETCH, tally_probe.GROUP_FETCH):
        assert "<FETCH>{}</FETCH>".format(fetch) in body


def test_gst_types_resolve_through_parents():
    parents = {"GST Sales": "Sales", "Sales": "Primary", "Journal": "Primary"}
    assert tally_probe._is_gst_type("GST Sales", parents)
    assert not tally_probe._is_gst_type("Journal", parents)


def test_trickling_reply_is_cut_at_the_limit(tmp_path):
    class Trickle(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(200)
            self.end_headers()
            for _ in range(40):
                self.wfile.write(b"x" * (2 * 1024 * 1024))
                time.sleep(0.05)
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Trickle)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with pytest.raises(TimeoutError):
            tally_probe.post_to_file("127.0.0.1", server.server_address[1],
                                     tally_probe.collection_request("X", "Group"), str(tmp_path / "r.xml"), 0.5)
    finally:
        server.shutdown()


def test_logger_works_without_a_console(tmp_path, monkeypatch):
    # The windowed exe has sys.stdout = None; print() is then a no-op, so lines still reach the file and sink.
    monkeypatch.setattr(sys, "stdout", None)
    lines = []
    log = tally_probe.Logger(str(tmp_path / "probe.log"), lines.append)
    log("hello")
    log.close()
    assert lines and lines[0].endswith("hello")
    assert (tmp_path / "probe.log").read_text().strip().endswith("hello")


def test_no_arguments_opens_the_window(monkeypatch):
    calls = []
    monkeypatch.setattr(tally_probe, "gui_main", lambda selftest=False: calls.append(selftest) or 0)
    assert tally_probe.main([]) == 0
    assert tally_probe.main(["--selftest"]) == 0
    assert calls == [False, True]


# --- window -----------------------------------------------------------------------

@pytest.fixture(scope="module")
def tk_root():
    tk = pytest.importorskip("tkinter")
    try:
        root = tk.Tk()  # one per process: a second Tk() after destroy() hangs on macOS
    except tk.TclError as exc:
        pytest.skip("no display: {}".format(exc))
    root.withdraw()
    yield root
    root.destroy()


@pytest.fixture
def window(tk_root, tmp_path):
    import tkinter as tk
    top = tk.Toplevel(tk_root)
    win = tally_probe.ProbeWindow(top, "127.0.0.1", out=str(tmp_path))
    shown = []
    win.messagebox = type("Box", (), {
        "showinfo": staticmethod(lambda *a, **k: shown.append(("info", a[1]))),
        "showerror": staticmethod(lambda *a, **k: shown.append(("error", a[1]))),
        "askyesno": staticmethod(lambda *a, **k: True)})
    win.shown = shown
    yield win
    top.destroy()


def pump(win, until, seconds=60):
    deadline = time.time() + seconds
    while not until() and time.time() < deadline:
        win.root.update()
        time.sleep(0.02)
    assert until(), "window did not reach the expected state"


def test_window_connects_runs_and_shows_the_zip(window, fake_tally):
    window.port_var.set(str(fake_tally))
    window.on_connect()
    pump(window, lambda: window.session is not None)
    assert window.company_var.get() == COMPANY
    window.version_var.set("TallyPrime 4.1 Silver")
    window.on_start()
    assert str(window.stop_button["state"]) == "normal"
    pump(window, lambda: window.zip_path is not None)
    manifest = json.loads(read_zip(window.zip_path, "manifest.json"))
    assert manifest["tally_version_reported_by_user"] == "TallyPrime 4.1 Silver"
    assert statuses(window.zip_path)["Q0"] == "PASS"
    assert window.shown[-1][0] == "info" and window.zip_path in window.shown[-1][1]
    assert not window.busy and str(window.stop_button["state"]) == "disabled"


def test_window_stop_still_writes_the_zip(window, fake_tally):
    window.port_var.set(str(fake_tally))
    window.on_connect()
    pump(window, lambda: window.session is not None)
    window.on_start()
    window.on_stop()
    pump(window, lambda: window.zip_path is not None)
    assert "Stopped by the user" in read_zip(window.zip_path, "RESULTS.txt").decode("utf-8")


def test_window_shows_the_connectivity_fix_when_tally_is_closed(window):
    window.port_var.set(str(free_port()))
    window.on_connect()
    pump(window, lambda: window.shown)
    assert window.shown[0][0] == "error" and "Settings > Connectivity" in window.shown[0][1]
    assert str(window.connect_button["state"]) == "normal" and window.session is None
