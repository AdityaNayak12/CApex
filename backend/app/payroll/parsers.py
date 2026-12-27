"""Parsers for PF and ESI inputs: the payroll register, the EPFO ECR (text file or return statement PDF), the ESIC
monthly contribution file or contribution history PDF, and PF or ESI challans (a listing, or one challan PDF).
Tables can be CSV, XLSX or PDF; app/payroll/pdf.py reads the PDFs.

Each returns canonical rows with Decimal amounts and the source row number; any bad row rejects the whole file.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from app.ingestion.source_common import AdapterValidationError, read_tabular
from app.payroll.pdf import TOTAL_LINE, is_pdf, read_challan, read_ecr, read_esi_history, read_table

REGISTER_ALIASES = {
    "employee_id": ("employee id", "emp id", "employee code", "emp code", "employee no", "emp no"),
    "name": ("employee name", "name", "emp name", "empname"),
    "uan": ("uan", "uan no", "uan number"),
    "month": ("month", "wage month", "pay month", "salary month", "period"),
    "gross": ("gross", "gross wages", "gross salary", "gross earnings", "total earnings"),
    "basic_da": ("basic + da", "basic+da", "basic da", "basic and da"),
    "basic": ("basic", "basic salary", "basic pay"),
    "da": ("da", "dearness allowance"),
    "employee_pf": ("employee pf", "pf deducted", "pf", "epf", "pf employee", "employee pf contribution", "pf deduction", "provident fund"),
    "ip_number": ("ip number", "ip no", "esi ip number", "esi ip no", "esic ip number", "esi number", "esi no", "insurance number"),
    "employee_esi": ("employee esi", "esi deducted", "esi", "esic", "esi employee", "employee esic", "esi deduction", "employee esi contribution"),
}
CHALLAN_ALIASES = {
    "month": ("wage month", "month", "contribution month", "period"),
    "trrn": ("trrn", "trrn no", "trrn number", "challan no", "challan number", "transaction no", "transaction number"),
    "paid_on": ("payment date", "date of payment", "paid on", "date of credit", "challan date", "date"),
    "employee_share": ("employee share", "ee share", "a/c 1 ee share", "ac 1 ee share", "a/c 1 employee share"),
    "total": ("total", "total amount", "amount", "amount paid"),
}
# "A/C.01 (Rs.)", "Account-1 Amount (Rs)", "A/c No 10": the account columns of an EPFO challan or payment receipt.
ACCOUNT_HEADER = re.compile(r"(?:a/?c|account)[\s.\-]*(?:no[\s.\-]*)?0?(1|2|10|21|22)(?: amount)?(?: ?\(?(?:rs\.?|inr|₹)\)?)?")
ACCOUNTS = ("ac1", "ac2", "ac10", "ac21", "ac22")
# ESIC monthly contribution template headers carry instructions, e.g. "IP Number (10 Digits)": match on the start.
ESI_RETURN_PREFIXES = {
    "ip_number": ("ip number", "ip no", "insurance number"),
    "name": ("ip name", "name"),
    "days": ("no of days", "no. of days", "number of days", "days"),
    "wages": ("total monthly wages", "monthly wages", "wages"),
    "reason": ("reason code",),
}
OLE_MAGIC = b"\xd0\xcf\x11\xe0"
ECR_FIELDS = ("uan", "name", "gross_wages", "epf_wages", "eps_wages", "edli_wages", "ee_share", "eps_share", "er_share", "ncp_days", "refund")
MONTHS = {name: number for number, name in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}
# "Salary Register For The Month Of APR-2025". A month with a day before it is a date, such as when the report was printed.
TITLE_MONTH = re.compile(r"(?<!\d[\s\-/.])\b(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)[\s\-/',.]*(\d{4})\b", re.IGNORECASE)


def _key(value: Any) -> str:
    return " ".join(str(value).strip().casefold().replace("_", " ").split())


def _pick(row: dict[str, Any], aliases: tuple[str, ...]) -> Any:
    keyed = {_key(header): value for header, value in row.items() if header is not None}
    for alias in aliases:
        if keyed.get(alias) not in (None, ""):
            return keyed[alias]
    return None


def _table(content: bytes, filename: str | None, aliases: dict[str, tuple[str, ...]], titles: list[str] | None = None) -> list[tuple[int, dict[str, Any]]]:
    if not is_pdf(content):
        return read_tabular(content, filename)[0]
    names = {alias for field in aliases.values() for alias in field}
    return read_table(content, lambda cell: _key(cell) in names, titles)


def _amount(value: Any, label: str, row_number: int) -> Decimal:
    if value in (None, ""):
        return Decimal("0")
    try:
        result = Decimal(str(value).replace(",", "").replace("₹", "").strip())
    except InvalidOperation as exc:
        raise AdapterValidationError(f"Row {row_number}: {label} is not a number.", row_number=row_number) from exc
    if result < 0:
        raise AdapterValidationError(f"Row {row_number}: {label} is negative.", row_number=row_number)
    return result


def parse_month(value: Any, row_number: int | None = None) -> str:
    """'2026-04', '04/2026', 'Apr-2026', 'April 2026' or a date cell to 'YYYY-MM'."""
    if isinstance(value, (date, datetime)):
        return f"{value.year:04d}-{value.month:02d}"
    text = str(value or "").strip().casefold()
    match = re.fullmatch(r"(\d{4})[-/](\d{1,2})(?:[-/]\d{1,2})?", text) or re.fullmatch(r"(\d{1,2})[-/](\d{4})", text)
    if match:
        a, b = match.groups()
        year, month = (int(a), int(b)) if len(a) == 4 else (int(b), int(a))
    else:
        match = re.fullmatch(r"([a-z]{3})[a-z]*[\s\-/']*(\d{2}|\d{4})", text)
        if not match or match.group(1) not in MONTHS:
            where = f"Row {row_number}: " if row_number else ""
            raise AdapterValidationError(f"{where}month '{value}' is not recognised; use YYYY-MM.", row_number=row_number)
        month, year = MONTHS[match.group(1)], int(match.group(2))
        year += 2000 if year < 100 else 0
    if not 1 <= month <= 12:
        raise AdapterValidationError(f"Row {row_number}: month '{value}' is not recognised; use YYYY-MM.", row_number=row_number)
    return f"{year:04d}-{month:02d}"


def _uan(value: Any, row_number: int) -> str | None:
    text = str(value or "").strip().removesuffix(".0")
    if not text:
        return None
    if not re.fullmatch(r"\d{12}", text):
        raise AdapterValidationError(f"Row {row_number}: UAN '{text}' must be 12 digits.", row_number=row_number)
    return text


def _ip(value: Any, row_number: int) -> str | None:
    text = str(value or "").strip().removesuffix(".0")
    if not text:
        return None
    if not re.fullmatch(r"\d{10}", text):
        raise AdapterValidationError(f"Row {row_number}: ESI IP number '{text}' must be 10 digits.", row_number=row_number)
    return text


def _date(value: Any, row_number: int) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value or "").strip()
    for fmt in ("%d/%m/%Y", "%d-%m-%Y", "%Y-%m-%d", "%d-%b-%Y", "%d %b %Y", "%d.%m.%Y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    raise AdapterValidationError(f"Row {row_number}: payment date '{text}' is not a recognised date.", row_number=row_number)


def _is_footer(row: dict[str, Any]) -> bool:
    """A total line, or a line with nothing under any column the register uses."""
    first = next((str(value).strip() for value in row.values() if value not in (None, "")), "")
    return bool(TOTAL_LINE.match(first)) or all(_pick(row, aliases) is None for aliases in REGISTER_ALIASES.values())


def parse_register(content: bytes, filename: str | None = None) -> list[dict[str, Any]]:
    """One row per employee per wage month. Without a month column, the one month named above the table applies to every row."""
    titles: list[str] = []
    if is_pdf(content):
        rows = _table(content, filename, REGISTER_ALIASES, titles)
    else:
        rows, _, _, _ = read_tabular(content, filename, header_aliases=REGISTER_ALIASES["employee_id"], titles=titles, named_columns_only=True)
    rows = [(row_number, row) for row_number, row in rows if not _is_footer(row)]
    if not rows:
        raise AdapterValidationError("Payroll register has no rows.")
    title_month = None
    if not any(_key(header) in REGISTER_ALIASES["month"] for header in rows[0][1]):
        months = {parse_month(f"{name} {year}") for name, year in TITLE_MONTH.findall("\n".join(titles))}
        if len(months) != 1:
            raise AdapterValidationError("The wage month was not found: add a Month column, or name one month above the table, e.g. 'Salary register for April 2026'.")
        title_month = months.pop()
    result, seen = [], set()
    for row_number, row in rows:
        employee_id = str(_pick(row, REGISTER_ALIASES["employee_id"]) or "").strip().removesuffix(".0")
        month_cell = title_month or _pick(row, REGISTER_ALIASES["month"])
        if not employee_id or month_cell is None:
            raise AdapterValidationError(f"Row {row_number}: employee ID and month are required.", row_number=row_number)
        month = parse_month(month_cell, row_number)
        if (employee_id, month) in seen:
            raise AdapterValidationError(f"Row {row_number}: employee {employee_id} appears twice for {month}.", row_number=row_number)
        seen.add((employee_id, month))
        gross = _amount(_pick(row, REGISTER_ALIASES["gross"]), "gross", row_number)
        basic_da = _pick(row, REGISTER_ALIASES["basic_da"])
        if basic_da is not None:
            basic_da = _amount(basic_da, "basic + DA", row_number)
        elif _pick(row, REGISTER_ALIASES["basic"]) is not None:
            basic_da = _amount(_pick(row, REGISTER_ALIASES["basic"]), "basic", row_number) + _amount(_pick(row, REGISTER_ALIASES["da"]), "DA", row_number)
        else:
            raise AdapterValidationError(f"Row {row_number}: a basic (or basic + DA) column is required.", row_number=row_number)
        if basic_da > gross:
            raise AdapterValidationError(f"Row {row_number}: basic + DA is more than gross.", row_number=row_number)
        result.append({
            "employee_id": employee_id,
            "name": str(_pick(row, REGISTER_ALIASES["name"]) or "").strip() or None,
            "uan": _uan(_pick(row, REGISTER_ALIASES["uan"]), row_number),
            "month": month,
            "gross": gross,
            "basic_da": basic_da,
            "employee_pf": _amount(_pick(row, REGISTER_ALIASES["employee_pf"]), "employee PF", row_number),
            "ip_number": _ip(_pick(row, REGISTER_ALIASES["ip_number"]), row_number),
            "employee_esi": _amount(_pick(row, REGISTER_ALIASES["employee_esi"]), "employee ESI", row_number),
            "source_row_number": row_number,
        })
    return result


def parse_ecr(content: bytes, filename: str | None = None) -> list[dict[str, Any]]:
    """EPFO ECR 2.0 member file: 11 '#~#'-separated fields per line, whole rupees."""
    try:
        text = bytes(content).decode("utf-8-sig")
    except UnicodeDecodeError:
        text = bytes(content).decode("latin-1")
    result, seen = [], set()
    for line_number, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        fields = [part.strip() for part in line.split("#~#")]
        if len(fields) == 8:
            raise AdapterValidationError("This is an arrear ECR (8 fields); upload the monthly ECR instead.", row_number=line_number)
        if len(fields) != len(ECR_FIELDS):
            raise AdapterValidationError(f"Line {line_number}: expected 11 '#~#'-separated fields, found {len(fields)}. Is this an ECR 2.0 text file?", row_number=line_number)
        row: dict[str, Any] = dict(zip(ECR_FIELDS, fields))
        row["uan"] = _uan(row["uan"], line_number)
        if row["uan"] is None:
            raise AdapterValidationError(f"Line {line_number}: UAN is missing.", row_number=line_number)
        if row["uan"] in seen:
            raise AdapterValidationError(f"Line {line_number}: UAN {row['uan']} appears twice.", row_number=line_number)
        seen.add(row["uan"])
        for name in ECR_FIELDS[2:]:
            value = row[name] or "0"
            if not re.fullmatch(r"\d+", value):
                raise AdapterValidationError(f"Line {line_number}: {name.replace('_', ' ')} '{value}' must be whole rupees.", row_number=line_number)
            row[name] = Decimal(value)
        row["source_row_number"] = line_number
        result.append(row)
    if not result:
        raise AdapterValidationError("ECR file has no member lines.")
    return result


def parse_ecr_pdf(content: bytes) -> tuple[str, list[dict[str, Any]]]:
    """The wage month and member rows of the EPFO return statement PDF, shaped like parse_ecr's rows."""
    month, rows = read_ecr(content)
    if len({row["uan"] for row in rows}) != len(rows):
        raise AdapterValidationError("A UAN appears twice in this return statement.")
    return parse_month(month), rows


