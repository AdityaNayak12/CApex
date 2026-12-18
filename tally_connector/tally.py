"""Read-only TallyPrime transport and helpers.

Vendored from tally_probe/tally_probe.py (assert_read_only, tcp_open,
server_banner, post_to_file, company_collection_request, extract of company
names) and from backend/app/ingestion/tally_http.py (build_ledger_request,
which must stay byte-identical; see backend/tests/test_connector_request_parity.py).

Standard library only.
"""

from __future__ import annotations

import codecs
import hashlib
import logging
import re
import socket
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import date
from typing import List, Optional, Tuple, Union
from xml.sax.saxutils import escape

from .config import Config

log = logging.getLogger("tally_connector.tally")

READ_CHUNK_BYTES = 1024 * 1024
NO_COMPANY_HINT = "Open the company in Tally, then run check again."
# The company list is tiny; a hung Tally must not hold the GUI busy (and Pair disabled) for the full export timeout.
COMPANY_LIST_TIMEOUT_S = 30.0


class TallyError(Exception):
    pass


class CompanyNotLoadedError(TallyError):
    pass


def fix_text(port: int) -> str:
    return (
        "Fix: open Tally, press F1 (Help) > Settings > Connectivity, set 'TallyPrime acts as' "
        "to Server or Both, port {port}, then restart Tally and open the company you want to export."
    ).format(port=port)


# --- Safety -------------------------------------------------------------------

def assert_read_only(body: Union[str, bytes]) -> None:
    text = body.decode("utf-8", "replace") if isinstance(body, (bytes, bytearray)) else body
    upper = text.upper()
    if "<TALLYREQUEST>EXPORT</TALLYREQUEST>" not in upper:
        raise TallyError("Refusing to send a non-Export request to Tally.")
    for word in ("IMPORT", "ALTER", "CREATE", "DELETE"):
        if "<TALLYREQUEST>{}".format(word) in upper or "ACTION=\"{}\"".format(word) in upper:
            raise TallyError("Refusing to send a write request to Tally.")


# --- Transport ----------------------------------------------------------------

# Never route localhost Tally traffic through a system/corporate proxy.
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def tcp_open(host: str, port: int, timeout: float = 3) -> bool:
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except OSError:
        return False


def server_banner(host: str, port: int) -> str:
    """GET / returns e.g. 'TallyPrime Server is Running'."""
    try:
        with _OPENER.open("http://{}:{}/".format(host, port), timeout=10) as resp:
            return resp.read(4096).decode("utf-8", "replace").strip()
    except Exception as exc:  # banner is informational only
        return "unavailable: {}".format(type(exc).__name__)


def _prepare(body: Union[str, bytes], port: int, host: str, encoding: str):
    assert_read_only(body)
    data = body if isinstance(body, (bytes, bytearray)) else body.encode(encoding)
    return urllib.request.Request(
        "http://{}:{}/".format(host, port),
        data=bytes(data),
        headers={"Content-Type": "text/xml;charset={}".format(encoding)},
    )


def _translate(exc: BaseException, port: int) -> TallyError:
    reason = getattr(exc, "reason", exc)
    if isinstance(exc, ConnectionRefusedError) or isinstance(reason, ConnectionRefusedError):
        return TallyError("Cannot reach Tally on port {}. {}".format(port, fix_text(port)))
    if isinstance(exc, (socket.timeout, TimeoutError)) or isinstance(reason, (socket.timeout, TimeoutError)):
        return TallyError("Tally did not reply in time (port {}).".format(port))
    if isinstance(exc, urllib.error.HTTPError):
        return TallyError("Tally answered HTTP {}.".format(exc.code))
    return TallyError("Tally request failed: {}.".format(type(reason).__name__))


def post(host: str, port: int, body: Union[str, bytes], timeout: float, encoding: str = "utf-8") -> bytes:
    """POST an Export request to Tally and return the raw reply bytes."""
    request = _prepare(body, port, host, encoding)
    started = time.monotonic()
    try:
        with _OPENER.open(request, timeout=timeout) as resp:
            return resp.read()
    except TallyError:
        raise
    except Exception as exc:  # URLError, HTTPError, OSError, http.client.HTTPException
        # _translate keeps the message short for users; the file log keeps the real cause.
        log.warning("Tally request failed after %.1fs (timeout %ss): %r",
                    time.monotonic() - started, timeout, exc)
        raise _translate(exc, port) from None


