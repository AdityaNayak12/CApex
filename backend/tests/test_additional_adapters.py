import io
import os
from datetime import date
from decimal import Decimal

import openpyxl
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

import app.main  # noqa: F401 - register all foreign-key models for the isolated metadata
from app.main import app
from app.audit.reconciliations import match_payroll_challan
from app.ingestion.pipeline import _ingestion_failure_detail
from app.db.base import Base
from app.db.models import Entity, ImportBatch, JournalEntry, JournalLine, Organization
from app.ingestion.batches import activate_import_batch, stage_import_batch
from app.ingestion.bank_statement import parse_bank_statement
from app.ingestion.challan import parse_challan
from app.ingestion.sap import parse_sap
from app.ingestion.zoho import AdapterValidationError, parse_zoho
from app.ingestion.zoho import persist_journal_result
from conftest import TestingSessionLocal


client = TestClient(app)


def _csv(headers, rows):
    return (",".join(headers) + "\n" + "\n".join(",".join(str(value) for value in row) for row in rows)).encode()


def _xlsx(headers, rows):
    workbook = openpyxl.Workbook()
    worksheet = workbook.active
    worksheet.append(headers)
    for row in rows:
        worksheet.append(row)
    output = io.BytesIO()
    workbook.save(output)
    return output.getvalue()


def test_zoho_csv_is_a_source_preserving_balanced_canonical_journal():
    result = parse_zoho(_csv(
        ["Journal ID", "Date", "Account Code", "Account Name", "Debit", "Credit", "Description"],
        [
            ["J-1", "2025-04-01", "1000", "Cash", "100", "", "Capital"],
            ["J-1", "2025-04-01", "3000", "Capital", "", "100", "Capital"],
        ],
    ))

    assert result.input_rows == result.accepted_rows + result.rejected_rows + result.skipped_rows == 2
    assert result.accepted_rows == 2
    assert len(result.entries) == 1
    assert result.entries[0].source_family.value == "zoho"
    assert result.entries[0].lines[0].source_row_number == 2
    assert result.entries[0].lines[0].source_metadata["zoho_source_row_number"] == 2
    assert result.entries[0].lines[0].amount == Decimal("100")
    assert result.entries[0].lines[1].amount == Decimal("-100")


def test_sap_xlsx_maps_signed_amounts_and_preserves_row_metadata():
    result = parse_sap(_xlsx(
        ["Document Number", "G/L Account", "Posting Date", "Amount in local currency", "Text"],
        [
            ["S-1", "1000", date(2025, 4, 1), 250, "Receipt"],
            ["S-1", "2000", date(2025, 4, 1), -250, "Receipt"],
        ],
    ))

    assert result.input_rows == 2
    assert result.rows[0].source_row_number == 2
    assert result.entries[0].lines[1].side.value == "credit"
    assert result.entries[0].lines[1].source_metadata["sap_source_row_number"] == 3


@pytest.mark.parametrize(
    ("adapter", "payload"),
    [
        (
            parse_zoho,
            _csv(["Journal ID", "Date", "Account Code", "Debit", "Credit"], [["J-1", "2025-04-01", "1000", "oops", ""]]),
        ),
        (
            parse_sap,
            _csv(["Document Number", "G/L Account", "Posting Date", "Amount in local currency"], [["S-1", "1000", "bad", 1]]),
        ),
    ],
)
def test_journal_adapters_reject_malformed_rows_without_partial_acceptance(adapter, payload):
    with pytest.raises(AdapterValidationError):
        adapter(payload)


def test_bank_statement_and_challan_are_typed_source_rows_with_lineage():
    bank = parse_bank_statement(_csv(
        ["Date", "Transaction ID", "Description", "Debit", "Credit", "Balance"],
        [["2025-04-01", "TX-1", "Deposit", "", "100", "100"]],
    ))
    challan = parse_challan(_csv(
        ["Challan Number", "Payment Date", "Tax Period", "Amount"],
        [["C-1", "2025-04-15", "2025-03", "100"]],
    ))

    for result, family in ((bank, "bank_statement"), (challan, "challan")):
        assert result.input_rows == result.accepted_rows + result.rejected_rows + result.skipped_rows == 1
        assert result.rows[0].source_row_number == 2
        assert result.rows[0].source_row_id
        assert result.source_family == family
        assert result.content_sha256
        assert result.rows[0].values["row_hash"]


