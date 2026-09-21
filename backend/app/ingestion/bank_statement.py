"""Bank statement CSV/XLSX adapter for typed reconciliation sources."""

from typing import Any

from app.ingestion.schema import SourceFamily
from app.ingestion.source_common import AdapterValidationError, ReconciliationSourceResult, parse_reconciliation_source


def parse_bank_statement(
    content: bytes,
    filename: str | None = None,
    *,
    target_period_start: Any = None,
    target_period_end: Any = None,
) -> ReconciliationSourceResult:
    result = parse_reconciliation_source(
        content,
        source_family=SourceFamily.BANK_STATEMENT.value,
        adapter_key="bank_statement",
        filename=filename,
        required_id_aliases=("Transaction ID", "Transaction Number", "Reference", "Cheque Number", "ID"),
        required_date_aliases=("Date", "Transaction Date", "Value Date", "Posting Date"),
        target_period_start=target_period_start,
        target_period_end=target_period_end,
    )
    return result


__all__ = ["AdapterValidationError", "parse_bank_statement"]
