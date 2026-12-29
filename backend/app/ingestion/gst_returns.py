"""Parsers for GST portal downloads: the GSTR-2B Excel and the GSTR-3B / GSTR-1 PDFs.

No GSP integration is available, so these read the files a taxpayer downloads
from the GST portal. Layout is checked by header labels, never by fixed cell
positions, and anything unexpected raises ValueError instead of importing a
partial file.
"""

from __future__ import annotations

import calendar
import io
import re
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from app.ingestion import limits

TAX_HEADS = ("igst", "cgst", "sgst", "cess")

# GSTR-2B Excel ---------------------------------------------------------------

_SUMMARY_SHEETS = {"Read me", "ITC Available", "ITC not available", "ITC Reversal", "ITC Rejected"}
_BASE_FIELDS = ("gstin", "invoice_number", "invoice_date", "invoice_value", "taxable_amount", *TAX_HEADS)
_ORIGINAL = ("original_invoice_number", "original_invoice_date")
_ISD_FIELDS = ("gstin", "invoice_number", "invoice_date", "document_type", *TAX_HEADS)
_IMPORT_FIELDS = ("invoice_number", "invoice_date", "port_code", "taxable_amount", "igst", "cess")
# Detail sheets imported as reconciliation rows, with the columns each must have. Any other detail sheet that holds
# rows is rejected; B2B-DNRA is one: its portal header puts the tax columns under "Taxable Value", so they cannot be told apart.
_REQUIRED = {
    "B2B": (*_BASE_FIELDS, "reverse_charge", "itc"),
    "B2BA": (*_BASE_FIELDS, "reverse_charge", "itc", *_ORIGINAL),
    "B2B-CDNR": (*_BASE_FIELDS, "document_type", "reverse_charge", "itc"),
    "B2B-CDNRA": (*_BASE_FIELDS, "document_type", "reverse_charge", "itc", *_ORIGINAL),
    "ECO": (*_BASE_FIELDS, "document_type", "itc"),
    "ECOA": (*_BASE_FIELDS, "document_type", "itc", *_ORIGINAL),
    "ISD": (*_ISD_FIELDS, "itc"),
    "ISDA": (*_ISD_FIELDS, "itc", *_ORIGINAL),
    "IMPG": _IMPORT_FIELDS,
    "IMPGA": (*_IMPORT_FIELDS, "amendment_type"),
    "IMPGSEZ": ("gstin", *_IMPORT_FIELDS),
    "IMPGSEZA": ("gstin", *_IMPORT_FIELDS, "amendment_type"),
    "B2B (ITC Reversal)": _BASE_FIELDS,
    "B2BA (ITC Reversal)": (*_BASE_FIELDS, *_ORIGINAL),
    "B2B-DNR": (*_BASE_FIELDS, "document_type"),
    "B2B(Rejected)": _BASE_FIELDS,
    "B2BA(Rejected)": (*_BASE_FIELDS, *_ORIGINAL),
    "B2B-CDNR(Rejected)": (*_BASE_FIELDS, "document_type"),
    "B2B-CDNRA(Rejected)": (*_BASE_FIELDS, "document_type", *_ORIGINAL),
    "ECO(Rejected)": (*_BASE_FIELDS, "document_type"),
    "ECOA(Rejected)": (*_BASE_FIELDS, "document_type", *_ORIGINAL),
    "ISD(Rejected)": _ISD_FIELDS,
    "ISDA(Rejected)": (*_ISD_FIELDS, *_ORIGINAL),
}
_REVERSAL_SHEETS = {"B2B (ITC Reversal)", "B2BA (ITC Reversal)", "B2B-DNR"}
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
    "gstinofeco": "gstin",
    "documentnumber": "invoice_number",
    "documenttype": "document_type",
    "documentdate": "invoice_date",
    "documentvalue": "invoice_value",
    "gstinofisd": "gstin",
    "isddocumenttype": "document_type",
    "isddocumentnumber": "invoice_number",
    "isddocumentdate": "invoice_date",
    "originalinvoicenumber": "isd_invoice_number",  # the invoice an ISD credit note refers to, not an amendment
    "originalinvoicedate": "isd_invoice_date",
    "eligibilityofitc": "itc",
    "icegatereferencedate": "icegate_reference_date",
    "portcode": "port_code",
    "number": "invoice_number",  # bill of entry number and date
    "date": "invoice_date",
    "typeofamendment": "amendment_type",
    "rate": "rate_pct",  # not "tax_rate": one invoice can hold several rates
}
_TAX_LABELS = {"integratedtax": "igst", "centraltax": "cgst", "stateuttax": "sgst", "cess": "cess"}
_TAX_PARENTS = {"taxamount", "amountoftax", "inputtaxdistributionbyisd"}
_TIE_OUT_HEADINGS = {"B2B": "b2binvoicesims", "B2BA": "b2binvoicesamendmentims"}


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
    """True too when the summary sheets were deleted from the file: every portal sheet names the return in its first cell."""
    if "B2B" not in workbook.sheetnames:
        return False
    first = next(workbook["Read me" if "Read me" in workbook.sheetnames else "B2B"].iter_rows(min_row=1, max_row=1, values_only=True), ())
    return bool(first) and "GSTR-2B" in str(first[0] or "")


