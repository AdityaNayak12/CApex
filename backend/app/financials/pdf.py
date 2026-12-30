"""Print layout of a drafted statement set: cover, balance sheet, statement of
profit and loss, notes, and signature blocks.

Every page carries the draft banner: the statements are prepared from the
books for management to approve and adopt (PRD section 8, Section 144). When a
rounding unit is chosen, the face uses the engine's rounded figures and each
note line rounds its ledgers to the same unit, with any difference shown as a
rounding row so the note still agrees with the face.
"""

from __future__ import annotations

import io
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Mapping

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.platypus import KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from app.financials.notes import display_rows, face_parts, full_face, tail_notes

BANNER = "DRAFT: prepared from the books of account, subject to approval and adoption by management."
CENT = Decimal("0.01")
STYLES = getSampleStyleSheet()
BODY = ParagraphStyle("body", parent=STYLES["BodyText"], fontSize=8.5, leading=11)
SMALL = ParagraphStyle("small", parent=BODY, fontSize=7.5, leading=9.5, textColor=colors.HexColor("#555555"))
HEAD = ParagraphStyle("head", parent=STYLES["Heading3"], fontSize=11, spaceBefore=6, spaceAfter=4)
TITLE = ParagraphStyle("title", parent=STYLES["Title"], fontSize=16)
# Face statements list every Schedule III item, nil ones too: a tighter line keeps the balance sheet on one page.
FACE = ParagraphStyle("face", parent=BODY, fontSize=8, leading=9.5)
# Every table is boxed and ruled by column, as the signed accounts are.
GRID = TableStyle([
    ("FONTSIZE", (0, 0), (-1, -1), 8.5),
    ("BOX", (0, 0), (-1, -1), 0.6, colors.black),
    ("LINEAFTER", (0, 0), (-2, -1), 0.4, colors.black),
    ("LINEBELOW", (0, 0), (-1, 0), 0.6, colors.black),
    ("ALIGN", (1, 0), (-1, -1), "RIGHT"),
    ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
    ("TOPPADDING", (0, 0), (-1, -1), 2),
])
SIGNERS = {"company": "For and on behalf of the Board of Directors", "partnership": "For and on behalf of the partners", "llp": "For and on behalf of the designated partners"}


def _d(value: Any) -> Decimal:
    return Decimal(str(value)) if value not in (None, "") else Decimal("0")