def _pick_prefix(row: dict[str, Any], prefixes: tuple[str, ...]) -> Any:
    keyed = [(_key(header), value) for header, value in row.items() if header is not None]
    for prefix in prefixes:
        for header, value in keyed:
            if header.startswith(prefix) and value not in (None, ""):
                return value
    return None


def parse_esi_return(content: bytes, filename: str | None = None) -> list[dict[str, Any]]:
    """ESIC monthly contribution file: IP number, IP name, days worked, total monthly wages, reason code for zero days."""
    if bytes(content[:4]) == OLE_MAGIC:
        raise AdapterValidationError("This is an old-format .xls file; save it as .xlsx or CSV and upload again.")
    rows, _, _, _ = read_tabular(content, filename)
    result, seen = [], set()
    for row_number, row in rows:
        values = {field: _pick_prefix(row, prefixes) for field, prefixes in ESI_RETURN_PREFIXES.items()}
        if all(value is None for value in values.values()):
            continue
        ip_number = _ip(values["ip_number"], row_number)
        if ip_number is None:
            raise AdapterValidationError(f"Row {row_number}: IP number is missing.", row_number=row_number)
        if ip_number in seen:
            raise AdapterValidationError(f"Row {row_number}: IP number {ip_number} appears twice.", row_number=row_number)
        seen.add(ip_number)
        days = _amount(values["days"], "days", row_number)
        if days != days.to_integral_value() or days > 31:
            raise AdapterValidationError(f"Row {row_number}: days '{values['days']}' must be a whole number up to 31.", row_number=row_number)
        result.append({
            "ip_number": ip_number,
            "name": str(values["name"] or "").strip() or None,
            "days": int(days),
            "wages": _amount(values["wages"], "total monthly wages", row_number),
            "reason": str(values["reason"]).strip().removesuffix(".0") if values["reason"] is not None else None,
            "source_row_number": row_number,
        })
    if not result:
        raise AdapterValidationError("ESI contribution file has no IP rows.")
    return result


