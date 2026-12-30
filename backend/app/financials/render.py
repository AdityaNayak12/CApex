"""Excel export of a drafted statement set.

Each note gets its own sheet with the ledgers behind every line and a
subtotal per line. The face of the balance sheet and the statement of profit
and loss points at those subtotals with formulas, and totals are SUM
formulas, so a CA can still edit the workbook after export. Figures are in
rupees; the chosen rounding unit applies to the PDF only.
"""

from __future__ import annotations

import io
from decimal import Decimal
from typing import Any, Mapping

from datetime import date
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.properties import PageSetupProperties

from app.financials.notes import display_rows, face_parts, full_face, tail_notes

BOLD = Font(bold=True)
MONEY = "#,##0.00"
FONT = "Times New Roman"
# The accounting format the signed workbooks use: brackets for negatives, a dash for zero.
ACC = '_(* #,##0.00_);_(* \\(#,##0.00\\);_(* "-"??_);_(@_)'
MEDIUM = Side(style="medium")


def _ordinal(day: int) -> str:
    return "TH" if 11 <= day <= 13 else {1: "ST", 2: "ND", 3: "RD"}.get(day % 10, "TH")


def _date(value: Any) -> date | None:
    if value in (None, ""):
        return None
    return value if isinstance(value, date) else date.fromisoformat(str(value)[:10])


def _prior(day: date) -> date:
    try:
        return day.replace(year=day.year - 1)
    except ValueError:  # 29 February
        return day.replace(year=day.year - 1, day=28)


def _info(statements: Mapping[str, Any], meta: Mapping[str, Any] | None) -> dict[str, Any]:
    """Entity, signing details and year-end labels shared by every sheet, as the CA's own workbooks print them."""
    meta = meta or {}
    end = _date((statements.get("period") or {}).get("end") or meta.get("period_end"))
    sign = statements.get("presentation") or {}
    return {"entity": meta.get("entity") or "", "sign": sign, "end": end, "prior_end": _prior(end) if end else None}


def _title_block(sheet: Any, info: Mapping[str, Any], title: str, last_col: int) -> None:
    """Entity name, registered office, CIN and the statement's title: bold, centred, merged across the sheet."""
    sign = info["sign"]
    for text in (info["entity"].upper(), f"REGD OFF:{sign['registered_office']}" if sign.get("registered_office") else None, f"CIN : {sign['cin']}" if sign.get("cin") else None, title):
        if not text:
            continue
        sheet.append([text])
        row = sheet.max_row
        sheet.merge_cells(start_row=row, start_column=1, end_row=row, end_column=last_col)
        sheet.cell(row, 1).font = Font(name=FONT, size=14, bold=True)
        sheet.cell(row, 1).alignment = Alignment(horizontal="center")


def _long_date(day: date | None) -> str:
    return f"{day.day}{_ordinal(day.day)} {day.strftime('%B').upper()} {day.year}" if day else ""


def _short_date(day: date | None, two_digit_year: bool = False) -> str:
    return f"{day.day} {day.strftime('%b')} {day.strftime('%y') if two_digit_year else day.year}" if day else ""


def _typeface(sheet: Any, size: int = 12) -> None:
    """The signed workbooks are all Times New Roman; keep any larger size already set, such as the title block."""
    for row in sheet.iter_rows():
        for cell in row:
            if cell.value is not None:
                cell.font = Font(name=FONT, size=max(cell.font.sz or size, size) if cell.font.name == FONT else size, bold=cell.font.b)


def _page(sheet: Any) -> None:
    sheet.page_setup.orientation = "portrait"
    sheet.page_setup.paperSize = 9
    sheet.page_setup.fitToHeight = 0
    sheet.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)
    sheet.page_margins.left = sheet.page_margins.right = 0.7
    sheet.page_margins.top = sheet.page_margins.bottom = 0.5


def _frame(sheet: Any, first: int, last: int, columns: int, edges: tuple[int, ...] = ()) -> None:
    """A medium rule on every column edge, and top and bottom rules on the table's ends and on `edges` rows."""
    for row in range(first, last + 1):
        for column in range(1, columns + 1):
            sheet.cell(row, column).border = Border(left=MEDIUM, right=MEDIUM, top=MEDIUM if row == first or row in edges else None, bottom=MEDIUM if row == last or row in edges else None)



