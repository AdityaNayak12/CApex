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
    b'<COMPANY NAME="ABC &amp; Sons Pvt Ltd"><NAME>ABC &amp; Sons Pvt Ltd</NAME></COMPANY>'
    b'</COLLECTION></DATA></BODY></ENVELOPE>'
)
DAYBOOK_UTF16 = (
    '<ENVELOPE><BODY><DATA><TALLYMESSAGE><VOUCHER VCHTYPE="Sales">'
    '<DATE>20250402</DATE><NARRATION>Rs. 1,000 ₹</NARRATION></VOUCHER>'
    '</TALLYMESSAGE></DATA></BODY></ENVELOPE>'
).encode("utf-16")
LINEERROR_XML = b"<ENVELOPE><LINEERROR>Could not find Report 'Profit and Loss'!</LINEERROR></ENVELOPE>"
GENERIC_XML = b"<ENVELOPE><BODY><DATA><TALLYMESSAGE><LEDGER NAME=\"Cash\"/></TALLYMESSAGE></DATA></BODY></ENVELOPE>"


class FakeTally(http.server.BaseHTTPRequestHandler):
    bodies = []

    def log_message(self, *args):
        pass

    def do_GET(self):
        self._reply(b"<RESPONSE>TallyPrime Server is Running</RESPONSE>")

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"])).decode("utf-8")
        FakeTally.bodies.append(body)
        report_id = re.search(r"<ID>(.*?)</ID>", body).group(1)
        if report_id == "List of Companies":
            self._reply(COMPANIES_XML)
        elif report_id == "Day Book":
            self._reply(DAYBOOK_UTF16)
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


def test_dump_saves_raw_bytes_untouched(fake_tally, tmp_path):
    zip_path = run_probe(fake_tally, tmp_path)
    with zipfile.ZipFile(zip_path) as archive:
        names = archive.namelist()
        daybook = [n for n in names if n.endswith("responses/daybook_202504.xml")][0]
        assert archive.read(daybook) == DAYBOOK_UTF16
        companies = [n for n in names if n.endswith("responses/companies.xml")][0]
        assert archive.read(companies) == COMPANIES_XML
        assert any(n.endswith("probe.log") for n in names)
        manifest = json.loads(archive.read([n for n in names if n.endswith("manifest.json")][0]))
    assert manifest["company"] == "ABC & Sons Pvt Ltd"
    assert manifest["tally_banner"] == "<RESPONSE>TallyPrime Server is Running</RESPONSE>"
    by_name = {e["name"]: e for e in manifest["requests"]}
    assert by_name["daybook_202504"]["encoding"].startswith("utf-16")
    assert by_name["daybook_202504"]["tag_counts"] == {"TALLYMESSAGE": 1, "VOUCHER": 1}


def test_only_export_requests_reach_tally(fake_tally, tmp_path):
    run_probe(fake_tally, tmp_path)
    assert FakeTally.bodies
    for body in FakeTally.bodies:
        assert "<TALLYREQUEST>Export</TALLYREQUEST>" in body
        for word in ("Import", "Alter", "Create", "Delete"):
            assert "<TALLYREQUEST>{}".format(word) not in body


def test_day_book_is_split_by_month(fake_tally, tmp_path):
    run_probe(fake_tally, tmp_path)
    daybook = [b for b in FakeTally.bodies if "<ID>Day Book</ID>" in b and 'TYPE="Date">2025' in b]
    periods = [re.findall(r'TYPE="Date">(\d+)<', b) for b in daybook]
    assert periods == [["20250401", "20250430"], ["20250501", "20250531"], ["20250601", "20250630"]]


def test_company_name_is_escaped(fake_tally, tmp_path):
    run_probe(fake_tally, tmp_path)
    assert all("ABC &amp; Sons" in b for b in FakeTally.bodies if "SVCURRENTCOMPANY" in b)


def test_failures_are_recorded_and_do_not_stop_the_run(fake_tally, tmp_path):
    zip_path = run_probe(fake_tally, tmp_path)
    with zipfile.ZipFile(zip_path) as archive:
        manifest = json.loads(archive.read([n for n in archive.namelist() if n.endswith("manifest.json")][0]))
    by_name = {e["name"]: e for e in manifest["requests"]}
    assert "error" in by_name["balance_sheet"]
    assert "Could not find Report" in by_name["profit_and_loss"]["lineerror"]
    assert manifest["failed_requests"] == ["balance_sheet"]
    assert "trial_balance" in by_name and "error" not in by_name["trial_balance"]


def test_unreachable_tally_gives_exact_fix(tmp_path):
    with pytest.raises(tally_probe.ProbeError, match="F1 \\(Help\\) > Settings > Connectivity"):
        run_probe(free_port(), tmp_path)


def test_write_requests_are_refused():
    with pytest.raises(tally_probe.ProbeError):
        tally_probe.assert_read_only("<ENVELOPE><HEADER><TALLYREQUEST>Import</TALLYREQUEST></HEADER></ENVELOPE>")


def test_company_names_extracted_from_reply(tmp_path):
    path = tmp_path / "c.xml"
    path.write_bytes(COMPANIES_XML)
    assert tally_probe.extract_company_names(str(path)) == ["ABC &amp; Sons Pvt Ltd"]


def test_month_ranges_and_default_period():
    assert tally_probe.month_ranges("20250115", "20250310") == [
        ("20250115", "20250131"), ("20250201", "20250228"), ("20250301", "20250310")]
    import datetime as dt
    assert tally_probe.default_period(dt.date(2026, 10, 26)) == ("20250401", "20260331")
    assert tally_probe.default_period(dt.date(2026, 2, 1)) == ("20240401", "20250331")
