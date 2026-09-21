"""Validated Zoho Books journal export adapter.

Only documented CSV/XLSX file exports are supported.  Provider API access is
deliberately not part of this adapter.
"""

from __future__ import annotations

from datetime import date
from hashlib import sha256
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Entity, ImportBatch, JournalEntry, JournalLine, LedgerAccount
from app.ingestion.reconciliation import build_reconciliation_report
from app.ingestion.schema import BatchKind, BatchStatus, SourceFamily
from app.ingestion.source_common import (
    AdapterRow,
    AdapterValidationError,
    JournalAdapterResult,
    parse_journal_file,
)
from app.rules.account_groups import get_normal_balance


def parse_zoho(
    content: bytes,
    target_period_start: Any = None,
    target_period_end: Any = None,
    *,
    filename: str | None = None,
) -> JournalAdapterResult:
    return parse_journal_file(
        content,
        source_family=SourceFamily.ZOHO.value,
        adapter_key="zoho",
        filename=filename,
        target_period_start=target_period_start,
        target_period_end=target_period_end,
    )


def _entity(session: Session, entity_id: int) -> Entity:
    entity = session.scalar(select(Entity).where(Entity.id == entity_id))
    if entity is None:
        raise ValueError(f"Entity with ID {entity_id} not found.")
    return entity


def _replay_matches(session: Session, batch: ImportBatch, result: JournalAdapterResult, entity_id: int) -> bool:
    actual_entries = session.scalars(select(JournalEntry).where(JournalEntry.import_batch_id == batch.id)).all()
    expected_by_id = {entry.source_document_id: entry for entry in result.entries}
    actual_by_id = {entry.source_document_id: entry for entry in actual_entries}
    if len(actual_entries) != len(expected_by_id) or actual_by_id.keys() != expected_by_id.keys():
        return False
    for source_id, expected in expected_by_id.items():
        actual = actual_by_id[source_id]
        if (actual.entity_id, actual.posting_date, actual.document_date, actual.document_type, actual.narration) != (
            entity_id, expected.posting_date, expected.document_date, expected.document_type, expected.narration
        ):
            return False
        actual_lines = sorted(actual.lines, key=lambda line: line.source_row_number)
        expected_lines = sorted(expected.lines, key=lambda line: line.source_row_number)
        if len(actual_lines) != len(expected_lines):
            return False
        for actual_line, expected_line in zip(actual_lines, expected_lines):
            if (
                actual_line.source_row_number,
                actual_line.amount,
                actual_line.side,
                actual_line.ledger_account.external_code,
                actual_line.source_metadata,
            ) != (
                expected_line.source_row_number,
                expected_line.amount,
                expected_line.side.value,
                expected_line.ledger_account_code,
                dict(expected_line.source_metadata),
            ):
                return False
    return True