def _n(value: Any) -> float | None:
    return None if value is None else float(Decimal(str(value)))


def _u(value: Any, divisor: float) -> float | None:
    """A rupee amount in the statements' unit: Schedule III wants one unit throughout, notes included."""
    amount = _n(value)
    return None if amount is None else amount / divisor


def _bold_last(sheet: Any) -> None:
    for cell in sheet[sheet.max_row]:
        cell.font = BOLD


def _money_columns(sheet: Any, first: int, last: int) -> None:
    for row in sheet.iter_rows(min_row=2, min_col=first, max_col=last):
        for cell in row:
            cell.number_format = MONEY


def _note_sheet(book: Workbook, note: Mapping[str, Any], has_prior: bool, info: Mapping[str, Any], divisor: float, caption: str, form: Mapping[str, Any] | None) -> dict[str, tuple[str, str | None]]:
    """Write one note; return each face line's subtotal cells (current, prior) as sheet references.

    A note that splits its line (trade payables) also returns `<code>#in` and `<code>#out` for the two parts.
    """
    title = f"Note {note['number']}"
    sheet = book.create_sheet(title)
    end, prior_end = info["end"], info["prior_end"]
    _title_block(sheet, info, f"NOTES FORMING PART OF THE FINANCIAL STATEMENTS FOR THE YEAR ENDED {_long_date(end)}" if end else "NOTES FORMING PART OF THE FINANCIAL STATEMENTS", 3 if has_prior else 2)
    sheet.append([])
    sheet.append([f"Note {note['number']}: {note['title']}", *([None] if has_prior else []), caption])
    _bold_last(sheet)
    sheet.cell(sheet.max_row, 3 if has_prior else 2).alignment = Alignment(horizontal="right")
    refs: dict[str, tuple[str, str | None]] = {}
    profit_note = bool(note["lines"]) and note["lines"][0]["code"].startswith("PL.")
    note_day = lambda day: (f"For the Year Ended {day.strftime('%B')} {day.year}" if profit_note else f"As at {day.day}{_ordinal(day.day).lower()} {day.strftime('%B')} {day.year}") if day else ""
    if note["lines"]:
        sheet.append(["Particulars", note_day(end) or "Current year", *([note_day(prior_end) or "Previous year"] if has_prior else [])])
        _bold_last(sheet)
        table_top = sheet.max_row
        sheet.cell(sheet.max_row, 2).alignment = sheet.cell(sheet.max_row, 3).alignment = Alignment(horizontal="center", wrap_text=True)
        subtotals = []
        for line in note["lines"]:
            sheet.append([line["label"]])
            _bold_last(sheet)
            first = sheet.max_row + 1
            for label, current, prior, head in display_rows(line):
                sheet.append([f"  {label}", _u(current, divisor), *([_u(prior, divisor)] if has_prior else [])])
                if head:
                    refs[f"{line['code']}#{head}"] = (f"'{title}'!B{sheet.max_row}", f"'{title}'!C{sheet.max_row}" if has_prior else None)
            last = sheet.max_row
            sheet.append([f"Total {line['label'].lower()}", f"=SUM(B{first}:B{last})", *([f"=SUM(C{first}:C{last})"] if has_prior else [])])
            _bold_last(sheet)
            row = sheet.max_row
            subtotals.append(row)
            refs[line["code"]] = (f"'{title}'!B{row}", f"'{title}'!C{row}" if has_prior else None)
        sheet.append(["TOTAL", "=" + "+".join(f"B{r}" for r in subtotals), *(["=" + "+".join(f"C{r}" for r in subtotals)] if has_prior else [])])
        _bold_last(sheet)
        _frame(sheet, table_top, sheet.max_row, 3 if has_prior else 2, edges=(sheet.max_row,))
    if note.get("movement"):
        sheet.append([])
        sheet.append(["Movement during the year", "Opening balance", "Profit for the year", "Other movements", "Closing balance"])
        _bold_last(sheet)
        for row in note["movement"]:
            sheet.append([row["label"], *(_u(row[key], divisor) for key in ("opening", "profit", "other", "closing"))])
    split = note.get("split")
    if split:
        sheet.append([])
        for side in ("in", "out"):
            sheet.append([split[f"{side}_label"], _u(split[f"{side}_total"], divisor), *([_u(split[f"{side}_prior"], divisor)] if has_prior else [])])
            if note["lines"]:
                row = sheet.max_row
                refs[f"{note['lines'][0]['code']}#{side}"] = (f"'{title}'!B{row}", f"'{title}'!C{row}" if has_prior else None)
    if note.get("allocation"):
        sheet.append([])
        sheet.append(["Owner", "Share %", "Capital (books)", "Current (books)", "Share of profit", "Closing"])
        _bold_last(sheet)
        for row in note["allocation"]:
            sheet.append([row["name"], _n(row["share_percent"]), _u(row["capital"], divisor), _u(row["current"], divisor), _u(row["profit_share"], divisor), _u(row["closing"], divisor)])
    if note.get("ratios"):
        sheet.append(["Ratio", "Current year", *(["Previous year", "Change %"] if has_prior else []), "Reason for a change over 25%"])
        _bold_last(sheet)
        for row in note["ratios"]:
            sheet.append([f"{row['label']} ({'%' if row['unit'] == 'percent' else 'times'})", _n(row["current"]) if row["current"] is not None else row["note"],
                          *([_n(row["prior"]) if row["prior"] is not None else row["prior_note"], _n(row["change_percent"])] if has_prior else []),
                          row["reason"] or ("Reason required" if row["needs_reason"] else None)])
    ageing = note.get("ageing")
    if ageing:
        sheet.append([])
        sheet.append([f"Ageing as at {ageing['as_of']} (from {ageing.get('dated_from') or 'voucher date'})", *ageing["buckets"], "Total"])
        _bold_last(sheet)
        for row in ageing["rows"]:
            sheet.append([row["category"], *(_u(a, divisor) for a in row["amounts"]), _u(row["total"], divisor)])
        if Decimal(str(ageing["credit_balances"])):
            sheet.append(["Credit balances (not aged)", *([None] * len(ageing["buckets"])), _u(ageing["credit_balances"], divisor)])
        if Decimal(str(ageing.get("unidentified") or 0)):
            sheet.append(["Not linked to a party (included above, aged by ledger)", *([None] * len(ageing["buckets"])), _u(ageing["unidentified"], divisor)])
    if note.get("inputs"):
        sheet.append([])
        _inputs(sheet, note["inputs"], form, divisor)
    if note.get("not_applicable_reason"):
        sheet.append([f"Not applicable: {note['not_applicable_reason']}"])
    sheet.column_dimensions["A"].width = 60
    for column in range(2, 8):
        sheet.column_dimensions[get_column_letter(column)].width = 18
    _money_columns(sheet, 2, 7)
    return refs


