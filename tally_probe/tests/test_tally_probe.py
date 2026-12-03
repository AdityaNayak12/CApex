import http.server
import json
import os
import re
import socket
import sys
import threading
import xml.etree.ElementTree as ET
import zipfile

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import tally_probe  # noqa: E402

COMPANIES_XML = (
    b'<ENVELOPE><BODY><DATA><COLLECTION>'
    b'<COMPANY><BOOKSFROM>20240401</BOOKSFROM><NAME>ABC &amp; Sons Pvt Ltd</NAME></COMPANY>'
    b'</COLLECTION></DATA></BODY></ENVELOPE>'
)
VOUCHERS_UTF16 = (
    '<ENVELOPE><BODY><DATA><COLLECTION><VOUCHER VCHTYPE="Sales">'
    '<VOUCHERTYPENAME>Sales</VOUCHERTYPENAME>'
    '<DATE TYPE="Date">20250402</DATE><NARRATION>Rs. 1,000 ₹</NARRATION>'
    '<GSTCLASS>&#4; Not Applicable</GSTCLASS>'
    '<ALLLEDGERENTRIES.LIST><LEDGERNAME>Cash</LEDGERNAME><AMOUNT>-1000.00</AMOUNT></ALLLEDGERENTRIES.LIST>'
    '<ALLLEDGERENTRIES.LIST><LEDGERNAME>Sales</LEDGERNAME><AMOUNT>1000.00</AMOUNT></ALLLEDGERENTRIES.LIST>'
    '</VOUCHER></COLLECTION></DATA></BODY></ENVELOPE>'
).encode("utf-16")
LINEERROR_XML = b"<ENVELOPE><LINEERROR>Could not find Report 'Profit and Loss'!</LINEERROR></ENVELOPE>"
GENERIC_XML = b"<ENVELOPE><BODY><DATA><TALLYMESSAGE><LEDGER NAME=\"Cash\"/></TALLYMESSAGE></DATA></BODY></ENVELOPE>"


class FakeTally(http.server.BaseHTTPRequestHandler):
    bodies = []
    raw_bodies = []

    def log_message(self, *args):
        pass

    def do_GET(self):
        self._reply(b"<RESPONSE>TallyPrime Server is Running</RESPONSE>")

    def do_POST(self):
        raw = self.rfile.read(int(self.headers["Content-Length"]))
        charset = self.headers["Content-Type"].split("charset=")[-1]
        body = raw.decode(charset)
        FakeTally.bodies.append(body)
        FakeTally.raw_bodies.append(raw)
        report_id = re.search(r"<ID>(.*?)</ID>", body).group(1)
        if report_id == "ProbeCompanies":
            self._reply(COMPANIES_XML)
        elif report_id == "ProbeVouchers":
            self._reply(VOUCHERS_UTF16)
        elif report_id == "Profit and Loss":
            self._reply(LINEERROR_XML)
        elif report_id == "Balance Sheet":
            self.connection.close()  # simulate a dropped connection
        else:
            self._reply(GENERIC_XML)

    def _reply(self, payload):
        self.send_response(200)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


@pytest.fixture
def fake_tally():
    FakeTally.bodies = []
    FakeTally.raw_bodies = []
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
    args = tally_probe.parse_args([
        "--host", "127.0.0.1", "--port", str(port), "--out", str(out), "--yes",
        "--company", "ABC & Sons Pvt Ltd", "--from", "20250401", "--to", "20250630",
        *extra,
    ])
    return tally_probe.run(args)


def read_zip_path(out):
    return str(sorted(out.glob("tally_probe_*.zip"))[-1])


def read_manifest(zip_path):
    with zipfile.ZipFile(zip_path) as archive:
        return json.loads(archive.read([n for n in archive.namelist() if n.endswith("manifest.json")][0]))