def test_bank_statement_rejects_malformed_row():
    with pytest.raises(AdapterValidationError, match="amount"):
        parse_bank_statement(_csv(["Date", "Transaction ID", "Description", "Amount"], [["2025-04-01", "TX-1", "Deposit", "bad"]]))


def test_reconciliation_source_row_ids_are_unique_when_source_ids_repeat():
    result = parse_bank_statement(_csv(
        ["Date", "Transaction ID", "Description", "Amount"],
        [["2025-04-01", "TX-1", "Deposit", "100"], ["2025-04-02", "TX-1", "Deposit", "100"]],
    ))

    assert len({row.source_row_id for row in result.rows}) == 2
    assert all(str(row.source_row_number) in row.source_row_id for row in result.rows)


def test_challan_target_period_is_enforced():
    with pytest.raises(AdapterValidationError, match="outside declared coverage"):
        parse_challan(
            _csv(["Challan Number", "Payment Date", "Amount"], [["C-1", "2025-04-15", "100"]]),
            target_period_start=date(2025, 4, 1),
            target_period_end=date(2025, 4, 10),
        )


def test_xlsx_rejects_nonempty_columns_after_declared_header():
    with pytest.raises(AdapterValidationError, match="too many columns"):
        parse_sap(
            _xlsx(
                ["Document Number", "G/L Account", "Posting Date", "Amount in local currency"],
                [["S-1", "1000", date(2025, 4, 1), 100, "unexpected"]],
            )
        )


def test_source_contracts_reject_trailing_dates_precision_and_malformed_csv():
    with pytest.raises(AdapterValidationError):
        parse_bank_statement(_csv(["Date", "Transaction ID", "Amount"], [["2025-04-01 trailing", "TX-1", "1"]]))
    with pytest.raises(AdapterValidationError):
        parse_bank_statement(_csv(["Date", "Transaction ID", "Amount"], [["2025-04-01", "TX-1", "100.123"]]))
    with pytest.raises(AdapterValidationError):
        parse_bank_statement(b'Date,Transaction ID,Amount\n2025-04-01,"TX-1,100\n')


def test_typed_sources_emit_matcher_semantic_keys():
    bank = parse_bank_statement(_csv(["Date", "Transaction ID", "Amount"], [["2025-04-01", "TX-1", "100"]]))
    challan = parse_challan(_csv(["Challan Number", "Payment Date", "Tax Period", "Amount"], [["C-1", "2025-04-15", "2025-03", "100"]]))
    assert bank.source_rows[0]["transaction_id"] == "TX-1"
    assert bank.source_rows[0]["transaction_date"] == "2025-04-01"
    assert challan.source_rows[0]["challan_number"] == "C-1"
    assert challan.source_rows[0]["payment_date"] == "2025-04-15"


def test_keyed_challan_does_not_fallback_to_same_amount_different_identifier():
    result = match_payroll_challan(
        [{"challan_number": "C-1", "payment": "100", "period": "2025-03"}],
        [{"challan_number": "C-9", "payment": "100", "period": "2025-03"}],
    )
    assert not result.matches
    assert {item.code for item in result.exceptions} == {"MISSING", "EXTRA_BOOK_ROW"}


def test_keyed_bank_reference_does_not_fallback_to_same_amount_different_identifier():
    result = match_payroll_challan(
        [{"reference": "R-1", "payment": "100", "period": "2025-03"}],
        [{"reference": "R-9", "payment": "100", "period": "2025-03"}],
    )
    assert not result.matches
    assert {item.code for item in result.exceptions} == {"MISSING", "EXTRA_BOOK_ROW"}


def test_numeric_capacity_rejects_huge_decimal_without_leaking_decimal_error():
    with pytest.raises(AdapterValidationError):
        parse_bank_statement(_csv(["Date", "Transaction ID", "Amount"], [["2025-04-01", "TX-1", "1E+100"]]))


