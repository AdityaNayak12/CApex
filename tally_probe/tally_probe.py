"""Tally Probe 0.6: answer the Tally Connector's design questions on the CA's machine.

Runs on the machine where Tally is open. Sends small, read-only Export requests to
Tally's HTTP server, checks each reply itself and writes a verdict per question
(RESULTS.txt, verdict.json). No request grows with the size of the company: voucher
requests cover a day, a week or a month, and a month only after a smaller window shows
it fits. A tiny canary runs first, so a Tally that is not answering stops the run in
under a minute. See docs/tally-connector-audit/PROBE_0_6_DESIGN.md.

Standard library only. Python 3.8+.

    python tally_probe.py                         # the window
    python tally_probe.py --console               # questions in the terminal
    python tally_probe.py --company "ABC Ltd" --yes
"""

import argparse
import calendar
import codecs
import datetime as dt
import http.client
import json
import os
import platform
import re
import shutil
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from xml.sax.saxutils import escape

PROBE_VERSION = "0.6.1"
DEFAULT_HOST = "localhost"
DEFAULT_PORT = 9000
READ_CHUNK_BYTES = 1024 * 1024

# Seconds. Tests shrink these.
LIMITS = {"canary": 30.0, "masters": 90.0, "window": 90.0, "month": 180.0}
BUDGET = {"target": 600.0, "hard": 1200.0}  # tier 3 only before target; nothing starts past hard
RECOVERY = {"poll": 20.0, "max": 300.0}
SLOW_CENSUS_S = 30.0  # a census slower than this: test one filter variant only, skip tier 3
CHUNK_TARGET_S = 60.0  # the connector's per-chunk time budget, for the chunk-size advice

PASS, FAIL, PARTIAL, UNKNOWN, NOT_RUN, INFO = "PASS", "FAIL", "PARTIAL", "UNKNOWN", "NOT RUN", "INFO"


class ProbeError(Exception):
    pass


class Stopped(Exception):
    """The user pressed Stop, or Tally stopped answering: finish with what we have."""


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


def _collection(name, object_type, fetch, formulas=None):
    filter_tag, system = _filter_tdl(name, formulas or [])
    return ('<COLLECTION NAME="{name}" ISINITIALIZE="Yes"><TYPE>{type}</TYPE><FETCH>{fetch}</FETCH>{filter}'
            "</COLLECTION>{system}").format(name=name, type=object_type, fetch=fetch, filter=filter_tag,
                                            system=system)


def collection_request(name, object_type, company=None, date_from=None, date_to=None, fetch="Name",
                       formulas=None):
    variables = _company_var(company) if company else ""
    if date_from and date_to:
        variables += _period_vars(date_from, date_to)
    return _envelope("Collection", name, variables,
                     "<TDL><TDLMESSAGE>{}</TDLMESSAGE></TDL>".format(_collection(name, object_type, fetch, formulas)))


COMPANY_FETCH = "Name, GUID, BooksFrom, StartingFrom"
IDENTITY_FETCH = "Name, GUID, BooksFrom, StartingFrom, AltVchID, AltMstID"
IDENTITY_FORMULA = "$Name = ##SVCurrentCompany"
GROUP_FETCH = "Name, GUID, MasterID, Parent, ReservedName, IsRevenue, IsDeemedPositive, AffectsGrossProfit"
# The connector's ledger and voucher FETCH (tally_connector/tally.py build_ledger_request).
LEDGER_FETCH = ("Name, GUID, MasterID, Parent, OpeningBalance, ClosingBalance, IncomeTaxNumber, IsTDSApplicable, "
                "TDSApplicable, TDSRateName, TDSDeducteeType, TaxType, TDSDeducteeIsSpecialRate, "
                "TDSDeducteeSpecialRate, PartyGSTIN")
CONNECTOR_VOUCHER_FETCH = (
    "GUID, VCHKEY, MasterID, VoucherNumber, Date, VoucherTypeName, Narration, Reference, ReferenceDate, "
    "AllLedgerEntries.LedgerName, AllLedgerEntries.Amount, AllLedgerEntries.IsDeemedPositive"
)
FULL_VOUCHER_FETCH = "GUID, Date, VoucherTypeName, AllLedgerEntries.*"
CENSUS_FETCH = "Date, VoucherTypeName, AlterID, IsCancelled, IsOptional"
BALANCE_FETCH = "Name, OpeningBalance, ClosingBalance"
GST_TYPE_FORMULA = (
    "$$IsSales:$VoucherTypeName OR $$IsPurchase:$VoucherTypeName OR "
    "$$IsDebitNote:$VoucherTypeName OR $$IsCreditNote:$VoucherTypeName"
)
GST_BASE_TYPES = {"sales", "purchase", "debit note", "credit note"}
# 0.2, 0.3 and 0.6 on real Tally: every one-formula "A AND B" variant with SVTODATE set returns nothing unless the
# window ends on the 31st. The split and nosv variants tell the AND formula apart from the static dates.
FILTER_VARIANTS = ("split", "split_nosv", "parens", "literals_nosv", "literals", "isbetween", "longdates")


def tally_long_date(day):
    return "{}-{}-{}".format(day.day, day.strftime("%b"), day.year)


def ymd(day):
    return day.strftime("%Y%m%d")


def parse_ymd(value):
    return dt.datetime.strptime(value, "%Y%m%d").date()


def date_filter(variant, start, end):
    """(static from, static to, formulas) for one date-filter variant over [start, end]; no static dates for nosv."""
    low, high = tally_long_date(start), tally_long_date(end)
    if variant in ("split", "split_nosv"):  # one comparison per FILTER; Tally requires all filters to hold
        dates = (ymd(start), ymd(end)) if variant == "split" else (None, None)
        return dates + (['$Date &gt;= $$Date:"{}"'.format(low), '$Date &lt;= $$Date:"{}"'.format(high)],)
    if variant == "parens":  # TDL has no operator precedence: bracket each comparison
        return ymd(start), ymd(end), ['($Date &gt;= $$Date:"{}") AND ($Date &lt;= $$Date:"{}")'.format(low, high)]
    if variant == "literals_nosv":
        return None, None, ['$Date &gt;= $$Date:"{}" AND $Date &lt;= $$Date:"{}"'.format(low, high)]
    if variant == "isbetween":
        return ymd(start), ymd(end), ["$$IsBetween:$Date:##SVFromDate:##SVToDate"]
    if variant == "longdates":
        return low, high, ["$Date &gt;= ##SVFromDate AND $Date &lt;= ##SVToDate"]
    if variant == "literals":
        return ymd(start), ymd(end), ['$Date &gt;= $$Date:"{}" AND $Date &lt;= $$Date:"{}"'.format(low, high)]
    raise ValueError(variant)


def voucher_request(company, variant, start, end, fetch, extra_formulas=()):
    static_from, static_to, formulas = date_filter(variant, start, end)
    return collection_request("ProbeVouchers", "Voucher", company, static_from, static_to, fetch,
                              formulas + list(extra_formulas))


