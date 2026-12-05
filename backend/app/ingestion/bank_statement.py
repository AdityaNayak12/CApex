"""Bank statement CSV/XLSX adapter for typed reconciliation sources."""

from typing import Any

from app.ingestion.schema import SourceFamily
from app.ingestion.source_common import AdapterValidationError, ReconciliationSourceResult, parse_reconciliation_source


# HDFC, SBI and ICICI export headers as well as the generic ones.
REFERENCE_ALIASES = ("Transaction ID", "Transaction Number", "Reference", "Cheque Number", "Chq./Ref.No.", "Ref No./Cheque No.", "Cheque No.", "Ref No.", "ID")
DATE_ALIASES = ("Date", "Transaction Date", "Txn Date", "Value Date", "Value Dt", "Posting Date", "Tran Date")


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
        required_id_aliases=REFERENCE_ALIASES,
        required_date_aliases=DATE_ALIASES,
        semantic_fields={
            "transaction_id": ("Transaction ID", "Transaction Number", "ID"),
            "reference": ("Reference", "Cheque Number", "Chq./Ref.No.", "Ref No./Cheque No.", "Cheque No.", "Ref No."),
            "transaction_date": DATE_ALIASES,
            "description": ("Description", "Narration", "Remarks", "Transaction Remarks", "Particulars"),
            "debit": ("Debit", "Debit Amount", "Withdrawal", "Withdrawals", "Withdrawal Amt.", "Withdrawal Amount", "Withdrawal Amount (INR)", "Dr Amount"),
            "credit": ("Credit", "Credit Amount", "Deposit", "Deposits", "Deposit Amt.", "Deposit Amount", "Deposit Amount (INR)", "Cr Amount"),
            "balance": ("Balance", "Closing Balance", "Balance (INR)"),
        },
        # Banks leave the reference blank on many rows (charges, interest); the row number then identifies the row.
        id_required=False,
        statement_layout=True,
        target_period_start=target_period_start,
        target_period_end=target_period_end,
    )
    return result


__all__ = ["AdapterValidationError", "parse_bank_statement"]
