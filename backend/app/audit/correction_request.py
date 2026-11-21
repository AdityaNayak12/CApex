"""Client correction request: the unresolved findings, as a list the client's accountant works through."""

from __future__ import annotations

import io
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font
from openpyxl.utils import get_column_letter

from app.db.models import AuditException

# Findings the client still has to act on; resolved, accepted-risk and false-positive ones are not asked for.
OPEN_STATES = ("open", "assigned", "investigating", "client_query", "PENDING", "REVIEWED")

COLUMNS = ("No.", "Finding", "Rule", "Severity", "Account", "Vouchers", "Issue", "What to correct", "Reference", "Client response")
WIDTHS = (6, 10, 22, 10, 28, 22, 50, 50, 28, 40)


def correction_item(position: int, row: AuditException) -> dict[str, Any]:
    refs = row.journal_refs or []
    return {
        "no": position,
        "finding_id": row.id,
        "rule_id": row.rule_id or row.rule_name,
        "severity": row.severity,
        "account": row.ledger_account.name if row.ledger_account else "Entity-wide",
        "vouchers": ", ".join(str(ref) for ref in refs if isinstance(ref, (int, str))),
        "issue": row.explanation or row.message,
        "correction": row.suggested_action or "Auditor to advise.",
        "reference": row.professional_reference or "",
    }


def to_xlsx(items: list[dict[str, Any]], *, entity_name: str, period: str) -> bytes:
    book = Workbook()
    sheet = book.active
    sheet.title = "Corrections"
    sheet.append([f"Corrections required: {entity_name}"])
    sheet.append([f"Period {period}. Please correct the books, then note what you did in the last column."])
    sheet.append([])
    sheet.append(list(COLUMNS))
    sheet["A1"].font = Font(bold=True, size=13)
    for cell in sheet[4]:
        cell.font = Font(bold=True)
    for item in items:
        sheet.append([item["no"], f"F-{item['finding_id']}", item["rule_id"], item["severity"], item["account"], item["vouchers"], item["issue"], item["correction"], item["reference"], ""])
    for index, width in enumerate(WIDTHS, start=1):
        sheet.column_dimensions[get_column_letter(index)].width = width
    for row in sheet.iter_rows(min_row=5):
        for cell in row:
            cell.alignment = Alignment(wrap_text=True, vertical="top")
    sheet.freeze_panes = "A5"
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()
