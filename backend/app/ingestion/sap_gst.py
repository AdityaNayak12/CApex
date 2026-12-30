"""The GST purchase and sales registers SAP exports: one row per invoice item, most headings cut to ten letters, all GSTINs of the company in one file."""

from __future__ import annotations

from collections import Counter
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Iterator, Mapping, Sequence

from app.ingestion.gst_returns import TAX_HEADS, _filled, _key, _money

SOURCE_FAMILY = "sap_purchase_register"
SALES_FAMILY = "sap_sales_register"
# shortcut: headings are those of one client's SAP export; add another layout's names here when one is uploaded.
_REQUIRED = {
    "Doc Num": "voucher_number",
    "GSTIN_SUPPLIER": "gstin",
    "GSTIN_RECEIVER": "receiver_gstin",
    "Reference": "invoice_number",
    "DOCUMENTDA": "invoice_date",
    "TAXABLEVAL": "taxable_amount",
    "IGSTAMOUNT": "igst",
    "CGSTAMOUNT": "cgst",
    "SGSTAMOUNT": "sgst",
}
# heading -> (field, what is lost without it)
_OPTIONAL = {
    "DOC_YEAR": ("voucher_year", "a supplier's documents with the same number and invoice number in two years are added together"),
    "CO_CODE": ("company_code", "a supplier's documents with the same number and invoice number in two company codes are added together"),
    "DOCUMENT_T": ("voucher_type", "the SAP document type is not known"),
    "LEGALNAME": ("supplier", "supplier names are blank, so a purchase without a GSTIN cannot be matched by name"),
    "POSTING_DA": ("posting_date", "posting dates are blank, so a purchase booked in another month cannot be seen"),
    "INVOICECAT": ("category", "credit and debit notes are read as invoices"),
    "DRCRNOTETY": ("note_type", "a credit note cannot be told from a debit note"),
    "ISREVERSEC": ("reverse_charge", "every purchase is read as not under reverse charge, so its total includes the tax, and purchases a GSTR-2B never lists are reported as missing from it"),
    "ITCELIGIBI": ("itc_eligibility", "credit marked ineligible in SAP is not known"),
    "UGSTAMOUNT": ("utgst", "union territory tax is left out of the tax"),
    "CESSAMOUNT": ("cess", "cess is left out of the tax"),
    "GL_ACCOUNT": ("gl_account", "the books ledger is not shown"),
}
ROUNDING_NOTE = "All amounts are in whole rupees, so half a rupee per rounded figure is allowed on top of what the tolerance covers: a smaller difference is not an exception."
_DOCUMENT = ("company_code", "voucher_year", "voucher_number", "receiver_gstin", "gstin", "invoice_number")
_TAXES = ("igst", "cgst", "sgst", "utgst", "cess")
# Matched on the words of the heading, not on its letters: this export has both "Doc Type" and "DOCTYPE", with different contents.
_SALES_REQUIRED = {
    "GSTIN SUPPLIER": "supplier_gstin",
    "GSTIN RECEIVER": "gstin",
    "REFERENCE/ODN NO.": "invoice_number",
    "DOCUMENTDATE": "invoice_date",
    "INVOICECATEGORY": "category",
    "DRCRNOTETYPE": "note_type",
    "BCOUNTRYNAME": "country",
    "HSNCODE": "hsn",
    "TAXABLE VA": "taxable_amount",
    "IGST AMOUN": "igst",
    "CGST AMOUN": "cgst",
    "SGST AMOUN": "sgst",
}
_SALES_OPTIONAL = {
    "DOC NUM": ("voucher_number", "SAP document numbers are blank, and a customer's documents with the same invoice number are added together"),
    "LEGALNAME": ("customer", "customer names are blank, so a sale without a GSTIN cannot be matched by name"),
    "DOCTYPE": ("supply_code", "supplies to SEZ and deemed exports are not pointed out"),
    "ISREVERSECHORPREGST": ("reverse_charge", "every sale is read as not under reverse charge, so one without tax is counted as nil rated, not in table 4B"),
    "UGST AMOUN": ("utgst", "union territory tax is left out of the tax"),
    "CESS AMOUN": ("cess", "cess is left out of the tax"),
}
_SALES_COLUMNS = {**_SALES_REQUIRED, **{heading: field for heading, (field, _) in _SALES_OPTIONAL.items()}}
_SALES_CODES = {"SAL-I", "SAL-BOS", "SAL-CDN", "R", "B2B", "EUB", ""}
# Alcoholic liquor and spirit, crude, petrol, diesel, jet fuel and natural gas: sold without GST, they are non-GST supplies.
_NON_GST_HSN = {"2203", "2204", "2205", "2206", "2207", "2208", "2709", "2710", "2711"}