def _indian(value: Decimal) -> str:
    """1234567.5 -> 12,34,567.50 (Indian digit grouping); nil prints as a dash and a negative in brackets, as signed accounts do."""
    if value == 0:
        return "-"
    whole, _, fraction = f"{abs(value):.2f}".partition(".")
    head, tail = whole[:-3], whole[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    shown = ",".join([*groups, tail]) + "." + fraction
    return f"({shown})" if value < 0 else shown


class _Units:
    """Formats amounts in rupees or in the chosen unit (lakhs, crores ...)."""

    def __init__(self, rounding: Mapping[str, Any] | None):
        self.divisor = _d(rounding["divisor"]) if rounding else Decimal("1")
        # The base PDF fonts have no rupee glyph.
        self.caption = f"(All amounts in Rs. {rounding['unit']}, unless stated otherwise)" if rounding else "(All amounts in Rs., unless stated otherwise)"
        self.short = f"(Rs. in {rounding['unit']})" if rounding else "(Amount in Rs.)"

    def value(self, amount: Any) -> Decimal:
        return (_d(amount) / self.divisor).quantize(CENT, ROUND_HALF_UP)

    def show(self, amount: Any, scaled: bool = False) -> str:
        if amount is None:
            return ""
        return _indian(_d(amount) if scaled else self.value(amount))


def _esc(text: Any) -> str:
    return str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("\n", "<br/>")


def _p(text: Any, style: ParagraphStyle = BODY, markup: bool = False) -> Paragraph:
    """A paragraph of plain text; `markup` keeps reportlab tags the caller wrote."""
    return Paragraph(str(text) if markup else _esc(text), style)


HEADER = ParagraphStyle("header", parent=BODY, fontName="Helvetica-Bold", fontSize=8.5, leading=10)


def _table(rows: list[list[Any]], widths: list[float], bold_rows: tuple[int, ...] = ()) -> Table:
    # Text headings wrap, so a dated column heading ("As at 31 March 2026") stays inside its narrow column.
    head = [_p(cell, ParagraphStyle(f"header{min(i, 1)}", parent=HEADER, alignment=2 if i else 0)) if isinstance(cell, str) else cell for i, cell in enumerate(rows[0])]
    table = Table([head, *rows[1:]], colWidths=widths, repeatRows=1)
    style = TableStyle(GRID.getCommands() + [("FONTNAME", (0, r), (-1, r), "Helvetica-Bold") for r in (0, *bold_rows)])
    table.setStyle(style)
    return table


def _roman(number: int) -> str:
    return ["I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X"][number - 1]


def _face(
    tree: list[Mapping[str, Any]], refs: Mapping[str, int], units: _Units, has_prior: bool, rounded: bool,
    heads: tuple[str, str] = ("Current year", "Previous year"), splits: Mapping[str, list[tuple[str, Decimal, Decimal | None]]] | None = None,
) -> tuple[list[list[Any]], list[int], list[int]]:
    """The balance sheet as Schedule III lays it out: I. side, (1) sub-section, (a) line item, nil items included,
    a subtotal under each sub-section and a total per side. Returns the rows, bold rows and ruled (subtotal) rows."""
    rows: list[list[Any]] = [["Particulars", "Note No.", heads[0], *([heads[1]] if has_prior else [])]]
    bold: list[int] = []
    ruled: list[int] = []
    blank = [""] * (2 if has_prior else 1)
    amounts = lambda item: [units.show(item["current"], rounded), *([units.show(item["prior"], rounded)] if has_prior else [])]
    for number, node in enumerate(tree, start=1):
        rows.append([f"{_roman(number)}. {node['label']}", "", *blank])
        bold.append(len(rows) - 1)
        for index, group in enumerate([{"label": None, "lines": node["lines"]}, *node["groups"]]):
            lines = group["lines"]
            if group["label"] and len(lines) == 1 and lines[0]["label"].lower() == group["label"].lower():
                # A sub-section that is its own line item (share application money pending allotment) prints once.
                rows.append([f"({index}) {group['label']}", refs.get(lines[0]["code"], ""), *amounts(lines[0])])
                bold.append(len(rows) - 1)
                continue
            if group["label"]:
                rows.append([f"({index}) {group['label']}", "", *blank])
                bold.append(len(rows) - 1)
            for position, line in enumerate(lines):
                rows.append([_p(f"&nbsp;&nbsp;&nbsp;&nbsp;({chr(ord('a') + position)}) {_esc(line['label'])}", FACE, markup=True), refs.get(line["code"], ""), *amounts(line)])
                for label, current, prior in (splits or {}).get(line["code"], ()):
                    rows.append([_p(f"{'&nbsp;' * 12}{_esc(label)}", SMALL, markup=True), "", units.show(current, True), *([units.show(prior, True)] if has_prior else [])])
            if group["label"]:
                rows.append(["", "", *amounts(group)])
                ruled.append(len(rows) - 1)
        rows.append(["Total", "", *amounts(node)])
        bold.append(len(rows) - 1)
        ruled.append(len(rows) - 1)
    return rows, bold, ruled


def _face_table(rows: list[list[Any]], bold: list[int], ruled: list[int], tail: list[tuple[str, Any]], widths: list[float]) -> Table:
    """A face statement boxed and ruled by column like the signed accounts, with the notes and policies rows at its foot."""
    blank = [""] * (len(rows[0]) - 2)
    heading = ParagraphStyle("face_head", parent=FACE, fontName="Helvetica-Bold", alignment=1)
    rows = [[_p(cell, heading) for cell in rows[0]], *rows[1:], *([text, note or "", *blank] for text, note in tail)]
    table = _table(rows, widths, tuple(bold))
    table.setStyle(TableStyle([
        ("ALIGN", (1, 0), (1, -1), "CENTER"),
        ("VALIGN", (0, 0), (-1, 0), "MIDDLE"),
        ("FONTSIZE", (0, 0), (-1, -1), 8),
        ("TOPPADDING", (0, 1), (-1, -1), 1),
        ("BOTTOMPADDING", (0, 1), (-1, -1), 1),
        *(("LINEABOVE", (2, r), (-1, r), 0.4, colors.black) for r in ruled),
    ]))
    return table


def _profit_and_loss_rows(
    statements: Mapping[str, Any], tree: list[Mapping[str, Any]],
    refs: Mapping[str, int], units: _Units, has_prior: bool, rounded: bool, heads: tuple[str, str],
) -> tuple[list[list[Any]], list[int]]:
    """The statement of profit and loss in Schedule III order, items I to XI, with the tax split and earnings per share."""
    rows: list[list[Any]] = [["Particulars", "Note", heads[0], *([heads[1]] if has_prior else [])]]
    bold: list[int] = []
    lines = {line["code"]: line for node in tree for line in [*node["lines"], *(l for g in node["groups"] for l in g["lines"])]}
    scaled = lambda value: _d(value) if rounded else units.value(value)
    amount = lambda code, key: scaled(lines[code][key]) if code in lines and lines[code][key] is not None else Decimal("0")

    def add(label: str, note: Any = "", current: Decimal | None = None, prior: Decimal | None = None, strong: bool = False, indent: int = 0) -> None:
        cells = [_indian(current) if current is not None else "", *([_indian(prior) if prior is not None else ""] if has_prior else [])]
        rows.append([_p(f"{'&nbsp;' * indent}{_esc(label)}", markup=True), note, *cells])
        if strong:
            bold.append(len(rows) - 1)

    def line(label: str, code: str, indent: int = 0) -> tuple[Decimal, Decimal]:
        values = amount(code, "current"), amount(code, "prior")
        add(label, refs.get(code, ""), values[0], values[1] if has_prior else None, indent=indent)
        return values

    def total(label: str, current: Decimal, prior: Decimal) -> None:
        add(label, "", current, prior if has_prior else None, strong=True)

    revenue, other = line("I. Revenue from operations", "PL.IN.REV"), line("II. Other income", "PL.IN.OI")
    total("III. Total income (I + II)", revenue[0] + other[0], revenue[1] + other[1])
    add("IV. Expenses:", strong=True)
    expense_codes = [line["code"] for node in tree if node["code"] == "PL.EX" for line in [*node["lines"], *(l for g in node["groups"] for l in g["lines"])]]
    expenses = [line(lines[code]["label"], code, indent=4) for code in expense_codes]
    total("Total expenses (IV)", sum((e[0] for e in expenses), Decimal("0")), sum((e[1] for e in expenses), Decimal("0")))
    before = (revenue[0] + other[0] - sum((e[0] for e in expenses), Decimal("0")), revenue[1] + other[1] - sum((e[1] for e in expenses), Decimal("0")))
    total("V. Profit before exceptional and extraordinary items and tax (III - IV)", *before)
    exceptional = line("VI. Exceptional items", "PL.BT.EXC")
    before_extra = (before[0] - exceptional[0], before[1] - exceptional[1])
    total("VII. Profit before extraordinary items and tax (V - VI)", *before_extra)
    extraordinary = line("VIII. Extraordinary items", "PL.BT.EXT")
    before_tax = (before_extra[0] - extraordinary[0], before_extra[1] - extraordinary[1])
    total("IX. Profit before tax (VII - VIII)", *before_tax)
    parts = face_parts(statements, "PL.BT.TAX")
    tax = (amount("PL.BT.TAX", "current"), amount("PL.BT.TAX", "prior"))
    if parts:
        add("X. Tax expense:", refs.get("PL.BT.TAX", ""))
        # Each part rounds on its own; the last takes what is left, so the parts add up to the tax line as printed.
        shown = [(units.value(p["amount"]), units.value(p["prior"]) if p["prior"] is not None else Decimal("0")) for p in parts[:-1]]
        shown.append((tax[0] - sum((v[0] for v in shown), Decimal("0")), tax[1] - sum((v[1] for v in shown), Decimal("0"))))
        for number, (part, (current, prior)) in enumerate(zip(parts, shown), start=1):
            add(f"({number}) {part['label']}", "", current, prior if has_prior else None, indent=4)
    else:
        line("X. Tax expense", "PL.BT.TAX")
    total("XI. Profit (Loss) for the period (IX - X)", before_tax[0] - tax[0], before_tax[1] - tax[1])
    eps = statements.get("eps")
    if eps is not None:
        # Schedule III items XII-XV: the engine has no discontinuing operations, so they print nil and XV equals XI.
        nil = Decimal("0")
        for label in ("XII. Profit/(loss) from discontinuing operations", "XIII. Tax expense of discontinuing operations", "XIV. Profit/(loss) from discontinuing operations (after tax) (XII - XIII)"):
            add(label, "", nil, nil if has_prior else None)
        total("XV. Profit (Loss) for the period (XI + XIV)", before_tax[0] - tax[0], before_tax[1] - tax[1])
    if eps:
        add("XVI. Earnings per equity share (in Rs.):", strong=True)
        for number, kind in ((1, "basic"), (2, "diluted")):
            current, prior = eps[kind], eps[f"{kind}_prior"]
            add(f"({number}) {kind.capitalize()}", "", _d(current) if current is not None else None, _d(prior) if prior is not None else None, indent=4)
    return rows, bold


def _signatures(statements: Mapping[str, Any], meta: Mapping[str, Any]) -> Table:
    sign = statements.get("presentation") or {}
    blank = "__________"
    auditor = [
        "As per our report of even date attached",
        f"For {sign.get('auditor_firm') or blank}",
        "Chartered Accountants",
        f"Firm Registration No. {sign.get('firm_registration_no') or blank}",
        "", "",
        sign.get("auditor_partner") or blank,
        "Partner",
        f"Membership No. {sign.get('membership_no') or blank}",
        f"UDIN: {sign.get('udin') or blank}",
    ]
    entity = [SIGNERS.get(meta.get("constitution") or "", f"For {meta['entity']}"), meta["entity"] if meta.get("constitution") in SIGNERS else "", "", ""]
    for person in sign.get("signatories") or ():
        entity += [person.get("name") or blank, " ".join(filter(None, [person.get("designation"), f"({person['id_number']})" if person.get("id_number") else None])), ""]
    place_date = [f"Place: {sign.get('place') or blank}", f"Date: {sign.get('signing_date') or blank}"]
    left, right = auditor + [""] + place_date, entity + [""] + place_date
    height = max(len(left), len(right))
    rows = [[_p(a), _p(b)] for a, b in zip(left + [""] * (height - len(left)), right + [""] * (height - len(right)))]
    table = Table(rows, colWidths=[85 * mm, 85 * mm])
    table.setStyle(TableStyle([("FONTSIZE", (0, 0), (-1, -1), 8.5), ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 0)]))
    return table


