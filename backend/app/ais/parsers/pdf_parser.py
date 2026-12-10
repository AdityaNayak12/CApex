"""AIS PDF (the Compliance Portal download) to canonical AIS rows. Text extraction only, no OCR.

The PDF is encrypted with the taxpayer's own password (PAN in lower case + date of birth or
incorporation, DDMMYYYY). The caller passes it per upload; it is never stored.

Layout, as seen on a real FY 2025-26 AIS: every information block is a header line
(SR.NO. / INFORMATION CODE / DESCRIPTION / SOURCE (ID) / COUNT / AMOUNT) followed by a detail
table whose columns depend on the code. Each detail row carries an Active/Inactive status;
the block COUNT and AMOUNT are the count and sum of its Active rows, which this parser checks
for every block (amounts within display rounding; see _check_block). Part B3 (tax payments) and B4 (refunds) are plain tables. Page headers repeat
the PAN, name and FY and can fall inside a table, so they are skipped. Any table layout,
block header or total this parser does not recognise rejects the whole file.

A later FY 2025-26 download (December 2026) extracts differently: labels share a line
("Permanent Account Number (PAN) Aadhaar Number Name of Assessee", values on the next line),
"SR. NO." has a space, long block headers, rows and table headers wrap over several lines,
and a page footer ("PAN Name Financial Year", PAN + name, FY) ends each page. Both layouts are read.
"""

from __future__ import annotations

import io
import re
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from pypdf import PdfReader
from pypdf.errors import PdfReadError

from app.ais.canonical import category_for, codes
from app.ingestion.source_common import AdapterValidationError

PARSER_VERSION = "ais-pdf-1"

_AMT = r"-?[\d,]+(?:\.\d+)?"
_DATE = r"\d{2}/\d{2}/\d{4}"
_GSTIN = r"\d{2}[A-Z0-9]{10}[A-Z0-9]{3}"
_PERIOD = r"[A-Z]{3}-\d{4}"
_STATUS = r"(?P<status>Active|Inactive)"
_TAN = re.compile(r"[A-Z]{4}\d{5}[A-Z]")
_PAN = re.compile(r"[A-Z]{5}\d{4}[A-Z]")

BLOCK_HEADER = "SR.NO. INFORMATION CODE INFORMATION DESCRIPTION INFORMATION SOURCE COUNT AMOUNT"
_BLOCK = re.compile(rf"^(?P<block>\d+) (?P<code>[A-Z]{{3}}-[0-9A-Z()]+) (?P<text>.+) \((?P<source_id>[^()]+)\) (?P<count>\d+) (?P<amount>{_AMT})$")

# Detail-table header -> row pattern. "amount" is the column the block AMOUNT totals; "date" is the
# transaction date, or the reported-on date where the header says REPORTED ON.
_DETAIL_LAYOUTS: dict[str, re.Pattern[str]] = {
    "SR.NO. QUARTER DATE OF PAYMENT/CREDIT AMOUNT PAID/CREDITED TDS DEDUCTED TDS DEPOSITED STATUS": re.compile(
        rf"^(?P<line>\d+) (?P<quarter>Q[1-4])\([A-Za-z]{{3}}-[A-Za-z]{{3}}\) (?P<date>{_DATE}) (?P<amount>{_AMT}) (?P<tds_deducted>{_AMT}) (?P<tds_deposited>{_AMT}) {_STATUS}$"),
    "SR.NO. REPORTED ON DIVIDEND AMOUNT STATUS": re.compile(
        rf"^(?P<line>\d+) (?P<reported_on>{_DATE}) (?P<amount>{_AMT}) {_STATUS}$"),
    "SR.NO. REPORTED ON GROSS AMOUNT RECEIVED FROM THE PERSON GROSS AMOUNT PAID TO THE PERSON STATUS": re.compile(
        rf"^(?P<line>\d+) (?P<reported_on>{_DATE}) (?P<amount>{_AMT}) (?P<gross_paid>{_AMT}) {_STATUS}$"),
    "SR.NO. REPORTED ON ACCOUNT NUMBER ACCOUNT TYPE INTEREST AMOUNT STATUS": re.compile(
        rf"^(?P<line>\d+) (?P<reported_on>{_DATE}) (?P<account_number>\S+) (?P<account_type>.+?) (?P<amount>{_AMT}) {_STATUS}$"),
    "SR.NO. GSTIN RETURN PERIOD TOTAL TURNOVER TAXABLE TURNOVER STATUS": re.compile(
        rf"^(?P<line>\d+) (?P<gstin>{_GSTIN}) (?P<return_period>{_PERIOD}) (?P<amount>{_AMT}) (?P<taxable_turnover>{_AMT}) {_STATUS}$"),
    "SR.NO. GSTIN SUPPLIER NAME (GSTIN) RETURN PERIOD PURCHASE FROM SUPPLIER STATUS": re.compile(
        rf"^(?P<line>\d+) (?P<gstin>{_GSTIN}) (?P<supplier_name>.+) \((?P<supplier_gstin>{_GSTIN})\) (?P<return_period>{_PERIOD}) (?P<amount>{_AMT}) {_STATUS}$"),
}

