"""Deterministic in-memory workpaper exports."""

from __future__ import annotations

import hashlib
import io
import json
import re
import zipfile
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Iterable, Mapping


def _value(item: Any, key: str, default: Any = None) -> Any:
    if isinstance(item, Mapping):
        return item.get(key, default)
    return getattr(item, key, default)


def _payload(workpaper: Any) -> dict[str, Any]:
    raw = _value(workpaper, "payload_json")
    if raw is None:
        raw = _value(workpaper, "payload", {})
    return dict(raw or {}) if isinstance(raw, Mapping) else {"rows": raw}


def _json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, default=str, ensure_ascii=False)


def _html_text(value: str) -> str:
    return value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("\n", "<br/>")


def _text_chunks(text: str, chunk_size: int = 900) -> list[str]:
    return [text[index:index + chunk_size] for index in range(0, max(len(text), 1), chunk_size)]


def _manifest_chunks(value: Any, chunk_size: int = 900) -> list[str]:
    return _text_chunks(json.dumps(value, sort_keys=True, indent=2, default=str, ensure_ascii=False), chunk_size)


def _lines(workpaper: Any, *, evidence_links: Iterable[Any] | None = None, finding_links: Iterable[Any] | None = None, review_notes: Iterable[Any] | None = None, audit_trail: Iterable[Any] | None = None) -> list[tuple[str, Any]]:
    payload = _payload(workpaper)
    evidence = list(evidence_links if evidence_links is not None else (_value(workpaper, "evidence_links", []) or []))
    findings = list(finding_links if finding_links is not None else (_value(workpaper, "finding_links", []) or []))
    notes = list(review_notes if review_notes is not None else (_value(workpaper, "review_notes", []) or []))
    trail = list(audit_trail if audit_trail is not None else (_value(workpaper, "audit_trail", []) or []))
    lines: list[tuple[str, Any]] = [
        ("Workpaper", _value(workpaper, "name", _value(workpaper, "workpaper_type", "Workpaper"))),
        ("Type", _value(workpaper, "workpaper_type", "")),
        ("Status", _value(workpaper, "status", "draft")),
        ("Version", _value(workpaper, "version", 1)),
        ("Preparer", _value(workpaper, "prepared_by_user_id", "Not assigned")),
        ("Reviewer", _value(workpaper, "reviewed_by_user_id", "Not assigned")),
        ("Source data", payload),
        ("Source references", _value(workpaper, "source_references", {}) or {}),
        ("Evidence links", evidence),
        ("Finding links", findings),
        ("Review notes", notes),
        ("Audit trail", trail),
    ]
    if _value(workpaper, "manifest") is not None:
        lines.extend([
            ("Canonical manifest", _value(workpaper, "manifest", {})),
            ("Manifest SHA-256", _value(workpaper, "manifest_sha256", "")),
        ])
    return lines


# Internal ids and per-row lineage (the dataset fingerprint is printed once under "Source references").
_HIDDEN_COLUMNS = {"account_id", "account_code", "source_refs"}


def _is_scalar(value: Any) -> bool:
    return not isinstance(value, (Mapping, list, tuple))


def _cell_text(value: Any) -> str:
    if isinstance(value, Mapping):
        return ", ".join(f"{_label(k)}: {_cell_text(v)}" for k, v in value.items()) or "-"
    if isinstance(value, (list, tuple)):
        return "; ".join(_cell_text(v) for v in value) or "-"
    if value is None or value == "":
        return "-"
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, (float, Decimal)):
        return f"{value:,.2f}"
    return str(value)


def _label(key: Any) -> str:
    return str(key).replace("_", " ").capitalize()


