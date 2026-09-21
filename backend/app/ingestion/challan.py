"""Generic statutory challan CSV/XLSX adapter for reconciliation sources."""

from typing import Any

from app.ingestion.schema import SourceFamily
from app.ingestion.source_common import AdapterValidationError, ReconciliationSourceResult, parse_reconciliation_source


def parse_challan(
    content: bytes,
    filename: str | None = None,
    *,
    target_period_start: Any = None,
    target_period_end: Any = None,
) -> ReconciliationSourceResult:
    return parse_reconciliation_source(
        content,
        source_family=SourceFamily.CHALLAN.value,
        adapter_key="challan",
        filename=filename,
        required_id_aliases=("Challan Number", "Challan No", "Payment Reference", "Reference", "Transaction ID"),
        required_date_aliases=("Payment Date", "Date", "Transaction Date", "Due Date"),
        semantic_fields={
            "challan_number": ("Challan Number", "Challan No"),
            "payment_reference": ("Payment Reference", "Reference", "Transaction ID"),
            "payment_date": ("Payment Date", "Date", "Transaction Date"),
            "period": ("Tax Period", "Period"),
            "period_start": ("Tax Period", "Period"),
            "payment": ("Payment", "Paid Amount", "Amount"),
        },
        target_period_start=target_period_start,
        target_period_end=target_period_end,
    )


__all__ = ["AdapterValidationError", "parse_challan"]