# Plain tables with no block header: header -> (synthetic information code, row pattern).
_PLAIN_LAYOUTS: dict[str, tuple[str, re.Pattern[str]]] = {
    "SR.NO. FINANCIAL YEAR MODE NATURE OF REFUND REFUND AMOUNT DATE OF PAYMENT": ("REFUND", re.compile(
        rf"^(?P<line>\d+) (?P<refund_fy>\d{{4}}-\d{{2}}) (?P<mode>\S+) (?P<nature>.+) (?P<amount>{_AMT}) (?P<date>{_DATE})$")),
    "SR.NO. FINANCIAL YEAR MAJOR HEAD MINOR HEAD TAX (A) SURCHARGE (B) EDUCATION CESS (C) OTHERS (D) TOTAL (A+B+C+D) BSR CODE DATE OF DEPOSIT CHALLAN SERIAL NUMBER CHALLAN IDENTIFICATION NUMBER": ("TAX-PAYMENT", re.compile(
        rf"^(?P<line>\d+) (?P<tax_fy>\d{{4}}-\d{{2}}) (?P<heads>.+) (?P<tax>{_AMT}) (?P<surcharge>{_AMT}) (?P<cess>{_AMT}) (?P<others>{_AMT}) (?P<amount>{_AMT}) (?P<bsr_code>\d{{7}}) (?P<date>{_DATE}) (?P<challan_serial>\d+) (?P<cin>\S+)$")),
}

_MONTHS = {m: i for i, m in enumerate(("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"), 1)}
_PAGE_NOISE = re.compile(r"^(PAN|Name|Financial Year|PAN Name Financial Year|Annual Information Statement \(AIS\) Financial Year.*|Page \d+ of \d+|Download ID :.*|Generation Date :.*|\s*: IP Address.*)$")
_WRAP_LIMIT = 6  # most lines one wrapped row or header was seen to span (the B3 tax-payment row: 5)


def _squash(text: str) -> str:
    return re.sub(r"\s+", "", text)


_DETAIL_BY_SQUASH = {_squash(k): v for k, v in _DETAIL_LAYOUTS.items()}
_PLAIN_BY_SQUASH = {_squash(k): v for k, v in _PLAIN_LAYOUTS.items()}
_HEADERS = (_squash(BLOCK_HEADER), *_DETAIL_BY_SQUASH, *_PLAIN_BY_SQUASH)


def _header(lines: list[tuple[int, str]], index: int) -> tuple[str, int] | None:
    """A table header starting at lines[index], possibly wrapped: (squashed header, lines used)."""
    joined = ""
    for used in range(1, 4 * _WRAP_LIMIT + 1):  # the B3 header spans 12 lines; the prefix check stops early on anything else
        if index + used > len(lines):
            return None
        joined += _squash(lines[index + used - 1][1])
        if joined in _HEADERS:
            return joined, used
        if not any(h.startswith(joined) for h in _HEADERS):
            return None
    return None


def _wrapped(lines: list[tuple[int, str]], index: int, pattern: re.Pattern[str]) -> tuple[re.Match[str], int] | None:
    """A row or block line starting at lines[index] that the PDF wrapped: (match, lines used).

    Stops at a line that is a header or a whole row by itself, so one bad line never swallows the next row."""
    joined = lines[index][1]
    for used in range(2, _WRAP_LIMIT + 1):
        if index + used > len(lines):
            return None
        nxt = lines[index + used - 1][1]
        if nxt.startswith("SR.NO.") or pattern.match(nxt):
            return None
        joined = f"{joined} {nxt.strip()}"
        if match := pattern.match(joined):
            return match, used
    return None


def _amount(text: str) -> Decimal:
    return Decimal(text.replace(",", ""))


def _date(text: str) -> date:
    return datetime.strptime(text, "%d/%m/%Y").date()


def extract_pages(content: bytes, password: str | None) -> list[str]:
    try:
        reader = PdfReader(io.BytesIO(content))
        if reader.is_encrypted:
            if not password:
                raise AdapterValidationError("This AIS PDF is password-protected. Enter its password: the PAN in lower case followed by the date of birth or incorporation (DDMMYYYY).")
            if not reader.decrypt(password):
                raise AdapterValidationError("The password did not open this AIS PDF.")
        pages = [page.extract_text() or "" for page in reader.pages]
    except PdfReadError as exc:
        raise AdapterValidationError("The file is not a readable PDF.") from exc
    for number, text in enumerate(pages, 1):
        if not text.strip():
            raise AdapterValidationError(f"Page {number} has no text. Upload the AIS PDF downloaded from the portal; scanned copies are not supported.")
    return pages