def test_dump_saves_raw_bytes_untouched(fake_tally, tmp_path):
    zip_path = run_probe(fake_tally, tmp_path)
    with zipfile.ZipFile(zip_path) as archive:
        names = archive.namelist()
        vouchers = [n for n in names if n.endswith("responses/filter_longdates_202504.xml")][0]
        assert archive.read(vouchers) == VOUCHERS_UTF16
        companies = [n for n in names if n.endswith("responses/companies_collection.xml")][0]
        assert archive.read(companies) == COMPANIES_XML
        assert any(n.endswith("probe.log") for n in names)
    manifest = read_manifest(zip_path)
    assert manifest["probe_version"] == "0.5.0"
    assert manifest["company"] == "ABC & Sons Pvt Ltd"
    assert manifest["companies_seen"] == ["ABC & Sons Pvt Ltd"]
    assert manifest["tally_banner"] == "<RESPONSE>TallyPrime Server is Running</RESPONSE>"
    v = {e["name"]: e for e in manifest["requests"]}["filter_longdates_202504"]
    assert v["encoding"].startswith("utf-16")
    assert v["tag_counts"] == {"VOUCHER": 1, "ALLLEDGERENTRIES.LIST": 2}
    assert v["voucher_date_range"] == ["20250402", "20250402"]
    assert v["control_char_refs"] == 1
    assert v["has_rupee_sign"] is True
    assert v["voucher_count"] == 1
    assert v["bytes_per_voucher"] == v["bytes"]


def test_only_export_requests_reach_tally(fake_tally, tmp_path):
    run_probe(fake_tally, tmp_path)
    assert FakeTally.bodies
    for body in FakeTally.bodies:
        assert "<TALLYREQUEST>EXPORT</TALLYREQUEST>" in body.upper()
        for word in ("Import", "Alter", "Create", "Delete"):
            assert "<TALLYREQUEST>{}".format(word) not in body


FILTER_TAG = "<FILTER>ProbeVouchersFilter</FILTER>"
ISBETWEEN = "$$IsBetween:$Date:##SVFromDate:##SVToDate"
IN_PERIOD = "$Date &gt;= ##SVFromDate AND $Date &lt;= ##SVToDate"


def test_all_bodies_are_export_only_and_well_formed(fake_tally, tmp_path):
    run_probe(fake_tally, tmp_path)
    assert FakeTally.bodies
    for body in FakeTally.bodies:
        ET.fromstring(body)  # raises on malformed XML
        assert "<TALLYREQUEST>EXPORT</TALLYREQUEST>" in body.upper()


def test_slim_request_names_voucher_subfields_only(fake_tally, tmp_path):
    run_probe(fake_tally, tmp_path)
    slim = [b for b in FakeTally.bodies if "<ID>LedgerScrutinyCollection</ID>" in b and "BillAllocations" in b]
    assert len(slim) == 1
    body = slim[0]
    assert "<ID>LedgerScrutinyCollection</ID>" in body
    for field in ("GUID", "VCHKEY", "MasterID", "AlterID", "VoucherKey", "VoucherNumber", "Date",
                  "EffectiveDate", "VoucherTypeName", "PartyLedgerName", "Narration", "IsCancelled",
                  "IsOptional", "AllLedgerEntries.LedgerName", "AllLedgerEntries.Amount",
                  "AllLedgerEntries.IsDeemedPositive", "AllLedgerEntries.BillAllocations.*"):
        assert field in body
    assert "AllLedgerEntries.*" not in body
    for field in ("ReservedName", "IsRevenue", "IsDeemedPositive", "AffectsGrossProfit"):
        assert field in body
    assert "<TYPE>Group</TYPE>" in body and "<TYPE>Ledger</TYPE>" in body and "<TYPE>Voucher</TYPE>" in body
    assert 'TYPE="Date">1-Apr-2025<' in body and 'TYPE="Date">30-Jun-2025<' in body


def test_slim_request_is_in_the_plan_once_with_backend_request(fake_tally, tmp_path):
    names = [p[0] for p in tally_probe.build_plan("X", "20250401", "20260331")]
    assert names.count("slim_ledger_request") == 1
    assert names.count("backend_ledger_request") == 1


