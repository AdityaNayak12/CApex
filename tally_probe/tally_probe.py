"""Tally Probe: dump raw Tally XML exactly as Tally returns it.

Runs on the machine where Tally is open. Sends read-only Export requests to
Tally's HTTP server, saves every response byte-for-byte (no decoding, no
parsing, no rewrapping), and zips the results with a manifest so the data
model can be studied offline.

Standard library only. Python 3.8+.

    python tally_probe.py                      # the window
    python tally_probe.py --console            # questions in the terminal
    python tally_probe.py --company "ABC Ltd" --from 20250401 --to 20260331 --yes
"""

import argparse
import collections
import datetime as dt
import http.client
import json
import os
import platform
import re
import socket
import sys
import time
import urllib.error
import urllib.request
import zipfile
from xml.sax.saxutils import escape, unescape

PROBE_VERSION = "0.5.0"
DEFAULT_HOST = "localhost"
DEFAULT_PORT = 9000
REQUEST_TIMEOUT_SECONDS = 600
READ_CHUNK_BYTES = 1024 * 1024


class ProbeError(Exception):
    pass


# --- Request builders -------------------------------------------------------
# Every body is an Export request. assert_read_only() checks this before any
# request leaves the machine.

def _envelope(request_type, request_id, static_vars="", tdl=""):
    return (
        "<ENVELOPE>"
        "<HEADER><VERSION>1</VERSION><TALLYREQUEST>Export</TALLYREQUEST>"
        "<TYPE>{type}</TYPE><ID>{id}</ID></HEADER>"
        "<BODY><DESC><STATICVARIABLES>"
        "<SVEXPORTFORMAT>$$SysName:XML</SVEXPORTFORMAT>{vars}"
        "</STATICVARIABLES>{tdl}</DESC></BODY>"
        "</ENVELOPE>"
    ).format(type=request_type, id=request_id, vars=static_vars, tdl=tdl)


def _company_var(company):
    return "<SVCURRENTCOMPANY>{}</SVCURRENTCOMPANY>".format(escape(company))


def _period_vars(date_from, date_to):
    return (
        '<SVFROMDATE TYPE="Date">{}</SVFROMDATE>'
        '<SVTODATE TYPE="Date">{}</SVTODATE>'
    ).format(escape(date_from), escape(date_to))


def _filter_tdl(name, formulas):
    """FILTER tag and SYSTEM formulae for a collection; several formulas must all hold."""
    if not formulas:
        return "", ""
    names = ["{}Filter{}".format(name, i or "") for i in range(len(formulas))]
    systems = "".join('<SYSTEM TYPE="Formulae" NAME="{}">{}</SYSTEM>'.format(n, f)
                      for n, f in zip(names, formulas))
    return "<FILTER>{}</FILTER>".format(", ".join(names)), systems


def _collection_tdl(name, object_type, fetch="*", filter_formula=None):
    # Probe 0.1 showed Tally ignores SVFROMDATE/SVTODATE for voucher
    # collections, so date filtering is done with an explicit TDL filter.
    formulas = [filter_formula] if isinstance(filter_formula, str) else filter_formula
    filter_tag, system = _filter_tdl(name, formulas)
    return (
        "<TDL><TDLMESSAGE>"
        '<COLLECTION NAME="{name}" ISINITIALIZE="Yes">'
        "<TYPE>{type}</TYPE><FETCH>{fetch}</FETCH>{filter}"
        "</COLLECTION>{system}"
        "</TDLMESSAGE></TDL>"
    ).format(name=name, type=object_type, fetch=fetch, filter=filter_tag, system=system)


# FETCH * skips sub-collections (no ledger lines in probe 0.1), so fields are named.
VOUCHER_FETCH = (
    "GUID, MasterID, AlterID, VoucherKey, VoucherNumber, Date, EffectiveDate, "
    "VoucherTypeName, PartyLedgerName, PartyName, Narration, Reference, ReferenceDate, "
    "IsCancelled, IsOptional, IsDeleted, IsInvoice, PersistedView, "
    "AllLedgerEntries.*, AllInventoryEntries.*"
)
LEDGER_FETCH = "Name, Parent, GUID, MasterID, AlterID, OpeningBalance, ClosingBalance"
IN_PERIOD_FORMULA = "$Date &gt;= ##SVFromDate AND $Date &lt;= ##SVToDate"
ISBETWEEN_FORMULA = "$$IsBetween:$Date:##SVFromDate:##SVToDate"
# Same fields as the backend's voucher FETCH, but ledger lines name only what
# the parser reads instead of AllLedgerEntries.* (probe 0.3 slim-fetch experiment).
BACKEND_VOUCHER_FETCH = (
    "GUID, VCHKEY, MasterID, VoucherNumber, Date, VoucherTypeName, Narration, AllLedgerEntries.*"
)
SLIM_VOUCHER_FETCH = (
    "GUID, VCHKEY, MasterID, AlterID, VoucherKey, VoucherNumber, Date, EffectiveDate, "
    "VoucherTypeName, PartyLedgerName, Narration, IsCancelled, IsOptional, "
    "AllLedgerEntries.LedgerName, AllLedgerEntries.Amount, AllLedgerEntries.IsDeemedPositive, "
    "AllLedgerEntries.BillAllocations.*"
)
# The planned `core` pull profile: slim lines without bill allocations (those go to the `bills` profile).
CORE_VOUCHER_FETCH = SLIM_VOUCHER_FETCH.replace(", AllLedgerEntries.BillAllocations.*", "")
# The planned `gst` pull profile: GST invoice fields, sales/purchase/note vouchers only.
GST_VOUCHER_FETCH = (
    "GUID, MasterID, AlterID, VoucherNumber, Date, VoucherTypeName, PartyLedgerName, PartyGSTIN, "
    "PlaceOfSupply, Reference, ReferenceDate, IsCancelled, "
    "AllLedgerEntries.LedgerName, AllLedgerEntries.Amount, AllLedgerEntries.GSTClass, "
    "AllLedgerEntries.RateDetails.*"
)
GST_TYPE_FORMULA = (
    "$$IsSales:$VoucherTypeName OR $$IsPurchase:$VoucherTypeName OR "
    "$$IsDebitNote:$VoucherTypeName OR $$IsCreditNote:$VoucherTypeName"
)