def _inputs(sheet: Any, payload: Mapping[str, Any], form: Mapping[str, Any] | None, divisor: float) -> None:
    """Form inputs as plain rows: scalars as label and value, tables with their column names.

    Amounts the form types as money are shown in the statements' unit, like everything else.
    """
    fields = {field["name"]: field for field in (form or {}).get("fields", ())}

    def shown(value: Any, spec: Mapping[str, Any] | None) -> Any:
        return _u(value, divisor) if spec and spec["type"] == "money" and value not in (None, "") else value

    for name, value in payload.items():
        field = fields.get(name)
        if isinstance(value, list):
            if not value:
                continue
            sheet.append([name.replace("_", " ").capitalize()])
            _bold_last(sheet)
            columns = list(value[0])
            kinds = {column["name"]: column for column in (field or {}).get("columns", ())}
            sheet.append([c.replace("_", " ") for c in columns])
            for row in value:
                sheet.append([shown(row.get(c), kinds.get(c)) for c in columns])
        elif value not in (None, ""):
            sheet.append([name.replace("_", " ").capitalize(), shown(value, field)])


def _alpha(index: int) -> str:
    return f"({chr(ord('a') + index)})"


def _roman(number: int) -> str:
    return ["I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X", "XI", "XII"][number - 1]


def _cells(code: str, current: Any, prior: Any, refs: Mapping[str, tuple[str, str | None]], divisor: float, has_prior: bool) -> list[Any]:
    """One line's current and previous-year cells: a formula into its note, divided by the unit, or the figure itself."""
    ref = refs.get(code)
    def one(index: int, value: Any) -> Any:
        if ref and ref[index]:
            return f"={ref[index]}"
        return None if value is None else (_n(value) or 0) / divisor
    return [one(0, current), *([one(1, prior)] if has_prior else [])]