def post_to_file(host: str, port: int, body: Union[str, bytes], timeout: float, out_path: str,
                 encoding: str = "utf-8") -> int:
    """POST an Export request and stream the raw reply to out_path. Returns bytes written."""
    request = _prepare(body, port, host, encoding)
    size = 0
    started = time.monotonic()
    try:
        with _OPENER.open(request, timeout=timeout) as resp:
            with open(out_path, "wb") as out:
                while True:
                    chunk = resp.read(READ_CHUNK_BYTES)
                    if not chunk:
                        break
                    out.write(chunk)
                    size += len(chunk)
    except TallyError:
        raise
    except Exception as exc:
        log.warning("Tally export failed after %.1fs (timeout %ss) with %d bytes received: %r",
                    time.monotonic() - started, timeout, size, exc)
        raise _translate(exc, port) from None
    log.info("Tally export: %d bytes in %.1fs", size, time.monotonic() - started)
    return size


# --- Reply decoding -----------------------------------------------------------

def sniff_codec(head: bytes) -> str:
    if head.startswith((b"\xff\xfe", b"\xfe\xff")):
        return "utf-16"
    if head.startswith(b"\xef\xbb\xbf"):
        return "utf-8-sig"
    if len(head) > 1 and head[1:2] == b"\x00":
        return "utf-16-le"
    if len(head) > 1 and head[0:1] == b"\x00":
        return "utf-16-be"
    return "utf-8"


def decode_reply(raw: bytes) -> str:
    return raw.decode(sniff_codec(raw[:4096]), "replace").lstrip("﻿")


# --- Companies ----------------------------------------------------------------

# Tally writes control characters as numeric references (e.g. &#4;), which are
# illegal in XML 1.0.
_CONTROL_REF = re.compile(
    r"&#(?:[xX]0*(?:[0-8bBcCeEfF]|1[0-9a-fA-F])|0*(?:[0-8]|1[124-9]|2[0-9]|3[01]));")
_CONTROL_CHAR = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f]")
_XML_DECL = re.compile(r"^\s*<\?xml[^>]*\?>")
# DESC/CMPINFO holds object counts such as <COMPANY>0</COMPANY>, not objects.
_CMPINFO = re.compile(r"<CMPINFO\b.*?</CMPINFO>", re.IGNORECASE | re.DOTALL)


def clean_reply_text(text: str) -> str:
    text = _XML_DECL.sub("", text)
    text = _CONTROL_REF.sub("", text)
    text = _CONTROL_CHAR.sub("", text)
    return _CMPINFO.sub("", text)


@dataclass
class Company:
    name: str
    guid: str = ""
    books_from: str = ""  # YYYYMMDD exactly as Tally returns it ("" when absent)


def company_collection_request() -> str:
    # ID/collection name kept as proven on a real TallyPrime in the probe.
    return _envelope_collection(
        "ProbeCompanies", "Company", "Name, GUID, StartingFrom, BooksFrom, BasicCompanyFormalName")


def _envelope_collection(name: str, object_type: str, fetch: str) -> str:
    return (
        "<ENVELOPE>"
        "<HEADER><VERSION>1</VERSION><TALLYREQUEST>Export</TALLYREQUEST>"
        "<TYPE>Collection</TYPE><ID>{name}</ID></HEADER>"
        "<BODY><DESC><STATICVARIABLES>"
        "<SVEXPORTFORMAT>$$SysName:XML</SVEXPORTFORMAT>"
        "</STATICVARIABLES>"
        "<TDL><TDLMESSAGE>"
        '<COLLECTION NAME="{name}" ISINITIALIZE="Yes">'
        "<TYPE>{type}</TYPE><FETCH>{fetch}</FETCH>"
        "</COLLECTION>"
        "</TDLMESSAGE></TDL></DESC></BODY>"
        "</ENVELOPE>"
    ).format(name=name, type=object_type, fetch=fetch)


def _text(element) -> str:
    return (element.text or "").strip() if element is not None else ""


def parse_companies(raw: bytes) -> List[Company]:
    text = clean_reply_text(decode_reply(raw))
    try:
        root = ET.fromstring(text.encode("utf-8"))
    except ET.ParseError as exc:
        raise TallyError("Could not read Tally's company list ({}).".format(exc)) from None
    lineerror = root.find(".//LINEERROR")
    if lineerror is not None:
        raise TallyError("Tally replied with an error: {}".format(_text(lineerror)[:300]))
    companies: List[Company] = []
    seen = set()
    for element in root.iter("COMPANY"):
        children = list(element)
        if not children and not element.get("NAME"):
            continue  # count placeholder, not a company
        name = _text(element.find("NAME")) or (element.get("NAME") or "").strip()
        if not name:
            continue
        guid = _text(element.find("GUID"))
        key = guid.lower() or name
        if key in seen:
            continue
        seen.add(key)
        companies.append(Company(name=name, guid=guid, books_from=_text(element.find("BOOKSFROM"))))
    return companies