def company_collection_request():
    return _envelope(
        "Collection", "ProbeCompanies",
        tdl=_collection_tdl("ProbeCompanies", "Company",
                            "Name, GUID, StartingFrom, BooksFrom, BasicCompanyFormalName"),
    )


def report_request(report_id, company, date_from=None, date_to=None, extra_vars=""):
    variables = _company_var(company)
    if date_from and date_to:
        variables += _period_vars(date_from, date_to)
    return _envelope("Data", report_id, variables + extra_vars)


def collection_request(name, object_type, company, date_from=None, date_to=None,
                       fetch="*", filter_formula=None):
    variables = _company_var(company)
    if date_from and date_to:
        variables += _period_vars(date_from, date_to)
    return _envelope("Collection", name, variables,
                     _collection_tdl(name, object_type, fetch, filter_formula))


def backend_ledger_request(company, date_from, date_to):
    """Same body as backend/app/ingestion/tally_http.py build_ledger_request."""
    return """<ENVELOPE>
  <HEADER><VERSION>1</VERSION><TALLYREQUEST>EXPORT</TALLYREQUEST><TYPE>COLLECTION</TYPE><ID>LedgerScrutinyCollection</ID></HEADER>
  <BODY><DESC>
    <STATICVARIABLES>
      <SVCURRENTCOMPANY>{company}</SVCURRENTCOMPANY>
      <SVFROMDATE TYPE="Date">{date_from}</SVFROMDATE>
      <SVTODATE TYPE="Date">{date_to}</SVTODATE>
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
        <FETCH>Name, GUID, MasterID, Parent, OpeningBalance, ClosingBalance, IncomeTaxNumber, IsTDSApplicable, TDSApplicable, TDSRateName, TDSDeducteeType, TaxType, TDSDeducteeIsSpecialRate, TDSDeducteeSpecialRate, PartyGSTIN</FETCH>
      </COLLECTION>
      <COLLECTION NAME="LedgerScrutinyVouchers" ISINITIALIZE="Yes">
        <TYPE>Voucher</TYPE>
        <FETCH>GUID, VCHKEY, MasterID, VoucherNumber, Date, VoucherTypeName, Narration, AllLedgerEntries.*</FETCH>
      </COLLECTION>
    </TDLMESSAGE></TDL>
  </DESC></BODY>
</ENVELOPE>""".format(company=escape(company), date_from=tally_long_date(date_from),
                      date_to=tally_long_date(date_to))


def slim_ledger_request(company, date_from, date_to):
    """Backend request structure with a slim voucher FETCH (groups already carry
    ReservedName, IsRevenue, IsDeemedPositive, AffectsGrossProfit)."""
    body = backend_ledger_request(company, date_from, date_to)
    if BACKEND_VOUCHER_FETCH not in body:
        raise ProbeError("Backend request layout changed; update the slim request.")
    return body.replace(BACKEND_VOUCHER_FETCH, SLIM_VOUCHER_FETCH)


def core_request(company, date_from, date_to, filter_formula):
    """The planned `core` profile: backend structure, slim voucher lines, a date filter on vouchers."""
    body = backend_ledger_request(company, date_from, date_to)
    filter_tag, system = _filter_tdl("LedgerScrutinyVouchers", [filter_formula])
    old = "<FETCH>{}</FETCH>\n      </COLLECTION>\n    </TDLMESSAGE>".format(BACKEND_VOUCHER_FETCH)
    if old not in body:
        raise ProbeError("Backend request layout changed; update the core request.")
    return body.replace(old, "<FETCH>{}</FETCH>{}\n      </COLLECTION>{}\n    </TDLMESSAGE>".format(
        CORE_VOUCHER_FETCH, filter_tag, system))


def bills_request(company, date_from, date_to):
    """Bills collection (outstanding bills per party). date_to is the as-at date."""
    return collection_request(
        "LedgerScrutinyBills", "Bills", company, tally_long_date(date_from), tally_long_date(date_to),
        fetch="Name, Parent, BillDate, ClosingBalance, BillCreditPeriod, IsAdvance")


