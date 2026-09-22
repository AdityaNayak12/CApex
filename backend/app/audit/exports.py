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


def export_pdf(workpaper: Any, *, evidence_links: Iterable[Any] | None = None, finding_links: Iterable[Any] | None = None, review_notes: Iterable[Any] | None = None, audit_trail: Iterable[Any] | None = None) -> bytes:
    """Return a readable PDF containing workpaper data and its lineage."""
    try:
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.styles import getSampleStyleSheet
        from reportlab.lib.units import mm
        from reportlab.pdfgen.canvas import Canvas
        from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    except ImportError as exc:  # pragma: no cover - dependency installation is environment-specific
        raise RuntimeError("PDF export requires reportlab") from exc

    stream = io.BytesIO()
    document = SimpleDocTemplate(stream, pagesize=A4, rightMargin=16 * mm, leftMargin=16 * mm, topMargin=14 * mm, bottomMargin=14 * mm, pageCompression=0)
    styles = getSampleStyleSheet()
    body = styles["BodyText"]
    body.leading = 13
    title = styles["Title"]
    story = [Paragraph(str(_value(workpaper, "name", "Audit workpaper")), title), Spacer(1, 8)]
    rows: list[list[Any]] = []
    for label, value in _lines(workpaper, evidence_links=evidence_links, finding_links=finding_links, review_notes=review_notes, audit_trail=audit_trail):
        if label == "Canonical manifest":
            chunks = _manifest_chunks(value)
            for index, chunk in enumerate(chunks):
                rows.append([Paragraph(f"<b>{label}</b>" if index == 0 else "", body), Paragraph(_html_text(chunk), body)])
            continue
        text = value if isinstance(value, str) else _json(value)
        for index, chunk in enumerate(_text_chunks(str(text))):
            rows.append([Paragraph(f"<b>{label}</b>" if index == 0 else "", body), Paragraph(_html_text(chunk), body)])
    table = Table(rows, colWidths=[36 * mm, 142 * mm], repeatRows=0)
    table.setStyle(TableStyle([
        ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#cbd5e1")),
        ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#f1f5f9")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 5),
        ("RIGHTPADDING", (0, 0), (-1, -1), 5),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]))
    story.append(table)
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