def masters_request(company, start, end):
    """The masters request the connector would send: groups, ledgers and the company identity, no vouchers."""
    tdl = ('<COLLECTION NAME="ProbeMasters" ISINITIALIZE="Yes">'
           "<COLLECTION>ProbeIdentity, ProbeGroups, ProbeLedgers</COLLECTION></COLLECTION>"
           + _collection("ProbeIdentity", "Company", IDENTITY_FETCH, [IDENTITY_FORMULA])
           + _collection("ProbeGroups", "Group", GROUP_FETCH)
           + _collection("ProbeLedgers", "Ledger", LEDGER_FETCH))
    return _envelope("Collection", "ProbeMasters", _company_var(company) + _period_vars(
        tally_long_date(start), tally_long_date(end)), "<TDL><TDLMESSAGE>{}</TDLMESSAGE></TDL>".format(tdl))


def assert_read_only(body):
    upper = body.upper()
    if "<TALLYREQUEST>EXPORT</TALLYREQUEST>" not in upper:
        raise ProbeError("Refusing to send a non-Export request to Tally.")
    for word in ("IMPORT", "ALTER", "CREATE", "DELETE"):
        if "<TALLYREQUEST>{}".format(word) in upper or "ACTION=\"{}\"".format(word) in upper:
            raise ProbeError("Refusing to send a write request to Tally.")


# --- Transport --------------------------------------------------------------

_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # never proxy localhost Tally traffic


def tcp_open(host, port, timeout=3):
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except OSError:
        return False


def server_banner(host, port):
    """GET / returns e.g. 'TallyPrime Server is Running'."""
    try:
        with _OPENER.open("http://{}:{}/".format(host, port), timeout=10) as resp:
            return resp.read(4096).decode("utf-8", "replace").strip()
    except Exception as exc:  # banner is informational only
        return "unavailable: {}".format(type(exc).__name__)


def post_to_file(host, port, body, out_path, timeout, encoding="utf-8"):
    """POST body to Tally and stream the raw reply to out_path, all within timeout seconds."""
    assert_read_only(body)
    request = urllib.request.Request(
        "http://{}:{}/".format(host, port),
        data=body.encode(encoding),
        headers={"Content-Type": "text/xml;charset={}".format(encoding)},
    )
    started = time.monotonic()
    size = 0
    with _OPENER.open(request, timeout=timeout) as resp:
        with open(out_path, "wb") as out:
            while True:
                chunk = resp.read(READ_CHUNK_BYTES)
                if not chunk:
                    break
                out.write(chunk)
                size += len(chunk)
                if time.monotonic() - started > timeout:  # a trickling reply must not outlive the limit
                    raise TimeoutError("reply still arriving after {:.0f}s".format(timeout))
    return {"bytes": size, "seconds": round(time.monotonic() - started, 2)}


# --- Reading replies ------------------------------------------------------------

# Tally writes control characters as numeric references (e.g. &#4;), illegal in XML 1.0.
_CONTROL_REF = re.compile(
    r"&#(?:[xX]0*(?:[0-8bBcCeEfF]|1[0-9a-fA-F])|0*(?:[0-8]|1[124-9]|2[0-9]|3[01]));")
_CONTROL_CHAR = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f]")
_XML_DECL = re.compile(r"^\s*<\?xml[^>]*\?>")
# DESC/CMPINFO holds object counts such as <VOUCHER>0</VOUCHER>, not objects.
_CMPINFO = re.compile(r"<CMPINFO\b.*?</CMPINFO>", re.IGNORECASE | re.DOTALL)


def sniff_codec(head):
    if head.startswith((b"\xff\xfe", b"\xfe\xff")):
        return "utf-16"
    if head.startswith(b"\xef\xbb\xbf"):
        return "utf-8-sig"
    if len(head) > 1 and head[1:2] == b"\x00":
        return "utf-16-le"
    if len(head) > 1 and head[0:1] == b"\x00":
        return "utf-16-be"
    return "utf-8"


def read_text(path):
    with open(path, "rb") as handle:
        raw = handle.read()
    return raw.decode(sniff_codec(raw[:4096]), "replace").lstrip("﻿")


def read_root(path):
    text = _CMPINFO.sub("", _CONTROL_CHAR.sub("", _CONTROL_REF.sub("", _XML_DECL.sub("", read_text(path)))))
    try:
        return ET.fromstring(text)
    except ET.ParseError as exc:
        raise ProbeError("Could not read Tally's reply ({}).".format(exc)) from None


def count_token(path, token):
    """Streaming, decode-aware count of a lowercase token (for replies too large to parse)."""
    count, tail, decoder = 0, "", None
    with open(path, "rb") as handle:
        while True:
            chunk = handle.read(READ_CHUNK_BYTES)
            if not chunk:
                break
            if decoder is None:
                decoder = codecs.getincrementaldecoder(sniff_codec(chunk[:4096]))("replace")
            joined = tail + decoder.decode(chunk).lower()
            count += joined.count(token)
            tail = joined[-(len(token) - 1):]
    return count


def child(element, tag):
    found = element.find(tag)
    return (found.text or "").strip() if found is not None else ""


def name_of(element):
    return (element.get("NAME") or child(element, "NAME") or child(element, ".//NAME")).strip()


def objects(root, tag):
    return [e for e in root.iter(tag) if len(e) or e.get("NAME")]  # childless ones are count placeholders


def parse_companies(root):
    return [{"name": name_of(e), "guid": child(e, "GUID"), "books_from": child(e, "BOOKSFROM"),
             "starting_from": child(e, "STARTINGFROM"), "alt_vch_id": child(e, "ALTVCHID"),
             "alt_mst_id": child(e, "ALTMSTID")} for e in objects(root, "COMPANY") if name_of(e)]


def parse_census(root):
    rows = []
    for voucher in objects(root, "VOUCHER"):
        alter = child(voucher, "ALTERID")
        rows.append({"date": child(voucher, "DATE"), "type": child(voucher, "VOUCHERTYPENAME"),
                     "alter_id": int(alter) if alter.lstrip("-").isdigit() else None,
                     "narration": child(voucher, "NARRATION"), "cancelled": child(voucher, "ISCANCELLED"),
                     "optional": child(voucher, "ISOPTIONAL")})
    return rows


def voucher_lines(root):
    """GUID -> sorted (ledger, amount) lines, compared as Tally's own text."""
    result = {}
    for voucher in objects(root, "VOUCHER"):
        lines = sorted((child(line, "LEDGERNAME"), child(line, "AMOUNT"))
                       for line in voucher.iter("ALLLEDGERENTRIES.LIST"))
        result[child(voucher, "GUID") or "#{}".format(len(result))] = lines
    return result


# --- Dates ----------------------------------------------------------------------

def month_of(day):
    return day.replace(day=1), day.replace(day=calendar.monthrange(day.year, day.month)[1])


def complete_months(books_from, today):
    """Whole months inside [books_from, today), latest first."""
    months = []
    first, _ = month_of(today)
    while True:
        first = (first - dt.timedelta(days=1)).replace(day=1)
        start, end = month_of(first)
        if start < books_from:
            return months
        months.append((start, end))


def default_books_from(today):
    return month_of(today)[0].replace(year=today.year - 1)


# --- Run --------------------------------------------------------------------------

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


QUESTIONS = [
    ("Q0", "Tally answers for this company"),
    ("Q1", "Reply proves which company it came from"),
    ("Q2", "Date filter returns exactly the requested window"),
    ("Q3", "Filter reaches an earlier financial year"),
    ("Q4", "Ledger balances follow the requested dates"),
    ("Q5", "Slim voucher fetch is complete"),
    ("Q6", "Tally can filter GST vouchers by type"),
    ("Q7", "Speed of this Tally (chunk size)"),
    ("Q8", "Only changed vouchers can be pulled (AlterID)"),
    ("Q9", "Rupee sign survives a UTF-16 request"),
    ("Q10", "Bill-wise data (Bills collection)"),
    ("Q11", "Vouchers can be chunked by AlterID range"),
    ("Q12", "Cancelled and optional vouchers in the collection"),
]