def ledger_bills_request(company, date_from, date_to):
    """Fallback evidence: ledger-master and voucher bill allocations in one pull."""
    return """<ENVELOPE>
  <HEADER><VERSION>1</VERSION><TALLYREQUEST>EXPORT</TALLYREQUEST><TYPE>COLLECTION</TYPE><ID>LedgerScrutinyLedgerBills</ID></HEADER>
  <BODY><DESC>
    <STATICVARIABLES>
      <SVCURRENTCOMPANY>{company}</SVCURRENTCOMPANY>
      <SVFROMDATE TYPE="Date">{date_from}</SVFROMDATE>
      <SVTODATE TYPE="Date">{date_to}</SVTODATE>
      <SVEXPORTFORMAT>$$SysName:XML</SVEXPORTFORMAT>
    </STATICVARIABLES>
    <TDL><TDLMESSAGE>
      <COLLECTION NAME="LedgerScrutinyLedgerBills" ISINITIALIZE="Yes">
        <COLLECTION>LedgerScrutinyBillLedgers, LedgerScrutinyBillVouchers</COLLECTION>
      </COLLECTION>
      <COLLECTION NAME="LedgerScrutinyBillLedgers" ISINITIALIZE="Yes">
        <TYPE>Ledger</TYPE>
        <FETCH>Name, Parent, OpeningBalance, ClosingBalance, IsBillWiseOn, BillAllocations.*</FETCH>
      </COLLECTION>
      <COLLECTION NAME="LedgerScrutinyBillVouchers" ISINITIALIZE="Yes">
        <TYPE>Voucher</TYPE>
        <FETCH>Date, VoucherNumber, VoucherTypeName, AllLedgerEntries.LedgerName, AllLedgerEntries.Amount, AllLedgerEntries.IsDeemedPositive, AllLedgerEntries.BillAllocations.*</FETCH>
      </COLLECTION>
    </TDLMESSAGE></TDL>
  </DESC></BODY>
</ENVELOPE>""".format(company=escape(company), date_from=tally_long_date(date_from),
                      date_to=tally_long_date(date_to))


def assert_read_only(body):
    upper = body.upper()
    if "<TALLYREQUEST>EXPORT</TALLYREQUEST>" not in upper:
        raise ProbeError("Refusing to send a non-Export request to Tally.")
    for word in ("IMPORT", "ALTER", "CREATE", "DELETE"):
        if "<TALLYREQUEST>{}".format(word) in upper or "ACTION=\"{}\"".format(word) in upper:
            raise ProbeError("Refusing to send a write request to Tally.")


# --- Transport --------------------------------------------------------------

def tcp_open(host, port, timeout=3):
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except OSError:
        return False


def server_banner(host, port):
    """GET / returns e.g. 'TallyPrime Server is Running'."""
    try:
        with urllib.request.urlopen("http://{}:{}/".format(host, port), timeout=10) as resp:
            return resp.read(4096).decode("utf-8", "replace").strip()
    except Exception as exc:  # banner is informational only
        return "unavailable: {}".format(type(exc).__name__)


def post_to_file(host, port, body, out_path, encoding="utf-8"):
    """POST body to Tally and stream the raw response bytes to out_path."""
    assert_read_only(body)
    request = urllib.request.Request(
        "http://{}:{}/".format(host, port),
        data=body.encode(encoding),
        headers={"Content-Type": "text/xml;charset={}".format(encoding)},
    )
    started = time.time()
    size = 0
    with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS) as resp:
        status = resp.status
        content_type = resp.headers.get("Content-Type", "")
        with open(out_path, "wb") as out:
            while True:
                chunk = resp.read(READ_CHUNK_BYTES)
                if not chunk:
                    break
                out.write(chunk)
                size += len(chunk)
    return {
        "http_status": status,
        "content_type": content_type,
        "bytes": size,
        "seconds": round(time.time() - started, 2),
    }


# --- Inspection (for the manifest only; saved files are never touched) -------

def detect_encoding(head):
    if head.startswith(b"\xff\xfe"):
        return "utf-16-le (BOM)"
    if head.startswith(b"\xfe\xff"):
        return "utf-16-be (BOM)"
    if head.startswith(b"\xef\xbb\xbf"):
        return "utf-8 (BOM)"
    if len(head) > 1 and head[1:2] == b"\x00":
        return "utf-16-le (no BOM)"
    try:
        head.decode("utf-8")
        return "utf-8"
    except UnicodeDecodeError as exc:
        # A multi-byte char may be cut at the sample boundary.
        if exc.start >= len(head) - 3:
            return "utf-8"
        return "unknown"


def _decode_for_counting(raw, encoding):
    codec = "utf-16" if encoding.startswith("utf-16") else "utf-8"
    return raw.decode(codec, "replace")


