"""Read a trial balance exported to Excel (Tally, Busy, Zoho, hand-made) and compare it to the books.

Balances are signed debit-positive, the same convention as BalanceCheckpoint and TrialBalanceSnapshot.
"""

from __future__ import annotations

import csv
import io
import re
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable, Literal

import openpyxl
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import ImportBatch, LedgerAccount, TrialBalanceSnapshot
from app.ingestion.batches import activate_import_batch
from app.ingestion.limits import validate_xlsx_zip
from app.ingestion.schema import BatchStatus, SourceFamily
from app.rules.account_groups import UnrecognizedAccountGroupError, resolve_normal_balance

BalanceColumn = Literal["opening", "closing"]

_NAME_HEADERS = {"particulars", "ledger", "ledger name", "ledger account", "account", "account name", "account head", "name", "description", "a c name"}
_GROUP_HEADERS = {"group", "group name", "under", "parent", "parent group", "account group", "primary group"}
_CODE_HEADERS = {"code", "account code", "ledger code", "gl code", "account no", "account number", "acc", "a c no", "a c code"}
_TOTAL_NAMES = {"total", "totals", "grand total", "net total", "difference in opening balances"}
_HEADER_SCAN_ROWS = 20
_HEADER_DEPTH = 3
_SIDE_HEADERS = {"debit", "credit", "dr", "cr", "debit amount", "credit amount"}
_ZERO = Decimal("0")


class TrialBalanceFormatError(ValueError):
    """The workbook is not a trial balance this reader understands."""


@dataclass(frozen=True, slots=True)
class TrialBalanceRow:
    row_number: int
    name: str
    code: str | None
    opening: Decimal | None
    closing: Decimal | None
    group: str | None = None

    def balance(self, column: BalanceColumn) -> Decimal | None:
        return self.opening if column == "opening" else self.closing


