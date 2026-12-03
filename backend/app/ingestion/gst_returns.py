"""Parser for the GSTR-2B Excel downloaded from the GST portal.

No GSP integration is available, so this reads the file a taxpayer downloads
from the GST portal. Layout is checked by header labels, never by fixed cell
positions, and anything unexpected raises ValueError instead of importing a
partial file.
"""

from __future__ import annotations

import re
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from app.ingestion import limits

TAX_HEADS = ("igst", "cgst", "sgst", "cess")

# GSTR-2B Excel ---------------------------------------------------------------

_SUMMARY_SHEETS = {"Read me", "ITC Available", "ITC not available", "ITC Reversal", "ITC Rejected"}
# Detail sheets imported as reconciliation rows. Any other detail sheet that holds rows is rejected.
_SUPPORTED_SHEETS = {"B2B": "Invoice", "B2B-CDNR": None, "B2B(Rejected)": "Invoice"}
_BASE_FIELDS = ("gstin", "invoice_number", "invoice_date", "invoice_value", "taxable_amount", *TAX_HEADS)
_REQUIRED = {
    "B2B": (*_BASE_FIELDS, "reverse_charge", "itc"),
    "B2B-CDNR": (*_BASE_FIELDS, "document_type", "reverse_charge", "itc"),
    "B2B(Rejected)": _BASE_FIELDS,
}
_LABELS = {
    "gstinofsupplier": "gstin",
    "tradelegalname": "supplier_name",  # not "vendor": book ledger names rarely equal the registered name
    "invoicenumber": "invoice_number",
    "notenumber": "invoice_number",
    "invoicetype": "invoice_type",
    "notetype": "document_type",
    "notesupplytype": "invoice_type",
    "invoicedate": "invoice_date",
    "notedate": "invoice_date",
    "invoicevalue": "invoice_value",
    "notevalue": "invoice_value",
    "placeofsupply": "place_of_supply",
    "supplyattractreversecharge": "reverse_charge",
    "taxablevalue": "taxable_amount",
    "itcavailability": "itc",
    "reason": "itc_reason",
    "remarks": "remarks",
    "applicableoftaxrate": "applicable_tax_rate_pct",
    "source": "supplier_source",
    "irn": "supplier_irn",  # not "irn": books seldom record a supplier's IRN, so the IRN rules would flag every e-invoice
    "irndate": "supplier_irn_date",
}
_TAX_LABELS = {"integratedtax": "igst", "centraltax": "cgst", "stateuttax": "sgst", "cess": "cess"}
_TIE_OUT_HEADING = "b2binvoicesims"


