"""In-process fake TallyPrime HTTP server for connector tests."""

from __future__ import annotations

import http.server
import re
import threading

COMPANY_REPLY_TEMPLATE = (
    '<ENVELOPE><HEADER><VERSION>1</VERSION><STATUS>1</STATUS></HEADER><BODY>'
    '<DESC><CMPINFO><COMPANY>0</COMPANY><GROUP>0</GROUP><LEDGER>0</LEDGER></CMPINFO></DESC>'
    '<DATA><COLLECTION>{companies}</COLLECTION></DATA></BODY></ENVELOPE>'
)

# One company with NAME as a child element, one with NAME as an attribute; both
# carry the &#4; control-char reference Tally emits in real replies.
COMPANY_A = (
    '<COMPANY><STARTINGFROM TYPE="Date">20240401</STARTINGFROM>'
    '<BOOKSFROM TYPE="Date">20240401</BOOKSFROM>'
    '<NAME TYPE="String">  ABC &amp; Sons Pvt Ltd</NAME>'
    '<GUID TYPE="String">  a64a1111-2222-3333-4444-555566667777</GUID>'
    '<BASICCOMPANYFORMALNAME>&#4; ABC Sons</BASICCOMPANYFORMALNAME></COMPANY>'
)
COMPANY_B = (
    '<COMPANY NAME="Zed Traders">'
    '<BOOKSFROM TYPE="Date">20230401</BOOKSFROM>'
    '<GUID TYPE="String">b77b0000-aaaa-bbbb-cccc-ddddeeeeffff</GUID></COMPANY>'
)

DEFAULT_COMPANIES = COMPANY_REPLY_TEMPLATE.format(companies=COMPANY_A + COMPANY_B).encode("utf-8")
EMPTY_COMPANIES = COMPANY_REPLY_TEMPLATE.format(companies="").encode("utf-8")

VOUCHER_HEAD = b'<ENVELOPE><HEADER><VERSION>1</VERSION><STATUS>1</STATUS></HEADER><BODY><DATA><COLLECTION>'
VOUCHER_TAIL = b"</COLLECTION></DATA></BODY></ENVELOPE>"


def voucher_xml(count: int, narration_bytes: int = 900) -> bytes:
    filler = "x" * narration_bytes
    one = (
        '<VOUCHER VCHTYPE="Journal"><VOUCHERTYPENAME>Journal</VOUCHERTYPENAME>'
        '<DATE TYPE="Date">20250402</DATE><NARRATION>{}</NARRATION>'
        "<ALLLEDGERENTRIES.LIST><LEDGERNAME>Cash</LEDGERNAME><AMOUNT>-1.00</AMOUNT></ALLLEDGERENTRIES.LIST>"
        "</VOUCHER>"
    ).format(filler).encode("utf-8")
    return VOUCHER_HEAD + one * count + VOUCHER_TAIL


class FakeTallyServer:
    def __init__(self, companies: bytes = DEFAULT_COMPANIES, ledger_reply: bytes = b"<ENVELOPE/>"):
        self.companies = companies
        self.ledger_reply = ledger_reply
        self.bodies = []
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                self._reply(b"<RESPONSE>TallyPrime Server is Running</RESPONSE>")

            def do_POST(self):
                raw = self.rfile.read(int(self.headers["Content-Length"]))
                charset = self.headers["Content-Type"].split("charset=")[-1]
                body = raw.decode(charset)
                outer.bodies.append(body)
                report_id = re.search(r"<ID>(.*?)</ID>", body).group(1)
                if report_id == "ProbeCompanies":
                    self._reply(outer.companies)
                elif report_id == "LedgerScrutinyCollection":
                    self._reply(outer.ledger_reply)
                else:
                    self._reply(b"<ENVELOPE/>")

            def _reply(self, payload):
                self.send_response(200)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        self.thread.start()

    def stop(self):
        self.server.shutdown()
        self.server.server_close()