def test_nine_filter_experiments_with_right_formulas_and_dates(fake_tally, tmp_path):
    manifest = read_manifest(run_probe(fake_tally, tmp_path))
    names = [e["name"] for e in manifest["requests"]]
    expected = ["filter_{}_{}".format(v, m) for m in ("202504", "202506", "202505")
                for v in ("isbetween", "longdates", "literals")]
    assert [n for n in names if n.startswith("filter_")] == expected
    with zipfile.ZipFile(read_zip_path(tmp_path)) as archive:
        def request_body(name):
            return archive.read([n for n in archive.namelist() if n.endswith("requests/{}.xml".format(name))][0]).decode("utf-8")
        months = {"202504": ("20250401", "20250430", "1-Apr-2025", "30-Apr-2025"),
                  "202505": ("20250501", "20250531", "1-May-2025", "31-May-2025"),
                  "202506": ("20250601", "20250630", "1-Jun-2025", "30-Jun-2025")}
        for yyyymm, (f, t, lf, lt) in months.items():
            iso = request_body("filter_isbetween_" + yyyymm)
            assert ISBETWEEN in iso and re.findall(r'TYPE="Date">([^<]+)<', iso) == [f, t]
            long_ = request_body("filter_longdates_" + yyyymm)
            assert IN_PERIOD in long_ and re.findall(r'TYPE="Date">([^<]+)<', long_) == [lf, lt]
            lit = request_body("filter_literals_" + yyyymm)
            formula = '$Date &gt;= $$Date:"{}" AND $Date &lt;= $$Date:"{}"'.format(lf, lt)
            assert formula in lit and re.findall(r'TYPE="Date">([^<]+)<', lit) == [f, t]
            for body in (iso, long_, lit):
                assert FILTER_TAG in body and "AllLedgerEntries.*" in body
                ET.fromstring(body)


def test_filter_experiments_skip_months_that_do_not_exist():
    names = [p[0] for p in tally_probe.build_plan("X", "20250401", "20250515")]
    filters = [n for n in names if n.startswith("filter_")]
    assert len(filters) == 6
    assert not any(n.endswith("_202506") for n in filters)
    assert "utf16_month2" in names
    names = [p[0] for p in tally_probe.build_plan("X", "20250401", "20250430")]
    assert len([n for n in names if n.startswith("filter_")]) == 3
    assert "utf16_month2" not in names


def test_no_per_month_0_2_requests_remain(fake_tally, tmp_path):
    manifest = read_manifest(run_probe(fake_tally, tmp_path))
    names = [e["name"] for e in manifest["requests"]]
    assert not [n for n in names if re.match(r"vouchers_\d{6}", n)]
    assert "vouchers_fullperiod_unfiltered" in names
    for keep in ("companies_collection", "masters_all", "masters_ledgers", "masters_groups_collection",
                 "masters_stockitems_collection", "masters_vouchertypes_collection", "trial_balance",
                 "balance_sheet", "profit_and_loss", "backend_ledger_request"):
        assert keep in names


def test_utf16_month2_is_month_two_longdates_in_utf16(fake_tally, tmp_path):
    manifest = read_manifest(run_probe(fake_tally, tmp_path))
    by_name = {e["name"]: e for e in manifest["requests"]}
    assert by_name["utf16_month2"]["request_encoding"] == "utf-16"
    assert [e["name"] for e in manifest["requests"] if e["request_encoding"] == "utf-16"] == ["utf16_month2"]
    utf16 = [raw for raw in FakeTally.raw_bodies if raw.startswith((b"\xff\xfe", b"\xfe\xff"))]
    assert len(utf16) == 1
    body = utf16[0].decode("utf-16")
    assert IN_PERIOD in body
    assert re.findall(r'TYPE="Date">([^<]+)<', body) == ["1-May-2025", "31-May-2025"]


def test_voucher_responses_get_count_and_bytes_per_voucher(fake_tally, tmp_path):
    manifest = read_manifest(run_probe(fake_tally, tmp_path))
    by_name = {e["name"]: e for e in manifest["requests"]}
    for name in ("filter_isbetween_202504", "filter_longdates_202505", "filter_literals_202506",
                 "utf16_month2", "vouchers_fullperiod_unfiltered"):
        entry = by_name[name]
        assert entry["voucher_count"] == 1
        assert entry["bytes_per_voucher"] == entry["bytes"]
    assert by_name["masters_all"]["voucher_count"] == 0
    assert "bytes_per_voucher" not in by_name["masters_all"]


