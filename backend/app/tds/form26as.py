"""Form 26AS Part I (TDS credits for the deductee) from the TRACES text file, its PDF, or a CSV/XLSX conversion.

shortcut: TRACES publishes no spec for the 26AS text or PDF layout; both are read line by line by
pattern (TAN, date, section, status, last three amounts), unverified until tested on a real file.
A deductor name that the PDF wraps onto a second line keeps only its first line.
"""

from __future__ import annotations

import io
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from pypdf import PdfReader
from pypdf.errors import PdfReadError

from app.ingestion.source_common import AdapterValidationError, read_tabular

_TAN = re.compile(r"^[A-Z]{4}[0-9]{5}[A-Z]$")
_AMOUNT = re.compile(r"^-?[0-9,]+(\.[0-9]+)?$")
_SECTION = re.compile(r"^(19[0-9A-Z]{1,4}|393.*)$", re.IGNORECASE)
_STATUS = {"F", "O", "P", "U", "M", "Z"}
ALIASES = {
    "deductor_name": ("name of deductor", "deductor name", "deductor"),
    "tan": ("tan of deductor", "tan"),
    "section": ("section", "section code"),
    "transaction_date": ("transaction date", "date of payment/credit", "date"),
    "status": ("status of booking", "booking status", "status"),
    "amount_paid": ("amount paid / credited", "amount paid/credited", "amount paid", "amount"),
    "tax_deducted": ("tax deducted", "tds deducted", "tax deducted at source"),
    "tds_deposited": ("tds deposited", "tax deposited"),
}


def _date(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    for fmt in ("%d-%b-%Y", "%d/%m/%Y", "%d-%m-%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(str(value).strip(), fmt).date()
        except ValueError:
            continue
    return None


def _amount(value: Any) -> Decimal:
    try:
        return Decimal(str(value or "0").replace(",", "").strip() or "0")
    except InvalidOperation as exc:
        raise AdapterValidationError(f"'{value}' is not an amount.") from exc


def _row(name: str, tan: str, section: str, on: date, status: str, paid: Any, deducted: Any, deposited: Any) -> dict[str, Any]:
    return {"deductor_name": name, "tan": tan, "section": section.upper(), "transaction_date": on, "status": status.upper(),
            "amount_paid": _amount(paid), "tax_deducted": _amount(deducted), "tds_deposited": _amount(deposited)}


def _parse_text(text: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    in_part_one = False
    deductor = ("", "")
    for line in text.splitlines():
        fields = [f.strip() for f in line.split("^")] if "^" in line else line.split()  # text file is ^-delimited; PDF text is not
        upper = line.upper()
        if "PART-I" in upper.replace(" ", "-") and "PART-II" not in upper.replace(" ", "-"):
            in_part_one = True
            continue
        if re.search(r"PART[\s-]*(II|III|IV|V|VI|VII|VIII|IX|X)\b", upper):
            in_part_one = False
            continue
        if not in_part_one:
            continue
        tan_index = next((i for i, f in enumerate(fields) if _TAN.match(f)), None)
        if tan_index is not None:
            name = " ".join(f for f in fields[:tan_index] if f and not f.isdigit())
            deductor = (name, fields[tan_index])
            continue
        on = next((_date(f) for f in fields if _date(f)), None)
        section = next((f for f in fields if _SECTION.match(f)), None)
        amounts = [f for f in fields if _AMOUNT.match(f) and "-" not in f[1:]]
        if on and section and len(amounts) >= 3 and deductor[1]:
            status = next((f for f in fields if f.upper() in _STATUS), "F")
            rows.append(_row(deductor[0], deductor[1], section, on, status, *amounts[-3:]))
    return rows


def _pdf_text(content: bytes, password: str | None) -> str:
    try:
        reader = PdfReader(io.BytesIO(content))
        if reader.is_encrypted:
            if not password:
                raise AdapterValidationError("This 26AS PDF is password-protected. Enter its password: the date of birth or incorporation (DDMMYYYY).")
            if not reader.decrypt(password):
                raise AdapterValidationError("The password did not open this 26AS PDF.")
        text = "\n".join(page.extract_text() or "" for page in reader.pages)
    except PdfReadError as exc:
        raise AdapterValidationError("The file is not a readable PDF.") from exc
    if not text.strip():
        raise AdapterValidationError("The PDF has no text. Upload the 26AS PDF downloaded from TRACES; scanned copies are not read.")
    return text


def parse_form26as(content: bytes, filename: str | None = None, password: str | None = None) -> list[dict[str, Any]]:
    suffix = (filename or "").lower().rsplit(".", 1)[-1]
    if content[:5] == b"%PDF-" or suffix == "pdf":
        rows = _parse_text(_pdf_text(content, password))
    elif suffix in {"csv", "xlsx"} or content[:2] == b"PK":
        rows = []
        for row_number, raw in read_tabular(content, filename)[0]:
            keyed = {" ".join(str(k).casefold().split()): v for k, v in raw.items()}
            pick = lambda field: next((keyed[a] for a in ALIASES[field] if keyed.get(a) not in (None, "")), None)
            on, tan = _date(pick("transaction_date")), str(pick("tan") or "").strip().upper()
            if not on or not _TAN.match(tan):
                raise AdapterValidationError(f"Row {row_number}: needs a deductor TAN and a transaction date.", row_number=row_number)
            rows.append(_row(str(pick("deductor_name") or ""), tan, str(pick("section") or ""), on, str(pick("status") or "F"), pick("amount_paid"), pick("tax_deducted"), pick("tds_deposited")))
    else:
        try:
            text = content.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = content.decode("latin-1")
        rows = _parse_text(text)
    if not rows:
        raise AdapterValidationError("No Part I TDS transactions found in the 26AS file.")
    return rows