def header_row(values: Sequence[Sequence[Any]]) -> int | None:
    """Index of the SAP purchase register's heading row, or None when it is another kind of file."""
    for index, row in enumerate(values[:15]):
        found = {_key(cell) for cell in row}
        missing = [name for name in _REQUIRED if _key(name) not in found]
        if not missing:
            return index
        # A sales register shares some of the headings, and a file with the app's own column names is read as an ordinary table.
        if len(missing) <= 3 and len(missing) < len(_missing_sales(row)) and not {"gstin", "invoicenumber"} <= found:
            raise ValueError(_missing_message("purchase", missing))
    return None


def _missing_sales(row: Sequence[Any]) -> list[str]:
    found = {_sales_field(cell) for cell in row}
    return [name for name, field in _SALES_REQUIRED.items() if field not in found]


def _missing_message(register: str, missing: list[str]) -> str:
    return f"This looks like a SAP {register} register, but has no column {', '.join(missing)}. Add the missing column(s) under these headings, or export the register again."


def sales_header_row(values: Sequence[Sequence[Any]]) -> int | None:
    """Index of the SAP sales register's heading row, or None when it is another kind of file."""
    for index, row in enumerate(values[:15]):
        missing = _missing_sales(row)
        if not missing:
            return index
        if len(missing) <= 3:  # read as an ordinary table it would compare nothing, because its own type column is blank
            raise ValueError(_missing_message("sales", missing))
    return None


def _sales_field(heading: Any) -> str | None:
    """SAP writes one heading as GSTIN_SUPPLIER or GSTIN SUPPLIER, and cuts long ones to ten letters (Taxable Va) in a narrow column."""
    name = " ".join(_text(heading).upper().replace("_", " ").split())
    return _SALES_COLUMNS.get(name) or _SALES_COLUMNS.get(name[:10])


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


def _lost_columns_note(optional: Mapping[str, tuple[str, str]], columns: Mapping[str, int]) -> list[str]:
    lost = [f"{heading} ({effect})" for heading, (field, effect) in optional.items() if field not in columns]
    return [f"Columns missing from this register, and what follows from it: {'; '.join(lost)}."] if lost else []


def _blanks_note(documents: Sequence[Mapping[str, Any]], columns: Mapping[str, int]) -> list[str]:
    """How many documents lack what matching goes by. A column that is missing altogether has its own note."""
    labels = {"gstin": "supplier GSTIN", "supplier": "supplier name", "invoice_number": "invoice number"}
    blank = [f"without {label}: {count}" for field, label in labels.items() if field in columns and (count := sum(not row[field] for row in documents))]
    return [f"Of the {len(documents)} documents in the whole file, {', '.join(blank)}. These are matched only by the details they do have."] if blank else []


def parse_purchase_register(values: Sequence[Sequence[Any]], header: int) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """One row per SAP document, in 2B terms (credit notes positive). sheet_rows holds the rows of the sheet it adds up."""
    names = {_key(heading): field for heading, field in (*_REQUIRED.items(), *((heading, field) for heading, (field, _) in _OPTIONAL.items()))}
    columns: dict[str, int] = {}
    for index, heading in enumerate(values[header]):
        if _key(heading) in names:
            columns.setdefault(names[_key(heading)], index)
    documents: dict[tuple[str, ...], dict[str, Any]] = {}
    ledgers: dict[tuple[str, ...], list[str]] = {}
    figures: Counter[tuple[tuple[str, ...], str]] = Counter()
    whole_rupees = True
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
                "sheet_rows": [],
                **dict.fromkeys(("taxable_amount", *TAX_HEADS), Decimal("0")),
            }
            ledgers[key] = []
        document["sheet_rows"].append(number)
        for field, amount in amounts.items():
            document[field] += amount
            whole_rupees = whole_rupees and amount == amount.to_integral_value()
            figures[key, "taxable_amount" if field == "taxable_amount" else "tax_amount"] += bool(amount)
        if text.get("gl_account") and text["gl_account"] not in ledgers[key]:
            ledgers[key].append(text["gl_account"])
    for key, document in documents.items():
        document["tax_amount"] = sum((document[head] for head in TAX_HEADS), Decimal("0"))
        # Not SAP's DOCUMENTVA: that column is about twice the invoice on many documents. Under reverse charge the supplier bills no tax.
        reverse_charge = document["reverse_charge"].upper().startswith("Y")
        document["invoice_value"] = document["taxable_amount"] + (Decimal("0") if reverse_charge else document["tax_amount"])
        document["taxable_ledger"] = ", ".join(ledgers[key])
        if whole_rupees:  # each figure SAP rounded can be half a rupee off
            document["rounding"] = {field: format(Decimal(figures[key, field]) / 2, "f") for field in ("taxable_amount", "tax_amount")}
    rows = list(documents.values())
    notes = [*_lost_columns_note(_OPTIONAL, columns), *_unnumbered_note(unnumbered, "a document"), *_blanks_note(rows, columns), *([ROUNDING_NOTE] if whole_rupees else [])]
    return rows, {"source_family": SOURCE_FAMILY, "receiver_gstins": dict(Counter(row["receiver_gstin"] for row in rows)), "notes": notes}