def _sign_off(sheet: Any, info: Mapping[str, Any], columns: tuple[int, int], banner: str) -> None:
    """Auditor on the left, the signing directors on the right, as printed under the signed statements."""
    sign = info["sign"]
    auditor = ["As Per Our Report Of Even Date Attached", f"FOR {(sign.get('auditor_firm') or '').upper()}", "CHARTERED ACCOUNTANTS", f"FIRM REGN. NO: {sign.get('firm_registration_no') or ''}", None, None,
               sign.get("auditor_partner"), "Partner", f"M. No. {sign.get('membership_no') or ''}", f"Place : {(sign.get('place') or '').upper()}", f"Date : {_date(sign['signing_date']).strftime('%d/%m/%Y') if sign.get('signing_date') else ''}"]
    if sign.get("udin"):
        auditor.append(f"UDIN: {sign['udin']}")
    people = (sign.get("signatories") or [])[:2]
    start = sheet.max_row + 2
    for offset, text in enumerate(auditor):
        sheet.cell(start + offset, 1, text).font = Font(name=FONT, size=12, bold=True)
    if people:
        sheet.cell(start + 1, columns[0], banner).font = Font(name=FONT, size=12, bold=True)
    for person, column in zip(people, columns):
        for offset, text in ((5, person.get("name")), (6, f"({person['designation']})" if person.get("designation") else None), (7, f"DIN:{person['id_number']}" if person.get("id_number") else None)):
            if text:
                cell = sheet.cell(start + offset, column, text)
                cell.font = Font(name=FONT, size=12, bold=True)
                cell.alignment = Alignment(horizontal="center")