def _note_lines(note: Mapping[str, Any], face: Mapping[str, Mapping[str, Any]], units: _Units, has_prior: bool, heads: tuple[str, str]) -> list[Any]:
    """The sub-heads or ledgers behind each line, rounded to the unit, with a rounding row where they do not add up to the face."""
    rows: list[list[Any]] = [["Particulars", heads[0], *([heads[1]] if has_prior else [])]]
    bold = []
    for line in note["lines"]:
        rows.append([line["label"], "", *([""] if has_prior else [])])
        bold.append(len(rows) - 1)
        columns = [("amount", "current")] + ([("prior", "prior")] if has_prior else [])
        items = display_rows(line)
        shown = {col: [units.value(item[1 if col == "amount" else 2]) for item in items] for col, _ in columns}
        for i, (label, *_) in enumerate(items):
            rows.append([_p(f"&nbsp;&nbsp;&nbsp;&nbsp;{_esc(label)}", markup=True), *(_indian(shown[col][i]) for col, _ in columns)])
        target = face.get(line["code"], line)
        gaps = [_d(target.get(key)) if face else units.value(line[key]) for _, key in columns]
        gaps = [gap - sum(shown[col], Decimal("0")) for gap, (col, _) in zip(gaps, columns)]
        if any(gaps):
            rows.append(["    Rounding difference", *(_indian(g) for g in gaps)])
        rows.append([f"Total {line['label'].lower()}", *(_indian(_d(target.get(key)) if face else units.value(line[key])) for _, key in columns)])
        bold.append(len(rows) - 1)
    return [_table(rows, [110 * mm, 30 * mm, 30 * mm][: len(rows[0])], tuple(bold))]


