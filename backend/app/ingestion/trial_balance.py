"""Read a trial balance exported to Excel (Tally, Busy, Zoho, hand-made) and compare it to the books.

Balances are signed debit-positive, the same convention as BalanceCheckpoint and TrialBalanceSnapshot.
"""

from __future__ import annotations

import contextlib
import csv
import io
import re
from collections import Counter
from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable, Literal

import openpyxl
from pydantic import BaseModel, ConfigDict, Field, NonNegativeInt, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import ImportBatch, LedgerAccount, TrialBalanceSnapshot
from app.ingestion.batches import activate_import_batch
from app.ingestion.limits import validate_xlsx_zip
from app.ingestion.schema import BatchStatus, SourceFamily
from app.rules.account_groups import UnrecognizedAccountGroupError, account_group_path, knows_reserved_names, resolve_normal_balance

BalanceColumn = Literal["opening", "closing"]

_NAME_HEADERS = {"particulars", "ledger", "ledger name", "ledger account", "account", "account name", "account head", "name", "description", "a c name", "ac name"}
_GROUP_HEADERS = {"group", "group name", "under", "parent", "parent group", "account group", "primary group"}
_CODE_HEADERS = {"code", "account code", "ledger code", "gl code", "account no", "account number", "acc", "a c no", "a c code", "ac no", "ac code",
                 "account id", "ledger id", "gl account", "g l account", "g l code"}
_TOTAL_NAMES = {"total", "totals", "grand total", "net total", "difference in opening balances"}
_HEADER_SCAN_ROWS = 20
_HEADER_DEPTH = 3
_PREVIEW_ROWS = 30
_SIDE_HEADERS = {"debit", "credit", "dr", "cr", "debit amount", "credit amount"}
# 'Debit', 'Transactions Debit', 'Debit during the year': the period's turnover, not a balance.
_MOVEMENT_WORDS = {"debit", "credit", "dr", "cr", "amount", "transactions", "transaction", "movement", "turnover", "during", "for", "the", "year", "period", "total"}
# The statement sections a client's sheet files its group headings under ('&' is dropped from a label).
_SECTION_SIDES = {
    "asset": "debit", "assets": "debit", "expense": "debit", "expenses": "debit", "expenditure": "debit",
    "income": "credit", "incomes": "credit", "revenue": "credit", "liability": "credit", "liabilities": "credit",
    "equity and liabilities": "credit", "equity liabilities": "credit", "capital and liabilities": "credit", "capital liabilities": "credit",
}
_LIABILITY_HEADING = re.compile(r"liabilit|payable|borrowing")
_ZERO = Decimal("0")
_TALLY_GUID = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}(-[0-9a-f]+)?", re.IGNORECASE)
_PAISA_ROUNDING = Decimal("0.02")


class TrialBalanceFormatError(ValueError):
    """The workbook is not a trial balance this reader understands."""


class TrialBalanceMapping(BaseModel):
    """Which columns (0-based) of the sheet hold what: guessed from the headers, or chosen by the user."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    header_row: int = Field(ge=1)  # 1-based, as the sheet shows it
    name: NonNegativeInt
    code: NonNegativeInt | None = None
    groups: list[NonNegativeInt] = []  # broadest first; the deepest filled one is the ledger's group
    opening: dict[Literal["net", "dr", "cr"], NonNegativeInt] = {}
    closing: dict[Literal["net", "dr", "cr"], NonNegativeInt] = {}
    movement: dict[Literal["dr", "cr"], NonNegativeInt] = {}  # debits and credits during the period

    @model_validator(mode="after")
    def _check_columns(self) -> TrialBalanceMapping:
        for label, columns in (("opening", self.opening), ("closing", self.closing)):
            if set(columns) not in (set(), {"net"}, {"dr", "cr"}):
                raise ValueError(f"Choose one {label} balance column, or both a debit and a credit column.")
        if not self.opening and not self.closing:
            raise ValueError("Choose a balance column.")
        if len(self.movement) == 1:
            raise ValueError("Choose both a debit and a credit column for the movement during the year.")
        used = [self.name, *self.opening.values(), *self.closing.values(), *self.movement.values()]
        if len(used) != len(set(used)):
            raise ValueError("The ledger name, each balance and the movement need columns of their own.")
        return self


@dataclass(frozen=True, slots=True)
class TrialBalanceRow:
    row_number: int
    name: str
    code: str | None
    opening: Decimal | None
    closing: Decimal | None
    group: str | None = None
    debits: Decimal | None = None  # during the period
    credits: Decimal | None = None
    side: str | None = None  # the side its headings normally stand on; None when none of them says
    headings: tuple[str, ...] = ()  # every group level above it, closest first

    def balance(self, column: BalanceColumn) -> Decimal | None:
        return self.opening if column == "opening" else self.closing


def normalise_name(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip().casefold()


def _label(value: Any) -> str:
    text = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", str(value or ""))  # 'AccountName', 'OpenDebit'
    text = re.sub(r"[^a-z0-9 ]+", " ", normalise_name(text)).strip()
    text = re.sub(r"\b(opbal|opening|closing)(debit|credit|balance)\b", r"\1 \2", text)  # 'OpbalDebit', 'ClosingBalance'
    text = re.sub(r"\b(open|close)(?= (debit|credit|dr|cr|balance)\b)", lambda found: {"open": "opening", "close": "closing"}[found[1]], text)
    return re.sub(r"\bopbal\b", "opening", text)


def _is_group_header(label: str) -> bool:
    """'Group', 'Under', or one level of a hierarchy: 'Main Category 2', 'AcGroup3'."""
    return label in _GROUP_HEADERS or re.fullmatch(r"(main |account |ac ?)?(category|catagory|group)( ?\d+)?", label) is not None


def _side(label: str) -> str | None:
    words = set(label.split())
    if words & {"debit", "dr"}:
        return "dr"
    if words & {"credit", "cr"}:
        return "cr"
    return None


def _amount(value: Any, row_number: int) -> Decimal | None:
    """A cell as a signed amount: numbers as-is, '1,200.00 Dr' / '(1,200.00)' / '1,200.00 Cr' as text."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if isinstance(value, bool):
        raise TrialBalanceFormatError(f"Row {row_number}: {value!r} is not an amount.")
    if isinstance(value, (int, float, Decimal)):
        return Decimal(str(value)).quantize(Decimal("0.01"))
    text = str(value).strip().replace(",", "").replace("₹", "")
    sign = 1
    lowered = text.lower()
    if lowered.endswith("cr"):
        sign, text = -1, text[:-2]
    elif lowered.endswith("dr"):
        text = text[:-2]
    text = text.strip()
    if text.startswith("(") and text.endswith(")"):
        sign, text = -sign, text[1:-1]
    try:
        return (Decimal(text) * sign).quantize(Decimal("0.01"))
    except InvalidOperation:
        hint = "" if re.search(r"\d", text) else f" If it is a column heading, row {row_number} is the header row."
        raise TrialBalanceFormatError(f"Row {row_number}: {value!r} is not an amount.{hint}") from None