def _balance_sheet(book: Workbook, statements: Mapping[str, Any], info: Mapping[str, Any], refs: Mapping[str, tuple[str, str | None]], divisor: float, caption: str) -> None:
    sheet = book.create_sheet("Balance Sheet")
    has_prior = statements.get("prior_profit") is not None
    columns = 6 if has_prior else 4
    _title_block(sheet, info, f"BALANCE SHEET AS AT {_long_date(info['end'])}".strip(), columns)
    sheet.append([])
    sheet.append([*([None] * (columns - 1)), caption])
    sheet.cell(sheet.max_row, columns).font = Font(name=FONT, size=12, bold=True)
    sheet.cell(sheet.max_row, columns).alignment = Alignment(horizontal="right")
    top = sheet.max_row + 1
    year = lambda day: f"As at {_short_date(day)}" if day else ""
    sheet.append(["P a r t i c u l a r s", "Note", year(info["end"]) or "Current year", None, *([year(info["prior_end"]) or "Previous year", None] if has_prior else [])])
    sheet.append([None, "No."])
    sheet.merge_cells(start_row=top, start_column=1, end_row=top + 1, end_column=1)
    sheet.merge_cells(start_row=top, start_column=3, end_row=top + 1, end_column=4)
    if has_prior:
        sheet.merge_cells(start_row=top, start_column=5, end_row=top + 1, end_column=6)
    centred = Alignment(horizontal="center", vertical="center", wrap_text=True)
    for row in (top, top + 1):
        for column in range(1, columns + 1):
            sheet.cell(row, column).font = Font(name=FONT, size=12, bold=True)
            sheet.cell(row, column).alignment = centred
    bold_rows: set[int] = {top, top + 1}
    edges: list[int] = []
    split_labels = {note["lines"][0]["code"]: note["split"] for note in statements.get("notes", ()) if note.get("face_split") and note.get("split") and note["lines"]}

    def add(label: Any = None, note: Any = None, values: list[Any] | None = None, subtotal: list[Any] | None = None, bold: bool = False) -> int:
        row = [label, note, None, None, None, None]
        for index, value in enumerate(values or ()):
            row[2 + 2 * index] = value
        for index, value in enumerate(subtotal or ()):
            row[3 + 2 * index] = value
        sheet.append(row[:columns])
        if bold:
            bold_rows.add(sheet.max_row)
        return sheet.max_row

    for number, node in enumerate(full_face(statements, statements["balance_sheet"]), start=1):
        add()
        add(f"{_roman(number)}. {node['label']}", bold=True)
        group_totals: list[int] = []
        blocks = [(None, node["lines"]), *((g["label"], g["lines"]) for g in node["groups"])]
        group_number = 0
        for label, lines in (b for b in blocks if b[1]):
            add()
            # A sub-section that is its own line item (share application money pending allotment) prints once.
            single = bool(label) and len(lines) == 1 and lines[0]["label"].lower() == label.lower()
            if label:
                group_number += 1
                if not single:
                    add(f"{group_number}. {label}", bold=True)
            first = sheet.max_row + 1
            for position, line in enumerate(lines):
                parts = [refs.get(f"{line['code']}#in"), refs.get(f"{line['code']}#out")]
                split = parts[0] and parts[1] and line["code"] in split_labels
                add(f"{group_number}. {label}" if single else f"{_alpha(position)} {line['label']}", None if split else statements["note_refs"].get(line["code"]), None if split else _cells(line["code"], line["current"], line["prior"], refs, divisor, has_prior), bold=single)
                if split:
                    for part_ref, side in zip(parts, ("in", "out")):
                        add(f"        {split_labels[line['code']][f'{side}_label']}", statements["note_refs"].get(line["code"]), [f"={ref}" for ref in part_ref if ref][: 2 if has_prior else 1])
            last = sheet.max_row
            sub = ["=SUM(C%d:C%d)" % (first, last), *(["=SUM(E%d:E%d)" % (first, last)] if has_prior else [])]
            for index, value in enumerate(sub):
                sheet.cell(last, 4 + 2 * index, value)
            group_totals.append(last)
        add()
        add("TOTAL", subtotal=["=" + "+".join(f"D{r}" for r in group_totals), *(["=" + "+".join(f"F{r}" for r in group_totals)] if has_prior else [])], bold=True)
        edges.append(sheet.max_row)
    add()
    for text, note in tail_notes(statements.get("notes", ())):
        add(text, note)
    last_row = sheet.max_row
    _frame(sheet, top, last_row, columns, edges=(top + 1, *edges))
    for row in range(top + 2, last_row + 1):
        sheet.cell(row, 1).font = Font(name=FONT, size=12, bold=row in bold_rows)
        sheet.cell(row, 2).alignment = Alignment(horizontal="center")
        for column in range(3, columns + 1):
            cell = sheet.cell(row, column)
            cell.number_format = ACC
            cell.font = Font(name=FONT, size=12, bold=row in bold_rows)
    _sign_off(sheet, info, (4, 6), "For and on behalf of the Board of Directors")
    sheet.column_dimensions["A"].width = 64
    sheet.column_dimensions["B"].width = 8
    for column in range(3, 7):
        sheet.column_dimensions[get_column_letter(column)].width = 20
    _page(sheet)


