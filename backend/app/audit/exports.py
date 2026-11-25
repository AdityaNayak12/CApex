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
    from reportlab.lib.units import mm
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
    if isinstance(value, (dict, list, tuple)):
        return _json(value)
    text = str(value)
    return "'" + text if text[:1] in {"=", "+", "-", "@"} else text


def _xlsx_text(value: Any) -> str:
    text = str(value)
    return "'" + text if text[:1] in {"=", "+", "-", "@"} else text


def export_xlsx(workpaper: Any) -> bytes:
    """Return an XLSX with scalar numbers kept as numeric cells."""
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Font
    except ImportError as exc:  # pragma: no cover - dependency installation is environment-specific
        raise RuntimeError("XLSX export requires openpyxl") from exc
    workbook = Workbook()
    fixed_time = datetime(2000, 1, 1)
    workbook.properties.created = fixed_time
    workbook.properties.modified = fixed_time
    workbook.properties.lastModifiedBy = ""
    sheet = workbook.active
    sheet.title = "Workpaper"
    sheet.append(["Field", "Value"])
    sheet["A1"].font = Font(bold=True)
    sheet["B1"].font = Font(bold=True)
    def append_values(label: str, value: Any) -> None:
        if isinstance(value, Mapping):
            for key, child in value.items():
                append_values(f"{label}.{key}", child)
        elif isinstance(value, (list, tuple)):
            for index, child in enumerate(value):
                append_values(f"{label}[{index}]", child)
        else:
            sheet.append([_xlsx_text(label), _xlsx_value(value)])

    for label, value in _lines(workpaper):
        append_values(label, value)
    sheet.freeze_panes = "A2"
    sheet.column_dimensions["A"].width = 32
    sheet.column_dimensions["B"].width = 80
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


__all__ = ["export_pdf", "export_xlsx", "export_evidence_zip"]