def _pdf_flowables(value: Any, body: Any, small: Any, width: float) -> list[Any]:
    """Render a payload value as readable flowables instead of a JSON dump."""
    from reportlab.lib import colors
    from reportlab.platypus import Paragraph, Spacer, Table, TableStyle

    def para(text: Any, style: Any = body) -> Any:
        return Paragraph(_html_text(_cell_text(text)), style)

    if isinstance(value, Mapping) and value:
        scalars = [(k, v) for k, v in value.items() if _is_scalar(v)]
        out: list[Any] = []
        if scalars:
            kv = [[para(_label(k) if i == 0 else "", small), para(chunk, small)] for k, v in scalars for i, chunk in enumerate(_text_chunks(_cell_text(v)))]
            table = Table(kv, colWidths=[width * 0.3, width * 0.7])
            table.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#e2e8f0")), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
            out.append(table)
        for key, child in value.items():
            if not _is_scalar(child):
                out += [Spacer(1, 4), Paragraph(f"<b>{_html_text(_label(key))}</b>", body), *_pdf_flowables(child, body, small, width)]
        return out
    if isinstance(value, (list, tuple)) and value and all(isinstance(row, Mapping) for row in value):
        columns = [k for k in dict.fromkeys(k for row in value for k in row) if k not in _HIDDEN_COLUMNS and any(row.get(k) not in (None, "") for row in value)]
        weights = [min(max(len(_label(k)), *(len(_cell_text(row.get(k))) for row in value[:200])), 40) + 4 for k in columns]
        widths = [width * w / sum(weights) for w in weights]
        numeric = [all(isinstance(row.get(k), (int, float, Decimal)) and not isinstance(row.get(k), bool) or row.get(k) is None for row in value) for k in columns]
        data = [[Paragraph(f"<b>{_html_text(_label(k))}</b>", small) for k in columns]]
        for row in value:
            # A table cell cannot split across pages, so long text spills into continuation rows.
            parts = [_text_chunks(_cell_text(row.get(k))) if row.get(k) is not None else [""] for k in columns]
            for line in range(max(len(chunks) for chunks in parts)):
                data.append([para(chunks[line] if line < len(chunks) else "", small) for chunks in parts])
        table = Table(data, colWidths=widths, repeatRows=1)
        style = [
            ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#cbd5e1")),
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e2e8f0")),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 3), ("RIGHTPADDING", (0, 0), (-1, -1), 3),
            ("TOPPADDING", (0, 0), (-1, -1), 2), ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
        ]
        table.setStyle(TableStyle(style))
        for index, is_num in enumerate(numeric):
            if is_num:
                for row_index in range(1, len(data)):
                    data[row_index][index].style = right_style(small)
        return [table]
    if isinstance(value, (list, tuple)) and value:
        return [para(chunk) for chunk in _text_chunks("; ".join(_cell_text(item) for item in value))]
    if isinstance(value, Mapping) or isinstance(value, (list, tuple)):
        return [para("None")]
    return [para(chunk) for chunk in _text_chunks(_cell_text(value))]


def right_style(base: Any) -> Any:
    from reportlab.lib.enums import TA_RIGHT
    from reportlab.lib.styles import ParagraphStyle

    return ParagraphStyle("num", parent=base, alignment=TA_RIGHT)


