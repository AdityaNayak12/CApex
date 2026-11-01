"""Form 26Q quarterly statement parser (Protean/NSDL `^`-delimited text, .txt or .fvu).

Field positions follow the published 26Q regular file format (1-based, as in the spec):
BH 13 TAN, 16 AY, 17 FY, 18 period; CD 4 challan no, 12 challan serial, 16 BSR,
18 deposit date, 29 tax per deductees, 34 interest, 39 fee, 40 minor head;
DD 4 challan no, 10 PAN, 13 name, 17 TDS, 19 deposited, 22 amount paid,
23 paid/credited on, 24 deducted on, 26 rate, 30 remark, 33 section code, 34 197 certificate.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from app.ingestion.source_common import AdapterValidationError

QUARTER_DUE = {"Q1": (7, 31, 0), "Q2": (10, 31, 0), "Q3": (1, 31, 1), "Q4": (5, 31, 1)}  # month, day, years after FY start
_TAN = re.compile(r"^[A-Z]{4}[0-9]{5}[A-Z]$")


def _field(record: list[str], position: int) -> str:
    return record[position - 1].strip() if len(record) >= position else ""


def _amount(value: str, label: str, line: int) -> Decimal:
    if not value:
        return Decimal("0")
    try:
        return Decimal(value)
    except InvalidOperation as exc:
        raise AdapterValidationError(f"Line {line}: {label} '{value}' is not a number.", row_number=line) from exc


def _date(value: str, label: str, line: int) -> date | None:
    if not value:
        return None
    try:
        return datetime.strptime(value, "%d%m%Y").date()
    except ValueError as exc:
        raise AdapterValidationError(f"Line {line}: {label} '{value}' is not a ddmmyyyy date.", row_number=line) from exc


def statement_due_date(financial_year_start: int, quarter: str) -> date:
    month, day, offset = QUARTER_DUE[quarter]
    return date(financial_year_start + offset, month, day)


def quarter_of(on: date) -> str:
    return {4: "Q1", 5: "Q1", 6: "Q1", 7: "Q2", 8: "Q2", 9: "Q2", 10: "Q3", 11: "Q3", 12: "Q3"}.get(on.month, "Q4")


def parse_statement(content: bytes) -> dict[str, Any]:
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = content.decode("latin-1")
    header: dict[str, Any] | None = None
    challans: dict[str, dict[str, Any]] = {}
    deductees: list[dict[str, Any]] = []
    for line_no, raw in enumerate(text.splitlines(), 1):
        if not raw.strip():
            continue
        record = raw.split("^")
        kind = _field(record, 2)
        if kind == "FH" and _field(record, 3) != "NS1":
            raise AdapterValidationError(f"File type '{_field(record, 3)}' is not a 26Q regular statement (NS1). 24Q/27Q are not supported yet.")
        elif kind == "BH":
            if header is not None:
                raise AdapterValidationError("Statement has more than one batch; upload one quarter per file.")
            form, tan, fy, quarter = _field(record, 5), _field(record, 13).upper(), _field(record, 17), _field(record, 18).upper()
            if form != "26Q":
                raise AdapterValidationError(f"Form '{form}' is not supported; only 26Q statements are parsed.")
            if not _TAN.match(tan) or not re.fullmatch(r"\d{6}", fy) or quarter not in QUARTER_DUE:
                raise AdapterValidationError(f"Line {line_no}: batch header has an invalid TAN, financial year, or quarter.", row_number=line_no)
            header = {"form": form, "tan": tan, "financial_year": f"{fy[:4]}-{fy[4:]}", "quarter": quarter, "due_date": statement_due_date(int(fy[:4]), quarter)}
        elif kind == "CD":
            number = _field(record, 4)
            bsr, serial, deposited = _field(record, 16), _field(record, 12), _date(_field(record, 18), "challan date", line_no)
            nil = _field(record, 6).upper() == "Y"
            challans[number] = {
                "cin": None if nil or not (bsr and serial and deposited) else f"{bsr.zfill(7)}{deposited.strftime('%d%m%Y')}{serial.zfill(5)}",
                "deposit_date": deposited,
                "tax_amount": _amount(_field(record, 29), "tax as per deductees", line_no),
                "interest": _amount(_field(record, 34), "interest", line_no),
                "fee": _amount(_field(record, 39), "fee", line_no),
                "minor_head": _field(record, 40),
                "line": line_no,
            }
        elif kind == "DD":
            number = _field(record, 4)
            deductees.append({
                "challan_record": number,
                "pan": _field(record, 10).upper(),
                "name": _field(record, 13),
                "section_code": _field(record, 33),
                "tds": _amount(_field(record, 17), "TDS", line_no),
                "deposited": _amount(_field(record, 19), "tax deposited", line_no),
                "amount_paid": _amount(_field(record, 22), "amount paid", line_no),
                "paid_on": _date(_field(record, 23), "date paid/credited", line_no),
                "deducted_on": _date(_field(record, 24), "date deducted", line_no),
                "rate": _amount(_field(record, 26), "rate", line_no),
                "remark": _field(record, 30),
                "certificate_197": _field(record, 34),
                "line": line_no,
            })
    if header is None:
        raise AdapterValidationError("No 26Q batch header (BH) record found; is this a TDS statement text file?")
    for row in deductees:
        challan = challans.get(row["challan_record"])
        if challan is None:
            raise AdapterValidationError(f"Line {row['line']}: deductee row points to challan record {row['challan_record']}, which is missing.", row_number=row["line"])
        row["challan_cin"] = challan["cin"]
    return {**header, "challans": list(challans.values()), "deductees": deductees}
