"""In-process fake TallyPrime HTTP server for connector tests."""

from __future__ import annotations

import html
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


_VOUCHER = re.compile(r"<VOUCHER[\s>].*?</VOUCHER>", re.S)
_BOM = {"utf-16": "\ufeff"}


def _codec(raw: bytes) -> str:
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return "utf-16"
    return "utf-8"


class FakeTallyServer:
    """Answers the connector's requests. The 0.3 year sync (canary, identity, masters, census, AlterID chunks)
    is derived from `ledger_reply`, a whole-year export: its vouchers get AlterIDs 1, 2, ... in order.

    Faults: `altered_during_pull` raises AltVchID after the first chunk (once per True), `chunk_drops` drops
    that many vouchers from the next chunk replies.
    """

    def __init__(self, companies: bytes = DEFAULT_COMPANIES, ledger_reply: bytes = b"<ENVELOPE/>"):
        self.companies = companies
        self.ledger_reply = ledger_reply
        self.bodies = []
        self.altered_during_pull = False
        self.chunk_drops = 0
        self.extra_alter = 0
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
                elif report_id.startswith("TC"):
                    self._reply(outer.year_reply(report_id, body))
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

    def _vouchers(self, text):
        """(text before the vouchers, [voucher texts with an ALTERID], text after)."""
        data = text.find("<DATA>")
        found = list(_VOUCHER.finditer(text, max(data, 0)))
        if not found:
            return text, [], ""
        blocks = [m.group(0).replace("</VOUCHER>", "<ALTERID> {}</ALTERID></VOUCHER>".format(i + 1), 1)
                  if "<ALTERID" not in m.group(0) else m.group(0) for i, m in enumerate(found)]
        return text[:found[0].start()], blocks, text[found[-1].end():]

    def year_reply(self, report_id, body):
        codec = _codec(self.ledger_reply)
        text = self.ledger_reply.decode(codec).lstrip("\ufeff")
        head, blocks, tail = self._vouchers(text)
        company = re.search(r"<SVCURRENTCOMPANY>(.*?)</SVCURRENTCOMPANY>", body).group(1)
        names = re.findall(r'<NAME TYPE="String">\s*([^<]*)</NAME>|<COMPANY NAME="([^"]*)"', self.companies.decode())
        known = [a or b for a, b in names]
        guids = re.findall(r"<GUID[^>]*>\s*([^<]*)</GUID>", self.companies.decode("utf-8"))
        guid = {html.unescape(k): g for k, g in zip(known, guids)}.get(html.unescape(company), "")
        identity = ('<COMPANY NAME="{}"><GUID>{}</GUID><ALTVCHID>{}</ALTVCHID></COMPANY>'.format(
            company, guid, len(blocks) + self.extra_alter))
        if report_id == "TCCanary":
            out = VOUCHER_HEAD.decode() + '<GROUP NAME="Capital Account"><PARENT/></GROUP>' + VOUCHER_TAIL.decode()
        elif report_id == "TCIdentity":
            out = VOUCHER_HEAD.decode() + identity + VOUCHER_TAIL.decode()
        elif report_id == "TCMasters":
            opened = head.index(">", head.index("<COLLECTION", head.index("<DATA>"))) + 1 if blocks else 0
            out = head[:opened] + identity + head[opened:] + tail if blocks else text
        elif report_id == "TCCensus":
            out = head + "".join(re.sub(r"<ALLLEDGERENTRIES\.LIST>.*?</ALLLEDGERENTRIES\.LIST>", "", b, flags=re.S)
                                 for b in blocks) + tail if blocks else text
        else:  # TCChunk
            low = int(re.search(r"\$AlterID &gt; (\d+)", body).group(1))
            high = int(re.search(r"\$AlterID &lt;= (\d+)", body).group(1))
            chosen = [b for i, b in enumerate(blocks, 1) if low < i <= high]
            if self.chunk_drops:
                self.chunk_drops -= 1
                chosen = chosen[1:]
            if self.altered_during_pull:
                self.altered_during_pull = False
                self.extra_alter += 1
            out = head + "".join(chosen) + tail if blocks else text
        return (_BOM.get(codec, "") + out).encode(codec) if codec == "utf-16" else out.encode(codec)

    def stop(self):
        self.server.shutdown()
        self.server.server_close()