def _inputs(form: Mapping[str, Any] | None, payload: Mapping[str, Any], names: Mapping[int, str], units: _Units) -> list[Any]:
    """Form inputs, laid out from the form's own field list."""
    if form is None:
        return []
    out: list[Any] = []

    def text(field: Mapping[str, Any], value: Any) -> str:
        if value in (None, ""):
            return ""
        if field["type"] == "ledger":
            return names.get(int(value), f"Ledger {value}")
        if field["type"] == "money":
            return units.show(value)
        if field["type"] == "bool":
            return "Yes" if value else "No"
        return str(value)

    for field in form["fields"]:
        value = payload.get(field["name"])
        if field["type"] != "table":
            if value not in (None, ""):
                label = field["label"] if field["label"].endswith("?") else f"{field['label']}:"
                answer = text(field, value)
                out.append(_p(f"<b>{_esc(label)}</b> {_esc(answer[:1].upper() + answer[1:] if field['type'] == 'enum' else answer)}", markup=True))
            continue
        if not value:
            continue
        columns = field["columns"]
        if [c["type"] for c in columns] == ["text", "longtext"]:
            # Heading-and-wording tables (accounting policies) read as numbered paragraphs.
            for number, row in enumerate(value, start=1):
                out.append(_p(f"<b>{number}. {_esc(row.get(columns[0]['name']) or '')}</b>", markup=True))
                out.append(_p(row.get(columns[1]["name"]) or ""))
                out.append(Spacer(1, 3))
            continue
        out.append(_p(f"<b>{_esc(field['label'])}</b>", markup=True))
        width = 170 * mm / len(columns)
        out.append(_table([[_p(c["label"], SMALL) for c in columns], *([_p(text(c, row.get(c["name"])), SMALL) for c in columns] for row in value)], [width] * len(columns)))
        out.append(Spacer(1, 3))
    return out