def list_companies(cfg: Config) -> List[Company]:
    raw = post(cfg.tally_host, cfg.tally_port, company_collection_request(),
               min(cfg.tally_timeout_s, COMPANY_LIST_TIMEOUT_S))
    return parse_companies(raw)


@dataclass
class PreflightResult:
    reachable: bool
    banner: str = ""
    companies: List[Company] = field(default_factory=list)
    fix_hint: str = ""


def preflight(cfg: Config) -> PreflightResult:
    if not tcp_open(cfg.tally_host, cfg.tally_port):
        return PreflightResult(False, "", [], fix_text(cfg.tally_port))
    banner = server_banner(cfg.tally_host, cfg.tally_port)
    try:
        companies = list_companies(cfg)
    except TallyError as exc:
        return PreflightResult(True, banner, [], str(exc))
    return PreflightResult(True, banner, companies, "" if companies else NO_COMPANY_HINT)


def verify_company_loaded(cfg: Config, guid_or_name: str) -> Company:
    wanted = (guid_or_name or "").strip().casefold()
    companies = list_companies(cfg)
    for company in companies:
        if wanted and wanted in (company.guid.casefold(), company.name.casefold()):
            return company
    raise CompanyNotLoadedError(
        "Company {!r} is not open in Tally. Open it in Tally, then try again.".format(guid_or_name))


# --- Ledger export ------------------------------------------------------------

def _tally_date(value: date) -> str:
    # Same output as the backend's strftime("%-d-%b-%Y"), which Windows rejects.
    return "{}-{}-{}".format(value.day, value.strftime("%b"), value.year)


def build_ledger_request(company_name: str, period_start: date, period_end: date) -> bytes:
    """Build one read-only TDL request for account master data and vouchers."""
    company = escape(company_name)
    return f"""<ENVELOPE>
  <HEADER><VERSION>1</VERSION><TALLYREQUEST>EXPORT</TALLYREQUEST><TYPE>COLLECTION</TYPE><ID>LedgerScrutinyCollection</ID></HEADER>
  <BODY><DESC>
    <STATICVARIABLES>
      <SVCURRENTCOMPANY>{company}</SVCURRENTCOMPANY>
      <SVFROMDATE TYPE="Date">{_tally_date(period_start)}</SVFROMDATE>
      <SVTODATE TYPE="Date">{_tally_date(period_end)}</SVTODATE>
      <SVEXPORTFORMAT>$$SysName:XML</SVEXPORTFORMAT>
    </STATICVARIABLES>
    <TDL><TDLMESSAGE>
      <COLLECTION NAME="LedgerScrutinyCollection" ISINITIALIZE="Yes">
        <COLLECTION>LedgerScrutinyLedgers, LedgerScrutinyGroups, LedgerScrutinyVouchers</COLLECTION>
      </COLLECTION>
      <COLLECTION NAME="LedgerScrutinyGroups" ISINITIALIZE="Yes">
        <TYPE>Group</TYPE>
        <FETCH>Name, GUID, MasterID, Parent, ReservedName, IsRevenue, IsDeemedPositive, AffectsGrossProfit</FETCH>
      </COLLECTION>
      <COLLECTION NAME="LedgerScrutinyLedgers" ISINITIALIZE="Yes">
        <TYPE>Ledger</TYPE>
        <FETCH>Name, GUID, MasterID, Parent, OpeningBalance, ClosingBalance, IncomeTaxNumber, IsTDSApplicable, TDSApplicable, TDSRateName, TDSDeducteeType, TaxType, TDSDeducteeIsSpecialRate, TDSDeducteeSpecialRate, PartyGSTIN, LedGSTRegDetails.GSTIN, LedGSTRegDetails.ApplicableFrom</FETCH>
      </COLLECTION>
      <COLLECTION NAME="LedgerScrutinyVouchers" ISINITIALIZE="Yes">
        <TYPE>Voucher</TYPE>
        <FETCH>GUID, VCHKEY, MasterID, VoucherNumber, Date, VoucherTypeName, Narration, Reference, ReferenceDate, PartyGSTIN, AllLedgerEntries.LedgerName, AllLedgerEntries.Amount, AllLedgerEntries.IsDeemedPositive</FETCH>
      </COLLECTION>
    </TDLMESSAGE></TDL>
  </DESC></BODY>
</ENVELOPE>""".encode("utf-8")