def _meta(text: str) -> dict[str, Any]:
    if "Annual Information Statement" not in text:
        raise AdapterValidationError("This PDF is not an Annual Information Statement (AIS).")
    pan = re.search(r"Permanent Account Number \(PAN\)[^\n]*\n\s*([A-Z]{5}\d{4}[A-Z])\b", text) or re.search(r"(?m)^PAN\s*\n\s*([A-Z]{5}\d{4}[A-Z])\s*$", text)
    footer = re.search(r"(?m)^PAN Name Financial Year\n[A-Z]{5}\d{4}[A-Z] (.+?)\n\d{4}-\d{2}$", text, re.S)
    name = footer or re.search(r"Name of Assessee\s*\n\s*(.+)", text) or re.search(r"(?m)^Name\s*\n\s*(.+)$", text)
    fy = re.search(r"Financial Year\s*(\d{4}-\d{2})", text)
    generated = re.search(r"Generation Date : (\d{2}/\d{2}/\d{4}), (\d{2}:\d{2}:\d{2})", text)
    download = re.search(r"Download ID : (\S+)", text)
    if not (pan and fy and generated):
        raise AdapterValidationError("The AIS PDF is missing its PAN, financial year or generation date.")
    return {
        "pan": pan.group(1), "name": " ".join(name.group(1).split()) if name else None, "fy": fy.group(1),
        "as_of": datetime.strptime(" ".join(generated.groups()), "%d/%m/%Y %H:%M:%S"),
        "download_id": download.group(1) if download else None, "parser_version": PARSER_VERSION,
    }


def _source(source_id: str) -> dict[str, Any]:
    pan, _, reporting_id = source_id.partition(".")
    if _TAN.fullmatch(source_id):
        return {"source_tan": source_id, "source_pan": None, "reporting_id": None}
    if _PAN.fullmatch(pan):
        return {"source_tan": None, "source_pan": pan, "reporting_id": reporting_id or None}
    return {"source_tan": None, "source_pan": None, "reporting_id": source_id}


def _split_description(code: str, text: str) -> tuple[str, str]:
    """(description, source name): the code table's description, else up to '(Section ..)' / '(SFT-..)'."""
    known = (codes()["codes"].get(code) or {}).get("description")
    if known and text.startswith(known + " "):
        return known, text[len(known) + 1:]
    split = re.match(r"^(.*?\((?:Section [^)]*|SFT-[^)]*)\))\s+(.+)$", text)
    return (split.group(1), split.group(2)) if split else ("", text)


def _period_quarter(period: str) -> str:
    return f"Q{(_MONTHS[period[:3]] - 4) % 12 // 3 + 1}"


def _row(block: dict[str, Any], match: re.Match[str], page: int) -> dict[str, Any]:
    fields = match.groupdict()
    details = {k: v for k, v in fields.items() if k not in {"line", "amount", "status", "quarter", "date"}}
    for key in ("tds_deducted", "tds_deposited", "gross_paid", "taxable_turnover", "tax", "surcharge", "cess", "others"):
        if key in details:
            details[key] = _amount(details[key])
    for key in ("reported_on",):
        if key in details:
            details[key] = _date(details[key])
    if block.get("reporting_id"):
        details["reporting_id"] = block["reporting_id"]
    period = fields.get("return_period")
    return {
        "category": category_for(block["code"]), "info_code": block["code"], "info_description": block["description"],
        "source_name": block["source_name"], "source_tan": block["source_tan"], "source_pan": block["source_pan"],
        "txn_date": _date(fields["date"]) if fields.get("date") else None,
        "quarter": fields.get("quarter") or (_period_quarter(period) if period else None),
        "reported_value": _amount(fields["amount"]), "modified_value": None, "feedback_status": None,
        "status": fields.get("status") or "Active",
        "source_ref": {"page": page, "block": block["block"], "line": int(fields["line"])},
        "details": details,
    }


def _check_block(block: dict[str, Any]) -> dict[str, Any] | None:
    """Count must tie exactly; the amount within display rounding. Returns a warning, or raises.

    Rows are shown rounded to the rupee while the block total is not, so each row may be off by 50
    paise. SFT blocks may show a processed value in the header (a real SFT-016 header carried the
    TDS-194A total for the same deposits), so an SFT amount difference is a warning, not a rejection.
    """
    active = [r for r in block["rows"] if r["status"] == "Active"]
    total = sum((r["reported_value"] for r in active), Decimal("0"))
    rejected = f"AIS block {block['block']} ({block['code']}, page {block['page']}) shows {block['count']} entries totalling {block['amount']}, but its table has {len(active)} active entries totalling {total}. The file was not imported."
    if len(active) != block["count"]:
        raise AdapterValidationError(rejected)
    if abs(total - block["amount"]) <= Decimal("0.5") * len(active):
        return None
    if not block["code"].startswith("SFT-"):
        raise AdapterValidationError(rejected)
    return {"block": block["block"], "code": block["code"], "page": block["page"], "header_amount": block["amount"], "rows_total": total}


