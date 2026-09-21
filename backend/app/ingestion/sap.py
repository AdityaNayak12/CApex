"""Validated SAP GL export adapter (CSV/XLSX only)."""

from typing import Any

from sqlalchemy.orm import Session

from app.ingestion.schema import SourceFamily
from app.ingestion.source_common import AdapterValidationError, JournalAdapterResult, parse_journal_file
from app.ingestion.zoho import persist_journal_result


def parse_sap(
    content: bytes,
    target_period_start: Any = None,
    target_period_end: Any = None,
    *,
    filename: str | None = None,
) -> JournalAdapterResult:
    return parse_journal_file(
        content,
        source_family=SourceFamily.SAP.value,
        adapter_key="sap",
        filename=filename,
        target_period_start=target_period_start,
        target_period_end=target_period_end,
    )


def normalize_sap(
    content: bytes,
    entity_id: int,
    session: Session,
    *,
    import_batch_id: int,
    target_period_start: Any = None,
    target_period_end: Any = None,
    filename: str | None = None,
) -> dict[str, Any]:
    with session.begin_nested():
        result = parse_sap(content, target_period_start, target_period_end, filename=filename)
        return persist_journal_result(content, result, entity_id, session, import_batch_id=import_batch_id, parser_name="sap_export")


__all__ = ["AdapterValidationError", "normalize_sap", "parse_sap"]