def _note_title(text: str, caption: str) -> Table:
    """The note's heading with its unit at the right, as the signed accounts print it."""
    table = Table([[_p(text, HEAD), _p(caption, ParagraphStyle("note_unit", parent=SMALL, alignment=2))]], colWidths=[140 * mm, 30 * mm])
    table.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "BOTTOM"), ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0)]))
    return table


def _note(note: Mapping[str, Any], face: Mapping[str, Mapping[str, Any]], units: _Units, has_prior: bool, forms: Mapping[str, Any], names: Mapping[int, str], heads: tuple[str, str]) -> list[Any]:
    amounts = note["lines"] or note.get("inputs") or any(note.get(key) for key in ("movement", "split", "allocation", "ageing"))
    parts: list[Any] = [_note_title(f"Note {note['number']}: {note['title']}", units.short if amounts else "")]
    if note["lines"]:
        parts += _note_lines(note, face, units, has_prior, heads)
    if note.get("movement"):
        parts.append(_table([["Movement during the year", "Opening", "Profit for the year", "Other movements", "Closing"],
                             *([_p(row["label"], SMALL), *(units.show(row[key]) for key in ("opening", "profit", "other", "closing"))] for row in note["movement"])],
                            [62 * mm, 27 * mm, 27 * mm, 27 * mm, 27 * mm]))
    split = note.get("split")
    if split:
        parts.append(_table([["Of which", heads[0], *([heads[1]] if has_prior else [])]] + [
            [_p(split[f"{side}_label"]), units.show(split[f"{side}_total"]), *([units.show(split[f"{side}_prior"])] if has_prior else [])] for side in ("in", "out")
        ], [110 * mm, 30 * mm, 30 * mm][: 3 if has_prior else 2]))
    if note.get("allocation"):
        parts.append(_table([["Owner", "Share", "Capital", "Current", "Share of profit", "Closing"]] + [
            [row["name"], f"{_d(row['share_percent']).normalize()}%", units.show(row["capital"]), units.show(row["current"]), units.show(row["profit_share"]), units.show(row["closing"])] for row in note["allocation"]
        ], [50 * mm, 16 * mm, 26 * mm, 26 * mm, 26 * mm, 26 * mm]))
    if note.get("ratios"):
        rows = [["Ratio", heads[0], *([heads[1], "Change"] if has_prior else []), _p("Reason for a change over 25%", HEADER)]]
        for row in note["ratios"]:
            shown = lambda v, n: (f"{_d(v)}{'%' if row['unit'] == 'percent' else ''}" if v is not None else (n or "n/a"))
            rows.append([
                _p(row["label"], SMALL), _p(shown(row["current"], row["note"]), SMALL),
                *([_p(shown(row["prior"], row["prior_note"]), SMALL), f"{_d(row['change_percent'])}%" if row["change_percent"] is not None else ""] if has_prior else []),
                _p(row["reason"] or ("Reason required" if row["needs_reason"] else ""), SMALL),
            ])
        parts.append(_table(rows, [42 * mm, 24 * mm, *([24 * mm, 18 * mm] if has_prior else []), 62 * mm]))
    ageing = note.get("ageing")
    if ageing:
        due_dates = (ageing.get("dated_from") or "").startswith("due date")
        parts.append(_p(f"Ageing as at {ageing['as_of']}, from the {'due date, or the date of the transaction where no due date is specified' if due_dates else 'date of the transaction (no due dates specified)'}.", SMALL))
        n = len(ageing["buckets"]) + 1
        shown = [r for r in ageing["rows"] if _d(r["total"])]
        amounts = [[units.show(a) for a in r["amounts"]] + [units.show(r["total"])] for r in shown]
        rows = [[_p("Particulars", SMALL), *(_p(b, SMALL) for b in ageing["buckets"]), _p("Total", SMALL)]]
        rows += [[_p(r["category"], SMALL), *a] for r, a in zip(shown, amounts)]
        # Seven amount columns share the page: widen them to the widest figure (Particulars keeps at least 30 mm),
        # and shrink the figures only when even that is too narrow, so no amount spills into the next cell.
        need = max((stringWidth(s, "Helvetica", 8.5) for a in amounts for s in a), default=0)
        width = min(max(need + 6, 120 * mm / n), 140 * mm / n)
        table = _table(rows, [170 * mm - n * width] + [width] * n)
        table.setStyle(TableStyle([("LEFTPADDING", (1, 1), (-1, -1), 3), ("RIGHTPADDING", (1, 1), (-1, -1), 3),
                                   ("FONTSIZE", (1, 1), (-1, -1), min(8.5, 8.5 * (width - 6) / need) if need else 8.5)]))
        parts.append(table)
        if _d(ageing.get("credit_balances") or 0):
            parts.append(_p(f"Balances on the opposite side, {units.show(ageing['credit_balances'])}, are not aged.", SMALL))
        if ageing.get("brought_forward_note"):
            parts.append(_p(ageing["brought_forward_note"], SMALL))
    if note.get("inputs"):
        parts += _inputs(forms.get(note["form"]), note["inputs"], names, units)
    if note.get("not_applicable_reason"):
        parts.append(_p(f"Not applicable: {note['not_applicable_reason']}", SMALL))
    elif note.get("form") and not note.get("inputs"):
        parts.append(_p("[Inputs for this note have not been entered yet.]", SMALL))
    parts.append(Spacer(1, 6))
    return [KeepTogether(parts[:3]), *parts[3:]]