def summarize(path):
    with open(path, "rb") as handle:
        raw = handle.read()
    encoding = detect_encoding(raw[:4096])
    original = _decode_for_counting(raw, encoding)
    text = original.upper()
    counts = {}
    for tag in ("TALLYMESSAGE", "VOUCHER", "ALLLEDGERENTRIES.LIST", "ALLINVENTORYENTRIES.LIST",
                "LEDGER", "GROUP", "STOCKITEM", "COMPANY"):
        n = text.count("<{} ".format(tag)) + text.count("<{}>".format(tag))
        if n:
            counts[tag] = n
    summary = {"encoding": encoding, "tag_counts": counts}
    # Every voucher carries VOUCHERTYPENAME; the CMPINFO <VOUCHER>0</VOUCHER> placeholder does not.
    voucher_count = text.count("<VOUCHERTYPENAME")
    summary["voucher_count"] = voucher_count
    if voucher_count > 0:
        summary["bytes_per_voucher"] = len(raw) // voucher_count
        # Real replies carry attributes (<VOUCHERTYPENAME TYPE="String">) and escaped text.
        types = re.findall(r"<VOUCHERTYPENAME\b[^>]*>([^<]*)</VOUCHERTYPENAME>", original, re.IGNORECASE)
        summary["voucher_types"] = dict(collections.Counter(unescape(t.strip()) for t in types))
    dates = sorted(re.findall(r"<DATE[^>]*>(\d{8})</DATE>", text))
    if dates:
        summary["voucher_date_range"] = [dates[0], dates[-1]]
    summary["control_char_refs"] = len(re.findall(r"&#(?:X0*[0-8BCEF]|X0*1[0-9A-F]|0*(?:[0-8]|1[124-9]|2[0-9]|3[01]));", text))
    if "₹" in original:
        summary["has_rupee_sign"] = True
    if "<LINEERROR>" in text:
        start = text.index("<LINEERROR>") + len("<LINEERROR>")
        summary["lineerror"] = original[start:text.find("</LINEERROR>", start)][:300]
    return summary


def extract_company_names(path):
    """Best-effort list for the company prompt. Raw file stays authoritative."""
    with open(path, "rb") as handle:
        raw = handle.read()
    text = _decode_for_counting(raw, detect_encoding(raw[:4096]))
    names = re.findall(r'<COMPANY[^>]*\bNAME="([^"]+)"', text)
    names += re.findall(r"<(?:SVCURRENTCOMPANY|COMPANYNAME|NAME)>([^<]+)</", text)
    seen = []
    for name in names:
        # Raw XML text: "ABC &amp; Sons" must go back to Tally as "ABC & Sons".
        name = unescape(name.strip(), {"&quot;": '"', "&apos;": "'"})
        if name and name not in seen:
            seen.append(name)
    return seen


# --- Plan ---------------------------------------------------------------------

def month_ranges(date_from, date_to):
    start = dt.datetime.strptime(date_from, "%Y%m%d").date()
    end = dt.datetime.strptime(date_to, "%Y%m%d").date()
    if start > end:
        raise ProbeError("From date is after To date.")
    ranges = []
    cursor = start
    while cursor <= end:
        next_month = (cursor.replace(day=1) + dt.timedelta(days=32)).replace(day=1)
        month_end = min(next_month - dt.timedelta(days=1), end)
        ranges.append((cursor.strftime("%Y%m%d"), month_end.strftime("%Y%m%d")))
        cursor = next_month
    return ranges


def tally_long_date(yyyymmdd):
    d = dt.datetime.strptime(yyyymmdd, "%Y%m%d").date()
    return "{}-{}-{}".format(d.day, d.strftime("%b"), d.year)


def year_earlier(yyyymmdd):
    d = dt.datetime.strptime(yyyymmdd, "%Y%m%d").date()
    try:
        return d.replace(year=d.year - 1).strftime("%Y%m%d")
    except ValueError:  # 29 February
        return d.replace(year=d.year - 1, day=28).strftime("%Y%m%d")


def filter_variants(d_from, d_to):
    """(variant, static from, static to, formula) for each date-filter experiment."""
    long_from, long_to = tally_long_date(d_from), tally_long_date(d_to)
    literals = '$Date &gt;= $$Date:"{}" AND $Date &lt;= $$Date:"{}"'.format(long_from, long_to)
    return [
        ("isbetween", d_from, d_to, ISBETWEEN_FORMULA),
        ("longdates", long_from, long_to, IN_PERIOD_FORMULA),
        ("literals", d_from, d_to, literals),
    ]