def _profit_and_loss(book: Workbook, statements: Mapping[str, Any], info: Mapping[str, Any], refs: Mapping[str, tuple[str, str | None]], divisor: float, caption: str) -> None:
    sheet = book.create_sheet("Profit and Loss")
    has_prior = statements.get("prior_profit") is not None
    columns = 4 if has_prior else 3
    _title_block(sheet, info, f"STATEMENT OF PROFIT AND LOSS FOR THE YEAR ENDED {_long_date(info['end'])}".strip(), columns)
    sheet.append([])
    sheet.append([*([None] * (columns - 1)), caption])
    sheet.cell(sheet.max_row, columns).font = Font(name=FONT, size=12, bold=True)
    sheet.cell(sheet.max_row, columns).alignment = Alignment(horizontal="right")
    top = sheet.max_row + 1
    year = lambda day: f"For the Year Ended {_short_date(day, True)}" if day else ""
    sheet.append(["Particulars", "Note\nNo.", year(info["end"]) or "Current year", *([year(info["prior_end"]) or "Previous year"] if has_prior else [])])
    sheet.row_dimensions[top].height = 32
    for column in range(1, columns + 1):
        sheet.cell(top, column).font = Font(name=FONT, size=12, bold=True)
        sheet.cell(top, column).alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    nodes = {node["code"]: node for node in full_face(statements, statements["profit_and_loss"])}
    bold_rows: set[int] = {top}
    edges: list[int] = []
    cols = [get_column_letter(3 + i) for i in range(2 if has_prior else 1)]

    def add(label: Any = None, note: Any = None, values: list[Any] | None = None, bold: bool = False) -> int:
        sheet.append([label, note, *(values or [])])
        if bold:
            bold_rows.add(sheet.max_row)
        return sheet.max_row

    def lines(node: Mapping[str, Any] | None) -> list[int]:
        rows = []
        for line in (node or {}).get("lines", ()):
            rows.append(add(line["label"], statements["note_refs"].get(line["code"]), _cells(line["code"], line["current"], line["prior"], refs, divisor, has_prior)))
        return rows

    def total(label: str, formula: Any) -> int:
        row = add(label, values=[formula(c) for c in cols], bold=True)
        edges.append(row)
        return row

    def named(label: str, code: str) -> int:
        line = next((l for l in (nodes.get("PL.BT") or {}).get("lines", ()) if l["code"] == code), None)
        if line is None:
            return add(label, values=[0] * len(cols))
        return add(label, statements["note_refs"].get(code), _cells(code, line["current"], line["prior"], refs, divisor, has_prior))

    add()
    add("I) Income", bold=True)
    income = lines(nodes.get("PL.IN"))
    add()
    total_income = total("III) Total Income (I + II)", lambda c: f"=SUM({c}{income[0]}:{c}{income[-1]})" if income else "=0")
    add()
    add("IV) Expenses :", bold=True)
    expenses = lines(nodes.get("PL.EX"))
    add()
    total_expenses = total("Total Expenses", lambda c: f"=SUM({c}{expenses[0]}:{c}{expenses[-1]})" if expenses else "=0")
    add()
    before = total("V. Profit before exceptional and extraordinary items and tax (III - IV)", lambda c: f"={c}{total_income}-{c}{total_expenses}")
    add()
    exceptional = named("VI. Exceptional Items", "PL.BT.EXC")
    add()
    before_extra = total("VII. Profit before extraordinary items and tax (V - VI)", lambda c: f"={c}{before}-{c}{exceptional}")
    add()
    extraordinary = named("VIII. Extraordinary Items", "PL.BT.EXT")
    add()
    before_tax = total("IX. Profit before tax for the year(VII - VIII)", lambda c: f"={c}{before_extra}-{c}{extraordinary}")
    add()
    parts = face_parts(statements, "PL.BT.TAX")
    if parts:
        add("X. Tax expense:", statements["note_refs"].get("PL.BT.TAX"), bold=True)
        taxes = [add(f"     ({number}) {part['label']}", values=_cells(f"PL.BT.TAX#{part['code']}", part["amount"], part["prior"], refs, divisor, has_prior)) for number, part in enumerate(parts, start=1)]
        tax_total = lambda c: f"SUM({c}{taxes[0]}:{c}{taxes[-1]})"
    else:
        add("X. Tax expense:", bold=True)
        tax = named("     Tax expense", "PL.BT.TAX")
        tax_total = lambda c: f"{c}{tax}"
    add()
    profit = total("XI. Profit (Loss) for the period (IX - X)", lambda c: f"={c}{before_tax}-{tax_total(c)}")
    add()
    eps = statements.get("eps")
    if eps is not None:
        # Schedule III items XII-XV: the engine has no discontinuing operations, so they print nil and XV equals XI.
        discontinuing = add("XII. Profit/(loss) from discontinuing operations", values=[0] * len(cols))
        add()
        discontinuing_tax = add("XIII. Tax expense of discontinuing operations", values=[0] * len(cols))
        add()
        after_tax = total("XIV. Profit/(loss) from discontinuing operations (after tax) (XII - XIII)", lambda c: f"={c}{discontinuing}-{c}{discontinuing_tax}")
        add()
        total("XV. Profit (Loss) for the period (XI + XIV)", lambda c: f"={c}{profit}+{c}{after_tax}")
        add()
    if eps:
        add("XVI. Earnings per equity share (in Rs.):", bold=True)
        for number, kind in ((1, "basic"), (2, "diluted")):
            add(f"     ({number}) {kind.capitalize()}", values=[_n(eps[kind]), *([_n(eps[f"{kind}_prior"])] if has_prior else [])])
        add()
    for text, note in tail_notes(statements.get("notes", ())):
        add(text, note)
    last_row = sheet.max_row
    _frame(sheet, top, last_row, columns, edges=tuple(edges))
    for row in range(top + 1, last_row + 1):
        sheet.cell(row, 1).font = Font(name=FONT, size=12, bold=row in bold_rows)
        sheet.cell(row, 2).alignment = Alignment(horizontal="center")
        for column in range(3, columns + 1):
            cell = sheet.cell(row, column)
            cell.number_format = ACC
            cell.font = Font(name=FONT, size=12, bold=row in bold_rows)
    _sign_off(sheet, info, (3, 4), "For and on behalf of the Board of Directors")
    sheet.column_dimensions["A"].width = 70
    sheet.column_dimensions["B"].width = 9
    for column in range(3, 5):
        sheet.column_dimensions[get_column_letter(column)].width = 22
    _page(sheet)


