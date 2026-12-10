"""TDS challan parser: OLTAS / TRACES export (CSV or XLSX), or one e-Pay Tax challan receipt PDF (ITNS 281).

shortcut: the receipt PDF is read by label ("BSR code", "Challan No", "Tax Breakup" ...) from a published
sample, not from a spec; verify on real receipts and add labels here if the portal layout differs.
"""

from __future__ import annotations

import io
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from pypdf import PdfReader

from app.ingestion.source_common import AdapterValidationError, read_tabular

ALIASES = {
    "bsr": ("bsr code", "bsr", "bsr code of bank branch"),
    "deposit_date": ("date of deposit", "deposit date", "challan date", "tender date"),
    "serial": ("challan serial no", "challan serial number", "challan serial no.", "challan no", "serial no"),
    "section": ("section", "section code", "nature of payment", "nature of payment code"),
    "minor_head": ("minor head", "minor head code", "type of payment"),
    "tax": ("tds", "tax", "income tax", "basic tax"),
    "surcharge": ("surcharge",),
    "cess": ("education cess", "cess", "health and education cess"),
    "interest": ("interest",),
    "fee": ("fee", "fees", "late fee", "fee u/s 234e"),
    "others": ("others", "penalty"),
    "total": ("total", "total amount", "amount"),
}
TDS_MINOR_HEAD = "200"


def _key(value: str) -> str:
    return " ".join(str(value).strip().casefold().replace("_", " ").split())


def _pick(row: dict[str, Any], field: str) -> Any:
    keyed = {_key(header): value for header, value in row.items()}
    for alias in ALIASES[field]:
        if alias in keyed and keyed[alias] not in (None, ""):
            return keyed[alias]
    return None


def _amount(value: Any, label: str, row_number: int) -> Decimal:
    if value in (None, ""):
        return Decimal("0")
    try:
        return Decimal(str(value).replace(",", "").replace("₹", "").strip())
    except InvalidOperation as exc:
        raise AdapterValidationError(f"Row {row_number}: {label} is not a number.", row_number=row_number) from exc


def _date(value: Any, row_number: int) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value or "").strip()
    for fmt in ("%d/%m/%Y", "%d-%m-%Y", "%Y-%m-%d", "%d-%b-%Y", "%d %b %Y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    raise AdapterValidationError(f"Row {row_number}: date of deposit '{text}' is not a recognised date.", row_number=row_number)


def _digits(value: Any, length: int, label: str, row_number: int) -> str:
    text = str(value or "").strip()
    if text.endswith(".0"):
        text = text[:-2]
    if not text.isdigit() or len(text) > length:
        raise AdapterValidationError(f"Row {row_number}: {label} must be up to {length} digits.", row_number=row_number)
    return text.zfill(length)


_AMOUNT = r"[^\d]{0,12}?([\d,]+(?:\.\d{1,2})?)"
_RECEIPT_HEADER = {
    "BSR Code": r"BSR\s*code\s*:?\s*(\d{7})\b",
    "Challan Serial No": r"Challan\s*No\.?\s*:?\s*(\d{1,5})\b",
    "Date of Deposit": r"Date\s*of\s*Deposit\s*:?\s*(\d{1,2}[-/ ][A-Za-z]{3}[-/ ]\d{4}|\d{2}/\d{2}/\d{4})",
    "Minor Head": r"Minor\s*Head\s*:?[^()]*?\((\d{3})\)",
    "Section": r"Nature\s*of\s*Payment\s*:?\s*([0-9]{1,2}[A-Z]{1,2}|19[2-6][A-Z]{0,2})\b",
}
_RECEIPT_BREAKUP = {
    "TDS": r"Tax\b" + _AMOUNT,
    "Surcharge": r"Surcharge" + _AMOUNT,
    "Cess": r"Cess" + _AMOUNT,
    "Interest": r"Interest" + _AMOUNT,
    "Others": r"Penalty" + _AMOUNT,
    "Fee": r"Fee(?:\s*under\s*section\s*234E)?" + _AMOUNT,
    "Total": r"Total\s*\(A\+B\+C\+D\+E\+F\)" + _AMOUNT,
}


def _receipt_row(content: bytes) -> dict[str, Any]:
    """One challan receipt PDF as an export-shaped row, so it goes through the same checks as a CSV row."""
    try:
        text = "\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(content)).pages)
    except Exception as exc:  # pypdf raises many types for damaged or password-protected files
        raise AdapterValidationError("The file is not a readable PDF.") from exc
    row: dict[str, Any] = {}
    for header, pattern in _RECEIPT_HEADER.items():
        found = re.search(pattern, text)
        if found is None:
            raise AdapterValidationError(f"{header} not found. Upload the challan receipt PDF downloaded from the e-Pay Tax page; scanned copies are not read.")
        row[header] = found.group(1)
    breakup = text[text.find("Breakup"):] if "Breakup" in text else text
    for header, pattern in _RECEIPT_BREAKUP.items():
        found = re.search(pattern, breakup)
        row[header] = found.group(1) if found else None
    if row["TDS"] is None and row["Total"] is None:
        raise AdapterValidationError("Tax amount not found in the challan receipt.")
    return row


def parse_challans(content: bytes, filename: str | None = None) -> list[dict[str, Any]]:
    """Return one canonical row per TDS challan; CIN = BSR + DDMMYYYY + serial."""
    if content[:5] == b"%PDF-" or (filename or "").lower().endswith(".pdf"):
        rows = [(1, _receipt_row(content))]
    else:
        rows, _, _, _ = read_tabular(content, filename)
    if not rows:
        raise AdapterValidationError("Challan file has no rows.")
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row_number, row in rows:
        for field in ("bsr", "deposit_date", "serial", "section"):
            if _pick(row, field) is None:
                raise AdapterValidationError(f"Row {row_number}: missing {field.replace('_', ' ')}.", row_number=row_number)
        minor_head = str(_pick(row, "minor_head") or TDS_MINOR_HEAD).strip().split(".")[0]
        if minor_head != TDS_MINOR_HEAD:
            continue  # 400 = demand raised by the department; not a periodic TDS deposit.
        bsr = _digits(_pick(row, "bsr"), 7, "BSR code", row_number)
        serial = _digits(_pick(row, "serial"), 5, "challan serial number", row_number)
        deposited = _date(_pick(row, "deposit_date"), row_number)
        cin = f"{bsr}{deposited.strftime('%d%m%Y')}{serial}"
        if cin in seen:
            raise AdapterValidationError(f"Row {row_number}: duplicate challan {cin}.", row_number=row_number)
        seen.add(cin)
        tax = sum((_amount(_pick(row, field), field, row_number) for field in ("tax", "surcharge", "cess")), Decimal("0"))
        interest = _amount(_pick(row, "interest"), "interest", row_number)
        fee = _amount(_pick(row, "fee"), "fee", row_number)
        if tax == 0:
            tax = _amount(_pick(row, "total"), "total", row_number) - interest - fee - _amount(_pick(row, "others"), "others", row_number)
        if tax < 0:
            raise AdapterValidationError(f"Row {row_number}: challan tax amount is negative.", row_number=row_number)
        result.append({
            "cin": cin,
            "bsr_code": bsr,
            "challan_serial": serial,
            "deposit_date": deposited,
            "section_code": str(_pick(row, "section")).strip(),
            "tax_amount": tax,
            "interest": interest,
            "fee": fee,
            "source_row_number": row_number,
        })
    if not result:
        raise AdapterValidationError("Challan file has no minor head 200 (TDS) challans.")
    return result