def build_plan(company, date_from, date_to):
    """Ordered list of (name, description, body, request encoding).

    Small requests that decide the design run first; the full-period pulls
    that may time out on a large company run last.
    """
    plan = [
        ("masters_all", "List of Accounts, All Masters",
         report_request("List of Accounts", company,
                        extra_vars="<ACCOUNTTYPE>All Masters</ACCOUNTTYPE>"), "utf-8"),
        ("masters_ledgers", "Ledgers with opening and closing balances",
         collection_request("ProbeLedgers", "Ledger", company, date_from, date_to,
                            fetch=LEDGER_FETCH), "utf-8"),
        # Confirms the TDS/PAN tag names the backend fetch relies on (FETCH * = every scalar field).
        ("masters_ledgers_all_fields", "Ledger collection, all fields (PAN, TDS deductee, nature of payment)",
         collection_request("ProbeLedgersAll", "Ledger", company), "utf-8"),
        ("masters_groups_collection", "Group collection, all fields",
         collection_request("ProbeGroups", "Group", company), "utf-8"),
        ("masters_stockitems_collection", "Stock item collection, all fields",
         collection_request("ProbeStockItems", "StockItem", company), "utf-8"),
        ("masters_vouchertypes_collection", "Voucher type collection, all fields",
         collection_request("ProbeVoucherTypes", "VoucherType", company), "utf-8"),
        ("trial_balance", "Trial Balance for the period (cross-check)",
         report_request("Trial Balance", company, date_from, date_to,
                        "<EXPLODEFLAG>Yes</EXPLODEFLAG>"), "utf-8"),
        ("balance_sheet", "Balance Sheet for the period (cross-check)",
         report_request("Balance Sheet", company, date_from, date_to), "utf-8"),
        ("profit_and_loss", "Profit and Loss for the period (cross-check)",
         report_request("Profit and Loss", company, date_from, date_to), "utf-8"),
    ]
    months = month_ranges(date_from, date_to)
    # 1st, 3rd, 2nd month, then February: 0.2 returned nothing for 30/28-day months.
    indexes = [i for i in (0, 2, 1) if i < len(months)]
    indexes += [i for i, (m_from, _) in enumerate(months) if m_from[4:6] == "02" and i not in indexes][:1]
    for index in indexes:
        m_from, m_to = months[index]
        for variant, static_from, static_to, formula in filter_variants(m_from, m_to):
            plan.append((
                "filter_{}_{}".format(variant, m_from[:6]),
                "Vouchers {} to {}: {} filter".format(m_from, m_to, variant),
                collection_request("ProbeVouchers", "Voucher", company, static_from, static_to,
                                   fetch=VOUCHER_FETCH, filter_formula=formula), "utf-8",
            ))
    # A part-year period ending on the 30th (end of the third month), with the connector's
    # long-form static dates; only the formula changes between variants.
    part_to = months[min(2, len(months) - 1)][1]
    for variant, _, _, formula in filter_variants(date_from, part_to):
        plan.append((
            "core_" + variant,
            "Planned core pull {} to {}: groups, ledgers, slim vouchers, {} filter".format(
                date_from, part_to, variant),
            core_request(company, date_from, part_to, formula), "utf-8",
        ))
    gst_from, gst_to = next((m for m in months if m[1].endswith("31")), months[0])
    plan.append((
        "gst_vouchers_" + gst_from[:6],
        "Planned GST pull {} to {}: sales, purchase and note vouchers only".format(gst_from, gst_to),
        collection_request("ProbeGstVouchers", "Voucher", company, gst_from, gst_to, fetch=GST_VOUCHER_FETCH,
                           filter_formula=[IN_PERIOD_FORMULA, GST_TYPE_FORMULA]), "utf-8",
    ))
    prior_from, prior_to = year_earlier(date_from), year_earlier(date_to)
    for name, b_from, b_to in (("fullperiod", date_from, date_to), ("partyear", date_from, part_to),
                               ("prior_year", prior_from, prior_to)):
        plan.append((
            "ledger_balances_" + name,
            "Ledger opening and closing balances {} to {} (do balances follow the dates?)".format(b_from, b_to),
            collection_request("ProbeLedgerBalances", "Ledger", company, tally_long_date(b_from),
                               tally_long_date(b_to), fetch=LEDGER_FETCH), "utf-8",
        ))
    if len(months) > 1:
        m_from, m_to = months[1]
        plan.append((
            "utf16_month2", "Vouchers {} to {}, long-form dates, UTF-16 request (special character check)".format(
                m_from, m_to),
            collection_request("ProbeVouchers", "Voucher", company, tally_long_date(m_from), tally_long_date(m_to),
                               fetch=VOUCHER_FETCH, filter_formula=IN_PERIOD_FORMULA), "utf-16",
        ))
    plan += [
        ("backend_ledger_request", "Backend's own server-side pull request, full period",
         backend_ledger_request(company, date_from, date_to), "utf-8"),
        ("slim_ledger_request", "Backend request with slim voucher FETCH, full period",
         slim_ledger_request(company, date_from, date_to), "utf-8"),
        ("bills_collection", "Bills collection (outstanding bills), as at period end",
         bills_request(company, date_from, date_to), "utf-8"),
        ("ledger_bills_request", "Ledger master and voucher bill allocations (bill-wise fallback)",
         ledger_bills_request(company, date_from, date_to), "utf-8"),
        ("vouchers_fullperiod_unfiltered", "Vouchers with ledger lines, full period, no filter (fallback)",
         collection_request("ProbeVouchers", "Voucher", company, date_from, date_to,
                            fetch=VOUCHER_FETCH), "utf-8"),
    ]
    return plan


# --- Run ----------------------------------------------------------------------

class Logger:
    def __init__(self, path, sink=None):
        self.handle = open(path, "a", encoding="utf-8")
        self.sink = sink

    def __call__(self, message):
        line = "[{}] {}".format(dt.datetime.now().strftime("%H:%M:%S"), message)
        print(line, flush=True)  # a no-op in the windowed exe, which has no console
        self.handle.write(line + "\n")
        self.handle.flush()
        if self.sink:
            self.sink(line)

    def close(self):
        self.handle.close()


def fetch_one(host, port, name, description, body, out_dir, log, encoding="utf-8"):
    requests_dir = os.path.join(out_dir, "requests")
    responses_dir = os.path.join(out_dir, "responses")
    with open(os.path.join(requests_dir, name + ".xml"), "w", encoding="utf-8") as handle:
        handle.write(body)
    response_path = os.path.join(responses_dir, name + ".xml")
    entry = {"name": name, "description": description,
             "request_file": "requests/{}.xml".format(name), "request_encoding": encoding}
    log("Pulling {} ...".format(description))
    try:
        entry.update(post_to_file(host, port, body, response_path, encoding))
        entry["response_file"] = "responses/{}.xml".format(name)
        entry.update(summarize(response_path))
        note = ", ".join("{} {}".format(v, k) for k, v in entry["tag_counts"].items())
        log("  saved {:,} bytes in {}s{}".format(
            entry["bytes"], entry["seconds"], " ({})".format(note) if note else ""))
        if "lineerror" in entry:
            log("  Tally replied with an error: {}".format(entry["lineerror"]))
    except (urllib.error.URLError, http.client.HTTPException, socket.timeout, TimeoutError, OSError) as exc:
        entry["error"] = "{}: {}".format(type(exc).__name__, exc)
        log("  FAILED: {}".format(entry["error"]))
        if os.path.exists(response_path) and os.path.getsize(response_path) == 0:
            os.remove(response_path)
    return entry