class Probe:
    """One export: runs the questions in order, within the limits and the time budget."""

    def __init__(self, session, company, today=None, stop=None, progress=None, clock=time.monotonic):
        self.host, self.port = session["host"], session["port"]
        self.work_dir, self.log, self.manifest = session["work_dir"], session["log"], session["manifest"]
        self.company = company
        self.known = next((c for c in session["companies"] if c["name"] == company), {})
        self.today = today or dt.date.today()
        self.stop = stop or threading.Event()
        self.progress = progress
        self.clock = clock
        self.started = clock()
        self.abort_reason = None
        self.verdicts = {qid: {"id": qid, "question": title, "status": NOT_RUN, "summary": "Not reached.",
                               "data": {}} for qid, title in QUESTIONS}
        self.census_seconds = []
        self.identity = {}

    # --- plumbing ---

    def elapsed(self):
        return self.clock() - self.started

    def verdict(self, qid, status, summary, **data):
        entry = self.verdicts[qid]
        entry.update(status=status, summary=summary)
        entry["data"].update(data)
        self.log("{} {}: {}".format(qid, status, summary))

    def call(self, name, purpose, body, limit, keep=False, encoding="utf-8", recover=True):
        """Send one request. Returns the reply path, or None (failure recorded in the manifest)."""
        if self.stop.is_set():
            raise Stopped("Stopped by the user.")
        if self.abort_reason:
            raise Stopped(self.abort_reason)
        entry = {"name": name, "purpose": purpose, "limit_s": limit, "request_encoding": encoding}
        self.manifest["requests"].append(entry)
        if self.elapsed() + limit > BUDGET["hard"]:
            entry["status"] = "not run (time budget)"
            return None
        if self.progress:
            self.progress(name, self.elapsed())
        with open(os.path.join(self.work_dir, "requests", name + ".xml"), "w", encoding="utf-8") as handle:
            handle.write(body)
        path = os.path.join(self.work_dir, "responses", name + ".xml")
        self.log("{} ...".format(purpose))
        try:
            entry.update(post_to_file(self.host, self.port, body, path, limit, encoding))
        except (urllib.error.URLError, http.client.HTTPException, OSError) as exc:  # timeouts are OSError
            timed_out = isinstance(exc, (socket.timeout, TimeoutError)) or isinstance(
                getattr(exc, "reason", None), (socket.timeout, TimeoutError))
            entry["status"] = "timeout" if timed_out else "error"
            entry["error"] = "{}: {}".format(type(exc).__name__, exc)
            self.log("  FAILED after {:.0f}s: {}".format(self.elapsed(), entry["error"]))
            _remove(path)
            self.save_manifest()
            if timed_out and recover:
                self.recover(name)
            return None
        entry["status"] = "ok"
        entry["keep"] = bool(keep)
        self.save_manifest()
        self.log("  {:,} bytes in {}s".format(entry["bytes"], entry["seconds"]))
        head = read_text(path)[:200000] if entry["bytes"] < 50 * 1024 * 1024 else ""
        match = re.search(r"<LINEERROR>(.*?)</LINEERROR>", head, re.IGNORECASE | re.DOTALL)
        if match:
            entry["status"] = "lineerror"
            entry["lineerror"] = match.group(1).strip()[:300]
            self.log("  Tally replied with an error: {}".format(entry["lineerror"]))
            return None
        return path

    def recover(self, after):
        """After a timeout, wait for Tally to answer the canary before sending anything else."""
        waited_from = self.clock()
        self.log("Waiting for Tally to finish '{}' before the next request ...".format(after))
        while self.clock() - waited_from < RECOVERY["max"]:
            if self.stop.is_set():
                raise Stopped("Stopped by the user.")
            if self.call("canary_after_{}".format(after), "Is Tally answering again?",
                         self.canary_body(), LIMITS["canary"], recover=False):
                seconds = round(self.clock() - waited_from, 1)
                self.manifest.setdefault("recoveries", []).append({"after": after, "seconds": seconds})
                self.log("  Tally answered again after {}s.".format(seconds))
                return
            time.sleep(RECOVERY["poll"])
        self.manifest.setdefault("recoveries", []).append({"after": after, "seconds": None})
        self.abort_reason = ("Tally stopped answering after '{}' and did not recover within {:.0f} minutes. "
                             "Look at the Tally window for an open message or prompt.".format(
                                 after, RECOVERY["max"] / 60))
        raise Stopped(self.abort_reason)

    def save_manifest(self):
        self.manifest["verdicts"] = list(self.verdicts.values())
        with open(os.path.join(self.work_dir, "manifest.json"), "w", encoding="utf-8") as handle:
            json.dump(self.manifest, handle, indent=2, default=str)

    def drop(self, path):
        """Delete a reply we were not asked to keep, once its numbers are taken."""
        if path and not any(e.get("keep") for e in self.manifest["requests"]
                            if os.path.join(self.work_dir, "responses", e["name"] + ".xml") == path):
            _remove(path)

    def canary_body(self):
        return collection_request("ProbeCanary", "Group", self.company, fetch="Name")

    def census(self, name, variant, start, end, keep=True):
        """Census of [start, end]: rows, or None when the request failed."""
        path = self.call(name, "Census {} to {} ({} filter)".format(start, end, variant),
                         voucher_request(self.company, variant, start, end, CENSUS_FETCH), LIMITS["window"], keep)
        if path is None:
            return None
        rows = parse_census(read_root(path))
        self.census_seconds.append(self.manifest["requests"][-1]["seconds"])
        self.drop(path)
        return rows

    # --- questions ---

    def run(self):
        try:
            self.q0_canary()
            self.q1_identity()
            self.choose_dates()
            self.q2_date_filter()
            self.q3_earlier_year()
            self.q4_balances()
            self.q5_parity()
            self.q6_gst()
            self.q7_speed()
            self.q11_alter_ranges()
            self.q12_voucher_flags()
            if self.elapsed() < BUDGET["target"] and not self.slow:
                self.q8_alter_id()
                self.q9_rupee()
                self.q10_bills()
            else:
                for qid in ("Q8", "Q9", "Q10"):
                    self.verdict(qid, NOT_RUN, "Skipped to stay inside the time budget.")
        except Stopped as exc:
            self.manifest["stopped"] = str(exc)
            self.log("Stopped: {}".format(exc))
        self.save_manifest()

    def q0_canary(self):
        path = self.call("q0_canary", "Q0: is Tally answering for this company?", self.canary_body(),
                         LIMITS["canary"], keep=True, recover=False)
        groups = objects(read_root(path), "GROUP") if path else []
        if not groups:
            self.verdict("Q0", FAIL, "Tally did not answer a tiny request for '{}' within {:.0f}s. Look at the Tally "
                         "window for an open message, prompt or 'please wait', close it, check the company is open, "
                         "then press Start again.".format(self.company, LIMITS["canary"]))
            raise Stopped("Tally is not answering for this company.")
        self.verdict("Q0", PASS, "Tally answered in {}s ({} groups).".format(
            self.manifest["requests"][-1]["seconds"], len(groups)))

    def q1_identity(self):
        path = self.call("q1_identity", "Q1: which company does Tally say it is serving?",
                         collection_request("ProbeIdentity", "Company", self.company, fetch=IDENTITY_FETCH,
                                            formulas=[IDENTITY_FORMULA]), LIMITS["canary"], keep=True)
        found = parse_companies(read_root(path)) if path else []
        self.identity = found[0] if len(found) == 1 else {}
        guid = self.known.get("guid", "")
        if len(found) == 1 and (found[0]["guid"] == guid or not guid) and found[0]["name"] == self.company:
            self.verdict("Q1", PASS, "Exactly one company, the one picked. The connector can send this as proof.",
                         alt_vch_id=found[0]["alt_vch_id"], alt_mst_id=found[0]["alt_mst_id"])
        elif len(found) == 1:
            self.verdict("Q1", FAIL, "Tally answered for '{}', not '{}'. Close the other companies in Tally and run "
                         "again.".format(found[0]["name"], self.company))
            raise Stopped("Tally is serving a different company.")
        else:
            self.verdict("Q1", UNKNOWN, "The company filter returned {} companies, so the server cannot check the "
                         "company this way.".format(len(found)))

    def choose_dates(self):
        info = dict(self.known, **{k: v for k, v in self.identity.items() if v})
        try:
            self.books_from = parse_ymd(info["books_from"])
            note = "Books begin {}.".format(self.books_from)
        except (KeyError, ValueError):
            self.books_from = default_books_from(self.today)
            note = "Tally did not report when the books begin; assumed {}.".format(self.books_from)
        self.months = complete_months(self.books_from, self.today)
        self.manifest["books"] = {"books_from": str(self.books_from), "starting_from": info.get("starting_from", ""),
                                  "complete_months": len(self.months), "note": note}
        self.log(note)
        self.ref = None  # (start, end, rows) of the reference month
        self.variant = None
        self.slow = False

    def q2_date_filter(self):
        thirty_one = [m for m in self.months if m[1].day == 31] or self.months
        candidates = thirty_one[:3] or ([(self.books_from, self.today)] if self.books_from < self.today else [])
        if not candidates:
            self.verdict("Q2", UNKNOWN, "The books begin today; no dates to test.")
            return
        # Reference: the first month where some variant returns in-window vouchers.
        for start, end in candidates:
            results = {}
            for variant in FILTER_VARIANTS:
                rows = self.census("q2_ref_{}_{}".format(variant, ymd(start)[:6]), variant, start, end)
                results[variant] = rows
                if rows and min(self.census_seconds) > SLOW_CENSUS_S:
                    self.slow = True
                    break
            good = {v: r for v, r in results.items() if r and _inside(r, start, end)}
            if good:
                truth = max(good.values(), key=len)
                self.ref = (start, end, truth)
                break
        if self.ref is None:
            self.verdict("Q2", UNKNOWN, "No vouchers found in {} with any filter: no data in those months, or no "
                         "filter works.".format(", ".join(ymd(s)[:6] for s, _ in candidates)),
                         replies={v: (len(r) if r is not None else None) for v, r in results.items()})
            return
        start, end, truth = self.ref
        passing = [v for v in FILTER_VARIANTS if results.get(v) is not None and len(results[v]) == len(truth)
                   and _inside(results[v], start, end)]
        if self.slow:
            passing = passing[:1]
        detail = {}
        windows = [(start, min(end, start + dt.timedelta(days=d - 1))) for d in (15, 28, 30)]
        # Chunks after the first start mid-month: test a from-date that is not the 1st.
        windows += [(start + dt.timedelta(days=15), end), (start + dt.timedelta(days=9), start + dt.timedelta(days=19))]
        others = [m for m in self.months if m[1].day in (30, 28, 29) and m[1].month != 2][:1]
        others += [m for m in self.months if m[1].month == 2][:1]
        for variant in list(passing):
            problems = []
            for w_start, w_end in windows:
                rows = self.census("q2_{}_{}_{}".format(variant, ymd(w_start), ymd(w_end)), variant, w_start, w_end)
                want = [r for r in truth if ymd(w_start) <= r["date"] <= ymd(w_end)]
                if rows is None or len(rows) != len(want) or not _inside(rows, w_start, w_end):
                    problems.append("{} to {}: got {}, expected {}".format(
                        w_start, w_end, "no reply" if rows is None else len(rows), len(want)))
            for m_start, m_end in others:
                half_end = m_start + dt.timedelta(days=14)
                half = self.census("q2_{}_{}_half".format(variant, ymd(m_start)[:6]), variant, m_start, half_end)
                full = self.census("q2_{}_{}_full".format(variant, ymd(m_start)[:6]), variant, m_start, m_end)
                in_half = [r for r in (full or []) if r["date"] <= ymd(half_end)]
                if half is None or full is None or not _inside(full, m_start, m_end) or len(in_half) != len(half) \
                        or (half and not full):
                    problems.append("{} ({} days): half {} vouchers, whole month {}".format(
                        ymd(m_start)[:6], m_end.day, "?" if half is None else len(half),
                        "?" if full is None else len(full)))
            detail[variant] = problems or "all windows correct"
            if problems:
                passing.remove(variant)
        tested = "windows ending on the 15th, 28th and 30th of {}, and two starting mid-month".format(ymd(start)[:6])
        if others:
            tested += ", and the whole of " + ", ".join("{} ({} days)".format(ymd(s)[:6], e.day) for s, e in others)
        no_feb = not any(e.month == 2 for _, e in others)
        if passing:
            self.variant = passing[0]
            summary = "'{}' filter is exact on {}. The connector can pull vouchers month by month.".format(
                self.variant, tested)
            if no_feb:
                summary += " No February in the books, so a 28-day month itself is untested."
            self.verdict("Q2", PASS, summary, variants=detail, reference_month=ymd(start)[:6],
                         reference_vouchers=len(truth))
        else:
            self.variant = next((v for v in FILTER_VARIANTS if results.get(v) and _inside(results[v], start, end)),
                                None)
            self.verdict("Q2", FAIL, "No filter variant was exact on every window ({}). The connector must pull "
                         "whole months that work, or filter after the pull.".format(tested), variants=detail,
                         reference_month=ymd(start)[:6], reference_vouchers=len(truth))

    def q3_earlier_year(self):
        if not self.ref:
            self.verdict("Q3", NOT_RUN, "Needs the Q2 reference month.")
            return
        start = self.ref[0]
        try:
            earlier = start.replace(year=start.year - 1)
        except ValueError:
            earlier = start.replace(year=start.year - 1, day=28)
        if earlier < self.books_from:
            self.verdict("Q3", NOT_RUN, "The books hold no earlier year (they begin {}).".format(self.books_from))
            return
        e_start, e_end = month_of(earlier)
        rows = self.census("q3_{}".format(ymd(e_start)[:6]), self.variant, e_start, e_end)
        if rows is None:
            self.verdict("Q3", FAIL, "The request for {} failed.".format(ymd(e_start)[:6]))
        elif rows and _inside(rows, e_start, e_end):
            self.verdict("Q3", PASS, "{} vouchers from {}, a year before the reference month. The connector can pull "
                         "any year without changing the period in Tally.".format(len(rows), ymd(e_start)[:6]),
                         vouchers=len(rows))
        elif rows:
            self.verdict("Q3", FAIL, "Dates outside the requested month came back.")
        else:
            self.verdict("Q3", UNKNOWN, "No vouchers for {}: that month has none, or Tally only serves the period "
                         "loaded in Tally. Compare with the Current Period on Tally's Gateway.".format(
                             ymd(e_start)[:6]))

    def balances(self, name, purpose, date_from, date_to):
        """Ledger name -> (opening, closing) for one period (None: no dates sent), or None when the request failed."""
        dates = (tally_long_date(date_from), tally_long_date(date_to)) if date_from else (None, None)
        path = self.call(name, purpose, collection_request("ProbeBalances", "Ledger", self.company, *dates,
                                                           fetch=BALANCE_FETCH), LIMITS["masters"], keep=True)
        return _balances(read_root(path)) if path else None

    def q4_balances(self):
        if not self.ref:
            self.verdict("Q4", NOT_RUN, "Needs a month with vouchers (Q2).")
            return
        r_start, r_end, _ = self.ref
        # Both to-dates on a 31st: 0.6.0 compared against a 30th, which Tally may ignore like the Q2 filter.
        earlier = [e for _, e in self.months if e.day == 31 and e < r_start]
        early_end = earlier[0] if earlier else (
            r_start - dt.timedelta(days=1) if r_start > self.books_from else r_start + dt.timedelta(days=14))
        path_a = self.call("q4_masters", "Q4: masters request (groups, ledgers, company) to {}".format(r_end),
                           masters_request(self.company, self.books_from, r_end), LIMITS["masters"], keep=True)
        self.masters_seconds = self.manifest["requests"][-1].get("seconds") if path_a else None
        early = self.balances("q4_balances_early", "Q4: ledger balances to {}".format(early_end), self.books_from,
                              early_end)
        if path_a is None or early is None:
            self.verdict("Q4", FAIL, "A ledger request failed or timed out (see manifest).")
            return
        root_a = read_root(path_a)
        late = _balances(root_a)
        identity = parse_companies(root_a)
        differ = sum(1 for name, value in late.items() if name in early and early[name][1] != value[1])
        data = {"ledgers": len(late), "groups": len(objects(root_a, "GROUP")), "differ": differ,
                "masters_seconds": self.masters_seconds, "identity_in_masters": len(identity) == 1,
                "periods": [str(early_end), str(r_end)]}
        notes = []
        day_before = r_start - dt.timedelta(days=1)
        if day_before.day != 31 and early_end < day_before:
            mid = self.balances("q4_balances_30th", "Q4: ledger balances to {} (not a 31st)".format(day_before),
                                self.books_from, day_before)
            plain = self.balances("q4_balances_undated", "Q4: ledger balances, no dates sent", None, None) \
                if mid is not None else None
            if plain is not None:
                # Ignored: the 30th gives Tally's undated (loaded period) balances, which a 31st does not.
                same = sum(1 for n, v in plain.items() if n in mid and mid[n][1] != v[1]) == 0
                moved = sum(1 for n, v in plain.items() if n in early and early[n][1] != v[1]) > 0
                data["to_not_31st"] = str(day_before)
                data["not_31st_ignored"] = same and moved
                if data["not_31st_ignored"]:
                    notes.append("A to-date of {} was ignored, as in Q2: ask Tally for balances only at a 31st, or "
                                 "derive them.".format(day_before))
        fy_start = dt.date(r_start.year if r_start.month >= 4 else r_start.year - 1, 4, 1)
        if fy_start > self.books_from:
            year = self.balances("q4_openings_fy", "Q4: opening balances from {}".format(fy_start), fy_start, r_end)
            if year is not None:
                data["fy_start"] = str(fy_start)
                data["opening_differ"] = sum(1 for n, v in late.items() if n in year and year[n][0] != v[0])
                notes.append("Opening balances {} the from-date ({} vs {}).".format(
                    "follow" if data["opening_differ"] else "do not follow", fy_start, self.books_from))
        if differ:
            self.verdict("Q4", PASS, " ".join(["{} of {} ledgers have a different closing balance at {} than at {}: "
                                               "balances follow the dates.".format(differ, len(late), early_end,
                                                                                  r_end)] + notes), **data)
        else:
            self.verdict("Q4", FAIL, " ".join(["No closing balance changed between {} and {}, though the month had "
                                               "vouchers: balances are the loaded period's. The server must derive "
                                               "period balances.".format(early_end, r_end)] + notes), **data)

    def q5_parity(self):
        if not self.ref or not self.variant:
            self.verdict("Q5", NOT_RUN, "Needs a working date filter (Q2).")
            return
        per_day = {}
        for row in self.ref[2]:
            per_day[row["date"]] = per_day.get(row["date"], 0) + 1
        day = parse_ymd(max(per_day, key=lambda d: (per_day[d] <= 200, per_day[d])))
        self.day = (day, per_day[ymd(day)])
        slim = self.call("q5_slim_{}".format(ymd(day)), "Q5: one day, connector fetch",
                         voucher_request(self.company, self.variant, day, day, CONNECTOR_VOUCHER_FETCH),
                         LIMITS["window"], keep=True)
        self.slim_day = self.manifest["requests"][-1] if slim else None
        full = self.call("q5_full_{}".format(ymd(day)), "Q5: one day, AllLedgerEntries.*",
                         voucher_request(self.company, self.variant, day, day, FULL_VOUCHER_FETCH),
                         LIMITS["window"], keep=True)
        if slim is None or full is None:
            self.verdict("Q5", FAIL, "A one-day pull failed (see manifest).")
            return
        a, b = voucher_lines(read_root(slim)), voucher_lines(read_root(full))
        mismatched = sorted(k for k in set(a) | set(b) if a.get(k) != b.get(k))
        lines = sum(len(v) for v in a.values())
        if not a:
            self.verdict("Q5", UNKNOWN, "No vouchers came back for {}.".format(day))
        elif mismatched:
            self.verdict("Q5", FAIL, "{} of {} vouchers on {} differ between the slim and full fetch.".format(
                len(mismatched), len(b), day), mismatched=mismatched[:20])
        else:
            self.verdict("Q5", PASS, "{} vouchers, {} lines on {}: identical ledger lines in both fetches.".format(
                len(a), lines, day), vouchers=len(a), lines=lines)

    def q6_gst(self):
        if not self.ref or not self.variant:
            self.verdict("Q6", NOT_RUN, "Needs a working date filter (Q2).")
            return
        types_path = self.call("q6_voucher_types", "Q6: voucher types",
                               collection_request("ProbeVoucherTypes", "VoucherType", self.company,
                                                  fetch="Name, Parent"), LIMITS["masters"], keep=True)
        parents = {name_of(e): child(e, "PARENT") for e in objects(read_root(types_path), "VOUCHERTYPE")} \
            if types_path else {}
        start, end, truth = self.ref
        expected = [r for r in truth if _is_gst_type(r["type"], parents)]
        path = self.call("q6_gst_{}".format(ymd(start)), "Q6: GST vouchers {} to {}".format(start, end),
                         voucher_request(self.company, self.variant, start, end, CENSUS_FETCH, [GST_TYPE_FORMULA]),
                         LIMITS["window"], keep=True)
        if path is None:
            self.verdict("Q6", FAIL, "The GST-filtered request failed (see manifest).")
            return
        rows = parse_census(read_root(path))
        data = {"got": len(rows), "expected": len(expected), "types_known": bool(parents)}
        if not rows and not expected:
            self.verdict("Q6", UNKNOWN, "No sales, purchase or note vouchers in {}, so nothing to compare.".format(
                ymd(start)[:6]), **data)
        elif len(rows) == len(expected) and all(_is_gst_type(r["type"], parents) for r in rows):
            self.verdict("Q6", PASS, "{} sales, purchase and note vouchers, as expected. The gst pull can filter in "
                         "Tally.".format(len(rows)), **data)
        else:
            self.verdict("Q6", FAIL, "Got {} vouchers, expected {}. Filter GST vouchers in the connector "
                         "instead.".format(len(rows), len(expected)), **data)

    def q7_speed(self):
        if not self.ref or not self.variant or not getattr(self, "slim_day", None):
            self.verdict("Q7", NOT_RUN, "Needs Q2 and Q5.")
            return
        overhead = min(self.census_seconds) if self.census_seconds else 0.0
        points = [(self.day[1], self.slim_day["seconds"], self.slim_day["bytes"])]
        start, end, truth = self.ref
        week_end = min(end, start + dt.timedelta(days=6))
        steps = [("week", start, week_end, LIMITS["window"], True), ("month", start, end, LIMITS["month"], False)]
        for label, w_start, w_end, limit, keep in steps:
            vouchers = sum(1 for r in truth if ymd(w_start) <= r["date"] <= ymd(w_end))
            per_voucher = max(sum(p[1] for p in points) - overhead * len(points), 0) / max(sum(p[0] for p in points), 1)
            projected = overhead + per_voucher * vouchers
            if projected > 0.8 * limit:
                self.log("Q7: skipping the {} pull; it would take about {:.0f}s.".format(label, projected))
                break
            path = self.call("q7_{}_{}".format(label, ymd(w_start)), "Q7: {} with the connector fetch".format(label),
                             voucher_request(self.company, self.variant, w_start, w_end, CONNECTOR_VOUCHER_FETCH),
                             limit, keep)
            if path is None:
                break
            entry = self.manifest["requests"][-1]
            points.append((count_token(path, "<vouchertypename"), entry["seconds"], entry["bytes"]))
            self.drop(path)
        n = sum(p[0] for p in points)
        per_voucher = max(sum(p[1] for p in points) - overhead * len(points), 0) / max(n, 1)
        bytes_per_voucher = sum(p[2] for p in points) // max(n, 1)
        month_vouchers = len(truth)
        month_s = overhead + per_voucher * month_vouchers
        per_day = month_vouchers / max((end - start).days + 1, 1)
        if month_s <= CHUNK_TARGET_S:
            advice = "one month per request (about {:.0f}s each)".format(month_s)
        else:
            days = max(1, int((CHUNK_TARGET_S - overhead) / max(per_voucher * per_day, 1e-9)))
            advice = "{} days per request".format(days)
        self.verdict("Q7", INFO, "Fixed cost {:.1f}s a request, {:.4f}s and {:,} bytes a voucher. A month here ({} "
                     "vouchers) takes about {:.0f}s: use {}.".format(overhead, per_voucher, bytes_per_voucher,
                                                                     month_vouchers, month_s, advice),
                     overhead_s=overhead, seconds_per_voucher=per_voucher, bytes_per_voucher=bytes_per_voucher,
                     month_vouchers=month_vouchers, projected_month_s=round(month_s, 1), advice=advice,
                     masters_s=getattr(self, "masters_seconds", None), points=points)

    def q8_alter_id(self):
        top = (self.identity or {}).get("alt_vch_id", "")
        if not top.isdigit():
            self.verdict("Q8", UNKNOWN, "Tally did not report the company's last voucher AlterID (AltVchID).")
            return
        cutoff = int(top) - 50
        path = self.call("q8_alter_id", "Q8: vouchers altered after {}".format(cutoff),
                         collection_request("ProbeAltered", "Voucher", self.company, fetch=CENSUS_FETCH,
                                            formulas=["$AlterID &gt; {}".format(cutoff)]), LIMITS["window"], keep=True)
        if path is None:
            self.verdict("Q8", FAIL, "The AlterID request failed (see manifest).")
            return
        rows = parse_census(read_root(path))
        if 0 < len(rows) <= 50 and all(r["alter_id"] is not None and r["alter_id"] > cutoff for r in rows):
            self.verdict("Q8", PASS, "{} vouchers altered after {}. Incremental sync by AlterID works.".format(
                len(rows), cutoff), vouchers=len(rows))
        else:
            self.verdict("Q8", FAIL, "Got {} vouchers for AlterID above {}.".format(len(rows), cutoff),
                         vouchers=len(rows))

    def q9_rupee(self):
        if not self.ref or not self.variant:
            self.verdict("Q9", NOT_RUN, "Needs a working date filter (Q2).")
            return
        start = self.ref[0]
        end = min(self.ref[1], start + dt.timedelta(days=14))
        found = {}
        for encoding in ("utf-8", "utf-16"):
            path = self.call("q9_{}".format(encoding.replace("-", "")), "Q9: narrations, {} request".format(encoding),
                             voucher_request(self.company, self.variant, start, end, "Date, Narration"),
                             LIMITS["window"], keep=True, encoding=encoding)
            text = "".join(r["narration"] for r in parse_census(read_root(path))) if path else None
            found[encoding] = text
        if found["utf-8"] is None or found["utf-16"] is None:
            self.verdict("Q9", FAIL, "A narration request failed (see manifest).")
        elif "₹" in found["utf-16"] and "₹" not in found["utf-8"]:
            self.verdict("Q9", PASS, "The rupee sign arrives only with UTF-16 requests: send connector requests in "
                         "UTF-16.")
        elif "₹" in found["utf-8"]:
            self.verdict("Q9", PASS, "The rupee sign arrives with UTF-8 requests already.")
        else:
            self.verdict("Q9", UNKNOWN, "No rupee sign in these narrations, so nothing to compare.")

    def q10_bills(self):
        if not self.ref:
            self.verdict("Q10", NOT_RUN, "Needs the Q2 reference month.")
            return
        path = self.call("q10_bills", "Q10: outstanding bills at {}".format(self.ref[1]),
                         collection_request("ProbeBills", "Bills", self.company, tally_long_date(self.books_from),
                                            tally_long_date(self.ref[1]), "Name, Parent, BillDate, ClosingBalance"),
                         LIMITS["masters"], keep=True)
        if path is None:
            self.verdict("Q10", FAIL, "The Bills collection failed or timed out (see manifest).")
            return
        self.verdict("Q10", PASS, "{} bills in {}s.".format(len(objects(read_root(path), "BILL")),
                                                           self.manifest["requests"][-1]["seconds"]))

    def q11_alter_ranges(self):
        """The fallback chunking if no date filter works: AlterID ranges, no dates at all."""
        ids = sorted(r["alter_id"] for r in (self.ref[2] if self.ref else []) if r["alter_id"] is not None)
        if not ids:
            self.verdict("Q11", NOT_RUN, "Needs AlterIDs from the Q2 reference month.")
            return
        centre = len(ids) // 2
        part = ids[max(0, centre - 200):centre + 200]
        lo, mid, hi = part[0] - 1, part[len(part) // 2], part[-1]
        got = {}
        for label, low, high in (("whole", lo, hi), ("low", lo, mid), ("high", mid, hi)):
            path = self.call("q11_alter_{}".format(label), "Q11: vouchers with AlterID in ({}, {}]".format(low, high),
                             collection_request("ProbeAlterRange", "Voucher", self.company, fetch=CENSUS_FETCH,
                                                formulas=["$AlterID &gt; {}".format(low),
                                                          "$AlterID &lt;= {}".format(high)]),
                             LIMITS["window"], keep=True)
            if path is None:
                self.verdict("Q11", FAIL, "The AlterID range request failed (see manifest).")
                return
            got[label] = [r["alter_id"] for r in parse_census(read_root(path))]
        whole = got["whole"]
        problems = []
        if any(i is None or not lo < i <= hi for i in whole):
            problems.append("AlterIDs outside the range came back")
        missing = set(part) - set(whole)
        if missing:
            problems.append("{} of the {} reference vouchers in the range are missing".format(len(missing), len(part)))
        if sorted(got["low"] + got["high"]) != sorted(whole):
            problems.append("the two halves ({} + {}) do not add up to the whole range ({})".format(
                len(got["low"]), len(got["high"]), len(whole)))
        data = {"range": [lo, hi], "vouchers": len(whole), "reference_in_range": len(part)}
        if problems:
            self.verdict("Q11", FAIL, "AlterID chunks are not exact: {}.".format("; ".join(problems)), **data)
        else:
            self.verdict("Q11", PASS, "{} vouchers in AlterID range ({}, {}], every reference voucher among them, and "
                         "the two halves add up exactly. The connector can chunk by AlterID without a date "
                         "filter.".format(len(whole), lo, hi), **data)

    def q12_voucher_flags(self):
        if not self.ref:
            self.verdict("Q12", NOT_RUN, "Needs the Q2 reference month.")
            return
        rows = self.ref[2]
        cancelled = sum(1 for r in rows if r["cancelled"].lower() == "yes")
        optional = sum(1 for r in rows if r["optional"].lower() == "yes")
        seen = any(r["cancelled"] or r["optional"] for r in rows)
        if not seen:
            self.verdict("Q12", UNKNOWN, "Tally sent no IsCancelled or IsOptional fields.")
            return
        self.verdict("Q12", INFO, "{}: {} vouchers, {} cancelled and {} optional, all in the collection the connector "
                     "pulls.".format(ymd(self.ref[0])[:6], len(rows), cancelled, optional),
                     vouchers=len(rows), cancelled=cancelled, optional=optional)


def _balances(root):
    return {name_of(e): (child(e, "OPENINGBALANCE"), child(e, "CLOSINGBALANCE")) for e in objects(root, "LEDGER")}


def _inside(rows, start, end):
    return all(ymd(start) <= r["date"] <= ymd(end) for r in rows)


def _is_gst_type(name, parents):
    for _ in range(10):  # custom types chain to a base type through Parent
        if name.strip().lower() in GST_BASE_TYPES:
            return True
        if name not in parents:
            return False
        name = parents[name]
    return False


def _remove(path):
    try:
        os.remove(path)
    except OSError:
        pass


# --- Session, export, zip -------------------------------------------------------

def default_out_dir():
    # Next to the .exe when frozen, else the current folder.
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.getcwd()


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
        "limits": dict(LIMITS),
        "requests": [],
    }
    log("Tally says: {}".format(manifest["tally_banner"]))
    body = collection_request("ProbeCompanies", "Company", fetch=COMPANY_FETCH)
    path = os.path.join(work_dir, "responses", "companies.xml")
    with open(os.path.join(work_dir, "requests", "companies.xml"), "w", encoding="utf-8") as handle:
        handle.write(body)
    entry = {"name": "companies", "purpose": "Company list", "limit_s": LIMITS["canary"]}
    manifest["requests"].append(entry)
    try:
        entry.update(post_to_file(host, port, body, path, LIMITS["canary"]))
        entry["status"], entry["keep"] = "ok", True
        companies = parse_companies(read_root(path))
    except (urllib.error.URLError, http.client.HTTPException, OSError, ProbeError) as exc:
        entry["status"], entry["error"] = "error", "{}: {}".format(type(exc).__name__, exc)
        companies = []
    if companies:
        log("Companies open in Tally: {}".format("; ".join(c["name"] for c in companies)))
    else:
        log("Could not read the company list from Tally ({}).".format(entry.get("error", "empty reply")))
    return {"host": host, "port": port, "out": out, "stamp": stamp, "work_dir": work_dir, "log": log,
            "manifest": manifest, "companies": companies}