def parse_text(pages: list[str]) -> dict[str, Any]:
    """Canonical rows and metadata from the AIS text, page by page."""
    meta = _meta("\n".join(pages))
    page_values = {meta["pan"], meta["name"], meta["fy"]}
    name = meta["name"] or ""

    def footer(line: str) -> bool:
        """The new layout's page footer: PAN + the start of the name, or the rest of a wrapped name."""
        text = line.strip()
        if text.startswith(meta["pan"] + " "):
            text = text[len(meta["pan"]) + 1:]
        return bool(text) and text.isupper() and text in name

    lines = [(number, re.sub(r"^SR\. NO\.", "SR.NO.", line.rstrip())) for number, text in enumerate(pages, 1) for line in text.splitlines()]
    rows: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    blocks = 0
    block: dict[str, Any] | None = None
    layout: re.Pattern[str] | None = None
    plain: tuple[str, re.Pattern[str]] | None = None
    index = 0

    def close() -> None:
        nonlocal block, layout, plain
        if block is not None:
            if warning := _check_block(block):
                warnings.append(warning)
            rows.extend(block["rows"])
        block, layout, plain = None, None, None

    while index < len(lines):
        page, line = lines[index]
        index += 1
        found = _header(lines, index - 1) if line.startswith("SR.NO.") else None
        if found:
            index += found[1] - 1
        if found and found[0] == _HEADERS[0]:
            close()
            head = _BLOCK.match(lines[index][1]) if index < len(lines) else None
            wrapped = None if head or index >= len(lines) else _wrapped(lines, index, _BLOCK)
            if wrapped:
                head = wrapped[0]
            if head is None:
                raise AdapterValidationError(f"Page {page}: an AIS block header is followed by an unreadable line.")
            index += wrapped[1] if wrapped else 1
            description, source_name = _split_description(head["code"], head["text"])
            block = {"block": int(head["block"]), "code": head["code"], "description": description, "source_name": source_name,
                     "count": int(head["count"]), "amount": _amount(head["amount"]), "page": page, "rows": [], **_source(head["source_id"])}
            blocks += 1
            continue
        if line.startswith("SR.NO."):
            # A detail header opens the block's table, or repeats it after a page break.
            key = found[0] if found else ""
            if block is not None and key in _DETAIL_BY_SQUASH and layout in (None, _DETAIL_BY_SQUASH[key]):
                layout = _DETAIL_BY_SQUASH[key]
                continue
            if key not in _PLAIN_BY_SQUASH:
                raise AdapterValidationError(f"Page {page}: AIS table layout not recognised: '{line[:120]}'. The file was not imported.")
            close()
            plain = _PLAIN_BY_SQUASH[key]
            continue
        active = layout if layout is not None else plain[1] if plain is not None else None
        match = active.match(line) if active is not None else None
        if active is not None and match is None and (wrapped := _wrapped(lines, index - 1, active)):
            match, index = wrapped[0], index + wrapped[1] - 1
        if layout is not None and match:
            block["rows"].append(_row(block, match, page))
            continue
        if plain is not None and match:
            code = plain[0]
            plain_block = {"block": None, "code": code, "description": codes()["codes"][code]["description"], "source_name": None,
                           "source_tan": None, "source_pan": None, "reporting_id": None}
            row = _row(plain_block, match, page)
            parts = [row["details"][k] for k in ("tax", "surcharge", "cess", "others") if k in row["details"]]
            if parts and sum(parts, Decimal("0")) != row["reported_value"]:
                raise AdapterValidationError(f"Page {page}: tax payment line {row['source_ref']['line']} does not add up. The file was not imported.")
            rows.append(row)
            continue
        if _PAGE_NOISE.match(line) or line.strip() in page_values or footer(line):
            continue  # a page header inside a table
        if layout is not None or plain is not None:
            close()  # any other text ends the table
    close()
    if not rows:
        raise AdapterValidationError("No AIS information was found in the PDF.")
    meta.update(blocks=blocks, pages=len(pages), rows=len(rows), warnings=warnings)
    return {"meta": meta, "rows": rows}


def parse_ais_pdf(content: bytes, password: str | None) -> dict[str, Any]:
    return parse_text(extract_pages(content, password))