def _header_block(rows: list[tuple[Any, ...]], header_index: int) -> int:
    """Rows the header spans: down to the Debit/Credit row if one follows within three rows."""
    for offset in range(_HEADER_DEPTH):
        index = header_index + offset
        if index < len(rows) and offset and any(_label(cell) in _SIDE_HEADERS for cell in rows[index]):
            return index + 1
    return header_index + 1


def _column_labels(rows: list[tuple[Any, ...]], header_index: int, end: int) -> list[str]:
    """One label per column from the stacked header rows, carrying merged headers across."""
    block = [list(row) for row in rows[header_index:end]]
    width = max(len(row) for row in block)
    for row in block:
        row.extend([None] * (width - len(row)))
    labels = [""] * width
    for depth, row in enumerate(block):
        carried = ""
        for index, cell in enumerate(row):
            text = _label(cell)
            below = any(_label(lower[index]) for lower in block[depth + 1:])
            if text:
                carried = text
            elif below:
                text = carried  # merged cell: 'Closing Balance' spans its Debit and Credit columns
            else:
                carried = ""
            labels[index] = f"{labels[index]} {text}".strip()
    return labels


def _section_heading(values: list[Any]) -> str | None:
    """A row holding one piece of text and nothing else, e.g. 'BANK ACCOUNTS': the group of the ledgers under it."""
    cells = [value for value in values if value is not None and str(value).strip()]
    if len(cells) == 1 and isinstance(cells[0], str) and re.search(r"[A-Za-z]", cells[0]):
        return cells[0].strip()
    return None


def _section_side(heading: str) -> str | None:
    return _SECTION_SIDES.get(" ".join(_label(heading).split()))


def _heading_side(heading: str) -> str | None:
    """The side a heading's ledgers normally stand on, from a Tally group name, a statement section or liability wording."""
    try:
        return resolve_normal_balance([], heading)
    except UnrecognizedAccountGroupError:
        label = _label(heading)
    return _section_side(heading) or ("credit" if _LIABILITY_HEADING.search(label) and "asset" not in label else None)


def _find_header(rows: list[tuple[Any, ...]]) -> int:
    for index, row in enumerate(rows[:_HEADER_SCAN_ROWS]):
        if any(_label(cell) in _NAME_HEADERS for cell in row):
            return index
    raise TrialBalanceFormatError(
        "No trial balance header found: the first rows need a ledger column such as 'Particulars', 'Ledger' or 'Account Name'."
    )


def _balance_columns(labels: list[str], prefix: str) -> dict[str, int]:
    """Columns for one balance: {'net': i} for a signed or Dr/Cr-suffixed column, or {'dr': i, 'cr': j}."""
    found: dict[str, int] = {}
    for index, label in enumerate(labels):
        if prefix not in label.split():
            continue
        side = _side(label)
        found.setdefault(side or "net", index)
    if "dr" in found and "cr" in found:
        return {"dr": found["dr"], "cr": found["cr"]}
    return {"net": found["net"]} if "net" in found else {}


def _movement_columns(labels: list[str], used: Iterable[int]) -> dict[str, int]:
    """The period's Debit and Credit columns, when the balances have columns of their own."""
    taken = set(used)
    found: dict[str, int] = {}
    for index, label in enumerate(labels):
        side = _side(label)
        if side and index not in taken and set(label.split()) <= _MOVEMENT_WORDS:
            found.setdefault(side, index)
    return found if len(found) == 2 else {}