# --- Year sync (connector 0.3) ----------------------------------------------------
#
# Tally Probe 0.6.1 on a real company: voucher date filters are exact only for windows from a 1st to a 31st,
# so vouchers are never filtered on a date. A financial year (1 April to 31 March) is a safe scope, and AlterID
# ranges are exact. See docs/tally-connector-audit/CONNECTOR_V2_DESIGN.md.

CANARY_TIMEOUT_S = 30.0
GROUP_FETCH = "Name, GUID, MasterID, Parent, ReservedName, IsRevenue, IsDeemedPositive, AffectsGrossProfit"
LEDGER_FETCH = ("Name, GUID, MasterID, Parent, OpeningBalance, ClosingBalance, IncomeTaxNumber, IsTDSApplicable, "
                "TDSApplicable, TDSRateName, TDSDeducteeType, TaxType, TDSDeducteeIsSpecialRate, "
                "TDSDeducteeSpecialRate, PartyGSTIN")
# Never BooksFrom or StartingFrom: the server reads a COMPANY's BOOKSFROM as the start of the year.
IDENTITY_FETCH = "Name, GUID, AltVchID, AltMstID"
CENSUS_FETCH = "GUID, AlterID, Date"
VOUCHER_FETCH = ("GUID, VCHKEY, MasterID, AlterID, VoucherNumber, Date, VoucherTypeName, Narration, Reference, "
                 "ReferenceDate, IsCancelled, IsOptional, AllLedgerEntries.LedgerName, AllLedgerEntries.Amount, "
                 "AllLedgerEntries.IsDeemedPositive")


def _collection(name: str, object_type: str, fetch: str, formulas: tuple = ()) -> str:
    filters = ["{}F{}".format(name, i) for i in range(len(formulas))]
    return ('<COLLECTION NAME="{name}" ISINITIALIZE="Yes"><TYPE>{type}</TYPE><FETCH>{fetch}</FETCH>{filter}'
            "</COLLECTION>{systems}").format(
        name=name, type=object_type, fetch=fetch,
        filter="<FILTER>{}</FILTER>".format(", ".join(filters)) if filters else "",
        systems="".join('<SYSTEM TYPE="Formulae" NAME="{}">{}</SYSTEM>'.format(n, f) for n, f in zip(filters, formulas)))


def _request(request_id: str, company: str, tdl: str, start: Optional[date] = None,
             end: Optional[date] = None) -> bytes:
    dates = ('<SVFROMDATE TYPE="Date">{}</SVFROMDATE><SVTODATE TYPE="Date">{}</SVTODATE>'.format(
        _tally_date(start), _tally_date(end)) if start else "")
    return ("<ENVELOPE><HEADER><VERSION>1</VERSION><TALLYREQUEST>Export</TALLYREQUEST><TYPE>Collection</TYPE>"
            "<ID>{id}</ID></HEADER><BODY><DESC><STATICVARIABLES><SVEXPORTFORMAT>$$SysName:XML</SVEXPORTFORMAT>"
            "<SVCURRENTCOMPANY>{company}</SVCURRENTCOMPANY>{dates}</STATICVARIABLES>"
            "<TDL><TDLMESSAGE>{tdl}</TDLMESSAGE></TDL></DESC></BODY></ENVELOPE>").format(
        id=request_id, company=escape(company), dates=dates, tdl=tdl).encode("utf-8")


_IDENTITY = _collection("TCIdentity", "Company", IDENTITY_FETCH, ("$Name = ##SVCurrentCompany",))


def canary_request(company: str) -> bytes:
    return _request("TCCanary", company, _collection("TCCanary", "Group", "Name"))


def identity_request(company: str) -> bytes:
    return _request("TCIdentity", company, _IDENTITY)


def masters_request(company: str, start: date, end: date) -> bytes:
    """Groups, ledgers (balances for the year) and the company identity, no vouchers."""
    tdl = ('<COLLECTION NAME="TCMasters" ISINITIALIZE="Yes"><COLLECTION>TCIdentity, TCGroups, TCLedgers'
           "</COLLECTION></COLLECTION>" + _IDENTITY + _collection("TCGroups", "Group", GROUP_FETCH)
           + _collection("TCLedgers", "Ledger", LEDGER_FETCH))
    return _request("TCMasters", company, tdl, start, end)


def census_request(company: str, start: date, end: date) -> bytes:
    return _request("TCCensus", company, _collection("TCCensus", "Voucher", CENSUS_FETCH), start, end)