def results_text(manifest, verdicts):
    lines = ["Tally Probe {}: {}".format(PROBE_VERSION, manifest.get("company", "")),
             "Started {}, took {}s.".format(manifest.get("started_at"), manifest.get("seconds")), ""]
    if manifest.get("stopped"):
        lines += ["STOPPED: {}".format(manifest["stopped"]), ""]
    for v in verdicts:
        lines.append("{:<4} {:<8} {}: {}".format(v["id"], v["status"], v["question"], v["summary"]))
    return "\n".join(lines) + "\n"


def export(session, company, tally_version="", include_raw=True, today=None, stop=None, progress=None):
    """Run the questions for one company, then zip. Always returns the zip path, even after a stop."""
    if not company:
        raise ProbeError("No company chosen.")
    log, manifest, work_dir = session["log"], session["manifest"], session["work_dir"]
    manifest.update({"company": company, "tally_version_reported_by_user": tally_version or "",
                     "companies_seen": [c["name"] for c in session["companies"]], "include_raw": include_raw})
    if session["companies"] and company not in manifest["companies_seen"]:
        log("WARNING: '{}' is not in Tally's company list. Continuing anyway.".format(company))
    log("Probing '{}'. This takes about 10 minutes at most.".format(company))
    probe = Probe(session, company, today=today, stop=stop, progress=progress)
    try:
        probe.run()
    except Exception as exc:  # an unexpected bug must still leave a zip behind
        manifest["stopped"] = "Unexpected error: {}: {}".format(type(exc).__name__, exc)
        log(manifest["stopped"])
    finally:
        manifest["finished_at"] = dt.datetime.now().isoformat(timespec="seconds")
        manifest["seconds"] = round(probe.elapsed(), 1)
        probe.save_manifest()
        verdicts = list(probe.verdicts.values())
        with open(os.path.join(work_dir, "verdict.json"), "w", encoding="utf-8") as handle:
            json.dump({"probe_version": PROBE_VERSION, "company": company, "stopped": manifest.get("stopped"),
                       "books": manifest.get("books"), "recoveries": manifest.get("recoveries", []),
                       "verdicts": verdicts}, handle, indent=2, default=str)
        text = results_text(manifest, verdicts)
        with open(os.path.join(work_dir, "RESULTS.txt"), "w", encoding="utf-8") as handle:
            handle.write(text)
        for line in text.splitlines():
            log(line)
        log.close()
        if not include_raw:
            shutil.rmtree(os.path.join(work_dir, "responses"), ignore_errors=True)
        zip_path = os.path.join(session["out"], "tally_probe_{}_{}.zip".format(safe_name(company), session["stamp"]))
        zip_dir(work_dir, zip_path)
    return os.path.abspath(zip_path)