def _persist_journal_result_impl(
    content: bytes,
    result: JournalAdapterResult,
    entity_id: int,
    session: Session,
    *,
    import_batch_id: int,
    parser_name: str,
) -> dict[str, Any]:
    """Materialize one validated result into the existing canonical tables."""
    batch = session.get(ImportBatch, import_batch_id)
    if batch is None:
        raise ValueError(f"Import batch {import_batch_id} not found.")
    if batch.entity_id != entity_id:
        raise ValueError(f"Import batch {import_batch_id} does not belong to entity {entity_id}.")
    if batch.kind != BatchKind.JOURNAL.value:
        raise ValueError("Source adapter imports require a journal ImportBatch.")
    if batch.source_family != result.source_family.value:
        raise ValueError(f"Source family mismatch: batch uses {batch.source_family} but parser produced {result.source_family.value}.")
    if sha256(bytes(content)).hexdigest() != batch.content_sha256:
        raise ValueError("Source bytes do not match staged ImportBatch content_sha256.")
    if batch.status not in {BatchStatus.STAGED.value, BatchStatus.ACTIVE.value}:
        raise ValueError(f"Source normalization requires a staged or active batch; batch {batch.id} is {batch.status}.")
    requested_period = (result.requested_period_start, result.requested_period_end)
    if all(value is not None for value in requested_period):
        batch_period = (batch.financial_period.period_start, batch.financial_period.period_end)
        if requested_period != batch_period:
            raise ValueError("Source replay requested period does not match the staged ImportBatch.")
    batch_coverage = (batch.coverage_start, batch.coverage_end)
    if result.coverage_start and batch_coverage[0] and result.coverage_start < batch_coverage[0]:
        raise ValueError("Source replay coverage starts before the staged ImportBatch coverage.")
    if result.coverage_end and batch_coverage[1] and result.coverage_end > batch_coverage[1]:
        raise ValueError("Source replay coverage ends after the staged ImportBatch coverage.")

    if batch.status == BatchStatus.ACTIVE.value or session.scalar(select(JournalEntry.id).where(JournalEntry.import_batch_id == batch.id)) is not None:
        if _replay_matches(session, batch, result, entity_id):
            return dict(batch.validation_report or {})
        raise AdapterValidationError("Exact duplicate source import contains missing or altered canonical children.")

    entity = _entity(session, entity_id)
    accounts = session.scalars(select(LedgerAccount).where(LedgerAccount.entity_id == entity.id)).all()
    by_code = {str(account.external_code): account for account in accounts if account.external_code}
    by_name = {account.name: account for account in accounts}
    account_by_code: dict[str, LedgerAccount] = {}
    for entry in result.entries:
        for line in entry.lines:
            code = str(line.ledger_account_code).strip()
            name = line.account_name or code
            account = account_by_code.get(code) or by_code.get(code)
            if account is None:
                conflicting_name = by_name.get(name)
                if conflicting_name is not None and str(conflicting_name.external_code or "") != code:
                    raise ValueError(f"Account name {name!r} is already assigned to another source code.")
                account = LedgerAccount(
                    entity_id=entity.id,
                    external_code=code,
                    name=name,
                    group_name=line.group_name,
                    normal_balance=get_normal_balance(line.group_name) if line.group_name else None,
                )
                session.add(account)
                session.flush()
                by_code[code] = account
                by_name[name] = account
            elif line.group_name and account.group_name not in (None, line.group_name):
                raise ValueError(f"Account {code}: source group conflicts with existing account classification.")
            elif line.group_name:
                account.group_name = line.group_name
                account.normal_balance = get_normal_balance(line.group_name)
            account_by_code[code] = account

    for entry_record in result.entries:
        entry = JournalEntry(
            import_batch_id=batch.id,
            entity_id=entity.id,
            source_document_id=entry_record.source_document_id,
            posting_date=entry_record.posting_date,
            document_date=entry_record.document_date,
            document_type=entry_record.document_type,
            narration=entry_record.narration,
        )
        session.add(entry)
        for line_record in entry_record.lines:
            session.add(JournalLine(
                journal_entry=entry,
                ledger_account=account_by_code[line_record.ledger_account_code],
                source_row_number=line_record.source_row_number,
                amount=line_record.amount,
                side=line_record.side.value,
                reference=line_record.reference,
                text=line_record.text,
                supplier=line_record.supplier,
                customer=line_record.customer,
                dimensions=dict(line_record.dimensions),
                source_metadata=dict(line_record.source_metadata),
            ))

    report = build_reconciliation_report(
        result.entries,
        input_rows=result.input_rows,
        skipped=result.skipped_rows,
        rejected=result.rejected_rows,
        coverage_complete=True,
    )
    report.update({
        "parser": parser_name,
        "source_family": result.source_family.value,
        "coverage_start": result.coverage_start.isoformat() if result.coverage_start else None,
        "coverage_end": result.coverage_end.isoformat() if result.coverage_end else None,
        "skip_reasons": list(result.skip_reasons),
        "source_sha256": batch.content_sha256,
    })
    batch.source_metadata = {**(batch.source_metadata or {}), "parser": parser_name, "source_adapter": result.source_family.value}
    batch.validation_report = report
    session.flush()
    return report


def persist_journal_result(
    content: bytes,
    result: JournalAdapterResult,
    entity_id: int,
    session: Session,
    *,
    import_batch_id: int,
    parser_name: str,
) -> dict[str, Any]:
    """Materialize atomically even when called directly by an importer or test."""
    with session.begin_nested():
        return _persist_journal_result_impl(
            content,
            result,
            entity_id,
            session,
            import_batch_id=import_batch_id,
            parser_name=parser_name,
        )


def normalize_zoho(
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
        result = parse_zoho(content, target_period_start, target_period_end, filename=filename)
        return persist_journal_result(content, result, entity_id, session, import_batch_id=import_batch_id, parser_name="zoho_export")


__all__ = ["AdapterRow", "AdapterValidationError", "JournalAdapterResult", "normalize_zoho", "parse_zoho", "persist_journal_result"]