def _cash_flow_table(flow: Mapping[str, Any], units: _Units, heads: tuple[str, str]) -> Table:
    """Indirect-method cash flow; the previous year comes from last year's released draft when there is one."""
    prior = flow.get("prior")
    prior_rows = {s["code"]: {r["label"]: r["amount"] for r in s["rows"]} for s in (prior or {}).get("sections", ())}
    prior_totals = {s["code"]: s["total"] for s in (prior or {}).get("sections", ())}
    head = ["Particulars", heads[0], *([heads[1]] if prior else [])]
    rows: list[list[Any]] = [head]
    bold = []
    for section in flow["sections"]:
        rows.append([section["label"], "", *([""] if prior else [])])
        bold.append(len(rows) - 1)
        for row in section["rows"]:
            rows.append([_p(f"&nbsp;&nbsp;&nbsp;&nbsp;{_esc(row['label'])}", markup=True), units.show(row["amount"]), *([units.show(prior_rows.get(section["code"], {}).get(row["label"]))] if prior else [])])
        rows.append([f"Net cash from {section['code']} activities", units.show(section["total"]), *([units.show(prior_totals.get(section["code"]))] if prior else [])])
        bold.append(len(rows) - 1)
    for text, key in (("Net increase / (decrease) in cash and cash equivalents", "net_change"), ("Cash and cash equivalents at the beginning of the year", "opening_cash"), ("Cash and cash equivalents at the end of the year", "closing_cash")):
        rows.append([text, units.show(flow[key]), *([units.show(prior.get(key))] if prior else [])])
        bold.append(len(rows) - 1)
    return _table(rows, [110 * mm, 30 * mm, 30 * mm][: len(head)], tuple(bold))


