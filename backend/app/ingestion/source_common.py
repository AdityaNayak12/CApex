"""Small, deterministic helpers shared by the file source adapters.

Adapters intentionally stop at validated, source-preserving records.  They do
not contact provider APIs and they do not write database rows.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import PurePath
from typing import Any, Iterable, Mapping

import openpyxl

from app.ingestion import limits
from app.ingestion.schema import DOCUMENT_BALANCE_TOLERANCE, JournalEntryRecord, JournalLineRecord, JournalLineSide, SourceFamily


class AdapterValidationError(ValueError):
    """A hard source-contract error; no partially accepted result is returned."""

    def __init__(self, message: str, *, input_rows: int = 0, skipped_rows: int = 0, row_number: int | None = None):
        super().__init__(message)
        self.input_rows = input_rows
        self.accepted_rows = 0
        self.rejected_rows = max(0, input_rows - skipped_rows)
        self.skipped_rows = skipped_rows
        self.row_number = row_number


@dataclass(frozen=True, slots=True)
class AdapterRow:
    source_row_number: int
    source_row_id: str
    values: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class JournalAdapterResult:
    source_family: SourceFamily
    rows: tuple[AdapterRow, ...]
    entries: tuple[JournalEntryRecord, ...]
    input_rows: int
    accepted_rows: int
    rejected_rows: int = 0
    skipped_rows: int = 0
    skip_reasons: tuple[dict[str, Any], ...] = ()
    warnings: tuple[str, ...] = ()
    coverage_start: date | None = None
    coverage_end: date | None = None
    requested_period_start: date | None = None
    requested_period_end: date | None = None
    content_sha256: str = ""

    @property
    def records(self) -> tuple[JournalEntryRecord, ...]:
        return self.entries

    @property
    def row_count(self) -> int:
        return self.accepted_rows


@dataclass(frozen=True, slots=True)
class ReconciliationSourceResult:
    source_family: str
    rows: tuple[AdapterRow, ...]
    input_rows: int
    accepted_rows: int
    rejected_rows: int = 0
    skipped_rows: int = 0
    skip_reasons: tuple[dict[str, Any], ...] = ()
    content_sha256: str = ""
    media_type: str = "text/csv"
    validation_status: str = "validated"
    original_filename: str = "source.csv"

    @property
    def row_count(self) -> int:
        return self.accepted_rows

    @property
    def source_rows(self) -> tuple[dict[str, Any], ...]:
        result: list[dict[str, Any]] = []
        for row in self.rows:
            values = _json_safe(dict(row.values))
            values["row_id"] = row.source_row_id
            values["source_row_number"] = row.source_row_number
            result.append(values)
        return tuple(result)


def _json_safe(value: Any) -> Any:
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, Mapping):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    return value


def _header_key(value: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(value or "").strip().casefold())


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _date(value: Any, *, row_number: int, label: str, required: bool = True) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = _text(value)
    if not text:
        if required:
            raise AdapterValidationError(f"Row {row_number}: {label} is required.", row_number=row_number)
        return None
    # Two-digit years and month names are how Indian bank exports write dates (01/04/25, 01-Apr-2025).
    for pattern in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%m/%d/%Y", "%Y/%m/%d", "%d/%m/%y", "%d-%m-%y", "%d-%b-%Y", "%d %b %Y", "%d-%b-%y", "%d %b %y"):
        try:
            return datetime.strptime(text, pattern).date()
        except ValueError:
            continue
    raise AdapterValidationError(f"Row {row_number}: {label} must be a valid date.", row_number=row_number)


def _decimal(value: Any, *, row_number: int, label: str, required: bool = True) -> Decimal | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        if required:
            raise AdapterValidationError(f"Row {row_number}: {label} is required.", row_number=row_number)
        return None
    if isinstance(value, bool):
        raise AdapterValidationError(f"Row {row_number}: {label} must be a valid decimal.", row_number=row_number)
    text = str(value).strip().replace(",", "")
    if text.startswith("(") and text.endswith(")"):
        text = "-" + text[1:-1]
    try:
        parsed = Decimal(text)
    except (InvalidOperation, TypeError, ValueError):
        raise AdapterValidationError(f"Row {row_number}: {label} must be a valid decimal.", row_number=row_number) from None
    if not parsed.is_finite():
        raise AdapterValidationError(f"Row {row_number}: {label} must be a valid decimal.", row_number=row_number)
    try:
        exponent = parsed.as_tuple().exponent
        fits_scale = exponent >= -2
        fits_capacity = abs(parsed) <= Decimal("999999999999999999.99")
    except (InvalidOperation, ValueError, ArithmeticError):
        fits_scale = False
        fits_capacity = False
    if not fits_scale or not fits_capacity:
        raise AdapterValidationError(f"Row {row_number}: {label} must fit Numeric(20,2).", row_number=row_number)
    return parsed


def _pick(row: Mapping[str, Any], aliases: Iterable[str]) -> Any:
    by_key = {_header_key(key): value for key, value in row.items()}
    for alias in aliases:
        value = by_key.get(_header_key(alias))
        if value not in (None, ""):
            return value
    return None


def _header_index(rows: list[Any], header_aliases: Iterable[str] | None) -> int:
    """Index of the header row: the first row, or with aliases the first row naming one (bank exports put titles above the table)."""
    if header_aliases is None:
        return 0
    wanted = {_header_key(alias) for alias in header_aliases}
    for index, row in enumerate(rows):
        if any(_header_key(cell) in wanted for cell in row or ()):
            return index
    raise AdapterValidationError(_no_header(header_aliases))


def _no_header(header_aliases: Iterable[str]) -> str:
    return f"No header row was found: no column is named {', '.join(list(header_aliases)[:3])} or similar."


def read_tabular(content: bytes, filename: str | None = None, *, header_aliases: Iterable[str] | None = None, titles: list[str] | None = None, named_columns_only: bool = False) -> tuple[list[tuple[int, dict[str, Any]]], int, int, str]:
    """Read CSV/XLSX with source row numbers; reject malformed containers. Rows above the header are not input rows.
    titles collects the text above the header; named_columns_only leaves out columns without a heading instead of rejecting the file."""
    content = bytes(content)
    suffix = PurePath(filename or "").suffix.casefold()
    if suffix == ".xlsm":
        raise AdapterValidationError("Only CSV and XLSX files are supported.")
    is_xlsx = suffix == ".xlsx" or content[:2] == b"PK"
    if is_xlsx:
        try:
            limits.validate_xlsx_zip(content)
        except ValueError as exc:
            raise AdapterValidationError(str(exc)) from exc
        try:
            workbook = openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=True)
        except Exception as exc:
            raise AdapterValidationError("XLSX file could not be opened or is corrupt.") from exc
        try:
            sheet = workbook.active
            if (sheet.max_row or 0) > limits.MAX_XLSX_ROWS or (sheet.max_column or 0) > limits.MAX_XLSX_COLUMNS or (sheet.max_row or 0) * (sheet.max_column or 0) > limits.MAX_XLSX_CELLS:
                raise AdapterValidationError("XLSX worksheet exceeds the maximum row, column, or cell limit.")
            values = list(sheet.iter_rows(values_only=True))
        finally:
            workbook.close()
        media_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        first = _header_index(values, header_aliases) if values else 0
        if not values or not values[first]:
            raise AdapterValidationError("XLSX must include a non-empty header row.")
        if titles is not None:
            titles.extend(_text(cell) for row in values[:first] for cell in row if _text(cell))
        if named_columns_only:
            named = [index for index, value in enumerate(values[first]) if _text(value)]
            values = [tuple(row[index] for index in named if index < len(row)) for row in values]
        raw_headers = list(values[first])
        non_empty_headers = [index for index, value in enumerate(raw_headers) if _text(value)]
        if not non_empty_headers:
            raise AdapterValidationError("XLSX must include a non-empty header row.")
        last_header = max(non_empty_headers)
        headers = [str(value).strip() for value in raw_headers[:last_header + 1]]
        if any(not header for header in headers):
            raise AdapterValidationError("XLSX must include a non-empty header row.")
        if len({_header_key(header) for header in headers}) != len(headers):
            raise AdapterValidationError("XLSX headers must be unique.")
        result = []
        skipped = 0
        for row_number, values_row in enumerate(values[first + 1:], first + 2):
            row = {headers[index]: value for index, value in enumerate(values_row[:len(headers)])}
            if any(_text(value) for value in values_row[len(headers):]):
                raise AdapterValidationError(
                    f"Row {row_number}: too many columns.",
                    input_rows=len(values) - first - 1,
                    row_number=row_number,
                )
            if not any(value not in (None, "") for value in row.values()):
                skipped += 1
                continue
            result.append((row_number, row))
        return result, len(values) - first - 1, skipped, media_type

    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise AdapterValidationError("CSV must be UTF-8 encoded.") from exc
    reader = csv.reader(io.StringIO(text), strict=True)
    first = 0
    wanted = None if header_aliases is None else {_header_key(alias) for alias in header_aliases}
    try:
        headers = next(reader)
        while wanted is not None and not any(_header_key(cell) in wanted for cell in headers):
            if titles is not None:
                titles.extend(_text(cell) for cell in headers if _text(cell))
            headers = next(reader)
            first += 1
    except StopIteration as exc:
        raise AdapterValidationError("CSV must include a non-empty header row." if header_aliases is None else _no_header(header_aliases)) from exc
    except csv.Error as exc:
        raise AdapterValidationError("CSV has malformed quoting or field structure.") from exc
    headers = [str(value).strip() for value in headers]
    columns = [index for index, value in enumerate(headers) if value or not named_columns_only]
    if not columns or any(not headers[index] for index in columns):
        raise AdapterValidationError("CSV must include a non-empty header row.")
    if len({_header_key(headers[index]) for index in columns}) != len(columns):
        raise AdapterValidationError("CSV headers must be unique.")
    result = []
    skipped = 0
    input_rows = 0
    try:
        for row_number, values_row in enumerate(reader, first + 2):
            input_rows += 1
            if not any(_text(value) for value in values_row):
                skipped += 1
                continue
            if len(values_row) != len(headers):
                raise AdapterValidationError(f"Row {row_number}: inconsistent field count.", input_rows=input_rows, skipped_rows=skipped, row_number=row_number)
            result.append((row_number, {headers[index]: values_row[index] for index in columns}))
    except csv.Error as exc:
        # The malformed record is still an input row even though csv.reader
        # could not yield it; preserve a truthful failure count.
        malformed_rows = max(input_rows, max(0, text.count("\n") - 1))
        raise AdapterValidationError("CSV has malformed quoting or field structure.", input_rows=malformed_rows, skipped_rows=skipped) from exc
    return result, input_rows, skipped, "text/csv"


def _amount(row: Mapping[str, Any], *, row_number: int) -> Decimal:
    signed = _pick(row, ("Amount", "Amount in local currency", "Signed Amount", "Net Amount", "Transaction Amount"))
    debit = _pick(row, ("Debit", "Debit Amount", "Withdrawal", "Withdrawals", "Withdrawal Amt.", "Withdrawal Amount", "Withdrawal Amount (INR)", "Dr Amount"))
    credit = _pick(row, ("Credit", "Credit Amount", "Deposit", "Deposits", "Deposit Amt.", "Deposit Amount", "Deposit Amount (INR)", "Cr Amount"))
    if signed not in (None, ""):
        return _decimal(signed, row_number=row_number, label="amount") or Decimal("0")
    if debit in (None, "") and credit in (None, ""):
        raise AdapterValidationError(f"Row {row_number}: amount is required.", row_number=row_number)
    debit_value = _decimal(debit, row_number=row_number, label="debit", required=False) or Decimal("0")
    credit_value = _decimal(credit, row_number=row_number, label="credit", required=False) or Decimal("0")
    if debit_value < 0 or credit_value < 0:
        raise AdapterValidationError(f"Row {row_number}: debit and credit must be non-negative.", row_number=row_number)
    if debit_value and credit_value:
        raise AdapterValidationError(f"Row {row_number}: debit and credit cannot both be populated.", row_number=row_number)
    return debit_value - credit_value


def parse_journal_file(
    content: bytes,
    *,
    source_family: str,
    adapter_key: str,
    filename: str | None = None,
    target_period_start: Any = None,
    target_period_end: Any = None,
) -> JournalAdapterResult:
    source_rows, input_rows, skipped_rows, _media_type = read_tabular(content, filename)
    start = _date(target_period_start, row_number=0, label="target period start") if target_period_start is not None else None
    end = _date(target_period_end, row_number=0, label="target period end") if target_period_end is not None else None
    if (start is None) != (end is None):
        raise AdapterValidationError("Target period requires both start and end dates.", input_rows=input_rows, skipped_rows=skipped_rows)
    if start is not None and start > end:
        raise AdapterValidationError("Target period start must be on or before end.", input_rows=input_rows, skipped_rows=skipped_rows)
    rows: list[AdapterRow] = []
    entries: OrderedDict[str, dict[str, Any]] = OrderedDict()
    for source_row_number, raw in source_rows:
        try:
            row = {str(key).strip(): value for key, value in raw.items()}
            posting_date = _date(_pick(row, ("Posting Date", "Date", "Transaction Date", "Document Date")), row_number=source_row_number, label="date")
            assert posting_date is not None
            if start is not None and not start <= posting_date <= end:
                raise AdapterValidationError(f"Row {source_row_number}: date is outside declared coverage.", input_rows=input_rows, skipped_rows=skipped_rows, row_number=source_row_number)
            account_code = _text(_pick(row, ("G/L Account", "GL Account", "Account Code", "Account ID", "Account")))
            if not account_code:
                raise AdapterValidationError(f"Row {source_row_number}: account is required.", input_rows=input_rows, skipped_rows=skipped_rows, row_number=source_row_number)
            source_document_id = _text(_pick(row, ("Document Number", "Document No", "Journal ID", "Journal Number", "Transaction ID", "Reference", "Voucher Number"))) or f"{adapter_key}-row-{source_row_number}"
            amount = _amount(row, row_number=source_row_number)
            source_row_id = f"{adapter_key}:{source_row_number}:{source_document_id}"
            metadata = _json_safe(dict(row))
            metadata.update({"source_adapter": adapter_key, f"{adapter_key}_source_row_number": source_row_number, "source_row_id": source_row_id})
            document_type = _text(_pick(row, ("Document Type", "Voucher Type", "Transaction Type"))) or None
            line = JournalLineRecord(
                source_row_number=source_row_number,
                ledger_account_code=account_code,
                amount=amount,
                side=JournalLineSide.DEBIT if amount >= 0 else JournalLineSide.CREDIT,
                account_name=_text(_pick(row, ("Account Name", "G/L Account Name", "Ledger Name"))) or None,
                group_name=_text(_pick(row, ("Group Name", "Account Group", "Account Type"))) or None,
                reference=_text(_pick(row, ("Reference", "Invoice Reference", "Invoice Number", "Invoice No"))) or None,
                text=_text(_pick(row, ("Description", "Narration", "Text", "Remarks"))) or None,
                supplier=_text(_pick(row, ("Supplier", "Vendor", "Vendor Name"))) or None,
                customer=_text(_pick(row, ("Customer", "Customer Name"))) or None,
                dimensions=metadata,
                source_metadata=metadata,
            )
            grouped = entries.setdefault(source_document_id, {"posting_date": posting_date, "document_date": _date(_pick(row, ("Document Date",)), row_number=source_row_number, label="document date", required=False), "document_type": document_type, "narration": line.text, "lines": []})
            if grouped["posting_date"] != posting_date:
                raise AdapterValidationError(f"Document {source_document_id} has inconsistent dates.", input_rows=input_rows, skipped_rows=skipped_rows, row_number=source_row_number)
            grouped["lines"].append(line)
            rows.append(AdapterRow(source_row_number, source_row_id, metadata))
        except AdapterValidationError as error:
            if error.input_rows:
                raise
            raise AdapterValidationError(
                str(error),
                input_rows=input_rows,
                skipped_rows=skipped_rows,
                row_number=error.row_number or source_row_number,
            ) from error
    canonical: list[JournalEntryRecord] = []
    for source_document_id, grouped in entries.items():
        lines = tuple(grouped["lines"])
        signed_total = sum((line.amount for line in lines), Decimal("0"))
        if abs(signed_total) > DOCUMENT_BALANCE_TOLERANCE:
            raise AdapterValidationError(f"Document {source_document_id} does not balance within {DOCUMENT_BALANCE_TOLERANCE}.", input_rows=input_rows, skipped_rows=skipped_rows)
        canonical.append(JournalEntryRecord(source_document_id=source_document_id, posting_date=grouped["posting_date"], document_date=grouped["document_date"], document_type=grouped["document_type"], narration=grouped["narration"], lines=lines, source_family=SourceFamily(source_family)))
    dates = [entry.posting_date for entry in canonical]
    return JournalAdapterResult(source_family=SourceFamily(source_family), rows=tuple(rows), entries=tuple(canonical), input_rows=input_rows, accepted_rows=len(rows), skipped_rows=skipped_rows, coverage_start=min(dates) if dates else start, coverage_end=max(dates) if dates else end, requested_period_start=start, requested_period_end=end, content_sha256=hashlib.sha256(bytes(content)).hexdigest())


def _is_decoration(row: Mapping[str, Any], date_aliases: Iterable[str]) -> bool:
    """A separator or footer line in a bank export: no readable date and no readable amount."""
    try:
        if _date(_pick(row, date_aliases), row_number=0, label="date", required=False) is not None:
            return False
    except AdapterValidationError:
        pass
    try:
        _amount(row, row_number=0)
    except AdapterValidationError:
        return True
    return False


def parse_reconciliation_source(
    content: bytes,
    *,
    source_family: str,
    adapter_key: str,
    filename: str | None = None,
    required_id_aliases: Iterable[str],
    required_date_aliases: Iterable[str],
    semantic_fields: Mapping[str, Iterable[str]] | None = None,
    target_period_start: Any = None,
    target_period_end: Any = None,
    id_required: bool = True,
    statement_layout: bool = False,
) -> ReconciliationSourceResult:
    """statement_layout: find the header below title lines and skip rows with neither a date nor an amount (separators, footers)."""
    source_rows, input_rows, skipped_rows, media_type = read_tabular(content, filename, header_aliases=required_date_aliases if statement_layout else None)
    start = _date(target_period_start, row_number=0, label="target period start") if target_period_start is not None else None
    end = _date(target_period_end, row_number=0, label="target period end") if target_period_end is not None else None
    if (start is None) != (end is None):
        raise AdapterValidationError("Target period requires both start and end dates.", input_rows=input_rows, skipped_rows=skipped_rows)
    if start is not None and start > end:
        raise AdapterValidationError("Target period start must be on or before end.", input_rows=input_rows, skipped_rows=skipped_rows)
    rows: list[AdapterRow] = []
    for source_row_number, raw in source_rows:
        try:
            row = {str(key).strip(): value for key, value in raw.items()}
            if statement_layout and _is_decoration(row, required_date_aliases):
                skipped_rows += 1
                continue
            source_id = _text(_pick(row, required_id_aliases))
            if not source_id and id_required:
                raise AdapterValidationError(f"Row {source_row_number}: source identifier is required.", input_rows=input_rows, skipped_rows=skipped_rows, row_number=source_row_number)
            parsed_date = _date(_pick(row, required_date_aliases), row_number=source_row_number, label="date")
            assert parsed_date is not None
            if start is not None and not start <= parsed_date <= end:
                raise AdapterValidationError(f"Row {source_row_number}: date is outside declared coverage.", input_rows=input_rows, skipped_rows=skipped_rows, row_number=source_row_number)
            amount = _amount(row, row_number=source_row_number)
            source_row_id = f"{adapter_key}:{source_row_number}:{source_id}" if source_id else f"{adapter_key}:{source_row_number}"
            normalized = _json_safe(dict(row))
            normalized.update({"row_id": source_row_id, "source_row_id": source_row_id, "source_reference": source_id or None, "source_row_number": source_row_number, "date": parsed_date.isoformat(), "amount": format(amount, "f"), "source_adapter": adapter_key})
            for field_name, aliases in (semantic_fields or {}).items():
                value = _pick(row, aliases)
                if value not in (None, ""):
                    normalized[field_name] = _json_safe(value)
            normalized["row_hash"] = hashlib.sha256(json.dumps(normalized, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()
            rows.append(AdapterRow(source_row_number, source_row_id, normalized))
        except AdapterValidationError as error:
            if error.input_rows:
                raise
            raise AdapterValidationError(
                str(error),
                input_rows=input_rows,
                skipped_rows=skipped_rows,
                row_number=error.row_number or source_row_number,
            ) from error
    return ReconciliationSourceResult(source_family=source_family, rows=tuple(rows), input_rows=input_rows, accepted_rows=len(rows), skipped_rows=skipped_rows, content_sha256=hashlib.sha256(bytes(content)).hexdigest(), media_type=media_type, original_filename=filename or f"{adapter_key}.csv")
