"""Tally Probe: dump raw Tally XML exactly as Tally returns it.

Runs on the machine where Tally is open. Sends read-only Export requests to
Tally's HTTP server, saves every response byte-for-byte (no decoding, no
parsing, no rewrapping), and zips the results with a manifest so the data
model can be studied offline.

Standard library only. Python 3.8+.

    python tally_probe.py                      # interactive prompts
    python tally_probe.py --company "ABC Ltd" --from 20250401 --to 20260331 --yes
"""

import argparse
import datetime as dt
import http.client
import json
import os
import platform
import socket
import sys
import time
import urllib.error
import urllib.request
import zipfile
from xml.sax.saxutils import escape

PROBE_VERSION = "0.1.0"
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


def _collection_tdl(name, object_type, fetch="*"):
    return (
        "<TDL><TDLMESSAGE>"
        '<COLLECTION NAME="{name}" ISINITIALIZE="Yes">'
        "<TYPE>{type}</TYPE><FETCH>{fetch}</FETCH>"
        "</COLLECTION>"
        "</TDLMESSAGE></TDL>"
    ).format(name=name, type=object_type, fetch=fetch)


def companies_request():
    return _envelope("Data", "List of Companies")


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


def collection_request(name, object_type, company, date_from=None, date_to=None):
    variables = _company_var(company)
    if date_from and date_to:
        variables += _period_vars(date_from, date_to)
    return _envelope("Collection", name, variables, _collection_tdl(name, object_type))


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