def _face_lines(trees: list[list[Mapping[str, Any]]]) -> dict[str, Mapping[str, Any]]:
    return {line["code"]: line for tree in trees for node in tree for line in [*node["lines"], *(l for g in node["groups"] for l in g["lines"])]}


def _face_splits(statements: Mapping[str, Any], trees: list[list[Mapping[str, Any]]], units: _Units, rounded: bool, has_prior: bool) -> dict[str, list[tuple[str, Decimal, Decimal | None]]]:
    """Lines the face shows in two parts (trade payables: micro and small enterprises, and others).

    The second part is the line less the first, so the two always add up to the line as printed.
    """
    lines = _face_lines(trees)
    scaled = lambda value: _d(value) if rounded else units.value(value)
    out = {}
    for note in statements.get("notes", ()):
        split = note.get("split")
        if not (note.get("face_split") and split and note["lines"] and note["lines"][0]["code"] in lines):
            continue
        line = lines[note["lines"][0]["code"]]
        first = units.value(split["in_total"])
        first_prior = units.value(split["in_prior"]) if has_prior and split["in_prior"] is not None and line["prior"] is not None else None
        out[line["code"]] = [
            (split["in_label"], first, first_prior),
            (split["out_label"], scaled(line["current"]) - first, scaled(line["prior"]) - first_prior if first_prior is not None else None),
        ]
    return out


def _prior_end(day: date) -> date:
    try:
        return day.replace(year=day.year - 1)
    except ValueError:  # 29 February
        return day.replace(year=day.year - 1, day=28)


def _entity_header(meta: Mapping[str, Any], sign: Mapping[str, Any]) -> list[Any]:
    lines = [_p(meta["entity"], ParagraphStyle("entity", parent=HEAD, alignment=1, spaceBefore=0, spaceAfter=1))]
    for text in (f"Regd. office: {sign['registered_office']}" if sign.get("registered_office") else None, f"CIN: {sign['cin']}" if sign.get("cin") else None):
        if text:
            lines.append(_p(text, ParagraphStyle("entity_sub", parent=SMALL, alignment=1)))
    return lines