def test_summarize_counts_vouchers_by_type_name(tmp_path):
    path = tmp_path / "r.xml"
    path.write_bytes(b"<E><VOUCHER>0</VOUCHER><VOUCHERTYPENAME>A</VOUCHERTYPENAME>"
                     b"<vouchertypename>B</vouchertypename><X>" + b"z" * 100 + b"</X></E>")
    summary = tally_probe.summarize(str(path))
    assert summary["voucher_count"] == 2
    assert summary["bytes_per_voucher"] == path.stat().st_size // 2


def test_dropped_requests_are_not_sent(fake_tally, tmp_path):
    run_probe(fake_tally, tmp_path)
    ids = [re.search(r"<ID>(.*?)</ID>", b).group(1) for b in FakeTally.bodies]
    assert "Day Book" not in ids and "List of Companies" not in ids
    vouchers = [b for b in FakeTally.bodies if "<TYPE>Voucher</TYPE>" in b]
    assert vouchers and all("<FETCH>*</FETCH>" not in b for b in vouchers)


def test_ledgers_fetch_balances_explicitly(fake_tally, tmp_path):
    run_probe(fake_tally, tmp_path)
    ledgers = [b for b in FakeTally.bodies if "<ID>ProbeLedgers</ID>" in b]
    assert len(ledgers) == 1
    assert "OpeningBalance, ClosingBalance" in ledgers[0]


def test_utf16_request_is_sent_as_utf16(fake_tally, tmp_path):
    run_probe(fake_tally, tmp_path)
    utf16 = [raw for raw in FakeTally.raw_bodies if raw.startswith((b"\xff\xfe", b"\xfe\xff"))]
    assert len(utf16) == 1


def test_backend_request_matches_backend_builder():
    backend = os.path.join(os.path.dirname(__file__), "..", "..", "backend")
    sys.path.insert(0, backend)
    try:
        from app.ingestion.tally_http import build_ledger_request
    except Exception as exc:
        pytest.skip("backend not importable here: {}".format(exc))
    import datetime as dt
    expected = build_ledger_request("ABC & Sons", dt.date(2025, 4, 1), dt.date(2026, 3, 31)).decode("utf-8")
    assert tally_probe.backend_ledger_request("ABC & Sons", "20250401", "20260331") == expected


def test_failures_are_recorded_and_do_not_stop_the_run(fake_tally, tmp_path):
    manifest = read_manifest(run_probe(fake_tally, tmp_path))
    by_name = {e["name"]: e for e in manifest["requests"]}
    assert "error" in by_name["balance_sheet"]
    assert "Could not find Report" in by_name["profit_and_loss"]["lineerror"]
    assert manifest["failed_requests"] == ["balance_sheet"]
    assert "error" not in by_name["vouchers_fullperiod_unfiltered"]


def test_unreachable_tally_gives_exact_fix(tmp_path):
    with pytest.raises(tally_probe.ProbeError, match="F1 \\(Help\\) > Settings > Connectivity"):
        run_probe(free_port(), tmp_path)


def test_write_requests_are_refused():
    with pytest.raises(tally_probe.ProbeError):
        tally_probe.assert_read_only("<ENVELOPE><HEADER><TALLYREQUEST>Import</TALLYREQUEST></HEADER></ENVELOPE>")


def test_month_ranges_and_default_period():
    assert tally_probe.month_ranges("20250115", "20250310") == [
        ("20250115", "20250131"), ("20250201", "20250228"), ("20250301", "20250310")]
    import datetime as dt
    assert tally_probe.default_period(dt.date(2026, 10, 26)) == ("20250401", "20260331")
    assert tally_probe.default_period(dt.date(2026, 2, 1)) == ("20240401", "20250331")


TRICKY_COMPANY = "A & B <Ltd>"


def test_bills_request_shape_and_escaping():
    body = tally_probe.bills_request(TRICKY_COMPANY, "20250401", "20260331")
    tally_probe.assert_read_only(body)
    root = ET.fromstring(body)
    assert root.find(".//SVCURRENTCOMPANY").text == TRICKY_COMPANY
    assert root.find(".//SVTODATE").text == "31-Mar-2026"
    assert root.find(".//COLLECTION/TYPE").text == "Bills"
    assert root.find(".//COLLECTION/FETCH").text == (
        "Name, Parent, BillDate, ClosingBalance, BillCreditPeriod, IsAdvance")