def test_source_route_retains_failed_batch_without_touching_canonical_rows():
    auth = client.post(
        "/auth/register",
        json={
            "organization_name": "Adapter Route Firm",
            "email": f"adapter.{os.urandom(4).hex()}@integration.com",
            "password": "Password1234",
        },
    )
    assert auth.status_code == 201, auth.text
    headers = {"Authorization": f"Bearer {auth.json()['access_token']}"}
    created = client.post(
        "/entities",
        headers=headers,
        json={"name": "Adapter Route Entity", "materiality_threshold": "0.00"},
    )
    assert created.status_code == 201, created.text
    entity_id = created.json()["id"]
    response = client.post(
        f"/entities/{entity_id}/upload-source",
        headers=headers,
        data={"adapter": "zoho", "target_period_start": "2025-04-01", "target_period_end": "2026-03-31"},
        files={"file": ("journal.csv", b"Journal ID,Date,Account Code,Debit,Credit\nJ-1,2025-04-01,1000,oops,", "text/csv")},
    )

    assert response.status_code == 400, response.text
    detail = response.json()["detail"]
    assert detail["failed_batch_id"] is not None
    assert "Tally" not in str(detail)
    with TestingSessionLocal() as session:
        batch = session.get(ImportBatch, detail["failed_batch_id"])
        assert batch is not None
        assert batch.status == "FAILED"
        assert batch.raw_source_bytes.startswith(b"Journal ID")
        assert session.scalars(select(JournalEntry).where(JournalEntry.entity_id == entity_id)).all() == []


def test_active_overlap_conflict_preserves_existing_report_and_returns_conflict_reason():
    auth = client.post(
        "/auth/register",
        json={"organization_name": "Overlap Firm", "email": f"overlap.{os.urandom(4).hex()}@integration.com", "password": "Password1234"},
    )
    headers = {"Authorization": f"Bearer {auth.json()['access_token']}"}
    entity_id = client.post("/entities", headers=headers, json={"name": "Overlap Entity", "materiality_threshold": "0.00"}).json()["id"]
    first = b"Journal ID,Date,Account Code,Debit,Credit\nJ-1,2025-04-01,1000,100,\nJ-1,2025-04-01,3000,,100\n"
    second = b"Journal ID,Date,Account Code,Debit,Credit\nJ-2,2025-04-02,1000,200,\nJ-2,2025-04-02,3000,,200\n"
    form = {"adapter": "zoho", "target_period_start": "2025-04-01", "target_period_end": "2026-03-31"}
    created = client.post(f"/entities/{entity_id}/upload-source", headers=headers, data=form, files={"file": ("first.csv", first, "text/csv")})
    assert created.status_code == 200, created.text
    with TestingSessionLocal() as session:
        active = session.scalar(select(ImportBatch).where(ImportBatch.entity_id == entity_id, ImportBatch.status == "ACTIVE"))
        assert active is not None
        before = dict(active.validation_report or {})
        active_id = active.id
        session.commit()
    conflict = client.post(f"/entities/{entity_id}/upload-source", headers=headers, data=form, files={"file": ("second.csv", second, "text/csv")})
    assert conflict.status_code == 409, conflict.text
    detail = conflict.json()["detail"]
    assert detail["conflict_reason"] == "active_dataset_overlap"
    assert detail["failed_batch_id"] == active_id
    assert detail["failed_batch_status"] == "ACTIVE"
    assert detail["validation_report"] == before


def test_active_failure_detail_does_not_rewrite_persisted_report():
    with TestingSessionLocal() as session:
        organization = Organization(name="Report Firm")
        session.add(organization)
        session.flush()
        entity = Entity(organization_id=organization.id, name="Report Entity", materiality_threshold=Decimal("0"))
        session.add(entity)
        session.flush()
        batch = stage_import_batch(
            session,
            entity_id=entity.id,
            period_start=date(2025, 4, 1),
            period_end=date(2026, 3, 31),
            source="zoho_export",
            source_family="zoho",
            original_filename="journal.csv",
            contents=b"bytes",
            uploaded_by_user_id=None,
            validation_report={"readiness": "READY", "marker": "preserve"},
        )
        batch.status = "ACTIVE"
        session.commit()
        before = dict(batch.validation_report)
        detail = _ingestion_failure_detail(
            session,
            entity,
            source_family="zoho",
            message="Active journal coverage overlaps.",
            period_start=date(2025, 4, 1),
            failed_batch_id=batch.id,
            failed_batch_status="ACTIVE",
            failed_batch_report=before,
            errors=[],
        )
        assert detail["validation_report"] == before
        session.refresh(batch)
        assert batch.validation_report == before