def _column_fields(sheet: str, parents: tuple, children: tuple, bands: tuple = ()) -> dict[int, str]:
    """bands: the extra top header row of an amendment sheet, "Original Details" then "Revised Details"."""
    fields: dict[int, str] = {}
    parent = band = ""
    for index in range(max(len(parents), len(children))):
        top = parents[index] if index < len(parents) else None
        sub = children[index] if index < len(children) else None
        if index < len(bands) and bands[index] not in (None, ""):
            band = _key(bands[index])
        if top not in (None, ""):
            parent = _key(top)
        if sub in (None, ""):
            field = _LABELS.get(_key(top))
            key = _key(top).removeprefix("isd")
            if field is None and key.startswith("gstr") and key.endswith("filingdate"):
                field = "supplier_filing_date"
            elif field is None and key.startswith("gstr") and key.endswith("period"):
                field = "supplier_return_period"
        elif parent in _TAX_PARENTS:
            field = _TAX_LABELS.get(_key(sub))
        elif _key(sub) in _TAX_LABELS:
            field = None  # tax columns under another heading, e.g. the taxpayer's ITC-reduction input
        else:
            field = _LABELS.get(_key(sub))
        if field and band == "originaldetails":
            field = f"original_{field}"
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


def _header_from_name(filename: str) -> dict[str, str]:
    """The portal names the file 042026_<GSTIN>_GSTR2B_<date>: month, year and taxpayer, as on the "Read me" sheet."""
    found = re.search(r"(0[1-9]|1[0-2])(20\d{2})_([0-9A-Z]{15})_GSTR2B", filename.upper())
    if found is None:
        raise ValueError("GSTR-2B 'Read me' sheet is missing and the file name does not give the month and GSTIN. Upload the file as downloaded from the portal, or keep its portal name (042026_<GSTIN>_GSTR2B_...)")
    month, year = int(found[1]), int(found[2])
    start = year if month >= 4 else year - 1
    return {"financial_year": f"{start}-{(start + 1) % 100:02d}", "tax_period": calendar.month_name[month], "gstin": found[3]}


def _is_added_total(item: dict[str, Any], above: list[dict[str, Any]], where: str) -> bool:
    """A total typed under the portal's rows: amounts only, each equal to the rows above. Anything else without an identity is an error."""
    if any(str(item.get(field) or "").strip() for field in ("gstin", "invoice_number", "invoice_date")):
        return False
    totals = {field: _money(item[field], f"{where} {field}") for field in ("invoice_value", "taxable_amount", *TAX_HEADS) if item.get(field) not in (None, "")}
    return bool(totals) and all(abs(total - sum((row[field] for row in above), Decimal("0"))) <= Decimal("0.01") for field, total in totals.items())


def _is_amended(rows: list[tuple]) -> bool:
    """Amendment sheets have one more header row, with "Original Details" and "Revised Details"."""
    return len(rows) > 4 and "originaldetails" in {_key(value) for value in rows[4]}