def _key(value: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", str(value or "").lower())


def _money(value: Any, where: str) -> Decimal:
    if value in (None, ""):
        return Decimal("0")
    try:
        return Decimal(str(value).replace(",", "").strip())
    except InvalidOperation as exc:
        raise ValueError(f"{where}: '{value}' is not an amount") from exc


def is_gstr2b_workbook(workbook: Any) -> bool:
    names = set(workbook.sheetnames)
    if not {"Read me", "ITC Available", "B2B"} <= names:
        return False
    first = next(workbook["Read me"].iter_rows(min_row=1, max_row=1, values_only=True), ())
    return bool(first) and "GSTR-2B" in str(first[0] or "")


def _column_fields(sheet: str, parents: tuple, children: tuple) -> dict[int, str]:
    fields: dict[int, str] = {}
    parent = ""
    for index in range(max(len(parents), len(children))):
        top = parents[index] if index < len(parents) else None
        sub = children[index] if index < len(children) else None
        if top not in (None, ""):
            parent = _key(top)
        if sub in (None, ""):
            field = _LABELS.get(_key(top))
            key = _key(top)
            if field is None and key.startswith("gstr") and key.endswith("filingdate"):
                field = "supplier_filing_date"
            elif field is None and key.startswith("gstr") and key.endswith("period"):
                field = "supplier_return_period"
        elif parent == "taxamount":
            field = _TAX_LABELS.get(_key(sub))
        elif _key(sub) in _TAX_LABELS:
            field = None  # tax columns under another heading, e.g. the taxpayer's ITC-reduction input
        else:
            field = _LABELS.get(_key(sub))
        if field and field not in fields.values():
            fields[index] = field
    missing = [name for name in _REQUIRED[sheet] if name not in fields.values()]
    if missing:
        raise ValueError(f"GSTR-2B sheet '{sheet}' is missing expected columns for: {', '.join(missing)}")
    return fields


def _sheet_rows(sheet) -> list[tuple]:
    rows, columns = sheet.max_row or 0, sheet.max_column or 0
    if rows > limits.MAX_XLSX_ROWS or columns > limits.MAX_XLSX_COLUMNS or rows * columns > limits.MAX_XLSX_CELLS:
        raise ValueError(f"GSTR-2B sheet '{sheet.title}' exceeds the maximum row, column, or cell limit")
    return list(sheet.iter_rows(values_only=True))


def _filled(row: tuple) -> bool:
    return any(value not in (None, "") for value in row)


def _read_me(workbook: Any) -> dict[str, str]:
    labels = {"financialyear": "financial_year", "taxperiod": "tax_period", "gstin": "gstin", "legalname": "legal_name"}
    found: dict[str, str] = {}
    for row in _sheet_rows(workbook["Read me"])[3:10]:
        field = labels.get(_key(row[0] if row else None))
        value = next((str(v).strip() for v in row[1:] if v not in (None, "")), None)
        if field and value:
            found[field] = value
    missing = [name for name in ("financial_year", "tax_period", "gstin") if name not in found]
    if missing:
        raise ValueError(f"GSTR-2B 'Read me' sheet is missing: {', '.join(missing)}")
    return found


def _detail_rows(sheet_name: str, rows: list[tuple], header: dict[str, str]) -> list[dict[str, Any]]:
    if len(rows) < 6 or "gstinofsupplier" not in {_key(value) for value in rows[4]}:
        raise ValueError(f"GSTR-2B sheet '{sheet_name}' does not have the expected header in rows 5-6")
    fields = _column_fields(sheet_name, rows[4], rows[5])
    parsed = []
    for excel_row, values in enumerate(rows[6:], start=7):
        if not _filled(values):
            continue
        where = f"GSTR-2B sheet '{sheet_name}' row {excel_row}"
        item: dict[str, Any] = {"row_id": f"2B:{sheet_name}:{excel_row}", "section": sheet_name, "return_period": header["tax_period"]}
        for index, field in fields.items():
            value = values[index] if index < len(values) else None
            item[field] = str(value).strip() if isinstance(value, str) else value
        for field in ("invoice_value", "taxable_amount"):
            if item.get(field) in (None, ""):
                raise ValueError(f"{where}: {field} is blank")  # the tie-out covers tax heads only, so a deleted value would pass as zero
        for field in ("invoice_value", "taxable_amount", *TAX_HEADS):
            item[field] = _money(item.get(field), f"{where} {field}")
        if not str(item.get("gstin") or "").strip() or not str(item.get("invoice_number") or "").strip():
            raise ValueError(f"{where}: supplier GSTIN and document number are required")
        try:
            datetime.strptime(str(item.get("invoice_date") or ""), "%d/%m/%Y")
        except ValueError as exc:
            raise ValueError(f"{where}: document date '{item.get('invoice_date')}' is not dd/mm/yyyy") from exc
        item.setdefault("document_type", _SUPPORTED_SHEETS[sheet_name])
        if sheet_name == "B2B(Rejected)":
            item["ims_status"] = "Rejected"
        item["tax_amount"] = sum((item[head] for head in TAX_HEADS), Decimal("0"))
        parsed.append(item)
    return parsed


def _check_tie_out(workbook: Any, b2b_rows: list[dict[str, Any]]) -> dict[str, str]:
    """The portal's own summary must equal the invoices it summarises; a mismatch means an edited or truncated file."""
    rows = _sheet_rows(workbook["ITC Available"])
    labels = next(([_key(value) for value in row] for row in rows if "heading" in {_key(value) for value in row}), None)
    if labels is None:
        raise ValueError("GSTR-2B 'ITC Available' sheet has no 'Heading' header row")
    columns = {head: labels.index(label) for label, head in _TAX_LABELS.items() if label in labels}
    missing = [head for head in TAX_HEADS if head not in columns]
    if missing:
        raise ValueError(f"GSTR-2B 'ITC Available' sheet is missing tax columns for: {', '.join(missing)}")
    heading = labels.index("heading")
    summary = next((row for row in rows if len(row) > heading and _key(row[heading]) == _TIE_OUT_HEADING), None)
    if summary is None:
        raise ValueError("GSTR-2B 'ITC Available' sheet has no 'B2B - Invoices (IMS)' row")
    eligible = [row for row in b2b_rows if _key(row.get("reverse_charge")) == "no" and _key(row.get("itc")) == "yes"]
    totals = {}
    for head in TAX_HEADS:
        value = summary[columns[head]] if columns[head] < len(summary) else None
        expected = _money(value, f"GSTR-2B 'ITC Available' {head}")
        actual = sum((row[head] for row in eligible), Decimal("0"))
        if abs(expected - actual) > Decimal("0.01"):
            raise ValueError(f"GSTR-2B B2B invoices ({head} {actual}) do not add up to the ITC Available summary ({expected}); the file may have been edited or truncated")
        totals[head] = format(expected.quantize(Decimal("0.01")), "f")
    return totals


def parse_gstr2b_workbook(workbook: Any) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    header = _read_me(workbook)
    rows: list[dict[str, Any]] = []
    sections: dict[str, int] = {}
    for name in workbook.sheetnames:
        if name in _SUMMARY_SHEETS:
            continue
        sheet_rows = _sheet_rows(workbook[name])
        if name in _SUPPORTED_SHEETS:
            parsed = _detail_rows(name, sheet_rows, header)
            rows.extend(parsed)
            sections[name] = len(parsed)
            continue
        amended = len(sheet_rows) > 4 and sheet_rows[4] and _key(sheet_rows[4][0]) == "originaldetails"
        filled = sum(1 for row in sheet_rows[7 if amended else 6:] if _filled(row))
        if filled:
            raise ValueError(f"GSTR-2B sheet '{name}' has {filled} row(s); this section is not supported yet")
    tie_out = _check_tie_out(workbook, [row for row in rows if row["section"] == "B2B"])
    return rows, {"source_family": "gstr2b_portal", **header, "sections": sections, "itc_available_b2b": tie_out}