def default_period(today=None):
    """Last completed Indian financial year (April to March)."""
    today = today or dt.date.today()
    end_year = today.year if today.month >= 4 else today.year - 1
    return "{}0401".format(end_year - 1), "{}0331".format(end_year)


def ask(prompt, default=None):
    suffix = " [{}]".format(default) if default else ""
    value = input("{}{}: ".format(prompt, suffix)).strip()
    return value or (default or "")


def valid_yyyymmdd(value):
    try:
        dt.datetime.strptime(value, "%Y%m%d")
        return True
    except ValueError:
        return False


def zip_dir(src_dir, zip_path):
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as archive:
        for root, _, files in os.walk(src_dir):
            for file_name in sorted(files):
                full = os.path.join(root, file_name)
                archive.write(full, os.path.relpath(full, os.path.dirname(src_dir)))


def safe_name(value):
    keep = "".join(c if c.isalnum() else "_" for c in value).strip("_")
    return keep[:40] or "company"


CONNECT_FIX = (
    "Cannot reach Tally at {host}:{port}.\n"
    "Fix: open Tally, press F1 (Help) > Settings > Connectivity, set\n"
    "'TallyPrime acts as' to Server or Both, port {port}, then restart Tally\n"
    "and open the company you want to export.")


def open_session(host, port, out, sink=None):
    """Check Tally answers, start the dump folder and read the company list."""
    if not tcp_open(host, port):
        raise ProbeError(CONNECT_FIX.format(host=host, port=port))
    stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    work_dir = os.path.join(out, "tally_probe_{}".format(stamp))
    os.makedirs(os.path.join(work_dir, "requests"))
    os.makedirs(os.path.join(work_dir, "responses"))
    log = Logger(os.path.join(work_dir, "probe.log"), sink)
    manifest = {
        "probe_version": PROBE_VERSION,
        "started_at": dt.datetime.now().isoformat(timespec="seconds"),
        "tally_endpoint": "{}:{}".format(host, port),
        "tally_banner": server_banner(host, port),
        "machine": {"os": platform.platform(), "python": platform.python_version()},
        "requests": [],
    }
    log("Tally says: {}".format(manifest["tally_banner"]))
    entry = fetch_one(host, port, "companies_collection", "Company list", company_collection_request(), work_dir, log)
    manifest["requests"].append(entry)
    companies = extract_company_names(os.path.join(work_dir, entry["response_file"])) if entry.get(
        "response_file") else []
    if companies:
        log("Companies seen in Tally: {}".format("; ".join(companies)))
    else:
        log("Could not read company names from Tally's reply (raw reply saved anyway).")
    return {"host": host, "port": port, "out": out, "stamp": stamp, "work_dir": work_dir, "log": log,
            "manifest": manifest, "companies": companies}


def export(session, company, date_from, date_to, tally_version="", progress=None):
    """Run the plan for one company and period, then zip the dump. Returns the zip path."""
    if not company:
        raise ProbeError("No company chosen.")
    for value in (date_from, date_to):
        if not valid_yyyymmdd(value):
            raise ProbeError("Date must be YYYYMMDD, got {!r}.".format(value))
    plan = build_plan(company, date_from, date_to)  # raises if From is after To
    host, port, work_dir, log, manifest = (session[k] for k in ("host", "port", "work_dir", "log", "manifest"))
    companies = session["companies"]
    manifest.update({
        "company": company,
        "period": {"from": date_from, "to": date_to},
        "tally_version_reported_by_user": tally_version or "",
        "companies_seen": companies,
    })
    if companies and company not in companies:
        log("WARNING: '{}' is not in Tally's company list. Continuing anyway.".format(company))

    log("Exporting '{}' for {} to {}".format(company, date_from, date_to))
    for number, (name, description, body, encoding) in enumerate(plan, 1):
        if progress:
            progress(number, len(plan))
        manifest["requests"].append(fetch_one(host, port, name, description, body, work_dir, log, encoding))
        with open(os.path.join(work_dir, "manifest.json"), "w", encoding="utf-8") as handle:
            json.dump(manifest, handle, indent=2)

    manifest["finished_at"] = dt.datetime.now().isoformat(timespec="seconds")
    failed = [e["name"] for e in manifest["requests"] if "error" in e]
    manifest["failed_requests"] = failed
    with open(os.path.join(work_dir, "manifest.json"), "w", encoding="utf-8") as handle:
        json.dump(manifest, handle, indent=2)
    log("Done. {} of {} requests succeeded.".format(
        len(manifest["requests"]) - len(failed), len(manifest["requests"])))
    log.close()

    zip_path = os.path.join(session["out"], "tally_probe_{}_{}.zip".format(safe_name(company), session["stamp"]))
    zip_dir(work_dir, zip_path)
    return os.path.abspath(zip_path)