def _detail_rows(sheet_name: str, rows: list[tuple], header: dict[str, str], notes: list[str]) -> list[dict[str, Any]]:
    amended = _is_amended(rows)
    top = 5 if amended else 4
    required = _REQUIRED[sheet_name]
    if len(rows) < top + 2:
        raise ValueError(f"GSTR-2B sheet '{sheet_name}' does not have the expected header in rows {top + 1}-{top + 2}")
    fields = _column_fields(sheet_name, rows[top], rows[top + 1], rows[4] if amended else ())
    dates = [field for field in ("invoice_date", "original_invoice_date") if field in required]
    values_required = [field for field in ("invoice_value", "taxable_amount") if field in required]
    parsed = []
    for excel_row, values in enumerate(rows[top + 2:], start=top + 3):
        if not _filled(values):
            continue
        where = f"GSTR-2B sheet '{sheet_name}' row {excel_row}"
        item: dict[str, Any] = {"row_id": f"2B:{sheet_name}:{excel_row}", "section": sheet_name, "return_period": header["tax_period"]}
        for index, field in fields.items():
            value = values[index] if index < len(values) else None
            item[field] = str(value).strip() if isinstance(value, str) else value
        if _is_added_total(item, parsed, where):
            notes.append(f"Row {excel_row} of sheet {sheet_name} is a total added to the portal file; it agrees with the rows above it and was left out.")
            continue
        for field in values_required:
            if item.get(field) in (None, ""):
                raise ValueError(f"{where}: {field} is blank")  # the tie-out covers tax heads only, so a deleted value would pass as zero
        for field in (*values_required, *TAX_HEADS):
            item[field] = _money(item.get(field), f"{where} {field}")
        if ("gstin" in required and not str(item.get("gstin") or "").strip()) or not str(item.get("invoice_number") or "").strip():
            raise ValueError(f"{where}: supplier GSTIN and document number are required")
        if "original_invoice_number" in required and not str(item.get("original_invoice_number") or "").strip():
            raise ValueError(f"{where}: original invoice number is required")
        for field in dates:
            try:
                datetime.strptime(str(item.get(field) or ""), "%d/%m/%Y")
            except ValueError as exc:
                label = "document date" if field == "invoice_date" else "original document date"
                raise ValueError(f"{where}: {label} '{item.get(field)}' is not dd/mm/yyyy") from exc
        item.setdefault("document_type", "Bill of Entry" if sheet_name.startswith("IMPG") else "Invoice")
        item["tax_amount"] = sum((item[head] for head in TAX_HEADS), Decimal("0"))
        if "invoice_value" not in required:  # a bill of entry has no total; an ISD document only passes on tax
            item["invoice_value"] = item.get("taxable_amount", Decimal("0")) + item["tax_amount"]
        rejected = sheet_name.endswith("(Rejected)")
        if rejected:
            item["ims_status"] = "Rejected"
        # Rows about a document already listed elsewhere: matching them would use up the book row of the document itself.
        if sheet_name in _REVERSAL_SHEETS:
            item["report_as"] = "ITC_REVERSAL"
        elif rejected and amended:
            item["report_as"] = "AMENDMENT_REJECTED"
        elif _key(item.get("amendment_type")) == "gstin":
            item["report_as"] = "BOE_GSTIN_AMENDED"
        parsed.append(item)
    return _merge_rates(parsed) if "rate_pct" in fields.values() else parsed


