import http.server
import json
import os
import re
import socket
import sys
import threading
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


def read_manifest(zip_path):
    with zipfile.ZipFile(zip_path) as archive:
        return json.loads(archive.read([n for n in archive.namelist() if n.endswith("manifest.json")][0]))


def test_dump_saves_raw_bytes_untouched(fake_tally, tmp_path):
    zip_path = run_probe(fake_tally, tmp_path)
    with zipfile.ZipFile(zip_path) as archive:
        names = archive.namelist()
        vouchers = [n for n in names if n.endswith("responses/vouchers_202504.xml")][0]
        assert archive.read(vouchers) == VOUCHERS_UTF16
        companies = [n for n in names if n.endswith("responses/companies_collection.xml")][0]
        assert archive.read(companies) == COMPANIES_XML
        assert any(n.endswith("probe.log") for n in names)
    manifest = read_manifest(zip_path)
    assert manifest["probe_version"] == "0.2.0"
    assert manifest["company"] == "ABC & Sons Pvt Ltd"
    assert manifest["companies_seen"] == ["ABC &amp; Sons Pvt Ltd"]
    assert manifest["tally_banner"] == "<RESPONSE>TallyPrime Server is Running</RESPONSE>"
    v = {e["name"]: e for e in manifest["requests"]}["vouchers_202504"]
    assert v["encoding"].startswith("utf-16")
    assert v["tag_counts"] == {"VOUCHER": 1, "ALLLEDGERENTRIES.LIST": 2}
    assert v["voucher_date_range"] == ["20250402", "20250402"]
    assert v["control_char_refs"] == 1
    assert v["has_rupee_sign"] is True


def test_only_export_requests_reach_tally(fake_tally, tmp_path):
    run_probe(fake_tally, tmp_path)
    assert FakeTally.bodies
    for body in FakeTally.bodies:
        assert "<TALLYREQUEST>EXPORT</TALLYREQUEST>" in body.upper()
        for word in ("Import", "Alter", "Create", "Delete"):
            assert "<TALLYREQUEST>{}".format(word) not in body


def test_vouchers_split_by_month_with_tdl_filter(fake_tally, tmp_path):
    run_probe(fake_tally, tmp_path)
    filtered = [b for b in FakeTally.bodies if "<FILTER>ProbeVouchersFilter</FILTER>" in b]
    periods = [re.findall(r'TYPE="Date">(\d+)<', b) for b in filtered]
    # three months, then the first month again as the UTF-16 check
    assert periods == [["20250401", "20250430"], ["20250501", "20250531"],
                       ["20250601", "20250630"], ["20250401", "20250430"]]
    for body in filtered:
        assert "$Date &gt;= ##SVFromDate AND $Date &lt;= ##SVToDate" in body
        assert "AllLedgerEntries.*" in body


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