def parse_esi_history_pdf(content: bytes) -> tuple[str, list[dict[str, Any]]]:
    """The wage month and insured-person rows of the ESIC contribution history or monthly contribution report PDF, shaped like parse_esi_return's rows."""
    month, rows = read_esi_history(content)
    if len({row["ip_number"] for row in rows}) != len(rows):
        raise AdapterValidationError("An IP number appears twice in this PDF.")
    return parse_month(month), [{**row, "days": int(row["days"])} for row in rows]


def _accounts(row: dict[str, Any], total: Decimal, row_number: int) -> dict[str, Decimal | None]:
    """The challan's A/c 1, 2, 10, 21 and 22 amounts, or all None when the listing gives only a total."""
    found: dict[str, Decimal] = {}
    for header, value in row.items():
        match = ACCOUNT_HEADER.fullmatch(_key(header)) if header is not None else None
        if match and value not in (None, ""):
            found[f"ac{match[1]}"] = _amount(value, f"A/c {match[1]}", row_number)
    if not found:
        return dict.fromkeys(ACCOUNTS)
    if sum(found.values()) != total:
        raise AdapterValidationError(f"Row {row_number}: the account columns add up to {sum(found.values())} but the total is {total}. "
                                     "Give A/c 1, 2, 10, 21 and 22 amounts that add up to the total, or only the total.", row_number=row_number)
    return {name: found.get(name, Decimal("0")) for name in ACCOUNTS}