def _merge_rates(parsed: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Older sheets have a Rate column and one row per rate; the rows of one document become one row."""
    merged: dict[tuple, dict[str, Any]] = {}
    for item in parsed:
        item.pop("rate_pct")
        first = merged.setdefault((item.get("gstin"), item["invoice_number"], item["invoice_date"], item["document_type"]), item)
        if first is not item:
            for field in ("taxable_amount", "tax_amount", *TAX_HEADS):
                first[field] += item[field]
    return list(merged.values())


def _check_tie_out(workbook: Any, parsed: list[dict[str, Any]]) -> dict[str, dict[str, str]]:
    """The portal's own summary must agree with the invoices it summarises; a mismatch means an edited or truncated file.

    B2B must equal its summary line. The B2BA line holds only the change in tax (amended less original), while the
    rows hold full revised values, so that line can be lower than the rows but never higher.
    """
    rows = _sheet_rows(workbook["ITC Available"])
    labels = next(([_key(value) for value in row] for row in rows if "heading" in {_key(value) for value in row}), None)
    if labels is None:
        raise ValueError("GSTR-2B 'ITC Available' sheet has no 'Heading' header row")
    columns = {head: labels.index(label) for label, head in _TAX_LABELS.items() if label in labels}
    missing = [head for head in TAX_HEADS if head not in columns]
    if missing:
        raise ValueError(f"GSTR-2B 'ITC Available' sheet is missing tax columns for: {', '.join(missing)}")
    heading = labels.index("heading")
    headings = [_key(row[heading]) if len(row) > heading else "" for row in rows]
    has_ims = any(name.endswith("ims") for name in headings)  # files from before the Invoice Management System have no "(IMS)"
    result = {}
    for section, wanted in _TIE_OUT_HEADINGS.items():
        section_rows = [row for row in parsed if row["section"] == section]
        wanted = wanted if has_ims else wanted.removesuffix("ims")
        summary = next((row for row, name in zip(rows, headings) if name == wanted), None)  # the first is "All other ITC"; reverse charge follows
        if summary is None:
            if section == "B2BA" and not section_rows:
                continue
            raise ValueError(f"GSTR-2B 'ITC Available' sheet has no 'B2B - Invoices {'(Amendment) ' if section == 'B2BA' else ''}(IMS)' row")
        eligible = [row for row in section_rows if _key(row.get("reverse_charge")) == "no" and _key(row.get("itc")) == "yes"]
        totals = {}
        for head in TAX_HEADS:
            value = summary[columns[head]] if columns[head] < len(summary) else None
            expected = _money(value, f"GSTR-2B 'ITC Available' {head}")
            actual = sum((row[head] for row in eligible), Decimal("0"))
            excess = expected - actual
            if excess > Decimal("0.01") or (section == "B2B" and excess < Decimal("-0.01")):
                raise ValueError(f"GSTR-2B {section} invoices ({head} {actual}) do not add up to the ITC Available summary ({expected}); the file may have been edited or truncated")
            totals[head] = format(expected.quantize(Decimal("0.01")), "f")
        result[f"itc_available_{section.lower()}"] = totals
    return result


def parse_gstr2b_workbook(workbook: Any, filename: str = "") -> tuple[list[dict[str, Any]], dict[str, Any]]:
    header = _read_me(workbook) if "Read me" in workbook.sheetnames else _header_from_name(filename)
    notes: list[str] = []
    rows: list[dict[str, Any]] = []
    sections: dict[str, int] = {}
    for name in workbook.sheetnames:
        if name in _SUMMARY_SHEETS:
            continue
        sheet_rows = _sheet_rows(workbook[name])
        filled = sum(1 for row in sheet_rows[7 if _is_amended(sheet_rows) else 6:] if _filled(row))
        if name in _REQUIRED:
            # An empty sheet is not checked further, so a changed header there cannot block the file.
            parsed = _detail_rows(name, sheet_rows, header, notes) if filled or name == "B2B" else []
            rows.extend(parsed)
            sections[name] = len(parsed)
        elif filled:
            raise ValueError(f"GSTR-2B sheet '{name}' has {filled} row(s); this section is not supported yet")
    if "ITC Available" in workbook.sheetnames:
        tie_out = _check_tie_out(workbook, rows)
    else:
        tie_out = {}
        notes.insert(0, f"The portal's summary sheet (ITC Available) is not in this file, so its totals were not checked and deleted rows cannot be noticed. Only these sheets were read: {', '.join(sections)}.")
    return rows, {"source_family": "gstr2b_portal", **header, "sections": sections, **({"notes": notes} if notes else {}), **tie_out}


# GSTR-3B / GSTR-1 PDFs ---------------------------------------------------------

_AMOUNT = r"(-?[\d,]+\.\d{2}|-)"
_NOISE = re.compile(r"^\s*(FILED|FINAL|IP Address:.*|Description No\. of records.*)\s*$")
_MAX_PDF_PAGES = 40


def _clean_lines(text: str) -> list[str]:
    return [line.strip() for line in text.splitlines() if line.strip() and not _NOISE.match(line)]


def _amount(token: str) -> str | None:
    return None if token == "-" else str(Decimal(token.replace(",", "")))


def _header(text: str, patterns: dict[str, str], form: str) -> dict[str, str]:
    found = {}
    for field, pattern in patterns.items():
        match = re.search(pattern, text, re.MULTILINE)
        if match:
            found[field] = match.group(1).strip()
    missing = [name for name in ("gstin", "period") if name not in found]
    if missing:
        raise ValueError(f"{form} PDF header is missing: {', '.join(missing)}")
    return found


_GSTR3B_TABLES = (
    ("3.1(a)", r"\(a\) Outward taxable supplies \(other than zero rated, nil rated and exempted\)", ("taxable_value", *TAX_HEADS)),
    ("3.1(b)", r"\(b\) Outward taxable supplies \(zero rated\)", ("taxable_value", *TAX_HEADS)),
    ("3.1(c)", r"\(c ?\) Other outward supplies \(nil rated, exempted\)", ("taxable_value", *TAX_HEADS)),
    ("3.1(d)", r"\(d\) Inward supplies \(liable to reverse charge\)", ("taxable_value", *TAX_HEADS)),
    ("3.1(e)", r"\(e\) Non-GST outward supplies", ("taxable_value", *TAX_HEADS)),
    ("3.1.1(i)", r"\(i\) Taxable supplies on which electronic commerce operator pays tax u/s 9\(5\) \[[^\]]*\]", ("taxable_value", *TAX_HEADS)),
    ("3.1.1(ii)", r"\(ii\) Taxable supplies made by (?:the )?registered person through electronic commerce operator,? on which electronic commerce operator is required to pay tax u/s 9\(5\) \[[^\]]*\]", ("taxable_value", *TAX_HEADS)),
    ("4A(1)", r"\(1\) Import of goods", TAX_HEADS),
    ("4A(2)", r"\(2\) Import of services", TAX_HEADS),
    ("4A(3)", r"\(3\) Inward supplies liable to reverse charge \(other than 1 & 2 above\)", TAX_HEADS),
    ("4A(4)", r"\(4\) Inward supplies from ISD", TAX_HEADS),
    ("4A(5)", r"\(5\) All other ITC", TAX_HEADS),
    ("4B(1)", r"\(1\) As per rules 38,42 & 43 of CGST Rules and section 17\(5\)", TAX_HEADS),
    ("4B(2)", r"\(2\) Others", TAX_HEADS),
    ("4C", r"C\. Net ITC available \(A-B\)", TAX_HEADS),
    ("4D(1)", r"\(1\) ITC reclaimed which was reversed under Table 4\(B\)\(2\) in earlier tax period", TAX_HEADS),
    ("4D(2)", r"\(2\) Ineligible ITC under section 16\(4\) & ITC restricted due to PoS rules", TAX_HEADS),
)
# Tables added to the form later: older returns do not have them, so their absence is reported, not an error.
_GSTR3B_OPTIONAL = {"3.1.1(i)", "3.1.1(ii)", "4D(1)", "4D(2)"}
_GSTR3B_NOT_READ = ("3.2", "5", "5.1", "6.1")


def parse_gstr3b_text(text: str) -> dict[str, Any]:
    flat = " ".join(_clean_lines(text))  # labels wrap across lines; one line of text makes them searchable
    header = _header(
        text,
        {
            "financial_year": r"^Year\s+(\S+)",
            "period": r"^Period\s+(.+)$",
            "gstin": r"^GSTIN of the supplier\s+(\S+)",
            "arn": r"ARN\s+(\S+)\s*$",
            "arn_date": r"Date of ARN\s+(\S+)",
        },
        "GSTR-3B",
    )
    tables: dict[str, dict[str, str | None]] = {}
    not_read = []
    position = 0
    for code, label, columns in _GSTR3B_TABLES:
        pattern = re.compile(label + r"\s+" + r"\s+".join([_AMOUNT] * len(columns)))
        match = pattern.search(flat, position)  # tables appear in form order, which separates the repeated "(1)"/"(2)" labels
        if match is None:
            if code in _GSTR3B_OPTIONAL:
                not_read.append(code)
                continue
            raise ValueError(f"GSTR-3B PDF layout not recognised: table {code} not found")
        tables[code] = {column: _amount(value) for column, value in zip(columns, match.groups())}
        position = match.end()
    return {"form": "gstr3b", **header, "tables": tables, "not_read": [*not_read, *_GSTR3B_NOT_READ]}


_GSTR1_SECTIONS = {
    "4A": r"^4A\s*[-–]",
    "4B": r"^4B\s*[-–]",
    "5": r"^5\s*[-–]",
    "6A": r"^6A\s*[-–]",
    "6B": r"^6B\s*[-–]",
    "6C": r"^6C\s*[-–]",
    "7": r"^7\s*[-–]",
    "8": r"^8\s*[-–]",
    "9B-CDNR": r"^9B\s*[-–].*\bCDNR\b",
    "9B-CDNUR": r"^9B\s*[-–].*\bCDNUR\b",
}
_GSTR1_COLUMNS = {5: ("value", *TAX_HEADS), 3: ("value", "igst", "cess"), 1: ("value",)}
_GSTR1_DETAIL_ONLY = {"12", "13"}  # HSN summary and list of documents issued: they repeat the supplies of the other tables
_ANY_SECTION = re.compile(r"^\d{1,2}[A-C]?(\s*\(\w+\))?(,\s*\d{1,2}[A-C]?\(\d\))?\s*[-–]")


def _amounts(line: str) -> list[str]:
    return re.findall(r"-?[\d,]+\.\d{2}", line)


def parse_gstr1_text(text: str) -> dict[str, Any]:
    header = _header(
        text,
        {
            "financial_year": r"^Financial year\s+(\S+)",
            "period": r"^Tax period\s+(.+)$",
            "gstin": r"^1\s+GSTIN\s+(\S+)",
            "arn": r"^\(c\)\s+ARN\s+(\S+)",
            "arn_date": r"^\(d\)\s+ARN date\s+(\S+)",
        },
        "GSTR-1",
    )
    sections: dict[str, dict[str, Any]] = {}
    current = other = None
    amendments: dict[str, list[Decimal]] = {}  # table 9A repeats for each kind of supply; its blocks are added up
    with_amounts: set[str] = set()
    for line in _clean_lines(text):
        if line.startswith("Total Liability"):
            current = other = None
            continue
        if _ANY_SECTION.match(line):
            other = re.match(r"\d{1,2}[A-C]?", line)[0]
            current = next((code for code, pattern in _GSTR1_SECTIONS.items() if re.match(pattern, line)), None)
            if current in sections:
                current = other = None  # only the first block for a section (later 9A/9C amendment blocks reuse wording)
            continue
        if current is None:
            values = [Decimal(value.replace(",", "")) for value in _amounts(line)]
            if other is None or other in _GSTR1_DETAIL_ONLY or not values:
                continue
            if line.lower().startswith("net differential amount") and len(values) in _GSTR1_COLUMNS:
                total = amendments.setdefault(other, [Decimal("0.00")] * 5)
                for column, value in zip(_GSTR1_COLUMNS[len(values)], values):
                    total[("value", *TAX_HEADS).index(column)] += value
            elif any(values):
                with_amounts.add(other)
            continue
        if current == "8" and line.startswith("-"):
            match = re.match(r"^-\s*(Nil|Exempted|Non-GST)\s+(-?[\d,]+\.\d{2})$", line)
            if match:
                sections["8"][_key(match.group(1)).replace("nongst", "non_gst")] = _amount(match.group(2))
            continue
        if line.startswith("Total") and current not in sections:
            values = _amounts(line)
            columns = _GSTR1_COLUMNS.get(len(values))
            if columns is None:
                raise ValueError(f"GSTR-1 PDF table {current} total has an unexpected number of amounts")
            count = re.search(r"\s(\d+)\s+(?:Invoice|Note|Net Value|NA|Document)\b", line)
            sections[current] = {"records": int(count.group(1)) if count else None, **{c: _amount(v) for c, v in zip(columns, values)}}
            if current != "8":
                current = other = None  # the lines after a table's total only break it down
    missing = [code for code in _GSTR1_SECTIONS if code not in sections]
    if missing:
        raise ValueError(f"GSTR-1 PDF layout not recognised: table(s) {', '.join(missing)} not found")
    liability = re.search(r"Total Liability \(Outward supplies other than Reverse charge\)\s+" + r"\s+".join([_AMOUNT] * 5), " ".join(_clean_lines(text)))
    if liability is None:
        raise ValueError("GSTR-1 PDF layout not recognised: total liability line not found")
    total = dict(zip(("value", *TAX_HEADS), (_amount(v) for v in liability.groups())))
    for code, values in amendments.items():
        sections[code] = dict(zip(("value", *TAX_HEADS), (str(value) for value in values)))
    return {"form": "gstr1", **header, "tables": sections, "total_liability": total, "not_read": sorted(with_amounts - amendments.keys())}


def read_return_pdf(content: bytes) -> dict[str, Any] | None:
    """The parsed summary of a GSTR-3B or GSTR-1 PDF, or None for any other PDF."""
    from pypdf import PdfReader

    try:
        reader = PdfReader(io.BytesIO(content))
        head = (reader.pages[0].extract_text() or "")[:400] if len(reader.pages) else ""
    except Exception:  # a PDF pypdf cannot read is still accepted as plain evidence
        return None
    if re.search(r"Form GSTR-3B", head, re.IGNORECASE):
        form, parse = "GSTR-3B", parse_gstr3b_text
    elif re.search(r"FORM GSTR-1\b", head):
        form, parse = "GSTR-1", parse_gstr1_text
    else:
        return None
    if len(reader.pages) > _MAX_PDF_PAGES:
        raise ValueError(f"{form} PDF has {len(reader.pages)} pages; a portal return has at most {_MAX_PDF_PAGES}")
    try:
        text = "\n".join(page.extract_text() or "" for page in reader.pages)
    except Exception as exc:
        raise ValueError(f"{form} PDF text could not be read") from exc
    return parse(text)