def _read_movement(values: list[Any], columns: dict[str, int], row_number: int) -> tuple[Decimal | None, Decimal | None]:
    if not columns:
        return None, None
    try:
        debit, credit = (_amount(values[i], row_number) if i < len(values) else None for i in (columns["dr"], columns["cr"]))
    except TrialBalanceFormatError:
        return None, None  # the balances still import; the row is reported as not adding up
    return abs(debit or _ZERO), abs(credit or _ZERO)


def _read_balance(values: list[Any], columns: dict[str, int], row_number: int) -> Decimal | None:
    def cell(key: str) -> Decimal | None:
        index = columns.get(key)
        return _amount(values[index], row_number) if index is not None and index < len(values) else None

    if "net" in columns:
        return cell("net")
    debit, credit = cell("dr"), cell("cr")
    if debit is None and credit is None:
        return None
    return abs(debit or _ZERO) - abs(credit or _ZERO)


def read_trial_balance(file_bytes: bytes, filename: str | None = None) -> tuple[list[TrialBalanceRow], dict[str, Any]]:
    """A trial balance from an .xlsx workbook, or a .csv when the filename says so."""
    return _read_rows(_load_rows(file_bytes, filename))


def _is_csv(filename: str | None) -> bool:
    return (filename or "").lower().endswith(".csv")


def _load_rows(file_bytes: bytes, filename: str | None = None) -> list[tuple[Any, ...]]:
    if not _is_csv(filename):
        return _load_xlsx_rows(file_bytes)
    try:
        text = bytes(file_bytes).decode("utf-8-sig")
    except UnicodeDecodeError:
        text = bytes(file_bytes).decode("cp1252", errors="replace")
    return [tuple(row) for row in csv.reader(io.StringIO(text))]


def read_trial_balance_xlsx(file_bytes: bytes) -> tuple[list[TrialBalanceRow], dict[str, Any]]:
    """Ledger rows of the active sheet, plus a note of which columns were read."""
    return _read_rows(_load_xlsx_rows(file_bytes))


def _open_workbook(file_bytes: bytes) -> openpyxl.Workbook:
    file_bytes = bytes(file_bytes)
    validate_xlsx_zip(file_bytes)
    try:
        return openpyxl.load_workbook(io.BytesIO(file_bytes), data_only=True, read_only=True)
    except Exception as error:
        raise TrialBalanceFormatError(f"Failed to open the trial balance workbook: {error}") from error


def _load_xlsx_rows(file_bytes: bytes) -> list[tuple[Any, ...]]:
    with contextlib.closing(_open_workbook(file_bytes)) as workbook:
        sheet = workbook.active
        return [tuple(row) for row in sheet.iter_rows(values_only=True)] if sheet is not None else []


@dataclass(frozen=True, slots=True)
class _SheetRead:
    sheets: list[dict[str, Any]]  # every worksheet's name and whether it is hidden; empty for a .csv
    name: str | None  # the sheet read; None for a .csv, or when the user has yet to choose one
    rows: list[tuple[Any, ...]]


def _read_sheet(file_bytes: bytes, filename: str | None, sheet: str | None) -> _SheetRead:
    """The rows of the named sheet, or of the only one. With several sheets and no name, no rows are read."""
    if _is_csv(filename):
        return _SheetRead([], None, _load_rows(file_bytes, filename))
    with contextlib.closing(_open_workbook(file_bytes)) as workbook:
        worksheets = {worksheet.title: worksheet for worksheet in workbook.worksheets}
        sheets = [{"name": name, "hidden": worksheet.sheet_state != "visible"} for name, worksheet in worksheets.items()]
        if sheet is None and len(sheets) == 1:
            sheet = sheets[0]["name"]
        if sheet is None:
            return _SheetRead(sheets, None, [])
        if sheet not in worksheets:
            raise TrialBalanceFormatError(f"The workbook has no sheet named '{sheet}'. Its sheets are: {', '.join(worksheets)}.")
        return _SheetRead(sheets, sheet, [tuple(row) for row in worksheets[sheet].iter_rows(values_only=True)])


def active_sheet_name(file_bytes: bytes, filename: str | None) -> str | None:
    """The sheet read by imports made before the user chose one: the sheet open when the file was saved."""
    if _is_csv(filename):
        return None
    with contextlib.closing(_open_workbook(file_bytes)) as workbook:
        return workbook.active.title if workbook.active is not None else None