def test_ledger_bills_request_shape_and_escaping():
    body = tally_probe.ledger_bills_request(TRICKY_COMPANY, "20250401", "20260331")
    tally_probe.assert_read_only(body)
    root = ET.fromstring(body)
    assert root.find(".//SVCURRENTCOMPANY").text == TRICKY_COMPANY
    fetches = {c.find("TYPE").text: c.find("FETCH").text
               for c in root.iter("COLLECTION") if c.find("TYPE") is not None}
    assert fetches["Ledger"] == "Name, Parent, OpeningBalance, ClosingBalance, IsBillWiseOn, BillAllocations.*"
    assert fetches["Voucher"] == (
        "Date, VoucherNumber, VoucherTypeName, AllLedgerEntries.LedgerName, AllLedgerEntries.Amount, "
        "AllLedgerEntries.IsDeemedPositive, AllLedgerEntries.BillAllocations.*")


def test_run_registers_bill_requests_and_survives_their_failure(fake_tally, tmp_path):
    names = [p[0] for p in tally_probe.build_plan("X", "20250401", "20260331")]
    assert names.count("bills_collection") == 1 and names.count("ledger_bills_request") == 1
    manifest = read_manifest(run_probe(fake_tally, tmp_path))
    by_name = {e["name"]: e for e in manifest["requests"]}
    assert "response_file" in by_name["bills_collection"]
    assert "response_file" in by_name["ledger_bills_request"]


FULL_YEAR = tally_probe.build_plan("X", "20250401", "20260331")
PLAN = {name: body for name, _, body, _ in FULL_YEAR}


def static_dates(body):
    return re.findall(r'TYPE="Date">([^<]+)<', body)


def test_february_gets_the_three_filter_experiments():
    for variant in ("isbetween", "longdates", "literals"):
        assert "filter_{}_202602".format(variant) in PLAN
    assert static_dates(PLAN["filter_longdates_202602"]) == ["1-Feb-2026", "28-Feb-2026"]
    assert static_dates(PLAN["filter_isbetween_202602"]) == ["20260201", "20260228"]
    names = [n for n, *_ in FULL_YEAR if n.startswith("filter_")]
    assert len(names) == 12 and names[-3:] == ["filter_isbetween_202602", "filter_longdates_202602",
                                               "filter_literals_202602"]


def test_core_requests_are_the_planned_profile_with_each_filter():
    formulas = {"isbetween": ISBETWEEN, "longdates": IN_PERIOD,
                "literals": '$Date &gt;= $$Date:"1-Apr-2025" AND $Date &lt;= $$Date:"30-Jun-2025"'}
    for variant, formula in formulas.items():
        body = PLAN["core_" + variant]
        tally_probe.assert_read_only(body)
        root = ET.fromstring(body)
        assert static_dates(body) == ["1-Apr-2025", "30-Jun-2025"]
        collections = {c.get("NAME"): c for c in root.iter("COLLECTION") if c.get("NAME")}
        vouchers = collections["LedgerScrutinyVouchers"]
        assert vouchers.find("FETCH").text == tally_probe.CORE_VOUCHER_FETCH
        assert vouchers.find("FILTER").text == "LedgerScrutinyVouchersFilter"
        assert collections["LedgerScrutinyLedgers"].find("FILTER") is None
        assert root.find(".//SYSTEM[@NAME='LedgerScrutinyVouchersFilter']").text == formula.replace(
            "&gt;", ">").replace("&lt;", "<")
    assert "BillAllocations" not in tally_probe.CORE_VOUCHER_FETCH
    assert "AllLedgerEntries.*" not in tally_probe.CORE_VOUCHER_FETCH
    assert "AllLedgerEntries.LedgerName" in tally_probe.CORE_VOUCHER_FETCH