def post_to_file(host, port, body, out_path):
    """POST body to Tally and stream the raw response bytes to out_path."""
    assert_read_only(body)
    request = urllib.request.Request(
        "http://{}:{}/".format(host, port),
        data=body.encode("utf-8"),
        headers={"Content-Type": "text/xml;charset=utf-8"},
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
    for tag in ("TALLYMESSAGE", "VOUCHER", "LEDGER", "GROUP", "STOCKITEM", "COMPANY"):
        n = text.count("<{} ".format(tag)) + text.count("<{}>".format(tag))
        if n:
            counts[tag] = n
    summary = {"encoding": encoding, "tag_counts": counts}
    if "<LINEERROR>" in text:
        start = text.index("<LINEERROR>") + len("<LINEERROR>")
        summary["lineerror"] = original[start:text.find("</LINEERROR>", start)][:300]
    return summary


def extract_company_names(path):
    """Best-effort list for the company prompt. Raw file stays authoritative."""
    import re
    with open(path, "rb") as handle:
        raw = handle.read()
    text = _decode_for_counting(raw, detect_encoding(raw[:4096]))
    names = re.findall(r'<COMPANY[^>]*\bNAME="([^"]+)"', text)
    names += re.findall(r"<(?:SVCURRENTCOMPANY|COMPANYNAME|NAME)>([^<]+)</", text)
    seen = []
    for name in names:
        name = name.strip()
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


def build_plan(company, date_from, date_to):
    """Ordered list of (name, description, body)."""
    plan = [
        ("masters_all", "List of Accounts, All Masters",
         report_request("List of Accounts", company,
                        extra_vars="<ACCOUNTTYPE>All Masters</ACCOUNTTYPE>")),
        ("masters_ledgers_collection", "Ledger collection, all fields",
         collection_request("ProbeLedgers", "Ledger", company)),
        ("masters_groups_collection", "Group collection, all fields",
         collection_request("ProbeGroups", "Group", company)),
        ("masters_stockitems_collection", "Stock item collection, all fields",
         collection_request("ProbeStockItems", "StockItem", company)),
        ("masters_vouchertypes_collection", "Voucher type collection, all fields",
         collection_request("ProbeVoucherTypes", "VoucherType", company)),
        ("trial_balance", "Trial Balance for the period",
         report_request("Trial Balance", company, date_from, date_to,
                        "<EXPLODEFLAG>Yes</EXPLODEFLAG>")),
        ("balance_sheet", "Balance Sheet for the period",
         report_request("Balance Sheet", company, date_from, date_to)),
        ("profit_and_loss", "Profit and Loss for the period",
         report_request("Profit and Loss", company, date_from, date_to)),
    ]
    months = month_ranges(date_from, date_to)
    for m_from, m_to in months:
        plan.append((
            "daybook_{}".format(m_from[:6]), "Day Book {} to {}".format(m_from, m_to),
            report_request("Day Book", company, m_from, m_to,
                           "<EXPLODEFLAG>Yes</EXPLODEFLAG>"),
        ))
    first_from, first_to = months[0]
    plan.append((
        "vouchers_collection_{}".format(first_from[:6]),
        "Voucher collection, all fields, first month only",
        collection_request("ProbeVouchers", "Voucher", company, first_from, first_to),
    ))
    plan.append((
        "daybook_{}_dateformat_check".format(first_from[:6]),
        "Day Book first month with D-Mon-YYYY dates (date format check)",
        report_request("Day Book", company, tally_long_date(first_from),
                       tally_long_date(first_to), "<EXPLODEFLAG>Yes</EXPLODEFLAG>"),
    ))
    return plan


# --- Run ----------------------------------------------------------------------

class Logger:
    def __init__(self, path):
        self.handle = open(path, "a", encoding="utf-8")

    def __call__(self, message):
        line = "[{}] {}".format(dt.datetime.now().strftime("%H:%M:%S"), message)
        print(line, flush=True)
        self.handle.write(line + "\n")
        self.handle.flush()

    def close(self):
        self.handle.close()


def fetch_one(host, port, name, description, body, out_dir, log):
    requests_dir = os.path.join(out_dir, "requests")
    responses_dir = os.path.join(out_dir, "responses")
    with open(os.path.join(requests_dir, name + ".xml"), "w", encoding="utf-8") as handle:
        handle.write(body)
    response_path = os.path.join(responses_dir, name + ".xml")
    entry = {"name": name, "description": description,
             "request_file": "requests/{}.xml".format(name)}
    log("Pulling {} ...".format(description))
    try:
        entry.update(post_to_file(host, port, body, response_path))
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


def run(args):
    interactive = not args.yes
    host, port = args.host, args.port

    print("Tally Probe {} - read-only export of raw Tally data".format(PROBE_VERSION))
    print("Nothing is written to Tally. Nothing is uploaded anywhere.\n")

    if not tcp_open(host, port):
        raise ProbeError(
            "Cannot reach Tally at {}:{}.\n"
            "Fix: open Tally, press F1 (Help) > Settings > Connectivity, set\n"
            "'TallyPrime acts as' to Server or Both, port {}, then restart Tally\n"
            "and open the company you want to export.".format(host, port, port))

    stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    work_dir = os.path.join(args.out, "tally_probe_{}".format(stamp))
    os.makedirs(os.path.join(work_dir, "requests"))
    os.makedirs(os.path.join(work_dir, "responses"))
    log = Logger(os.path.join(work_dir, "probe.log"))

    manifest = {
        "probe_version": PROBE_VERSION,
        "started_at": dt.datetime.now().isoformat(timespec="seconds"),
        "tally_endpoint": "{}:{}".format(host, port),
        "tally_banner": server_banner(host, port),
        "machine": {"os": platform.platform(), "python": platform.python_version()},
        "requests": [],
    }
    log("Tally says: {}".format(manifest["tally_banner"]))

    for name, description, body in (
        ("companies", "List of Companies", companies_request()),
        ("companies_collection", "Company collection", company_collection_request()),
    ):
        manifest["requests"].append(fetch_one(host, port, name, description, body, work_dir, log))

    companies = []
    for entry in manifest["requests"]:
        if entry.get("response_file"):
            companies += [c for c in extract_company_names(os.path.join(work_dir, entry["response_file"]))
                          if c not in companies]
    if companies:
        log("Companies seen in Tally: {}".format("; ".join(companies)))
    else:
        log("Could not read company names from Tally's reply (raw reply saved anyway).")

    company = args.company
    if not company and interactive:
        if companies:
            for i, name in enumerate(companies, 1):
                print("  {}. {}".format(i, name))
            choice = ask("Company number or exact name", "1")
            company = companies[int(choice) - 1] if choice.isdigit() and 0 < int(choice) <= len(companies) else choice
        else:
            company = ask("Exact company name as shown in Tally")
    if not company:
        raise ProbeError("No company chosen.")

    d_from_default, d_to_default = default_period()
    date_from = args.date_from or (ask("From date YYYYMMDD", d_from_default) if interactive else d_from_default)
    date_to = args.date_to or (ask("To date YYYYMMDD", d_to_default) if interactive else d_to_default)
    for value in (date_from, date_to):
        if not valid_yyyymmdd(value):
            raise ProbeError("Date must be YYYYMMDD, got {!r}.".format(value))

    tally_version = args.tally_version
    if tally_version is None and interactive:
        tally_version = ask("Tally edition and version (shown in Tally's top bar, optional)", "")

    manifest.update({
        "company": company,
        "period": {"from": date_from, "to": date_to},
        "tally_version_reported_by_user": tally_version or "",
        "companies_seen": companies,
    })
    if companies and company not in companies:
        log("WARNING: '{}' is not in Tally's company list. Continuing anyway.".format(company))

    log("Exporting '{}' for {} to {}".format(company, date_from, date_to))
    for name, description, body in build_plan(company, date_from, date_to):
        manifest["requests"].append(fetch_one(host, port, name, description, body, work_dir, log))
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

    zip_path = os.path.join(args.out, "tally_probe_{}_{}.zip".format(safe_name(company), stamp))
    zip_dir(work_dir, zip_path)
    print("\nSend this file back:\n  {}".format(os.path.abspath(zip_path)))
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
    return parser.parse_args(argv)


def default_out_dir():
    # Next to the .exe when frozen, else the current folder.
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.getcwd()


def main(argv=None):
    args = parse_args(sys.argv[1:] if argv is None else argv)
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


if __name__ == "__main__":
    sys.exit(main())