def _detect_mapping(rows: list[tuple[Any, ...]]) -> TrialBalanceMapping:
    """The columns the headers name."""
    if not rows:
        raise TrialBalanceFormatError("The trial balance sheet is empty.")

    header_index = _find_header(rows)
    labels = _column_labels(rows, header_index, _header_block(rows, header_index))
    name_col = next(i for i, cell in enumerate(rows[header_index]) if _label(cell) in _NAME_HEADERS)
    code_col = next((i for i, cell in enumerate(rows[header_index]) if _label(cell) in _CODE_HEADERS), None)
    group_cols = [i for i, cell in enumerate(rows[header_index]) if _is_group_header(_label(cell))]
    opening = _balance_columns(labels, "opening")
    closing = _balance_columns(labels, "closing")
    if not closing:
        # A plain 'Particulars | Debit | Credit' or 'Particulars | Balance' sheet is a closing trial balance.
        debit = next((i for i, label in enumerate(labels) if label in {"debit", "dr", "debit amount"}), None)
        credit = next((i for i, label in enumerate(labels) if label in {"credit", "cr", "credit amount"}), None)
        net = next((i for i, label in enumerate(labels) if label in {"balance", "net balance", "amount", "signed balance"}), None)
        if debit is not None and credit is not None and not opening:  # beside an opening balance they are the period's movement
            closing = {"dr": debit, "cr": credit}
        elif net is not None:
            closing = {"net": net}
    if not opening and not closing:
        raise TrialBalanceFormatError(
            "No balance columns found: expected 'Closing Balance' / 'Opening Balance' (one signed column or Debit and Credit), or Debit and Credit."
        )
    movement = _movement_columns(labels, [name_col, *opening.values(), *closing.values()])
    return TrialBalanceMapping(header_row=header_index + 1, name=name_col, code=code_col, groups=group_cols, opening=opening, closing=closing, movement=movement)


def _read_rows(rows: list[tuple[Any, ...]], mapping: TrialBalanceMapping | None = None) -> tuple[list[TrialBalanceRow], dict[str, Any]]:
    """Ledger rows read with the given columns, or with the detected ones."""
    mapping = mapping or _detect_mapping(rows)
    if mapping.header_row > len(rows):
        raise TrialBalanceFormatError(f"The sheet has {len(rows)} rows, so row {mapping.header_row} cannot be its header.")
    name_col, code_col, group_cols, opening, closing = mapping.name, mapping.code, mapping.groups, mapping.opening, mapping.closing
    first_data = _header_block(rows, mapping.header_row - 1)

    # Working columns added to the right of the table (a 'Difference' check) are not part of a heading row.
    table_width = max(name_col, code_col or 0, *opening.values(), *closing.values(), *mapping.movement.values()) + 1
    coded = code_col is not None and any(len(row) > max(name_col, code_col) and row[code_col] not in (None, "") and row[name_col] for row in rows[first_data:])
    result: list[TrialBalanceRow] = []
    section: str | None = None  # without a Group column, the heading row above a ledger is its group
    parent: str | None = None  # the heading above that one, when ledger headings stand in the name column
    statement: str | None = None  # and the last 'Assets' / 'Liability' / 'Income' / 'Expense' heading is its section
    for row_number, row in enumerate(rows[first_data:], first_data + 1):
        values = list(row)
        name = str(values[name_col]).strip() if name_col < len(values) and values[name_col] is not None else ""
        heading = None if group_cols else _section_heading(values[:table_width])
        if heading and (coded or not name) and _section_side(heading):
            statement = heading
        if not name:
            if heading:
                section = parent = heading
            continue
        code = values[code_col] if code_col is not None and code_col < len(values) else None
        if normalise_name(name) in _TOTAL_NAMES or (code_col is not None and code in (None, "") and _label(name).endswith(" total")):
            continue  # 'Sub Group Day Total', 'Grand Day Total': subtotal rows carry no account code
        if heading and coded:
            section = heading  # a name with no code and no figures, where ledgers have codes, is a heading
            continue
        levels = [values[i] for i in group_cols if i < len(values) and values[i] is not None and str(values[i]).strip()]
        group = levels[-1] if levels else (section if not group_cols else None)  # the deepest level of a hierarchy
        headings = [str(level) for level in reversed(levels)] if group_cols else [h for h in (section, parent, statement) if h]
        if isinstance(code, float) and code.is_integer():
            code = int(code)
        debits, credits = _read_movement(values, mapping.movement, row_number)
        result.append(TrialBalanceRow(
            row_number=row_number,
            name=name,
            code=str(code).strip() if code not in (None, "") else None,
            opening=_read_balance(values, opening, row_number) if opening else None,
            closing=_read_balance(values, closing, row_number) if closing else None,
            group=str(group).strip() or None if group is not None else None,
            debits=debits,
            credits=credits,
            side=next((side for heading in headings if (side := _heading_side(heading))), None),  # the closest heading decides
            headings=tuple(dict.fromkeys(headings)),
        ))
    if not result:
        raise TrialBalanceFormatError("The trial balance has no ledger rows under its header.")
    layout = {
        "header_row": mapping.header_row,
        "has_opening": bool(opening),
        "has_closing": bool(closing),
        "has_code": code_col is not None,
        "has_group": bool(group_cols) or any(row.group for row in result),
    }
    return result, layout


def _client_code(account: Any) -> str | None:
    """The ledger's account code. Tally books hold Tally's own GUID there, which no client's sheet carries."""
    code = str(account.external_code or "").strip()
    return code if code and not _TALLY_GUID.fullmatch(code) else None


def _codes_differ(first: TrialBalanceRow, second: TrialBalanceRow) -> bool:
    return bool(first.code and second.code and first.code != second.code)