def chunk_request(company: str, start: date, end: date, low: int, high: int) -> bytes:
    """The year's vouchers with AlterID in (low, high]: one filter per bound, both must hold."""
    formulas = ("$AlterID &gt; {}".format(int(low)), "$AlterID &lt;= {}".format(int(high)))
    return _request("TCChunk", company, _collection("TCChunk", "Voucher", VOUCHER_FETCH, formulas), start, end)


# Vouchers sit inside <DATA>; DESC/CMPINFO before it holds a <VOUCHER>0</VOUCHER> count, not a voucher.
_DATA_OPEN = re.compile(r"<DATA[\s>]", re.IGNORECASE)
_VOUCHER_OPEN = re.compile(r"<VOUCHER[\s>]", re.IGNORECASE)
_VOUCHER_CLOSE = re.compile(r"</VOUCHER\s*>", re.IGNORECASE)
_ALTERID = re.compile(r"<ALTERID[^>]*>\s*(-?\d+)\s*</ALTERID>", re.IGNORECASE)
_DATE = re.compile(r"<DATE[^>]*>\s*(\d{8})\s*</DATE>", re.IGNORECASE)
_GUID = re.compile(r"<GUID[^>]*>([^<]*)</GUID>", re.IGNORECASE)
_LEDGERNAME = re.compile(r"<LEDGERNAME[\s>]", re.IGNORECASE)


def _decoded_chunks(path: str):
    decoder = None
    with open(path, "rb") as handle:
        while True:
            chunk = handle.read(READ_CHUNK_BYTES)
            if not chunk:
                break
            if decoder is None:
                decoder = codecs.getincrementaldecoder(sniff_codec(chunk[:4096]))("replace")
                yield decoder.decode(chunk).lstrip("\ufeff")
            else:
                yield decoder.decode(chunk)
    if decoder is not None:
        yield decoder.decode(b"", True)


def iter_vouchers(path: str):
    """Each <VOUCHER> element's text in a reply, streamed: memory holds one read chunk, not the reply."""
    buf, data_seen = "", False
    for text in _decoded_chunks(path):
        buf += text
        if not data_seen:
            found = _DATA_OPEN.search(buf)
            if found is None:
                buf = buf[-16:]  # a tag split across chunks is found next time
                continue
            data_seen, buf = True, buf[found.end():]
        pos = 0
        while True:
            opened = _VOUCHER_OPEN.search(buf, pos)
            closed = _VOUCHER_CLOSE.search(buf, opened.end()) if opened else None
            if closed is None:
                break
            yield buf[opened.start():closed.end()]
            pos = closed.end()
        buf = buf[pos:]


@dataclass
class VoucherRef:
    alter_id: int
    date: str  # YYYYMMDD
    guid: str


def _ref(block: str) -> VoucherRef:
    alter, day, guid = _ALTERID.search(block), _DATE.search(block), _GUID.search(block)
    if alter is None or day is None:
        raise TallyError("Tally sent a voucher without an AlterID or date. Send connector.log to support.")
    return VoucherRef(int(alter.group(1)), day.group(1), guid.group(1).strip() if guid else "")


def read_census(path: str) -> List[VoucherRef]:
    return [_ref(block) for block in iter_vouchers(path)]


def scan_chunk(path: str) -> Tuple[List[int], int]:
    """(AlterIDs, ledger line count) of a chunk reply."""
    ids, lines = [], 0
    for block in iter_vouchers(path):
        ids.append(_ref(block).alter_id)
        lines += len(_LEDGERNAME.findall(block))
    return ids, lines


@dataclass
class Identity:
    name: str
    guid: str
    alt_vch_id: int


def parse_identity(raw: bytes) -> Identity:
    companies = parse_companies(raw)
    if len(companies) != 1:
        raise TallyError("Tally named {} companies for the open company; expected exactly one.".format(len(companies)))
    found = re.search(r"<ALTVCHID[^>]*>\s*(\d+)", decode_reply(raw), re.IGNORECASE)
    return Identity(companies[0].name, companies[0].guid, int(found.group(1)) if found else 0)


def plan_chunks(alter_ids: List[int], per_chunk: int) -> List[Tuple[int, int, List[int]]]:
    """Cut sorted AlterIDs into ranges (low, high] of at most per_chunk vouchers, with the IDs each must hold."""
    ids = sorted(alter_ids)
    plan, low = [], 0
    for at in range(0, len(ids), per_chunk):
        part = ids[at:at + per_chunk]
        plan.append((low, part[-1], part))
        low = part[-1]
    return plan


def sha256_file(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(READ_CHUNK_BYTES), b""):
            digest.update(chunk)
    return digest.hexdigest()