def run(args):
    """The terminal flow: questions with input(), or none with --yes."""
    interactive = not args.yes
    print("Tally Probe {} - read-only export of raw Tally data".format(PROBE_VERSION))
    print("Nothing is written to Tally. Nothing is uploaded anywhere.\n")
    session = open_session(args.host, args.port, args.out)
    companies = session["companies"]

    company = args.company
    if not company and interactive:
        if companies:
            for i, name in enumerate(companies, 1):
                print("  {}. {}".format(i, name))
            choice = ask("Company number or exact name", "1")
            company = companies[int(choice) - 1] if choice.isdigit() and 0 < int(choice) <= len(companies) else choice
        else:
            company = ask("Exact company name as shown in Tally")

    d_from_default, d_to_default = default_period()
    date_from = args.date_from or (ask("From date YYYYMMDD", d_from_default) if interactive else d_from_default)
    date_to = args.date_to or (ask("To date YYYYMMDD", d_to_default) if interactive else d_to_default)

    tally_version = args.tally_version
    if tally_version is None and interactive:
        tally_version = ask("Tally edition and version (shown in Tally's top bar, optional)", "")

    zip_path = export(session, company, date_from, date_to, tally_version)
    print("\nSend this file back:\n  {}".format(zip_path))
    return zip_path


def parse_args(argv):
    parser = argparse.ArgumentParser(description="Dump raw Tally XML for offline inspection.")
    parser.add_argument("--host", default=os.getenv("TALLY_HOST", DEFAULT_HOST))
    parser.add_argument("--port", type=int, default=int(os.getenv("TALLY_PORT", DEFAULT_PORT)))
    parser.add_argument("--company", help="Exact company name as shown in Tally")
    parser.add_argument("--from", dest="date_from", help="Period start, YYYYMMDD")
    parser.add_argument("--to", dest="date_to", help="Period end, YYYYMMDD")
    parser.add_argument("--tally-version", help="Tally edition and version, for the manifest")
    parser.add_argument("--out", default=default_out_dir(), help="Folder for the dump and zip")
    parser.add_argument("--yes", action="store_true", help="No prompts; use defaults")
    parser.add_argument("--console", action="store_true", help="Ask the questions in the terminal, no window")
    return parser.parse_args(argv)


def default_out_dir():
    # Next to the .exe when frozen, else the current folder.
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.getcwd()


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if not argv or argv == ["--selftest"]:  # double-click: the window
        try:
            return gui_main(selftest=bool(argv))
        except ImportError as exc:  # Python built without Tk: fall back to the questions
            print("The window needs tkinter ({}); asking in the terminal instead.\n".format(exc))
    args = parse_args(argv)
    code = 0
    try:
        run(args)
    except ProbeError as exc:
        print("\nERROR: {}".format(exc))
        code = 1
    except KeyboardInterrupt:
        print("\nCancelled.")
        code = 130
    if not args.yes:
        input("\nPress Enter to close this window...")
    return code


# --- Window -------------------------------------------------------------------

def open_folder(path):
    if hasattr(os, "startfile"):
        os.startfile(path)  # Windows
    else:
        import subprocess
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", path])