def _same_ledger_error(first: TrialBalanceRow, second: TrialBalanceRow, name: str) -> TrialBalanceFormatError:
    same_code = first.code and first.code == second.code
    return TrialBalanceFormatError(
        f"Rows {first.row_number} and {second.row_number} " + (f"both have account code '{first.code}'." if same_code else f"are both ledger '{name}'.")
    )


def match_rows(rows: Iterable[TrialBalanceRow], accounts: Iterable[Any]) -> tuple[dict[int, TrialBalanceRow], list[TrialBalanceRow]]:
    """Pair rows with ledger accounts by code, then by name; group and other unknown rows come back unmatched.

    Different codes are different ledgers, even under one name. Only when more of the file's codes contradict the
    books than agree with them are the two numbered differently, and then the names decide.
    Accounts need .id, .name and .external_code. Two rows landing on one account is an error.
    """
    rows, accounts = list(rows), list(accounts)
    by_code = {str(a.external_code).strip(): a for a in accounts if a.external_code not in (None, "")}
    by_name = {normalise_name(a.name): a for a in accounts if a.name}
    found = [by_code.get(row.code) if row.code else None for row in rows]
    claimed = {account.id for account in found if account is not None}
    unknown = {(normalise_name(row.name), row.code) for row, account in zip(rows, found) if row.code and account is None}
    codes_per_name = Counter(name for name, _code in unknown)

    def namesake(row: TrialBalanceRow) -> Any | None:
        """The ledger of the row's name, unless other rows show that the name alone does not identify it."""
        name = normalise_name(row.name)
        account = by_name.get(name)
        if account is not None and row.code and (account.id in claimed or codes_per_name[name] > 1):
            return None
        return account

    named = [namesake(row) if account is None else None for row, account in zip(rows, found)]
    contradicted = [bool(row.code and account is not None and _client_code(account)) for row, account in zip(rows, named)]
    same_numbering = len(rows) - found.count(None) >= sum(contradicted)
    matched: dict[int, TrialBalanceRow] = {}
    unmatched: list[TrialBalanceRow] = []
    for row, by_its_code, by_its_name, contradicts in zip(rows, found, named, contradicted):
        account = by_its_code or (None if contradicts and same_numbering else by_its_name)
        if account is None:
            unmatched.append(row)
            continue
        if account.id in matched:
            raise _same_ledger_error(matched[account.id], row, account.name)
        matched[account.id] = row
    return matched, unmatched


def _with_distinct_names(rows: Iterable[TrialBalanceRow], accounts: Iterable[Any]) -> list[TrialBalanceRow]:
    """The unmatched rows, a coded one whose name is taken carrying its code: a second 'Rent' is 'Rent (5002)'.

    Ledger names are unique within an entity, and rules and reports tell ledgers apart by them.
    """
    taken = {normalise_name(account.name) for account in accounts}
    result: list[TrialBalanceRow] = []
    for row in rows:
        name, copy = row.name, 1
        while row.code and normalise_name(name) in taken:
            name = f"{row.name} ({row.code})" + (f" ({copy})" if copy > 1 else "")
            copy += 1
        taken.add(normalise_name(name))
        result.append(replace(row, name=name))
    return result


def compare_to_books(
    rows: Iterable[TrialBalanceRow],
    accounts: Iterable[Any],
    book_closing: dict[int, Decimal],
    *,
    tolerance: Decimal = Decimal("1.00"),
) -> dict[str, Any]:
    """Each ledger's closing balance in the client's trial balance against the books' closing balance.

    book_closing maps ledger account id to the signed closing from the books (TrialBalanceSnapshot).
    """
    accounts = list(accounts)
    names = {a.id: a.name for a in accounts}
    matched, unmatched = match_rows(rows, accounts)
    unmatched = _with_distinct_names(unmatched, accounts)
    lines: list[dict[str, Any]] = []
    for account_id in sorted(set(matched) | set(book_closing), key=lambda i: normalise_name(names.get(i, ""))):
        row = matched.get(account_id)
        client = row.closing if row is not None else None
        books = book_closing.get(account_id)
        if row is not None and client is None:
            continue  # the row has no closing figure to compare
        difference = (client or _ZERO) - (books or _ZERO)
        if row is None:
            status = "missing_in_client_tb" if abs(books or _ZERO) > tolerance else "agrees"
        elif books is None:
            status = "missing_in_books" if abs(client or _ZERO) > tolerance else "agrees"
        else:
            status = "differs" if abs(difference) > tolerance else "agrees"
        lines.append({
            "ledger_account_id": account_id,
            "name": names.get(account_id, row.name if row else ""),
            "row_number": row.row_number if row else None,
            "client_closing": client,
            "books_closing": books,
            "difference": difference,
            "status": status,
        })
    for row in unmatched:
        if row.closing is not None and abs(row.closing) > tolerance:
            lines.append({
                "ledger_account_id": None,
                "name": row.name,
                "row_number": row.row_number,
                "client_closing": row.closing,
                "books_closing": None,
                "difference": row.closing,
                "status": "not_in_books",
            })
    counts: dict[str, int] = {}
    for line in lines:
        counts[line["status"]] = counts.get(line["status"], 0) + 1
    return {
        "lines": lines,
        "counts": counts,
        "client_total": sum((r.closing or _ZERO for r in matched.values()), _ZERO) + sum((r.closing or _ZERO for r in unmatched), _ZERO),
        "tolerance": tolerance,
    }