def to_pdf(statements: Mapping[str, Any], meta: Mapping[str, Any], forms: Mapping[str, Any]) -> bytes:
    """Render the draft. `meta` holds entity, constitution, period_end and an optional version label."""
    rounding = statements.get("rounding")
    units = _Units(rounding)
    has_prior = statements.get("prior_profit") is not None
    refs = statements.get("note_refs", {})
    names = {row["ledger_account_id"]: row["name"] for row in statements["adjusted_trial_balance"] if row["ledger_account_id"] is not None}
    period_end = meta["period_end"] if isinstance(meta["period_end"], date) else date.fromisoformat(str(meta["period_end"]))
    year_end = f"{period_end.day} {period_end.strftime('%B %Y')}"
    bs, pl = (full_face(statements, (rounding or statements)[key]) for key in ("balance_sheet", "profit_and_loss"))

    def page(canvas: Any, doc: Any) -> None:
        canvas.saveState()
        canvas.setFont("Helvetica-Bold", 8)
        canvas.setFillColor(colors.HexColor("#b42318"))
        canvas.drawCentredString(A4[0] / 2, A4[1] - 12 * mm, BANNER)
        canvas.setFillColor(colors.HexColor("#555555"))
        canvas.setFont("Helvetica", 7.5)
        canvas.drawString(20 * mm, 10 * mm, f"{meta['entity']}: financial statements for the year ended {year_end}")
        canvas.drawRightString(A4[0] - 20 * mm, 10 * mm, f"Page {doc.page}")
        canvas.restoreState()

    story: list[Any] = [Spacer(1, 50 * mm), _p(meta["entity"], TITLE), _p(f"Financial statements for the year ended {year_end}", STYLES["Heading2"])]
    story += [Spacer(1, 6), _p(statements["pack"]["title"], BODY), _p(f"Draft {meta.get('version') or 'preview (not released)'}", BODY), Spacer(1, 12), _p(BANNER, SMALL), PageBreak()]

    prior_end = _prior_end(period_end)
    prior_year_end = f"{prior_end.day} {prior_end.strftime('%B %Y')}"
    sign = statements.get("presentation") or {}
    splits = _face_splits(statements, [bs, pl], units, rounding is not None, has_prior)
    pl_heads = (f"Year ended {year_end}", f"Year ended {prior_year_end}")
    bs_heads = (f"As at {year_end}", f"As at {prior_year_end}")
    tail = tail_notes(statements.get("notes", ()))
    for title, (rows, bold, ruled) in (
        (f"Balance Sheet as at {year_end}", _face(bs, refs, units, has_prior, rounding is not None, bs_heads, splits)),
        (f"Statement of Profit and Loss for the year ended {year_end}", (*_profit_and_loss_rows(statements, pl, refs, units, has_prior, rounding is not None, pl_heads), [])),
    ):
        story += [*_entity_header(meta, sign), _p(title, ParagraphStyle("statement_title", parent=HEAD, alignment=1)), _p(units.caption, ParagraphStyle("caption", parent=SMALL, alignment=2)), Spacer(1, 4),
                  _face_table(rows, bold, ruled, tail, [100 * mm, 14 * mm, 28 * mm, 28 * mm][: len(rows[0])])]
        story += [Spacer(1, 4), _p("The accompanying notes form an integral part of the financial statements.", SMALL), Spacer(1, 14), _signatures(statements, meta), PageBreak()]

    flow = statements.get("cash_flow")
    if flow and flow.get("required"):
        story += [_p(f"Cash Flow Statement for the year ended {year_end}", HEAD), _p(units.caption, SMALL), Spacer(1, 4), _cash_flow_table(flow, units, pl_heads), Spacer(1, 14), _signatures(statements, meta), PageBreak()]

    face = _face_lines([bs, pl]) if rounding else {}
    # A note on a profit and loss line reads "Year ended"; ratios cover the year too; the rest are balances "As at".
    pl_codes = set(_face_lines([pl]))
    story += [_p("Notes to the financial statements", HEAD), _p(units.caption, SMALL)]
    for note in statements.get("notes", ()):
        in_year = note.get("ratios") or any(line["code"] in pl_codes for line in note["lines"])
        story += _note(note, face, units, has_prior, forms, names, pl_heads if in_year else bs_heads)
    story += [Spacer(1, 14), _signatures(statements, meta)]

    buffer = io.BytesIO()
    SimpleDocTemplate(buffer, pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm, topMargin=20 * mm, bottomMargin=18 * mm, title=f"{meta['entity']}: draft financial statements").build(story, onFirstPage=page, onLaterPages=page)
    return buffer.getvalue()