def test_active_hash_replay_scope_mismatch_preserves_report_and_readiness():
    auth = client.post(
        "/auth/register",
        json={"organization_name": "Replay Scope Firm", "email": f"scope.{os.urandom(4).hex()}@integration.com", "password": "Password1234"},
    )
    headers = {"Authorization": f"Bearer {auth.json()['access_token']}"}
    entity_id = client.post("/entities", headers=headers, json={"name": "Replay Scope Entity", "materiality_threshold": "0.00"}).json()["id"]
    content = b"Journal ID,Date,Account Code,Debit,Credit\nJ-1,2025-04-01,1000,100,\nJ-1,2025-04-01,3000,,100\n"
    first = client.post(
        f"/entities/{entity_id}/upload-source",
        headers=headers,
        data={"adapter": "zoho", "target_period_start": "2025-04-01", "target_period_end": "2026-03-31"},
        files={"file": ("journal.csv", content, "text/csv")},
    )
    assert first.status_code == 200, first.text
    before = first.json()["validation_report"]
    replay = client.post(
        f"/entities/{entity_id}/upload-source",
        headers=headers,
        data={"adapter": "zoho", "target_period_start": "2026-04-01", "target_period_end": "2027-03-31"},
        files={"file": ("journal.csv", content, "text/csv")},
    )
    assert replay.status_code == 409, replay.text
    detail = replay.json()["detail"]
    assert detail["conflict_reason"] == "active_replay_scope_mismatch"
    assert detail["validation_report"] == before
    assert detail["readiness"] == before["readiness"]


def test_zoho_materialization_is_idempotent_and_keeps_import_batch_lineage():
    content = _csv(
        ["Journal ID", "Date", "Account Code", "Account Name", "Debit", "Credit"],
        [["J-1", "2025-04-01", "1000", "Cash", "100", ""], ["J-1", "2025-04-01", "3000", "Capital", "", "100"]],
    )
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    try:
        with Session(engine) as session:
            organization = Organization(name="Adapter Org")
            session.add(organization)
            session.flush()
            entity = Entity(organization_id=organization.id, name="Adapter Entity", materiality_threshold=Decimal("0"))
            session.add(entity)
            session.flush()
            batch = stage_import_batch(
                session,
                entity_id=entity.id,
                period_start=date(2025, 4, 1),
                period_end=date(2026, 3, 31),
                source="zoho_export",
                source_family="zoho",
                original_filename="journal.csv",
                contents=content,
                uploaded_by_user_id=None,
                coverage_start=date(2025, 4, 1),
                coverage_end=date(2026, 3, 31),
            )
            result = parse_zoho(content, date(2025, 4, 1), date(2026, 3, 31))
            report = persist_journal_result(content, result, entity.id, session, import_batch_id=batch.id, parser_name="zoho_export")
            activate_import_batch(session, batch, validation_report=report)
            session.commit()
            persist_journal_result(content, result, entity.id, session, import_batch_id=batch.id, parser_name="zoho_export")
            assert session.scalar(select(ImportBatch.content_sha256).where(ImportBatch.id == batch.id))
            assert len(session.scalars(select(JournalEntry)).all()) == 1
            assert len(session.scalars(select(JournalLine)).all()) == 2
    finally:
        Base.metadata.drop_all(engine)


def test_bank_statement_reads_indian_bank_export_layouts():
    hdfc = parse_bank_statement(
        b"HDFC BANK Ltd.,,,,,,\n"
        b"Account No : 50100123456789,,,,,,\n"
        b"Date,Narration,Chq./Ref.No.,Value Dt,Withdrawal Amt.,Deposit Amt.,Closing Balance\n"
        b"********,********,********,********,********,********,********\n"
        b'01/04/25,NEFT CR-ACME LTD,N091250123,01/04/25,,"1,00,000.00","1,50,000.00"\n'
        b'05/04/25,SERVICE CHARGES,,05/04/25,118.00,,"1,49,882.00"\n',
        "hdfc.csv",
    )
    rows = list(hdfc.source_rows)
    assert [(row["date"], row["amount"], row["source_reference"]) for row in rows] == [("2025-04-01", "-100000.00", "N091250123"), ("2025-04-05", "118.00", None)]
    assert rows[1]["row_id"] == "bank_statement:6"  # no reference: the file row number identifies it
    assert hdfc.skipped_rows == 1  # the ******** separator

    workbook = openpyxl.Workbook()
    for line in (["State Bank of India"], ["Txn Date", "Description", "Ref No./Cheque No.", "Debit", "Credit", "Balance"], ["1 Apr 2025", "TRANSFER", None, None, 500, 1500]):
        workbook.active.append(line)
    buffer = io.BytesIO()
    workbook.save(buffer)
    sbi = list(parse_bank_statement(buffer.getvalue(), "sbi.xlsx").source_rows)
    assert (sbi[0]["date"], sbi[0]["amount"], sbi[0]["row_id"]) == ("2025-04-01", "-500", "bank_statement:3")