@dataclass(frozen=True, slots=True)
class _ImportPlan:
    accounts: dict[int, LedgerAccount]
    matched: dict[int, TrialBalanceRow]  # by ledger account id
    new: list[TrialBalanceRow]
    skipped: list[TrialBalanceRow]

    @property
    def kept(self) -> list[TrialBalanceRow]:
        return [*self.matched.values(), *self.new]


def _fold_nil_copies(rows: list[TrialBalanceRow]) -> tuple[list[TrialBalanceRow], list[TrialBalanceRow]]:
    """Rows to import, and the nil-balance copies dropped because another row is the same ledger.

    'EVER GREEN  CLOTHING' and 'EVER GREEN CLOTHING' are one name here, and one ledger unless their codes differ.
    A dropped copy's debits and credits move to the row that stays; two copies that both carry a balance are left for
    the caller to refuse, and so is a row without a code that has debits or credits when its name has several codes.
    """
    codes: dict[str, set[str]] = {}
    for row in rows:
        if row.code:
            codes.setdefault(normalise_name(row.name), set()).add(row.code)
    shared = {name for name, found in codes.items() if len(found) > 1}
    by_ledger: dict[tuple[str, str | None], list[TrialBalanceRow]] = {}
    for row in rows:
        name = normalise_name(row.name)
        by_ledger.setdefault((name, row.code if name in shared else None), []).append(row)
    kept: list[TrialBalanceRow] = []
    dropped: list[TrialBalanceRow] = []
    for (name, code), copies in by_ledger.items():
        has_copy = len(copies) > 1 or (name in shared and code is None)
        nil = [row for row in copies if not row.opening and not row.closing] if has_copy else []
        stay = [row for row in copies if row not in nil]
        if nil and not stay:
            if not any(row.debits or row.credits for row in nil):
                dropped += nil
                continue
            stay, nil = nil[:1], nil[1:]
        if any(row.debits is not None for row in nil):
            stay[0] = replace(
                stay[0],
                debits=sum((row.debits or _ZERO for row in nil), stay[0].debits or _ZERO),
                credits=sum((row.credits or _ZERO for row in nil), stay[0].credits or _ZERO),
            )
        kept += stay
        dropped += nil
    return sorted(kept, key=lambda row: row.row_number), dropped


def _plan_import(session: Session, entity_id: int, rows: list[TrialBalanceRow]) -> _ImportPlan:
    """Sort the rows into the entity's ledgers, new ledgers and skipped subtotals, without changing anything."""
    group_names = {normalise_name(row.group) for row in rows if row.group}

    def is_subtotal(row: TrialBalanceRow) -> bool:
        # A row with an account code, or under a group of its own name, is a ledger: a group is never inside itself.
        name = normalise_name(row.name)
        return not row.code and name in group_names and name != normalise_name(row.group)

    candidates = [row for row in rows if not is_subtotal(row)]
    candidates, nil_copies = _fold_nil_copies(candidates)
    accounts = {account.id: account for account in session.scalars(select(LedgerAccount).where(LedgerAccount.entity_id == entity_id))}
    matched, unmatched = match_rows(candidates, accounts.values())
    skipped = [row for row in rows if is_subtotal(row)] + nil_copies + [row for row in unmatched if not row.group]
    new = [row for row in unmatched if row.group]
    first_by_code: dict[str, TrialBalanceRow] = {}
    first_by_name: dict[str, TrialBalanceRow] = {}
    for row in new:
        same_code = first_by_code.setdefault(row.code, row) if row.code else row
        same_name = first_by_name.setdefault(normalise_name(row.name), row)
        for other in (same_code, same_name):
            if other is not row and not _codes_differ(other, row):
                raise _same_ledger_error(other, row, row.name)
    if not matched and not new:
        raise TrialBalanceFormatError("No ledgers to import: add a Group column, or import the books' chart of accounts first.")
    return _ImportPlan(accounts, matched, _with_distinct_names(new, accounts.values()), skipped)


def _left_out(plan: _ImportPlan) -> str:
    """Names the skipped rows that carry a balance: they may be ledgers and not group totals. Empty when there are none."""
    rows = [row for row in plan.skipped if row.opening or row.closing]
    if not rows:
        return ""
    names = ", ".join(f"{row.name} (row {row.row_number})" for row in rows[:10])
    return f"Rows not imported that carry a balance: {names}{' and more' if len(rows) > 10 else ''}. A ledger among them needs a Group."


def _imbalance(plan: _ImportPlan, layout: dict[str, Any], tolerance: Decimal) -> str | None:
    """How far debits and credits differ, or None. It never stops an import: scrutiny raises it as a finding."""
    differences = []
    for column in ("opening", "closing"):
        total = sum((row.balance(column) or _ZERO for row in plan.kept), _ZERO)
        if layout[f"has_{column}"] and abs(total) > tolerance:
            differences.append(f"{abs(total):,.2f} in the {column} balances")
    if not differences:
        return None
    return f"Debits and credits differ by {' and '.join(differences)}. {_left_out(plan)}".strip()