def export_pdf(workpaper: Any, *, evidence_links: Iterable[Any] | None = None, finding_links: Iterable[Any] | None = None, review_notes: Iterable[Any] | None = None, audit_trail: Iterable[Any] | None = None) -> bytes:
    """Return a readable PDF containing workpaper data and its lineage."""
    try:
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import A4, landscape
        from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
        from reportlab.lib.units import mm
        from reportlab.pdfgen.canvas import Canvas
        from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    except ImportError as exc:  # pragma: no cover - dependency installation is environment-specific
        raise RuntimeError("PDF export requires reportlab") from exc

    stream = io.BytesIO()
    page = landscape(A4)
    document = SimpleDocTemplate(stream, pagesize=page, rightMargin=14 * mm, leftMargin=14 * mm, topMargin=12 * mm, bottomMargin=12 * mm, pageCompression=0)
    width = page[0] - 28 * mm
    styles = getSampleStyleSheet()
    body = styles["BodyText"]
    body.leading = 13
    small = ParagraphStyle("small", parent=body, fontSize=7.5, leading=9.5)
    heading = ParagraphStyle("section", parent=styles["Heading3"], spaceBefore=10, spaceAfter=3)
    story: list[Any] = [Paragraph(_html_text(str(_value(workpaper, "name", "Audit workpaper"))), styles["Title"]), Spacer(1, 6)]
    lines = _lines(workpaper, evidence_links=evidence_links, finding_links=finding_links, review_notes=review_notes, audit_trail=audit_trail)
    header_rows = [[Paragraph(f"<b>{label}</b>", body), Paragraph(_html_text(_cell_text(value)), body)] for label, value in lines[:6]]
    header = Table(header_rows, colWidths=[36 * mm, width - 36 * mm])
    header.setStyle(TableStyle([
        ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#cbd5e1")),
        ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#f1f5f9")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ]))
    story.append(header)
    for label, value in lines[6:]:
        story.append(Paragraph(_html_text(label), heading))
        if label == "Canonical manifest":
            # Manifest is a hashed canonical artifact: keep it verbatim.
            story += [Paragraph(_html_text(chunk), small) for chunk in _manifest_chunks(value)]
        elif isinstance(value, str):
            story.append(Paragraph(_html_text(value or "-"), body))
        else:
            story += _pdf_flowables(value, body, small, width)

    def deterministic_canvas(*args: Any, **kwargs: Any) -> Canvas:
        kwargs["invariant"] = 1
        return Canvas(*args, **kwargs)

    document.build(story, canvasmaker=deterministic_canvas)
    return stream.getvalue()


def _xlsx_value(value: Any) -> Any:
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return _cell_text(value) if isinstance(value, (Mapping, list, tuple)) else str(value)


def _flatten(record: Any, prefix: str = "") -> dict[str, Any]:
    """Expand nested mappings into one column per leaf so numbers stay numeric."""
    if not isinstance(record, Mapping):
        return {prefix or "Value": record}
    flat: dict[str, Any] = {}
    for key, child in record.items():
        name = f"{prefix}: {_label(key)}" if prefix else _label(key)
        flat.update(_flatten(child, name) if isinstance(child, Mapping) and child else {name: child})
    return flat


def _xlsx_sheet_name(name: str, used: set[str]) -> str:
    base = re.sub(r"[\\/*?:\[\]]", " ", _label(name)).strip()[:28] or "Sheet"
    candidate, index = base, 2
    while candidate.lower() in used:
        candidate, index = f"{base} {index}", index + 1
    used.add(candidate.lower())
    return candidate


def export_xlsx(workpaper: Any) -> bytes:
    """Return an XLSX: a Summary sheet plus one formatted table sheet per list."""
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Alignment, Font, PatternFill
        from openpyxl.utils import get_column_letter
    except ImportError as exc:  # pragma: no cover - dependency installation is environment-specific
        raise RuntimeError("XLSX export requires openpyxl") from exc
    workbook = Workbook()
    fixed_time = datetime(2000, 1, 1)
    workbook.properties.created = fixed_time
    workbook.properties.modified = fixed_time
    workbook.properties.lastModifiedBy = ""
    bold = Font(bold=True)
    header_fill = PatternFill("solid", start_color="E2E8F0")
    wrap = Alignment(wrap_text=True, vertical="top")

    def put(sheet: Any, row: int, column: int, value: Any) -> Any:
        cell = sheet.cell(row=row, column=column, value=_xlsx_value(value))
        if isinstance(cell.value, str):
            cell.data_type = "s"  # inert text: a leading "=" must never become a formula
            cell.alignment = wrap
        elif isinstance(cell.value, float):
            cell.number_format = "#,##0.00"
        return cell

    def fit(sheet: Any, widths: dict[int, int]) -> None:
        for column, width in widths.items():
            sheet.column_dimensions[get_column_letter(column)].width = max(10, min(width + 2, 50))

    def table(sheet: Any, records: list[Any]) -> None:
        records = [_flatten(record) for record in records]
        columns = list(dict.fromkeys(k for row in records for k in row))
        widths = {}
        for column, key in enumerate(columns, 1):
            cell = put(sheet, 1, column, key)
            cell.font, cell.fill = bold, header_fill
            widths[column] = len(str(cell.value))
        for row_index, record in enumerate(records, 2):
            for column, key in enumerate(columns, 1):
                cell = put(sheet, row_index, column, record.get(key))
                widths[column] = max(widths[column], len(str(cell.value if cell.value is not None else "")))
        fit(sheet, widths)
        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = f"A1:{get_column_letter(len(columns))}{len(records) + 1}"

    summary = workbook.active
    summary.title = "Summary"
    used = {"summary"}
    lines = _lines(workpaper)
    row = 1
    pending: list[tuple[str, list[Any]]] = []

    def summary_pair(label: str, value: Any) -> None:
        nonlocal row
        put(summary, row, 1, label).font = bold
        put(summary, row, 2, value)
        row += 1

    def collect(label: str, value: Any) -> None:
        if isinstance(value, (list, tuple)) and value and all(isinstance(item, Mapping) for item in value):
            pending.append((label, list(value)))
            summary_pair(label, f"{len(value)} rows - see sheet")
        elif isinstance(value, Mapping):
            for key, child in value.items():
                collect(_label(key) if label == "Source data" else f"{label}: {_label(key)}", child)
        elif isinstance(value, (list, tuple)):
            summary_pair(label, value if value else "None")
        else:
            summary_pair(label, value)

    for label, value in lines:
        if label == "Canonical manifest":
            summary_pair(label, "\n".join(_manifest_chunks(value)))
        else:
            collect(label, value)
    fit(summary, {1: 32, 2: 70})
    summary.column_dimensions["B"].width = 70
    for label, records in pending:
        table(workbook.create_sheet(_xlsx_sheet_name(label, used)), records)
    stream = io.BytesIO()
    workbook.save(stream)
    source = io.BytesIO(stream.getvalue())
    deterministic = io.BytesIO()
    with zipfile.ZipFile(source, "r") as original, zipfile.ZipFile(deterministic, "w", compression=zipfile.ZIP_STORED) as archive:
        for item in sorted(original.infolist(), key=lambda value: value.filename):
            info = zipfile.ZipInfo(item.filename, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_STORED
            info.external_attr = item.external_attr
            content = original.read(item.filename)
            if item.filename == "docProps/core.xml":
                content = re.sub(rb"(<dcterms:modified\b[^>]*>).*?(</dcterms:modified>)", rb"\g<1>2000-01-01T00:00:00Z\g<2>", content)
            archive.writestr(info, content)
    return deterministic.getvalue()


def preview_sheets(workpaper: Any, max_rows: int = 500) -> list[dict[str, Any]]:
    """Sheets of the XLSX export as JSON, so the in-app preview shows exactly what a download holds."""
    from openpyxl import load_workbook

    workbook = load_workbook(io.BytesIO(export_xlsx(workpaper)), read_only=True, data_only=True)
    sheets = []
    for sheet in workbook.worksheets:
        header = sheet.title != "Summary"
        # Read only the capped range; total comes from the sheet's dimensions, not from loading every row.
        rows = [list(row) for row in sheet.iter_rows(max_row=max_rows + int(header), values_only=True)]
        total = max((sheet.max_row or 0) - int(header), 0)
        sheets.append({"name": sheet.title, "rows": rows, "total_rows": total, "truncated": total > max_rows, "has_header": header})
    return sheets


def _safe_name(name: str, fallback: str) -> str:
    value = Path(str(name or fallback).replace("\\", "/")).name
    value = re.sub(r"[^A-Za-z0-9._ -]", "_", value).strip(" .")
    return value[:180] or fallback


def export_evidence_zip(workpaper: Any, evidence: Iterable[Any] | None = None) -> bytes:
    """Package evidence members and a hash manifest using stdlib ``zipfile``."""
    members: list[tuple[str, bytes]] = []
    for index, item in enumerate(evidence if evidence is not None else (_value(workpaper, "evidence", []) or []), start=1):
        filename = _safe_name(_value(item, "filename", _value(item, "original_filename", f"evidence-{index}")), f"evidence-{index}")
        content = _value(item, "content")
        if content is None:
            content = _value(item, "raw_evidence")
        if content is None:
            path = _value(item, "storage_path")
            if path:
                content = Path(path).read_bytes()
        if isinstance(content, str):
            content = content.encode()
        if not isinstance(content, (bytes, bytearray)):
            continue
        members.append((filename, bytes(content)))
    members.sort(key=lambda value: (value[0], value[1]))
    manifest = {
        "workpaper_id": _value(workpaper, "id"),
        "workpaper_type": _value(workpaper, "workpaper_type"),
        "files": [
            {"filename": name, "sha256": hashlib.sha256(content).hexdigest(), "byte_size": len(content)}
            for name, content in members
        ],
    }
    pack_manifest = _value(workpaper, "manifest")
    if pack_manifest is not None:
        manifest["audit_pack_manifest"] = pack_manifest
        manifest["audit_pack_manifest_sha256"] = _value(workpaper, "manifest_sha256", "")
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_STORED) as archive:
        for name, content in members:
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_STORED
            archive.writestr(info, content)
        info = zipfile.ZipInfo("manifest.json", date_time=(1980, 1, 1, 0, 0, 0))
        info.compress_type = zipfile.ZIP_STORED
        archive.writestr(info, json.dumps(manifest, sort_keys=True, indent=2).encode())
    return stream.getvalue()


__all__ = ["export_pdf", "export_xlsx", "export_evidence_zip", "preview_sheets"]