def normalise_name(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip().casefold()


def _label(value: Any) -> str:
    text = re.sub(r"[^a-z0-9 ]+", " ", normalise_name(value)).strip()
    text = re.sub(r"\b(opbal|opening|closing)(debit|credit|balance)\b", r"\1 \2", text)  # 'OpbalDebit', 'ClosingBalance'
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
        raise TrialBalanceFormatError(f"Row {row_number}: {value!r} is not an amount.") from None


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
    if not (filename or "").lower().endswith(".csv"):
        return read_trial_balance_xlsx(file_bytes)
    try:
        text = bytes(file_bytes).decode("utf-8-sig")
    except UnicodeDecodeError:
        text = bytes(file_bytes).decode("cp1252", errors="replace")
    return _read_rows([tuple(row) for row in csv.reader(io.StringIO(text))])


def read_trial_balance_xlsx(file_bytes: bytes) -> tuple[list[TrialBalanceRow], dict[str, Any]]:
    """Ledger rows of the active sheet, plus a note of which columns were read."""
    file_bytes = bytes(file_bytes)
    validate_xlsx_zip(file_bytes)
    try:
        workbook = openpyxl.load_workbook(io.BytesIO(file_bytes), data_only=True, read_only=True)
    except Exception as error:
        raise TrialBalanceFormatError(f"Failed to open the trial balance workbook: {error}") from error
    try:
        sheet = workbook.active
        rows = [tuple(row) for row in sheet.iter_rows(values_only=True)] if sheet is not None else []
    finally:
        workbook.close()
    return _read_rows(rows)


def _read_rows(rows: list[tuple[Any, ...]]) -> tuple[list[TrialBalanceRow], dict[str, Any]]:
    if not rows:
        raise TrialBalanceFormatError("The trial balance sheet is empty.")

    header_index = _find_header(rows)
    first_data = _header_block(rows, header_index)
    labels = _column_labels(rows, header_index, first_data)
    name_col = next(i for i, cell in enumerate(rows[header_index]) if _label(cell) in _NAME_HEADERS)
    code_col = next((i for i, cell in enumerate(rows[header_index]) if _label(cell) in _CODE_HEADERS), None)
    group_cols = [i for i, cell in enumerate(rows[header_index]) if _is_group_header(_label(cell))]
    group_col = group_cols[-1] if group_cols else None
    opening = _balance_columns(labels, "opening")
    closing = _balance_columns(labels, "closing")
    if not closing:
        # A plain 'Particulars | Debit | Credit' or 'Particulars | Balance' sheet is a closing trial balance.
        debit = next((i for i, label in enumerate(labels) if label in {"debit", "dr", "debit amount"}), None)
        credit = next((i for i, label in enumerate(labels) if label in {"credit", "cr", "credit amount"}), None)
        net = next((i for i, label in enumerate(labels) if label in {"balance", "net balance", "amount", "signed balance"}), None)
        if debit is not None and credit is not None:
            closing = {"dr": debit, "cr": credit}
        elif net is not None:
            closing = {"net": net}
    if not opening and not closing:
        raise TrialBalanceFormatError(
            "No balance columns found: expected 'Closing Balance' / 'Opening Balance' (one signed column or Debit and Credit), or Debit and Credit."
        )

    # Working columns added to the right of the table (a 'Difference' check) are not part of a heading row.
    table_width = max(name_col, code_col or 0, *opening.values(), *closing.values()) + 1
    result: list[TrialBalanceRow] = []
    section: str | None = None  # without a Group column, the heading row above a ledger is its group
    for row_number, row in enumerate(rows[first_data:], first_data + 1):
        values = list(row)
        name = str(values[name_col]).strip() if name_col < len(values) and values[name_col] is not None else ""
        if not name:
            if group_col is None:
                section = _section_heading(values[:table_width]) or section
            continue
        code = values[code_col] if code_col is not None and code_col < len(values) else None
        if normalise_name(name) in _TOTAL_NAMES or (code_col is not None and code in (None, "") and _label(name).endswith(" total")):
            continue  # 'Sub Group Day Total', 'Grand Day Total': subtotal rows carry no account code
        levels = [values[i] for i in group_cols if i < len(values) and values[i] is not None and str(values[i]).strip()]
        group = levels[-1] if levels else (section if group_col is None else None)  # the deepest level of a hierarchy
        if isinstance(code, float) and code.is_integer():
            code = int(code)
        result.append(TrialBalanceRow(
            row_number=row_number,
            name=name,
            code=str(code).strip() if code not in (None, "") else None,
            opening=_read_balance(values, opening, row_number) if opening else None,
            closing=_read_balance(values, closing, row_number) if closing else None,
            group=str(group).strip() or None if group is not None else None,
        ))
    if not result:
        raise TrialBalanceFormatError("The trial balance has no ledger rows under its header.")
    layout = {
        "header_row": header_index + 1,
        "has_opening": bool(opening),
        "has_closing": bool(closing),
        "has_code": code_col is not None,
        "has_group": group_col is not None or any(row.group for row in result),
    }
    return result, layout


def match_rows(rows: Iterable[TrialBalanceRow], accounts: Iterable[Any]) -> tuple[dict[int, TrialBalanceRow], list[TrialBalanceRow]]:
    """Pair rows with ledger accounts by code, then by name; group and other unknown rows come back unmatched.

    Accounts need .id, .name and .external_code. Two rows landing on one account is an error.
    """
    accounts = list(accounts)
    by_code = {str(a.external_code).strip(): a for a in accounts if a.external_code not in (None, "")}
    by_name = {normalise_name(a.name): a for a in accounts if a.name}
    matched: dict[int, TrialBalanceRow] = {}
    unmatched: list[TrialBalanceRow] = []
    for row in rows:
        account = (by_code.get(row.code) if row.code else None) or by_name.get(normalise_name(row.name))
        if account is None:
            unmatched.append(row)
            continue
        if account.id in matched:
            raise TrialBalanceFormatError(
                f"Rows {matched[account.id].row_number} and {row.row_number} are both ledger '{account.name}'."
            )
        matched[account.id] = row
    return matched, unmatched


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


def _normal_balance(group: str) -> str | None:
    try:
        return resolve_normal_balance([], group)
    except UnrecognizedAccountGroupError:
        return None


def normalize_trial_balance(session: Session, batch: ImportBatch, file_bytes: bytes, *, tolerance: Decimal = Decimal("1.00")) -> dict[str, Any]:
    """Persist a client trial balance as its period's snapshots: the dataset when there are no vouchers.

    Rows match the entity's ledgers by code, then name. A row the books lack becomes a ledger under its Group;
    a row with no Group, or without an account code whose name is another row's Group, is a group subtotal and is skipped.
    The kept rows must balance, so a real ledger skipped by mistake fails the upload instead of vanishing.
    """
    rows, layout = read_trial_balance(file_bytes, batch.original_filename)
    if not layout["has_closing"]:
        raise TrialBalanceFormatError("The trial balance has no closing balance column.")
    group_names = {normalise_name(row.group) for row in rows if row.group}

    def is_subtotal(row: TrialBalanceRow) -> bool:
        # A row with an account code, or under a group of its own name, is a ledger: a group is never inside itself.
        name = normalise_name(row.name)
        return not row.code and name in group_names and name != normalise_name(row.group)

    candidates = [row for row in rows if not is_subtotal(row)]
    names = Counter(normalise_name(row.name) for row in candidates)
    # 'EVER GREEN  CLOTHING' and 'EVER GREEN CLOTHING' are one name here; a nil copy carries nothing, so drop it.
    nil_copies = [row for row in candidates if names[normalise_name(row.name)] > 1 and not row.opening and not row.closing]
    candidates = [row for row in candidates if row not in nil_copies]
    accounts = {account.id: account for account in session.scalars(select(LedgerAccount).where(LedgerAccount.entity_id == batch.entity_id))}
    matched, unmatched = match_rows(candidates, accounts.values())
    skipped = [row for row in rows if is_subtotal(row)] + nil_copies + [row for row in unmatched if not row.group]
    # With no other source, the chart itself came from earlier trial balances, so a revised one corrects its groups.
    tb_only = session.scalar(select(ImportBatch.id).where(
        ImportBatch.entity_id == batch.entity_id,
        ImportBatch.status != BatchStatus.FAILED.value,
        ImportBatch.source_family.is_distinct_from(SourceFamily.TRIAL_BALANCE.value),
    ).limit(1)) is None and not any(account.group_path for account in accounts.values())
    kept: list[tuple[LedgerAccount, TrialBalanceRow]] = []
    for account_id, row in matched.items():
        account = accounts[account_id]
        if row.group and (not account.group_name or (tb_only and account.group_name != row.group)):
            account.group_name = row.group  # never overwrite the books' chart
            if tb_only or not account.normal_balance:
                account.normal_balance = _normal_balance(row.group)
        kept.append((account, row))
    created: dict[str, TrialBalanceRow] = {}
    for row in unmatched:
        if not row.group:
            continue
        key = normalise_name(row.name)
        if key in created:
            raise TrialBalanceFormatError(f"Rows {created[key].row_number} and {row.row_number} are both ledger '{row.name}'.")
        created[key] = row
        account = LedgerAccount(entity_id=batch.entity_id, name=row.name, external_code=row.code, group_name=row.group, normal_balance=_normal_balance(row.group))
        session.add(account)
        kept.append((account, row))
    if not kept:
        raise TrialBalanceFormatError("No ledgers to import: add a Group column, or import the books' chart of accounts first.")
    for column in ("opening", "closing"):
        total = sum((row.balance(column) or _ZERO for _account, row in kept), _ZERO)
        if layout[f"has_{column}"] and abs(total) > tolerance:
            weighed = [row for row in skipped if row.opening or row.closing]  # a nil row cannot explain a difference
            names = ", ".join(row.name for row in weighed[:10])
            raise TrialBalanceFormatError(
                f"Debits and credits in the {column} balances differ by {abs(total):,.2f}."
                + (f" Rows skipped as groups: {names}{' and more' if len(weighed) > 10 else ''}. A ledger among them needs a Group." if weighed else "")
            )
    session.flush()
    for account, row in kept:
        opening = row.opening or _ZERO
        closing = row.closing or _ZERO
        movement = closing - opening
        session.add(TrialBalanceSnapshot(
            import_batch_id=batch.id,
            entity_id=batch.entity_id,
            ledger_account_id=account.id,
            period_start=batch.coverage_start,
            period_end=batch.coverage_end,
            opening_balance=opening,
            # shortcut: net movement on one side, not gross Dr/Cr; read the 'Transactions' columns when a rule needs turnover.
            total_debits=max(movement, _ZERO),
            total_credits=max(-movement, _ZERO),
            closing_balance=closing,
        ))
    warnings = [] if layout["has_opening"] else ["The trial balance has no opening balance column: opening balances are taken as zero."]
    report = {
        "parser": "trial_balance",
        "source_family": SourceFamily.TRIAL_BALANCE.value,
        "layout": layout,
        "input_rows": len(rows),
        "imported_rows": len(kept),
        "created_accounts": sorted(row.name for row in created.values()),
        "skipped_rows": [{"row": row.row_number, "name": row.name} for row in skipped],
        "warnings": warnings,
        "errors": [],
        "readiness": "READY_WITH_WARNINGS" if warnings else "READY",
    }
    session.flush()
    activate_import_batch(session, batch, validation_report=report)
    return report