def zip_dir(src_dir, zip_path):
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as archive:
        for root, _, files in os.walk(src_dir):
            for file_name in sorted(files):
                full = os.path.join(root, file_name)
                archive.write(full, os.path.relpath(full, os.path.dirname(src_dir)))


# --- Terminal -------------------------------------------------------------------

def ask(prompt, default=None):
    suffix = " [{}]".format(default) if default else ""
    value = input("{}{}: ".format(prompt, suffix)).strip()
    return value or (default or "")


def run(args):
    """The terminal flow: questions with input(), or none with --yes."""
    interactive = not args.yes
    print("Tally Probe {} - read-only checks on Tally".format(PROBE_VERSION))
    print("Nothing is written to Tally. Nothing is uploaded anywhere.\n")
    session = open_session(args.host, args.port, args.out)
    names = [c["name"] for c in session["companies"]]
    company = args.company
    if not company and interactive:
        if names:
            for i, name in enumerate(names, 1):
                print("  {}. {}".format(i, name))
            choice = ask("Company number or exact name", "1")
            company = names[int(choice) - 1] if choice.isdigit() and 0 < int(choice) <= len(names) else choice
        else:
            company = ask("Exact company name as shown in Tally")
    if not company and names:
        company = names[0]
    tally_version = args.tally_version
    if tally_version is None and interactive:
        tally_version = ask("Tally edition and version (shown in Tally's top bar, optional)", "")
    today = parse_ymd(args.today) if args.today else None
    zip_path = export(session, company, tally_version or "", include_raw=not args.no_raw, today=today)
    print("\nSend this file back:\n  {}".format(zip_path))
    return zip_path


