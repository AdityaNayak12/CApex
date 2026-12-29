"""The GST purchase register SAP exports: one row per invoice item, headings cut to ten letters, all GSTINs of the company in one file."""

from __future__ import annotations

from collections import Counter
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Iterator, Mapping, Sequence

from app.ingestion.gst_returns import TAX_HEADS, _filled, _key, _money

SOURCE_FAMILY = "sap_purchase_register"
# shortcut: headings are those of one client's SAP export; add another layout's names here when one is uploaded.
_REQUIRED = {
    "docnum": "voucher_number",
    "gstinsupplier": "gstin",
    "gstinreceiver": "receiver_gstin",
    "reference": "invoice_number",
    "documentda": "invoice_date",
    "taxableval": "taxable_amount",
    "igstamount": "igst",
    "cgstamount": "cgst",
    "sgstamount": "sgst",
}
_OPTIONAL = {
    "docyear": "voucher_year",
    "cocode": "company_code",
    "documentt": "voucher_type",
    "legalname": "supplier",
    "postingda": "posting_date",
    "invoicecat": "category",
    "drcrnotety": "note_type",
    "isreversec": "reverse_charge",
    "itceligibi": "itc_eligibility",
    "ugstamount": "utgst",
    "cessamount": "cess",
    "glaccount": "gl_account",
}
_DOCUMENT = ("company_code", "voucher_year", "voucher_number", "receiver_gstin", "gstin", "invoice_number")
_TAXES = ("igst", "cgst", "sgst", "utgst", "cess")


def header_row(values: Sequence[Sequence[Any]]) -> int | None:
    """Index of the SAP heading row in the first rows of a sheet, or None when it is another kind of file."""
    return next((index for index, row in enumerate(values[:15]) if _REQUIRED.keys() <= {_key(cell) for cell in row}), None)


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _date(value: Any) -> str:
    if isinstance(value, (datetime, date)):
        return value.strftime("%Y-%m-%d")
    try:
        return datetime.strptime(_text(value), "%d.%m.%Y").date().isoformat()
    except ValueError:
        return _text(value)  # shown as it is: matching does not use the date


def _amount(value: Any, where: str) -> Decimal:
    text = _text(value)
    return _money(f"-{text[:-1]}" if text.endswith("-") else text, where)  # SAP writes the minus sign last


def _items(values: Sequence[Sequence[Any]], header: int, columns: Mapping[str, int], number_field: str, unnumbered: list[int]) -> Iterator[tuple[int, dict[str, Any], dict[str, str], dict[str, Decimal]]]:
    """Each item row as (sheet row, cells, texts, amounts); rows without a document number go to unnumbered."""
    for number, cells in enumerate(values[header + 1:], start=header + 2):
        if not _filled(cells):
            continue
        item = {field: cells[index] if index < len(cells) else None for field, index in columns.items()}
        if not _text(item[number_field]):
            unnumbered.append(number)
            continue
        text = {field: _text(value).upper() if field.endswith("gstin") else _text(value) for field, value in item.items()}
        amounts = {field: _amount(item.get(field), f"SAP register row {number} {field}") for field in ("taxable_amount", *_TAXES)}
        amounts["sgst"] += amounts.pop("utgst")
        yield number, item, text, amounts


def _unnumbered_note(rows: list[int], what: str) -> list[str]:
    return [f"{len(rows)} row(s) without {what} number were not read (first: row {rows[0]})."] if rows else []


def parse_purchase_register(values: Sequence[Sequence[Any]], header: int) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """One row per SAP document, in 2B terms (credit notes positive)."""
    names = {**_REQUIRED, **_OPTIONAL}
    columns: dict[str, int] = {}
    for index, heading in enumerate(values[header]):
        if _key(heading) in names:
            columns.setdefault(names[_key(heading)], index)
    documents: dict[tuple[str, ...], dict[str, Any]] = {}
    ledgers: dict[tuple[str, ...], list[str]] = {}
    unnumbered: list[int] = []
    for number, item, text, amounts in _items(values, header, columns, "voucher_number", unnumbered):
        key = tuple(text.get(field, "") for field in _DOCUMENT)
        document = documents.get(key)
        if document is None:
            note = text.get("category", "").upper().endswith("CDN")
            document = documents[key] = {
                "row_id": f"SAP:{text['voucher_number']}:{number}",
                **{field: text.get(field, "") for field in ("gstin", "supplier", "receiver_gstin", "invoice_number", "voucher_number", "voucher_type", "itc_eligibility", "reverse_charge")},
                "document_type": {"C": "Credit Note", "D": "Debit Note"}.get(text.get("note_type", "").upper(), "Credit / Debit Note") if note else "Invoice",
                "invoice_date": _date(item["invoice_date"]),
                "posting_date": _date(item.get("posting_date")),
                **dict.fromkeys(("taxable_amount", *TAX_HEADS), Decimal("0")),
            }
            ledgers[key] = []
        for field, amount in amounts.items():
            document[field] += amount
        if text.get("gl_account") and text["gl_account"] not in ledgers[key]:
            ledgers[key].append(text["gl_account"])
    for key, document in documents.items():
        document["tax_amount"] = sum((document[head] for head in TAX_HEADS), Decimal("0"))
        # Not SAP's DOCUMENTVA: that column is about twice the invoice on many documents. Under reverse charge the supplier bills no tax.
        reverse_charge = document["reverse_charge"].upper().startswith("Y")
        document["invoice_value"] = document["taxable_amount"] + (Decimal("0") if reverse_charge else document["tax_amount"])
        document["taxable_ledger"] = ", ".join(ledgers[key])
    return list(documents.values()), {"source_family": SOURCE_FAMILY, "receiver_gstins": dict(Counter(row["receiver_gstin"] for row in documents.values())), "notes": _unnumbered_note(unnumbered, "a document")}