def test_gst_request_filters_by_date_and_voucher_type():
    body = PLAN["gst_vouchers_202505"]  # first 31-day month: the 0.2 date filter worked there
    tally_probe.assert_read_only(body)
    root = ET.fromstring(body)
    assert static_dates(body) == ["20250501", "20250531"]
    assert root.find(".//COLLECTION/FILTER").text == "ProbeGstVouchersFilter, ProbeGstVouchersFilter1"
    systems = {s.get("NAME"): s.text for s in root.iter("SYSTEM")}
    assert systems["ProbeGstVouchersFilter"] == IN_PERIOD.replace("&gt;", ">").replace("&lt;", "<")
    assert systems["ProbeGstVouchersFilter1"] == tally_probe.GST_TYPE_FORMULA
    assert "PartyGSTIN" in root.find(".//COLLECTION/FETCH").text


def test_ledger_balance_requests_cover_three_periods():
    assert static_dates(PLAN["ledger_balances_fullperiod"]) == ["1-Apr-2025", "31-Mar-2026"]
    assert static_dates(PLAN["ledger_balances_partyear"]) == ["1-Apr-2025", "30-Jun-2025"]
    assert static_dates(PLAN["ledger_balances_prior_year"]) == ["1-Apr-2024", "31-Mar-2025"]
    assert tally_probe.year_earlier("20240229") == "20230228"


def test_design_requests_run_before_the_heavy_full_period_pulls():
    names = [n for n, *_ in FULL_YEAR]
    heavy = names.index("backend_ledger_request")
    assert names[heavy:] == ["backend_ledger_request", "slim_ledger_request", "bills_collection",
                             "ledger_bills_request", "vouchers_fullperiod_unfiltered"]
    for name in ("core_literals", "gst_vouchers_202505", "ledger_balances_prior_year", "filter_literals_202602"):
        assert names.index(name) < heavy


def test_summary_counts_voucher_types(tmp_path):
    path = tmp_path / "r.xml"
    path.write_bytes(b'<E><VOUCHERTYPENAME TYPE="String">Sales</VOUCHERTYPENAME><VOUCHERTYPENAME>Sales</VOUCHERTYPENAME>'
                     b'<VOUCHERTYPENAME TYPE="String">Sales &amp; Returns</VOUCHERTYPENAME></E>')
    assert tally_probe.summarize(str(path))["voucher_types"] == {"Sales": 2, "Sales & Returns": 1}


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


def pump(win, until, seconds=30):
    import time
    deadline = time.time() + seconds
    while not until() and time.time() < deadline:
        win.root.update()
        time.sleep(0.02)
    assert until(), "window did not reach the expected state"


def test_window_connects_exports_and_shows_the_zip(window, fake_tally, tmp_path):
    window.port_var.set(str(fake_tally))
    window.on_connect()
    pump(window, lambda: window.session is not None)
    assert window.company_var.get() == "ABC & Sons Pvt Ltd"
    assert str(window.start_button["state"]) == "normal"
    window.from_var.set("20250401")
    window.to_var.set("20250630")
    window.version_var.set("TallyPrime 4.1 Silver")
    window.on_start()
    pump(window, lambda: window.zip_path is not None)
    manifest = read_manifest(window.zip_path)
    assert manifest["company"] == "ABC & Sons Pvt Ltd"
    assert manifest["tally_version_reported_by_user"] == "TallyPrime 4.1 Silver"
    assert window.shown[-1][0] == "info" and window.zip_path in window.shown[-1][1]
    assert "Send this file back" in window.log_box.get("1.0", "end")
    assert not window.busy


def test_window_shows_the_connectivity_fix_when_tally_is_closed(window):
    window.port_var.set(str(free_port()))
    window.on_connect()
    pump(window, lambda: window.shown)
    assert window.shown[0][0] == "error" and "Settings > Connectivity" in window.shown[0][1]
    assert str(window.connect_button["state"]) == "normal" and window.session is None


def test_window_rejects_bad_dates_without_losing_the_session(window, fake_tally):
    window.port_var.set(str(fake_tally))
    window.on_connect()
    pump(window, lambda: window.session is not None)
    window.from_var.set("2025-04-01")
    window.on_start()
    pump(window, lambda: window.shown)
    assert "YYYYMMDD" in window.shown[0][1]
    assert str(window.start_button["state"]) == "normal"