def _header_signature(rows: list[tuple[Any, ...]], header_index: int) -> list[str]:
    """The header's labels with numbers masked, so 'Balance 31.03.2025' and 'Balance 31.03.2026' are one layout."""
    labels = [re.sub(r"\d+", "#", label) for label in _column_labels(rows, header_index, _header_block(rows, header_index))]
    while labels and not labels[-1]:
        labels.pop()
    return labels


def _saved_mapping(session: Session, entity_id: int, rows: list[tuple[Any, ...]]) -> TrialBalanceMapping | None:
    """The columns confirmed for this client's last trial balance with the same headers, wherever the header row now sits."""
    saved = session.scalars(select(ImportBatch.source_metadata).where(
        ImportBatch.entity_id == entity_id,
        ImportBatch.source_family == SourceFamily.TRIAL_BALANCE.value,
        ImportBatch.status != BatchStatus.FAILED.value,
    ).order_by(ImportBatch.id.desc()))
    signatures = [_header_signature(rows, index) for index in range(min(len(rows), _PREVIEW_ROWS))]
    for metadata in saved:
        headers = (metadata or {}).get("headers")
        if headers and headers in signatures:
            header_index = signatures.index(headers)
            mapping = TrialBalanceMapping.model_validate({**metadata["mapping"], "header_row": header_index + 1})
            if "movement" in metadata["mapping"]:
                return mapping
            # Confirmed before the movement was read: find its columns now.
            labels = _column_labels(rows, header_index, _header_block(rows, header_index))
            return mapping.model_copy(update={"movement": _movement_columns(labels, [mapping.name, *mapping.opening.values(), *mapping.closing.values()])})
    return None


def detect_trial_balance_mapping(file_bytes: bytes, filename: str | None, sheet: str | None = None) -> TrialBalanceMapping:
    return _detect_mapping(_read_sheet(file_bytes, filename, sheet).rows)


def _cell_text(value: Any) -> str:
    text = value.date().isoformat() if isinstance(value, datetime) else str(value if value is not None else "")
    return text.strip()[:80]


def preview_trial_balance(
    session: Session,
    entity_id: int,
    file_bytes: bytes,
    filename: str | None,
    mapping: TrialBalanceMapping | None = None,
    sheet: str | None = None,
    *,
    tolerance: Decimal = Decimal("1.00"),
) -> dict[str, Any]:
    """The top of the sheet, the columns to read, and what importing with them would do. Writes nothing.

    A workbook with several sheets and none chosen returns only their names, for the user to choose from.
    """
    read = _read_sheet(file_bytes, filename, sheet)
    if read.name is None and len(read.sheets) > 1:
        return {"sheets": read.sheets, "sheet": None, "rows": [], "labels": [], "mapping": None, "origin": "none", "check": None, "warning": None, "error": None}
    rows = read.rows
    if not rows:
        raise TrialBalanceFormatError("The trial balance sheet is empty.")
    origin, error = "chosen", None
    if mapping is None:
        origin, mapping = "saved", _saved_mapping(session, entity_id, rows)
    if mapping is None:
        try:
            origin, mapping = "detected", _detect_mapping(rows)
        except TrialBalanceFormatError as failure:
            origin, error = "none", str(failure)
    check: dict[str, Any] | None = None
    warning: str | None = None  # shown to the user, who may import all the same
    if mapping is not None:
        try:
            parsed, layout = _read_rows(rows, mapping)
            if not layout["has_closing"]:
                raise TrialBalanceFormatError("The trial balance has no closing balance column.")
            plan = _plan_import(session, entity_id, parsed)
            balances = [row.closing or _ZERO for row in plan.kept]
            check = {
                "ledgers": len(plan.kept),
                "new_ledgers": len(plan.new),
                "debit": str(sum((b for b in balances if b > 0), _ZERO)),
                "credit": str(-sum((b for b in balances if b < 0), _ZERO)),
                "skipped": [{"row": row.row_number, "name": row.name} for row in plan.skipped],
            }
            warning = _imbalance(plan, layout, tolerance)
        except TrialBalanceFormatError as failure:
            error = str(failure)
    top = [[_cell_text(value) for value in row] for row in rows[:_PREVIEW_ROWS]]
    width = max((index + 1 for row in top for index, text in enumerate(row) if text), default=0)
    return {
        "sheets": read.sheets,
        "sheet": read.name,
        "rows": [(row + [""] * width)[:width] for row in top],
        # The column labels if that row were the header, so the screen can name columns when the user moves it.
        "labels": [(_column_labels(rows, index, _header_block(rows, index)) + [""] * width)[:width] for index in range(len(top))],
        "mapping": mapping.model_dump() if mapping else None,
        "origin": origin,
        "check": check,
        "warning": warning,
        "error": error,
    }