def parse_challans(content: bytes, filename: str | None = None, scheme: str | None = None) -> list[dict[str, Any]]:
    """Challan listing: wage month, TRRN (PF) or challan number (ESI), payment date, total and (optionally) the employee share and the PF account split.
    Or one challan PDF from the portal; a provisional PF challan has paid_on None, as it is not a payment receipt."""
    if is_pdf(content) and (challan := read_challan(content, scheme)):
        return [{**challan, "month": parse_month(challan["month"], 1), "paid_on": challan["paid_on"] and _date(challan["paid_on"], 1), "source_row_number": 1}]
    rows = _table(content, filename, CHALLAN_ALIASES)
    if not rows:
        raise AdapterValidationError("Challan file has no rows.")
    result, seen = [], set()
    for row_number, row in rows:
        values = {field: _pick(row, aliases) for field, aliases in CHALLAN_ALIASES.items()}
        for field in ("month", "trrn", "paid_on", "total"):
            if values[field] is None:
                raise AdapterValidationError(f"Row {row_number}: missing {field.replace('_', ' ')}.", row_number=row_number)
        trrn = str(values["trrn"]).strip().removesuffix(".0")
        if trrn in seen:
            raise AdapterValidationError(f"Row {row_number}: TRRN {trrn} appears twice.", row_number=row_number)
        seen.add(trrn)
        total = _amount(values["total"], "total", row_number)
        result.append({
            "trrn": trrn,
            "month": parse_month(values["month"], row_number),
            "paid_on": _date(values["paid_on"], row_number),
            "employee_share": None if values["employee_share"] is None else _amount(values["employee_share"], "employee share", row_number),
            "total": total,
            **_accounts(row, total, row_number),
            "source_row_number": row_number,
        })
    return result