class ProbeWindow:
    """Tk front end. Tally calls run on a worker thread; it posts events to a queue the window polls."""

    def __init__(self, root, host=DEFAULT_HOST, port=DEFAULT_PORT, out=None):
        import queue
        import tkinter as tk
        from tkinter import messagebox, ttk
        from tkinter.scrolledtext import ScrolledText

        self.tk, self.messagebox = tk, messagebox
        self.root, self.host, self.out = root, host, out or default_out_dir()
        self.events = queue.Queue()
        self.session = None
        self.busy = False
        self.zip_path = None

        root.title("Tally Probe {}".format(PROBE_VERSION))
        frame = ttk.Frame(root, padding=12)
        frame.pack(fill="both", expand=True)
        frame.columnconfigure(1, weight=1)
        frame.rowconfigure(8, weight=1)
        ttk.Label(frame, text="Copies data out of Tally into a zip file. It changes nothing in Tally "
                              "and uploads nothing.", wraplength=560).grid(row=0, column=0, columnspan=3, sticky="w")

        d_from, d_to = default_period()
        self.port_var = tk.StringVar(value=str(port))
        self.company_var = tk.StringVar()
        self.from_var = tk.StringVar(value=d_from)
        self.to_var = tk.StringVar(value=d_to)
        self.version_var = tk.StringVar()
        self.status_var = tk.StringVar(value="Open Tally and the company, then press Connect.")

        ttk.Label(frame, text="Tally port").grid(row=1, column=0, sticky="w", pady=(10, 2))
        ttk.Entry(frame, textvariable=self.port_var, width=8).grid(row=1, column=1, sticky="w", pady=(10, 2))
        self.connect_button = ttk.Button(frame, text="Connect", command=self.on_connect)
        self.connect_button.grid(row=1, column=2, sticky="e", pady=(10, 2))
        ttk.Label(frame, text="Company").grid(row=2, column=0, sticky="w", pady=2)
        self.company_combo = ttk.Combobox(frame, textvariable=self.company_var, state="disabled")
        self.company_combo.grid(row=2, column=1, columnspan=2, sticky="ew", pady=2)
        ttk.Label(frame, text="From (YYYYMMDD)").grid(row=3, column=0, sticky="w", pady=2)
        ttk.Entry(frame, textvariable=self.from_var, width=12).grid(row=3, column=1, sticky="w", pady=2)
        ttk.Label(frame, text="To (YYYYMMDD)").grid(row=4, column=0, sticky="w", pady=2)
        ttk.Entry(frame, textvariable=self.to_var, width=12).grid(row=4, column=1, sticky="w", pady=2)
        ttk.Label(frame, text="Tally edition and version").grid(row=5, column=0, sticky="w", pady=2)
        ttk.Entry(frame, textvariable=self.version_var).grid(row=5, column=1, columnspan=2, sticky="ew", pady=2)
        ttk.Label(frame, text="Shown at the top of the Tally window, e.g. TallyPrime 4.1 Silver (optional)",
                  foreground="gray").grid(row=6, column=1, columnspan=2, sticky="w")
        self.start_button = ttk.Button(frame, text="Start export", command=self.on_start, state="disabled")
        self.start_button.grid(row=7, column=0, sticky="w", pady=8)
        ttk.Label(frame, textvariable=self.status_var).grid(row=7, column=1, columnspan=2, sticky="w", pady=8)
        self.log_box = ScrolledText(frame, height=16, width=80, state="disabled")
        self.log_box.grid(row=8, column=0, columnspan=3, sticky="nsew")
        self.folder_button = ttk.Button(frame, text="Open folder", command=self.on_open_folder, state="disabled")
        self.folder_button.grid(row=9, column=2, sticky="e", pady=(8, 0))

        root.protocol("WM_DELETE_WINDOW", self.on_close)
        root.after(100, self.poll)

    def background(self, work):
        import threading

        def target():
            try:
                work()
            except ProbeError as exc:
                self.events.put(("error", str(exc)))
            except Exception as exc:  # show it; the windowed exe has no console
                self.events.put(("error", "Unexpected error: {}: {}".format(type(exc).__name__, exc)))
        self.busy = True
        threading.Thread(target=target, daemon=True).start()

    def post_log(self, line):
        self.events.put(("log", line))

    def on_connect(self):
        try:
            port = int(self.port_var.get())
        except ValueError:
            self.messagebox.showerror("Tally Probe", "The port must be a number, usually 9000.", parent=self.root)
            return
        self.connect_button.configure(state="disabled")
        self.status_var.set("Connecting to Tally ...")

        def work():
            self.events.put(("connected", open_session(self.host, port, self.out, self.post_log)))
        self.background(work)

    def on_start(self):
        company = self.company_var.get().strip()
        if not company:
            self.messagebox.showerror("Tally Probe", "Choose the company to export.", parent=self.root)
            return
        args = (self.session, company, self.from_var.get().strip(), self.to_var.get().strip(),
                self.version_var.get().strip())
        self.start_button.configure(state="disabled")
        self.company_combo.configure(state="disabled")
        self.status_var.set("Exporting. Keep Tally open; a large company can take an hour.")

        def work():
            zip_path = export(*args, progress=lambda n, total: self.events.put(("progress", n, total)))
            self.events.put(("done", zip_path))
        self.background(work)

    def handle(self, event):
        kind = event[0]
        if kind == "log":
            self.log_box.configure(state="normal")
            self.log_box.insert("end", event[1] + "\n")
            self.log_box.see("end")
            self.log_box.configure(state="disabled")
            return
        if kind == "progress":
            self.status_var.set("Request {} of {}. Keep Tally open.".format(event[1], event[2]))
            return
        self.busy = False
        if kind == "connected":
            self.session = event[1]
            names = self.session["companies"]
            self.company_combo.configure(state="normal", values=names)
            if names:
                self.company_combo.current(0)
            self.start_button.configure(state="normal")
            self.status_var.set("Connected. Check the company and dates, then press Start export.")
        elif kind == "done":
            self.zip_path = event[1]
            self.folder_button.configure(state="normal")
            self.status_var.set("Finished. Send the zip file back.")
            self.post_log("Send this file back: {}".format(self.zip_path))
            self.messagebox.showinfo("Tally Probe", "Finished. Send this file back:\n\n{}".format(self.zip_path),
                                     parent=self.root)
        elif kind == "error":
            self.post_log("ERROR: {}".format(event[1]))
            self.status_var.set("Stopped with an error. See below.")
            if self.session is None:
                self.connect_button.configure(state="normal")
            else:
                self.start_button.configure(state="normal")
                self.company_combo.configure(state="normal")
            self.messagebox.showerror("Tally Probe", event[1], parent=self.root)

    def poll(self):
        import queue
        try:
            while True:
                self.handle(self.events.get_nowait())
        except queue.Empty:
            pass
        self.root.after(100, self.poll)

    def on_open_folder(self):
        open_folder(os.path.dirname(self.zip_path))

    def on_close(self):
        if self.busy and not self.messagebox.askyesno(
                "Tally Probe", "The probe is still running. Closing now loses this export. Close anyway?",
                parent=self.root):
            return
        self.root.destroy()


def gui_main(selftest=False):
    import tkinter as tk
    from tkinter import messagebox
    root = tk.Tk()
    # The windowed exe has no console, so an error in a callback would otherwise vanish.
    root.report_callback_exception = lambda kind, value, tb: messagebox.showerror(
        "Tally Probe", "Unexpected error: {}: {}".format(kind.__name__, value), parent=root)
    ProbeWindow(root, os.getenv("TALLY_HOST", DEFAULT_HOST), int(os.getenv("TALLY_PORT", DEFAULT_PORT)))
    if selftest:
        root.after(500, root.destroy)
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