def normalize_trial_balance(
    session: Session,
    batch: ImportBatch,
    file_bytes: bytes,
    mapping: TrialBalanceMapping | None = None,
    sheet: str | None = None,
    *,
    tolerance: Decimal = Decimal("1.00"),
) -> dict[str, Any]:
    """Persist a client trial balance as its period's snapshots: the dataset when there are no vouchers.

    Rows match the entity's ledgers by code, then name. A row the books lack becomes a ledger under its Group,
    named with its code when another ledger has the name;
    a row with no Group, or without an account code whose name is another row's Group, is a group subtotal and is skipped.
    Kept rows that do not balance are imported with a warning naming the skipped rows that carry a balance, and scrutiny raises
    the difference as a finding, so a real ledger skipped by mistake does not vanish.
    A mapping the user confirmed is kept on the batch and offered for the client's next file with the same headers.
    Only the named sheet is read; a workbook with several sheets and no name is refused.
    """
    read = _read_sheet(file_bytes, batch.original_filename, sheet)
    if read.name is None and len(read.sheets) > 1:
        raise TrialBalanceFormatError(f"Choose the sheet to read. This workbook has: {', '.join(item['name'] for item in read.sheets)}.")
    if read.name is not None:
        batch.source_metadata = {**(batch.source_metadata or {}), "sheet": read.name}
    rows, layout = _read_rows(read.rows, mapping)
    if not layout["has_closing"]:
        raise TrialBalanceFormatError("The trial balance has no closing balance column.")
    if mapping is not None:
        batch.source_metadata = {
            **(batch.source_metadata or {}),
            "mapping": mapping.model_dump(),
            "headers": _header_signature(read.rows, mapping.header_row - 1),
        }
    plan = _plan_import(session, batch.entity_id, rows)
    imbalance = _imbalance(plan, layout, tolerance)
    accounts, skipped = plan.accounts, plan.skipped
    # With no other source, the chart itself came from earlier trial balances, so a revised one corrects its groups.
    tb_only = session.scalar(select(ImportBatch.id).where(
        ImportBatch.entity_id == batch.entity_id,
        ImportBatch.status != BatchStatus.FAILED.value,
        ImportBatch.source_family.is_distinct_from(SourceFamily.TRIAL_BALANCE.value),
    ).limit(1)) is None and not any(knows_reserved_names(account.group_path) for account in accounts.values())
    renumbered = [
        f"{account.name} ({row.code} in the file, {code} in the books)"
        for account, row in ((accounts[account_id], row) for account_id, row in plan.matched.items())
        if row.code and (code := _client_code(account)) and code != row.code
    ]
    kept: list[tuple[LedgerAccount, TrialBalanceRow]] = []
    for account_id, row in plan.matched.items():
        account = accounts[account_id]
        if row.group and (tb_only or not account.group_name):
            account.group_name = row.group  # never overwrite the books' chart
            account.group_path = account_group_path(list(row.headings))
        if row.group and (tb_only or not account.normal_balance):
            account.normal_balance = row.side
        kept.append((account, row))
    for row in plan.new:
        account = LedgerAccount(entity_id=batch.entity_id, name=row.name, external_code=row.code, group_name=row.group, group_path=account_group_path(list(row.headings)), normal_balance=row.side)
        session.add(account)
        kept.append((account, row))
    session.flush()
    has_movement = any(row.debits is not None for row in rows)
    untied: list[str] = []
    for account, row in kept:
        opening = row.opening or _ZERO
        closing = row.closing or _ZERO
        movement = closing - opening
        # Without the period's own debits and credits, the net change stands on one side.
        debits, credits = max(movement, _ZERO), max(-movement, _ZERO)
        if row.debits is not None and row.credits is not None and abs(row.debits - row.credits - movement) <= _PAISA_ROUNDING:
            debits, credits = row.debits, row.credits
        elif has_movement:
            untied.append(row.name)
        session.add(TrialBalanceSnapshot(
            import_batch_id=batch.id,
            entity_id=batch.entity_id,
            ledger_account_id=account.id,
            period_start=batch.coverage_start,
            period_end=batch.coverage_end,
            opening_balance=opening,
            total_debits=debits,
            total_credits=credits,
            closing_balance=closing,
        ))
    warnings = [] if layout["has_opening"] else ["The trial balance has no opening balance column: opening balances are taken as zero."]
    if imbalance:
        warnings.insert(0, f"{imbalance} Scrutiny raises the difference as a finding.")
    if renumbered:
        warnings.append(
            f"Matched by name although the account code differs from the books: {', '.join(renumbered[:10])}{' and more' if len(renumbered) > 10 else ''}."
        )
    if untied:
        warnings.append(
            f"Opening plus debits less credits does not give the closing balance for {len(untied)} ledger(s), so their net change is used instead: "
            + ", ".join(untied[:10]) + (" and more" if len(untied) > 10 else "") + "."
        )
    report = {
        "parser": "trial_balance",
        "source_family": SourceFamily.TRIAL_BALANCE.value,
        "layout": layout,
        "input_rows": len(rows),
        "imported_rows": len(kept),
        "created_accounts": sorted(row.name for row in plan.new),
        "skipped_rows": [{"row": row.row_number, "name": row.name} for row in skipped],
        "left_out": _left_out(plan) if imbalance else "",
        "warnings": warnings,
        "errors": [],
        "readiness": "READY_WITH_WARNINGS" if warnings else "READY",
    }
    session.flush()
    activate_import_batch(session, batch, validation_report=report)
    return report