def _sales_type(text: Mapping[str, str], note: bool, taxed: bool) -> str:
    """The GSTR-1 section an item belongs to. The tax and the parties decide it: SAP's own type column is blank in this export."""
    abroad = text["country"].upper() not in ("", "IN")
    if note:
        # A note to an unregistered customer in India is netted in table 7, not listed in 9B.
        return "CDNR" if text["gstin"] else "CDNUR" if abroad else "B2CS"
    if abroad and not text["gstin"]:
        return "EXP"
    if not taxed and not text.get("reverse_charge", "").upper().startswith("Y"):
        return "NIL"
    return "B2B" if text["gstin"] else "B2CS"


def parse_sales_register(values: Sequence[Sequence[Any]], header: int) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """One row per SAP document and GSTR-1 section (an invoice with taxed and untaxed items falls in two), credit notes positive."""
    columns: dict[str, int] = {}
    for index, heading in enumerate(values[header]):
        if field := _sales_field(heading):
            columns.setdefault(field, index)
    documents: dict[tuple[str, ...], dict[str, Any]] = {}
    unnumbered: list[int] = []
    unknown: Counter[str] = Counter()
    for number, item, text, amounts in _items(values, header, columns, "invoice_number", unnumbered):
        unknown.update({code for code in (text["category"].upper(), text.get("supply_code", "").upper()) if code not in _SALES_CODES})
        note = text["category"].upper().endswith("CDN")
        section = _sales_type(text, note, any(amounts[head] for head in TAX_HEADS))
        credit = note and not text["note_type"].upper().startswith("D")
        key = (text["supplier_gstin"], text["gstin"], text["invoice_number"], text.get("voucher_number", ""), section)
        document = documents.get(key)
        if document is None:
            document = documents[key] = {
                "row_id": f"SAP:{text['invoice_number']}:{number}",
                "type": section,
                **{field: text.get(field, "") for field in ("supplier_gstin", "gstin", "customer", "invoice_number", "voucher_number", "reverse_charge")},
                "document_type": ("Credit Note" if credit else "Debit Note") if note else "Invoice",
                "note_type": ("C" if credit else "D") if note else "",
                "invoice_date": _date(item["invoice_date"]),
                "sheet_rows": [],
                **dict.fromkeys(("taxable_amount", *TAX_HEADS), Decimal("0")),
                **(dict.fromkeys(("nil_rated", "non_gst"), Decimal("0")) if section == "NIL" else {}),
            }
        document["sheet_rows"].append(number)
        sign = -1 if credit and section == "B2CS" else 1  # netted into the B2C sales
        for field, amount in amounts.items():
            document[field] += sign * amount
        if section == "NIL":
            document["non_gst" if text["hsn"][:4] in _NON_GST_HSN else "nil_rated"] += amounts["taxable_amount"]
    for document in documents.values():
        document["tax_amount"] = sum((document[head] for head in TAX_HEADS), Decimal("0"))
        reverse_charge = document["reverse_charge"].upper().startswith("Y")
        document["invoice_value"] = document["taxable_amount"] + (Decimal("0") if reverse_charge else document["tax_amount"])
    notes = [*_lost_columns_note(_SALES_OPTIONAL, columns), *_unnumbered_note(unnumbered, "an invoice")]
    if unknown:
        notes.append(f"Codes this reader does not know in INVOICECATEGORY or DOCTYPE: {', '.join(f'{code} ({count} rows)' for code, count in sorted(unknown.items()))}. Those rows were placed by customer GSTIN, country and tax: check them for SEZ supplies and deemed exports.")
    if any(row["type"] == "NIL" for row in documents.values()):
        notes.append("The register does not say whether a sale without GST is nil rated, exempt or non-GST. Liquor, spirit, petrol, diesel and gas (by HSN) are shown as non-GST, everything else as nil rated.")
    # Same state and PAN: a transfer within one registration is no supply, but another registration in the state is, so they stay in.
    own = [row for row in documents.values() if row["gstin"] and row["gstin"][:12] == row["supplier_gstin"][:12]]
    if own:
        notes.append(f"{len(own)} document(s) of {sum((row['taxable_amount'] for row in own), Decimal('0')):.2f} are billed to the company's own PAN in the same state ({', '.join(sorted({row['gstin'] for row in own}))}). They are counted as sales: check whether they are stock transfers, which GSTR-1 does not report.")
    return list(documents.values()), {"source_family": SALES_FAMILY, "notes": notes}