def to_xlsx(statements: Mapping[str, Any], meta: Mapping[str, Any] | None = None, forms: Mapping[str, Any] | None = None) -> bytes:
    book = Workbook()
    book.remove(book.active)
    has_prior = statements.get("prior_profit") is not None
    info = _info(statements, meta)
    notes = statements.get("notes", ())
    rounding = statements.get("rounding")
    divisor = float(Decimal(str(rounding["divisor"]))) if rounding else 1.0
    caption = f"(₹ in {rounding['unit']})" if rounding else "(₹)"
    refs: dict[str, tuple[str, str | None]] = {}
    for note in notes:
        refs.update(_note_sheet(book, note, has_prior, info, divisor, caption, (forms or {}).get(note.get("form"))))
    _balance_sheet(book, statements, info, refs, divisor, caption)
    _profit_and_loss(book, statements, info, refs, divisor, caption)
    # The faces were written after the notes they point at; show them first.
    book.move_sheet("Balance Sheet", offset=-len(notes))
    book.move_sheet("Profit and Loss", offset=-len(notes))

    flow = statements.get("cash_flow")
    if flow and flow.get("required"):
        sheet = book.create_sheet("Cash Flow", index=2)
        sheet.append(["Particulars", f"Current year {caption}"])
        _bold_last(sheet)
        for section in flow["sections"]:
            sheet.append([section["label"]])
            _bold_last(sheet)
            first = sheet.max_row + 1
            for row in section["rows"]:
                sheet.append([f"  {row['label']}", _u(row["amount"], divisor)])
            sheet.append([f"Net cash from {section['code']} activities", f"=SUM(B{first}:B{sheet.max_row})"])
            _bold_last(sheet)
        for text, key in (("Net increase / (decrease) in cash and cash equivalents", "net_change"), ("Cash and cash equivalents at the beginning of the year", "opening_cash"), ("Cash and cash equivalents at the end of the year", "closing_cash")):
            sheet.append([text, _u(flow[key], divisor)])
            _bold_last(sheet)
        sheet.column_dimensions["A"].width = 70
        sheet.column_dimensions["B"].width = 18
        _money_columns(sheet, 2, 2)

    tb = book.create_sheet("Adjusted TB")
    ids = statements["applied_adjustment_ids"]
    tb.append(["Ledger", "Line code", "Unadjusted closing (Dr +)", *(f"Adj #{i}" for i in ids), "Adjusted closing (Dr +)"])
    for row in statements["adjusted_trial_balance"]:
        adjustments = {int(k): v for k, v in row["adjustments"].items()}
        tb.append([row["name"], row["line_code"] or "UNMAPPED", _n(row["unadjusted"]), *(_n(adjustments.get(i)) for i in ids), _n(row["adjusted"])])

    sheet = book.create_sheet("Reclassifications")
    sheet.append(["Rule", "Ledger", "From", "To", "Amount (₹)", "Status"])
    for item in statements["reclassifications"]:
        status = f"Switched off: {item['reason']}" if item.get("switched_off") else item.get("error") or "Applied"
        sheet.append([item["label"], item["name"], item["from"], item["to"], _n(item["amount"]), status])

    sheet = book.create_sheet("Checks")
    sheet.append(["Check", "Status"])
    for check in statements["checks"]:
        sheet.append([check["label"], check["status"]])
    sheet.append([])
    sheet.append(["Format pack", f"{statements['pack']['pack']} {statements['pack']['version']}"])
    sheet.append(["Input fingerprint", statements["input_fingerprint"]])
    for sheet in book.worksheets:
        _typeface(sheet)
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()