def parse_args(argv):
    parser = argparse.ArgumentParser(description="Read-only checks on Tally for the Tally Connector.")
    parser.add_argument("--host", default=os.getenv("TALLY_HOST", DEFAULT_HOST))
    parser.add_argument("--port", type=int, default=int(os.getenv("TALLY_PORT", DEFAULT_PORT)))
    parser.add_argument("--company", help="Exact company name as shown in Tally")
    parser.add_argument("--tally-version", help="Tally edition and version, for the manifest")
    parser.add_argument("--out", default=default_out_dir(), help="Folder for the dump and zip")
    parser.add_argument("--no-raw", action="store_true", help="Leave Tally's replies out of the zip")
    parser.add_argument("--today", help=argparse.SUPPRESS)  # tests: fix the date, YYYYMMDD
    parser.add_argument("--yes", action="store_true", help="No prompts; use defaults")
    parser.add_argument("--console", action="store_true", help="Ask the questions in the terminal, no window")
    return parser.parse_args(argv)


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
        self.stop_event = threading.Event()

        root.title("Tally Probe {}".format(PROBE_VERSION))
        frame = ttk.Frame(root, padding=12)
        frame.pack(fill="both", expand=True)
        frame.columnconfigure(1, weight=1)
        frame.rowconfigure(7, weight=1)
        ttk.Label(frame, text="Checks how Tally answers the Tally Connector and saves the results in a zip file. "
                              "It changes nothing in Tally and uploads nothing. About 10 minutes.",
                  wraplength=560).grid(row=0, column=0, columnspan=3, sticky="w")

        self.port_var = tk.StringVar(value=str(port))
        self.company_var = tk.StringVar()
        self.version_var = tk.StringVar()
        self.raw_var = tk.BooleanVar(value=True)
        self.status_var = tk.StringVar(value="Open Tally and the company, then press Connect.")

        ttk.Label(frame, text="Tally port").grid(row=1, column=0, sticky="w", pady=(10, 2))
        ttk.Entry(frame, textvariable=self.port_var, width=8).grid(row=1, column=1, sticky="w", pady=(10, 2))
        self.connect_button = ttk.Button(frame, text="Connect", command=self.on_connect)
        self.connect_button.grid(row=1, column=2, sticky="e", pady=(10, 2))
        ttk.Label(frame, text="Company").grid(row=2, column=0, sticky="w", pady=2)
        self.company_combo = ttk.Combobox(frame, textvariable=self.company_var, state="disabled")
        self.company_combo.grid(row=2, column=1, columnspan=2, sticky="ew", pady=2)
        ttk.Label(frame, text="Tally edition and version").grid(row=3, column=0, sticky="w", pady=2)
        ttk.Entry(frame, textvariable=self.version_var).grid(row=3, column=1, columnspan=2, sticky="ew", pady=2)
        ttk.Label(frame, text="Shown at the top of the Tally window, e.g. TallyPrime 4.1 Silver (optional)",
                  foreground="gray").grid(row=4, column=1, columnspan=2, sticky="w")
        ttk.Checkbutton(frame, text="Include Tally's replies in the zip (helps us; holds accounting data)",
                        variable=self.raw_var).grid(row=5, column=1, columnspan=2, sticky="w", pady=2)
        buttons = ttk.Frame(frame)
        buttons.grid(row=6, column=0, sticky="w", pady=8)
        self.start_button = ttk.Button(buttons, text="Start", command=self.on_start, state="disabled")
        self.start_button.pack(side="left")
        self.stop_button = ttk.Button(buttons, text="Stop", command=self.on_stop, state="disabled")
        self.stop_button.pack(side="left", padx=(6, 0))
        ttk.Label(frame, textvariable=self.status_var).grid(row=6, column=1, columnspan=2, sticky="w", pady=8)
        self.log_box = ScrolledText(frame, height=16, width=80, state="disabled")
        self.log_box.grid(row=7, column=0, columnspan=3, sticky="nsew")
        self.folder_button = ttk.Button(frame, text="Open folder", command=self.on_open_folder, state="disabled")
        self.folder_button.grid(row=8, column=2, sticky="e", pady=(8, 0))

        root.protocol("WM_DELETE_WINDOW", self.on_close)
        root.after(100, self.poll)

    def background(self, work):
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
            self.messagebox.showerror("Tally Probe", "Choose the company to check.", parent=self.root)
            return
        self.stop_event.clear()
        self.start_button.configure(state="disabled")
        self.stop_button.configure(state="normal")
        self.company_combo.configure(state="disabled")
        self.status_var.set("Running. Keep Tally open.")
        args = (self.session, company, self.version_var.get().strip(), bool(self.raw_var.get()))

        def work():
            zip_path = export(*args, stop=self.stop_event,
                              progress=lambda name, elapsed: self.events.put(("progress", name, elapsed)))
            self.events.put(("done", zip_path))
        self.background(work)

    def on_stop(self):
        self.stop_event.set()
        self.stop_button.configure(state="disabled")
        self.status_var.set("Stopping after the current request, then writing the zip ...")

    def handle(self, event):
        kind = event[0]
        if kind == "log":
            self.log_box.configure(state="normal")
            self.log_box.insert("end", event[1] + "\n")
            self.log_box.see("end")
            self.log_box.configure(state="disabled")
            return
        if kind == "progress":
            self.status_var.set("{} ({:.0f} min {:02.0f} s). Keep Tally open.".format(
                event[1], event[2] // 60, event[2] % 60))
            return
        self.busy = False
        self.stop_button.configure(state="disabled")
        if kind == "connected":
            self.session = event[1]
            names = [c["name"] for c in self.session["companies"]]
            self.company_combo.configure(state="normal", values=names)
            if names:
                self.company_combo.current(0)
            self.start_button.configure(state="normal")
            self.status_var.set("Connected. Check the company, then press Start.")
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
                "Tally Probe", "The probe is still running. Closing now loses this run. Close anyway?",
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
