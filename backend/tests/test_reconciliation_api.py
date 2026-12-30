import uuid
from datetime import date, datetime

import pytest
from fastapi.testclient import TestClient

from app.main import app
from conftest import TestingSessionLocal, sign_up
from app.db.models import FinancialPeriod, ImportBatch, JournalEntry, JournalLine, LedgerAccount


client = TestClient(app)


def _register() -> dict[str, str]:
    response = sign_up(client, {
            "organization_name": f"Firm {uuid.uuid4().hex}",
            "email": f"{uuid.uuid4().hex}@example.com",
            "password": "Password123!",
        },
    )
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _entity_and_engagement(headers):
    entity = client.post("/entities", headers=headers, json={"name": "Client", "materiality_threshold": "100"})
    assert entity.status_code == 201, entity.text
    engagement = client.post(
        "/engagements",
        headers=headers,
        json={"entity_id": entity.json()["id"], "name": "FY25", "period_start": "2025-04-01", "period_end": "2026-03-31"},
    )
    assert engagement.status_code == 201, engagement.text
    return engagement.json()["id"]


def test_reconciliation_api_is_scoped_conserved_and_idempotent():
    headers = _register()
    engagement_id = _entity_and_engagement(headers)
    payload = {
        "kind": "gst_2b_purchases",
        "idempotency_key": "gst-import-1",
        "source_rows": [{"row_id": "2b-1", "invoice_number": "INV-1", "amount": "100"}],
        "book_rows": [{"row_id": "book-1", "invoice_number": "inv-1", "amount": "100"}],
    }
    created = client.post(f"/engagements/{engagement_id}/reconciliations", headers=headers, json=payload)
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["status"] == "matched"
    assert body["source_total"] == "100.00"
    assert body["source_total"] == body["matched_total"]
    assert body["conservation_ok"] is True
    repeated = client.post(f"/engagements/{engagement_id}/reconciliations", headers=headers, json=payload)
    assert repeated.status_code == 200, repeated.text
    assert repeated.json()["id"] == body["id"]
    listed = client.get(f"/engagements/{engagement_id}/reconciliations", headers=headers)
    assert listed.status_code == 200
    assert len(listed.json()) == 1


def test_reconciliation_api_rejects_foreign_engagement_and_keeps_pdf_opaque():
    owner = _register()
    engagement_id = _entity_and_engagement(owner)
    foreign = _register()
    assert client.get(f"/engagements/{engagement_id}/reconciliations", headers=foreign).status_code == 404
    pdf = client.post(
        f"/engagements/{engagement_id}/reconciliations/import",
        headers=owner,
        data={"kind": "tds_26as"},
        files={"file": ("statement.pdf", b"%PDF-not-extracted", "application/pdf")},
    )
    assert pdf.status_code == 201, pdf.text
    assert pdf.json()["status"] == "imported"
    assert pdf.json()["sources"][0]["evidence_reference"]["extraction"] == "not_performed"
    assert pdf.json()["sources"][0]["rows"] == []


def test_api_rejects_malformed_numbers_and_corrupt_xlsx():
    headers = _register()
    engagement_id = _entity_and_engagement(headers)
    malformed = client.post(
        f"/engagements/{engagement_id}/reconciliations",
        headers=headers,
        json={"kind": "gst_2b_purchases", "source_rows": [{"amount": "bad"}], "book_rows": []},
    )
    assert malformed.status_code == 422, malformed.text
    headers = _register()
    engagement_id = _entity_and_engagement(headers)
    corrupt = client.post(
        f"/engagements/{engagement_id}/reconciliations/import",
        headers=headers,
        data={"kind": "gst_2b_purchases"},
        files={"file": ("bad.xlsx", b"not-a-zip", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    assert corrupt.status_code == 422, corrupt.text


def test_pdf_on_either_side_stays_evidence_only_without_false_missing_rows():
    headers = _register()
    engagement_id = _entity_and_engagement(headers)
    source_csv_book_pdf = client.post(
        f"/engagements/{engagement_id}/reconciliations/import",
        headers=headers,
        data={"kind": "gst_2b_purchases"},
        files={
            "file": ("source.csv", b"invoice_number,amount\nINV-1,100\n", "text/csv"),
            "book_file": ("books.pdf", b"%PDF-opaque", "application/pdf"),
        },
    )
    assert source_csv_book_pdf.status_code == 201, source_csv_book_pdf.text
    assert source_csv_book_pdf.json()["status"] == "imported"
    assert source_csv_book_pdf.json()["exceptions"] == []
    source_pdf_book_csv = client.post(
        f"/engagements/{engagement_id}/reconciliations/import",
        headers=headers,
        data={"kind": "gst_2b_purchases"},
        files={
            "file": ("source.pdf", b"%PDF-opaque", "application/pdf"),
            "book_file": ("books.csv", b"invoice_number,amount\nINV-1,100\n", "text/csv"),
        },
    )
    assert source_pdf_book_csv.status_code == 201, source_pdf_book_csv.text
    assert source_pdf_book_csv.json()["status"] == "imported"
    assert source_pdf_book_csv.json()["exceptions"] == []


def test_tds_csv_import_ignores_deduction_dates_without_pdf_extraction():
    headers = _register()
    engagement_id = _entity_and_engagement(headers)
    response = client.post(
        f"/engagements/{engagement_id}/reconciliations/import",
        headers=headers,
        data={"kind": "tds_26as"},
        files={
            "file": (
                "tds.csv",
                b"row_id,pan,section,tds_amount,tds_rate,deduction_date\nsource-1,ABCDE1234F,194C,100,5,2025-05-01\n",
                "text/csv",
            ),
            "book_file": (
                "books.csv",
                b"row_id,pan,section,tds_amount,tds_rate,deduction_date\nbook-1,ABCDE1234F,194C,100,5,2025-09-30\n",
                "text/csv",
            ),
        },
    )

    assert response.status_code == 201, response.text
    assert response.json()["status"] == "matched"
    assert response.json()["tolerance_config"] == {"amount_tolerance": "0.01"}


def test_exception_patch_is_rejected_after_approval():
    headers = _register()
    engagement_id = _entity_and_engagement(headers)
    created = client.post(
        f"/engagements/{engagement_id}/reconciliations",
        headers=headers,
        json={
            "kind": "gst_2b_purchases",
            "source_rows": [{"row_id": "source-1", "invoice_number": "INV-1", "amount": "100"}],
            "book_rows": [],
        },
    )
    assert created.status_code == 201, created.text
    exception_id = created.json()["exceptions"][0]["id"]
    reviewed = client.patch(
        f"/engagements/{engagement_id}/reconciliations/{created.json()['id']}/exceptions/{exception_id}",
        headers=headers,
        json={"status": "reviewed", "resolution": "No book row supplied yet"},
    )
    assert reviewed.status_code == 200, reviewed.text
    from app.audit.reconciliations import Reconciliation
    from conftest import TestingSessionLocal
    with TestingSessionLocal() as db:
        reconciliation = db.get(Reconciliation, created.json()["id"])
        reconciliation.status = "approved"
        db.commit()
    immutable = client.patch(
        f"/engagements/{engagement_id}/reconciliations/{created.json()['id']}/exceptions/{exception_id}",
        headers=headers,
        json={"status": "open", "resolution": "late edit"},
    )
    assert immutable.status_code == 409, immutable.text


def test_api_rejects_cross_period_journal_lineage():
    headers = _register()
    engagement_id = _entity_and_engagement(headers)
    with TestingSessionLocal() as db:
        from app.audit.planning import Engagement

        engagement = db.get(Engagement, engagement_id)
        period = FinancialPeriod(entity_id=engagement.entity_id, period_start=date(2040, 4, 1), period_end=date(2041, 3, 31), source="test")
        db.add(period)
        db.flush()
        batch = ImportBatch(entity_id=engagement.entity_id, financial_period_id=period.id, source="test", original_filename="test.csv", content_sha256="a" * 64)
        account = LedgerAccount(entity_id=engagement.entity_id, name="Purchases")
        db.add_all([batch, account])
        db.flush()
        entry = JournalEntry(import_batch_id=batch.id, entity_id=engagement.entity_id, source_document_id="DOC-1", posting_date=date(2040, 5, 1))
        db.add(entry)
        db.flush()
        line = JournalLine(journal_entry_id=entry.id, ledger_account_id=account.id, source_row_number=1, amount="100", side="debit")
        db.add(line)
        db.commit()
        line_id = line.id
    response = client.post(
        f"/engagements/{engagement_id}/reconciliations",
        headers=headers,
        json={
            "kind": "gst_2b_purchases",
            "source_rows": [{"row_id": "source-1", "invoice_number": "INV-1", "amount": "100"}],
            "book_rows": [{"row_id": "book-1", "invoice_number": "INV-1", "amount": "100", "journal_line_id": line_id}],
        },
    )
    assert response.status_code == 201, response.text
    # The line belongs to the same entity but a different financial period;
    # exact engagement/entity/period lineage must not retain it.
    assert response.json()["matches"][0]["journal_line_id"] is None
    foreign = client.post(
        f"/engagements/{engagement_id}/reconciliations",
        headers=headers,
        json={
            "kind": "gst_2b_purchases",
            "source_rows": [{"row_id": "source-2", "invoice_number": "INV-2", "amount": "100"}],
            "book_rows": [{"row_id": "book-2", "invoice_number": "INV-2", "amount": "100", "journal_line_id": 999999}],
        },
    )
    assert foreign.status_code == 201, foreign.text
    assert foreign.json()["matches"][0]["journal_line_id"] is None


def test_file_import_with_source_rows_requires_a_books_file():
    headers = _register()
    engagement_id = _entity_and_engagement(headers)
    response = client.post(
        f"/engagements/{engagement_id}/reconciliations/import",
        headers=headers,
        data={"kind": "gst_2b_purchases"},
        files={"file": ("source.csv", b"invoice_number,amount\nINV-1,100\n", "text/csv")},
    )

    assert response.status_code == 422, response.text
    assert "books file" in response.json()["detail"]
    assert client.get(f"/engagements/{engagement_id}/reconciliations", headers=headers).json() == []


def test_books_can_be_added_once_to_a_reconciliation_created_without_them():
    headers = _register()
    engagement_id = _entity_and_engagement(headers)
    created = client.post(
        f"/engagements/{engagement_id}/reconciliations",
        headers=headers,
        json={"kind": "gst_2b_purchases", "source_rows": [{"row_id": "s-1", "invoice_number": "INV-1", "amount": "100"}], "book_rows": []},
    )
    assert created.status_code == 201, created.text
    assert [e["code"] for e in created.json()["exceptions"]] == ["MISSING"]
    url = f"/engagements/{engagement_id}/reconciliations/{created.json()['id']}/books"

    added = client.post(url, headers=headers, files={"book_file": ("books.csv", b"invoice_number,amount\ninv-1,100\n", "text/csv")})

    assert added.status_code == 200, added.text
    body = added.json()
    assert body["status"] == "matched"
    assert body["exceptions"] == [] and len(body["matches"]) == 1
    assert [(s["source_role"], s["original_filename"], s["row_count"]) for s in body["sources"]] == [("statutory", "gst_2b_purchases-statutory.json", 1), ("book", "books.csv", 1)]
    again = client.post(url, headers=headers, files={"book_file": ("books.csv", b"invoice_number,amount\ninv-1,100\n", "text/csv")})
    assert again.status_code == 409, again.text


_Q1 = ("q1.csv", b"row_id,invoice_number,amount\n1,inv-1,100\n", "text/csv")
_Q2 = ("q2.csv", b"row_id,invoice_number,amount\n1,inv-2,200\n", "text/csv")


def test_several_books_files_make_one_books_side_and_survive_a_rerun():
    headers = _register()
    engagement_id = _entity_and_engagement(headers)
    created = client.post(
        f"/engagements/{engagement_id}/reconciliations/import",
        headers=headers,
        data={"kind": "gst_2b_purchases"},
        files=[
            ("file", ("2b.csv", b"invoice_number,amount\nINV-1,100\nINV-2,200\n", "text/csv")),
            ("book_file", _Q1),
            ("book_file", _Q2),
            ("book_file", _Q2),  # the same file picked twice
        ],
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["status"] == "matched" and body["exceptions"] == []
    assert [(s["source_role"], s["original_filename"]) for s in body["sources"]] == [("statutory", "2b.csv"), ("book", "q1.csv"), ("book", "q2.csv")]
    # Both files number their rows from 1: the ids are kept apart per file.
    assert sorted(m["book_row_ids"][0] for m in body["matches"]) == ["B1:1", "B2:1"]

    rerun = client.post(f"/engagements/{engagement_id}/reconciliations/{body['id']}/run", headers=headers)

    assert rerun.status_code == 200, rerun.text
    assert rerun.json()["status"] == "matched" and rerun.json()["exceptions"] == []
    exported = client.get(f"/engagements/{engagement_id}/reconciliations/{body['id']}/export", headers=headers)
    assert exported.status_code == 200, exported.text


def test_several_books_files_can_be_added_to_a_reconciliation():
    headers = _register()
    engagement_id = _entity_and_engagement(headers)
    created = client.post(
        f"/engagements/{engagement_id}/reconciliations",
        headers=headers,
        json={"kind": "gst_2b_purchases", "source_rows": [{"row_id": "s-1", "invoice_number": "INV-1", "amount": "100"}, {"row_id": "s-2", "invoice_number": "INV-2", "amount": "200"}], "book_rows": []},
    )
    assert created.status_code == 201, created.text

    added = client.post(f"/engagements/{engagement_id}/reconciliations/{created.json()['id']}/books", headers=headers, files=[("book_file", _Q1), ("book_file", _Q2)])

    assert added.status_code == 200, added.text
    assert added.json()["status"] == "matched"
    assert [s["original_filename"] for s in added.json()["sources"] if s["source_role"] == "book"] == ["q1.csv", "q2.csv"]


def test_a_pdf_among_several_books_files_is_rejected():
    headers = _register()
    engagement_id = _entity_and_engagement(headers)
    created = _books_less(headers, engagement_id)

    added = client.post(f"/engagements/{engagement_id}/reconciliations/{created['id']}/books", headers=headers, files=[("book_file", _Q1), ("book_file", ("books.pdf", b"%PDF-opaque", "application/pdf"))])

    assert added.status_code == 422, added.text
    assert added.json()["detail"].startswith("books.pdf: ")
    after = client.get(f"/engagements/{engagement_id}/reconciliations/{created['id']}", headers=headers).json()
    assert [s["source_role"] for s in after["sources"]] == ["statutory"]


def _books_less(headers, engagement_id):
    created = client.post(
        f"/engagements/{engagement_id}/reconciliations",
        headers=headers,
        json={"kind": "gst_2b_purchases", "source_rows": [{"row_id": "s-1", "invoice_number": "INV-1", "amount": "100"}], "book_rows": []},
    )
    assert created.status_code == 201, created.text
    return created.json()


@pytest.mark.parametrize("name, content, mime", [
    ("books.pdf", b"%PDF-opaque", "application/pdf"),
    ("books.csv", b"invoice_number,amount\nINV-1,not-a-number\n", "text/csv"),
])
def test_rejected_books_file_leaves_the_reconciliation_untouched(name, content, mime):
    headers = _register()
    engagement_id = _entity_and_engagement(headers)
    created = _books_less(headers, engagement_id)

    added = client.post(f"/engagements/{engagement_id}/reconciliations/{created['id']}/books", headers=headers, files={"book_file": (name, content, mime)})

    assert added.status_code == 422, added.text
    after = client.get(f"/engagements/{engagement_id}/reconciliations/{created['id']}", headers=headers).json()
    assert [s["source_role"] for s in after["sources"]] == ["statutory"]
    assert [e["code"] for e in after["exceptions"]] == ["MISSING"]
    assert after["input_fingerprint"] == created["input_fingerprint"]


def test_adding_books_clears_the_old_review_and_changes_the_fingerprint():
    headers = _register()
    engagement_id = _entity_and_engagement(headers)
    created = _books_less(headers, engagement_id)
    base = f"/engagements/{engagement_id}/reconciliations/{created['id']}"
    reviewed = client.patch(base, headers=headers, json={"status": "reviewed"})
    assert reviewed.status_code == 200, reviewed.text
    assert reviewed.json()["reviewed_by_user_id"] is not None

    added = client.post(f"{base}/books", headers=headers, files={"book_file": ("books.csv", b"invoice_number,amount\ninv-1,100\n", "text/csv")})

    assert added.status_code == 200, added.text
    body = added.json()
    assert body["status"] == "matched"
    assert body["reviewed_by_user_id"] is None and body["reviewed_at"] is None
    assert body["input_fingerprint"] != created["input_fingerprint"]


def test_discard_sets_a_reconciliation_aside_without_deleting_it():
    headers = _register()
    engagement_id = _entity_and_engagement(headers)
    created = _books_less(headers, engagement_id)
    base = f"/engagements/{engagement_id}/reconciliations/{created['id']}"

    discarded = client.post(f"{base}/discard", headers=headers, json={"reason": "Imported without the purchase register"})

    assert discarded.status_code == 200, discarded.text
    body = discarded.json()
    assert body["status"] == "discarded"
    assert body["discard_reason"] == "Imported without the purchase register"
    assert body["discarded_by_user_id"] is not None and body["discarded_at"] is not None
    assert [s["source_role"] for s in body["sources"]] == ["statutory"]
    assert [e["code"] for e in body["exceptions"]] == ["MISSING"]
    assert client.get(f"/engagements/{engagement_id}/reconciliations", headers=headers).json() == []
    listed = client.get(f"/engagements/{engagement_id}/reconciliations?include_discarded=true", headers=headers).json()
    assert [r["id"] for r in listed] == [created["id"]]
    exception_id = body["exceptions"][0]["id"]
    for response in (
        client.post(f"{base}/run", headers=headers),
        client.post(f"{base}/books", headers=headers, files={"book_file": ("books.csv", b"invoice_number,amount\ninv-1,100\n", "text/csv")}),
        client.patch(base, headers=headers, json={"status": "imported"}),
        client.patch(f"{base}/exceptions/{exception_id}", headers=headers, json={"status": "resolved", "explanation": "late"}),
        client.post(f"{base}/discard", headers=headers, json={"reason": "again"}),
    ):
        assert response.status_code == 409, response.text
    from app.db.models import AuditActivity
    from sqlalchemy import select
    with TestingSessionLocal() as db:
        activity = db.scalar(select(AuditActivity).where(AuditActivity.action == "reconciliation.discarded", AuditActivity.object_id == created["id"]))
    assert activity is not None


def test_discard_needs_a_reason_and_is_refused_after_review():
    headers = _register()
    engagement_id = _entity_and_engagement(headers)
    created = _books_less(headers, engagement_id)
    base = f"/engagements/{engagement_id}/reconciliations/{created['id']}"
    assert client.post(f"{base}/discard", headers=headers, json={"reason": "   "}).status_code == 422
    assert client.patch(base, headers=headers, json={"status": "reviewed"}).status_code == 200

    refused = client.post(f"{base}/discard", headers=headers, json={"reason": "Wrong file"})

    assert refused.status_code == 409, refused.text
    assert client.get(base, headers=headers).json()["status"] == "reviewed"


def test_discard_frees_the_idempotency_key_for_a_corrected_import():
    headers = _register()
    engagement_id = _entity_and_engagement(headers)
    payload = {"kind": "gst_2b_purchases", "idempotency_key": "gst-jan", "source_rows": [{"row_id": "s-1", "invoice_number": "INV-1", "amount": "100"}], "book_rows": []}
    first = client.post(f"/engagements/{engagement_id}/reconciliations", headers=headers, json=payload).json()
    assert client.post(f"/engagements/{engagement_id}/reconciliations/{first['id']}/discard", headers=headers, json={"reason": "No books"}).status_code == 200

    again = client.post(f"/engagements/{engagement_id}/reconciliations", headers=headers, json=payload)

    assert again.status_code == 201, again.text
    assert again.json()["id"] != first["id"]


def _sheet_rows(sheet):
    header, *rows = sheet.iter_rows(values_only=True)
    return [dict(zip(header, row)) for row in rows]


def test_export_writes_summary_exceptions_and_matches_without_live_formulas():
    import io

    from openpyxl import load_workbook

    headers = _register()
    engagement_id = _entity_and_engagement(headers)
    created = client.post(
        f"/engagements/{engagement_id}/reconciliations",
        headers=headers,
        json={
            "kind": "gst_2b_purchases",
            "source_rows": [
                {"row_id": "s1", "gstin": "27AAAAA0000A1Z5", "invoice_number": "INV-1", "amount": "100"},
                {"row_id": "s2", "gstin": "=HYPERLINK(\"x\")", "invoice_number": "INV-2", "amount": "50"},
            ],
            "book_rows": [{"row_id": "b1", "gstin": "27AAAAA0000A1Z5", "invoice_number": "inv-1", "amount": "100"}],
        },
    )
    assert created.status_code == 201, created.text
    recon_id = created.json()["id"]
    response = client.get(f"/engagements/{engagement_id}/reconciliations/{recon_id}/export", headers=headers)
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("application/vnd.openxmlformats")
    book = load_workbook(io.BytesIO(response.content))
    assert book.sheetnames == ["Summary", "Exceptions", "Matched"]
    summary = {row[0]: row[1] for row in book["Summary"].iter_rows(values_only=True) if row and row[0]}
    assert summary["Kind"] == "gst_2b_purchases" and summary["Matched pairs"] == 1 and summary["Exceptions"] == 1
    exception, = _sheet_rows(book["Exceptions"])
    assert exception["GSTR-2B invoice number"] == "INV-2" and exception["GSTR-2B invoice value"] == 50
    party = book["Exceptions"]["D2"]
    assert party.data_type == "s" and party.value.startswith("=")  # client text stays text
    match, = _sheet_rows(book["Matched"])
    assert (match["GSTIN"], match["GSTR-2B invoice number"], match["Books invoice number"]) == ("27AAAAA0000A1Z5", "INV-1", "inv-1")
    foreign = _register()
    assert client.get(f"/engagements/{engagement_id}/reconciliations/{recon_id}/export", headers=foreign).status_code == 404


def test_export_shows_the_amounts_each_exception_compared():
    import io

    from openpyxl import load_workbook

    headers = _register()
    engagement_id = _entity_and_engagement(headers)
    created = client.post(
        f"/engagements/{engagement_id}/reconciliations",
        headers=headers,
        json={
            "kind": "gst_2b_purchases",
            "source_rows": [{"row_id": "s1", "gstin": "27AAAAA0000A1Z5", "invoice_number": "INV-1", "taxable_amount": "100", "tax_amount": "18", "total_amount": "118"},
                            {"row_id": "s2", "gstin": "27AAAAA0000A1Z5", "invoice_number": "INV-2", "taxable_amount": "124.58", "tax_amount": "22.42", "total_amount": "147"}],
            "book_rows": [{"row_id": "b1", "gstin": "27AAAAA0000A1Z5", "invoice_number": "INV-1", "taxable_amount": "120", "tax_amount": "21.60", "total_amount": "141.60"},
                          # GST booked as cost: the totals agree, the taxable values do not.
                          {"row_id": "b2", "gstin": "27AAAAA0000A1Z5", "invoice_number": "INV-2", "taxable_amount": "147", "total_amount": "147"}],
        },
    )
    assert created.status_code == 201, created.text
    response = client.get(f"/engagements/{engagement_id}/reconciliations/{created.json()['id']}/export", headers=headers)
    first, first_taxable, second = _sheet_rows(load_workbook(io.BytesIO(response.content))["Exceptions"])
    assert (first["Code"], first["Books tax"], first["GSTR-2B tax"], first["Tax: GSTR-2B less books"]) == ("TAX_MISMATCH", 21.6, 18, -3.6)
    assert (first_taxable["Code"], first_taxable["Books taxable value"], first_taxable["GSTR-2B taxable value"], first_taxable["Taxable value: GSTR-2B less books"]) == ("TAXABLE_MISMATCH", 120, 100, -20)
    assert (second["Code"], second["Books taxable value"], second["GSTR-2B taxable value"], second["Taxable value: GSTR-2B less books"]) == ("TAXABLE_MISMATCH", 147, 124.58, -22.42)
    # Books that do not give the tax show none, not 0, and no difference.
    assert second["GSTR-2B tax"] == 22.42 and second["Books tax"] is None and second["Tax: GSTR-2B less books"] is None


def test_an_amount_only_match_is_returned_and_exported_with_its_note():
    import io

    from openpyxl import load_workbook

    headers = _register()
    engagement_id = _entity_and_engagement(headers)
    created = client.post(
        f"/engagements/{engagement_id}/reconciliations",
        headers=headers,
        json={
            "kind": "gst_2b_purchases",
            "source_rows": [{"row_id": "s1", "gstin": "27AAAAA0000A1Z5", "supplier_name": "Delta Services", "invoice_number": "501", "total_amount": "118"}],
            "book_rows": [{"row_id": "b1", "gstin": "", "supplier": "", "invoice_number": "OTHER", "voucher_number": "V7", "total_amount": "118"}],
        },
    )
    assert created.status_code == 201, created.text
    note = "Delta Services, invoice 501 was matched to an unnamed party, invoice OTHER, voucher V7 in the books on the amount only."
    assert [match["comparison"]["note"] for match in created.json()["matches"]] == [note]
    response = client.get(f"/engagements/{engagement_id}/reconciliations/{created.json()['id']}/export", headers=headers)
    header, row = load_workbook(io.BytesIO(response.content))["Matched"].iter_rows(values_only=True)
    assert dict(zip(header, row))["Note"] == note


def test_purchases_a_gstr2b_never_lists_are_exported_on_their_own_sheet():
    import io

    from openpyxl import load_workbook

    headers = _register()
    engagement_id = _entity_and_engagement(headers)
    created = client.post(
        f"/engagements/{engagement_id}/reconciliations",
        headers=headers,
        json={
            "kind": "gst_2b_purchases",
            "source_rows": [{"row_id": "s1", "gstin": "27AAAAA0000A1Z5", "invoice_number": "INV-1", "total_amount": "118"}],
            "book_rows": [{"row_id": f"b{i}", "gstin": "", "supplier": f"Grower {i}", "invoice_number": f"G{i}", "voucher_number": f"V{i}", "invoice_date": "2025-05-01",
                           "taxable_amount": "100", "tax_amount": "5", "invoice_value": "100", "reverse_charge": "YES"} for i in range(2)],
        },
    )
    assert created.status_code == 201, created.text
    response = client.get(f"/engagements/{engagement_id}/reconciliations/{created.json()['id']}/export", headers=headers)
    book = load_workbook(io.BytesIO(response.content))
    row = next(row for row in _sheet_rows(book["Exceptions"]) if row["Code"] == "NOT_IN_GSTR2B")
    assert {name: value for name, value in row.items() if value is not None and name not in ("Code", "Status", "Reason", "Explanation")} == {
        "Books invoice number": "2 purchases", "Books taxable value": 200, "Books tax": 10, "Books invoice value": 200}
    assert [{name: value for name, value in row.items() if value is not None} for row in _sheet_rows(book["Not in GSTR-2B"])] == [
        {"Supplier": f"Grower {i}", "Books invoice number": f"G{i}", "Books invoice date": datetime(2025, 5, 1), "Books voucher": f"V{i}",
         "Books taxable value": 100, "Books tax": 5, "Books invoice value": 100} for i in range(2)]


def _exported(kind, source_rows, book_rows):
    import io

    from openpyxl import load_workbook

    headers = _register()
    engagement_id = _entity_and_engagement(headers)
    created = client.post(f"/engagements/{engagement_id}/reconciliations", headers=headers, json={"kind": kind, "source_rows": source_rows, "book_rows": book_rows})
    assert created.status_code == 201, created.text
    response = client.get(f"/engagements/{engagement_id}/reconciliations/{created.json()['id']}/export", headers=headers)
    assert response.status_code == 200, response.text
    return load_workbook(io.BytesIO(response.content))


def test_a_gst_export_gives_the_references_and_amounts_of_both_sides():
    source = {"gstin": "27AAAAA0000A1Z5", "supplier_name": "Delta Services", "taxable_amount": "1000.40", "tax_amount": "180.07", "invoice_value": "1180.47"}
    books = {"gstin": "27AAAAA0000A1Z5", "supplier": "Delta", "taxable_amount": "1000.40", "tax_amount": "180.07", "invoice_value": "1180.47", "posting_date": "2026-05-02"}
    book = _exported("gst_2b_purchases", [
        {**source, "row_id": "s1", "invoice_number": "001", "invoice_date": "10/04/2026"},
        {**source, "row_id": "s2", "invoice_number": "2", "invoice_date": "11/04/2026", "tax_amount": "200"},
        {**source, "row_id": "s3", "invoice_number": "3", "invoice_date": "12/04/2026", "invoice_value": "77"},
    ], [
        {**books, "row_id": "b1", "invoice_number": "1", "invoice_date": "2026-04-09T00:00:00", "voucher_number": "V1", "sheet_rows": [5, 6, 7, 9]},
        {**books, "row_id": "b2", "invoice_number": "2", "invoice_date": "2026-04-11", "voucher_number": "V2", "sheet_rows": [8]},
        {**books, "row_id": "b4", "invoice_number": "4", "invoice_date": "not a date", "voucher_number": "V4", "invoice_value": "55"},
    ])
    match, = _sheet_rows(book["Matched"])
    assert match == {
        "Supplier": "Delta Services", "GSTIN": "27AAAAA0000A1Z5", "Books GSTIN": "27AAAAA0000A1Z5", "Month": "April 2026",
        "GSTR-2B invoice number": "001", "GSTR-2B invoice date": datetime(2026, 4, 10),
        "Books invoice number": "1", "Books invoice date": datetime(2026, 4, 9), "Posting date": datetime(2026, 5, 2), "Books voucher": "V1", "Books file rows": "5-7, 9",
        "GSTR-2B taxable value": 1000.4, "Books taxable value": 1000.4, "Taxable value: GSTR-2B less books": 0,
        "GSTR-2B tax": 180.07, "Books tax": 180.07, "Tax: GSTR-2B less books": 0,
        "GSTR-2B invoice value": 1180.47, "Books invoice value": 1180.47, "Invoice value: GSTR-2B less books": 0, "Note": None,
    }
    rows = {row["Code"]: row for row in _sheet_rows(book["Exceptions"])}
    assert rows["TAX_MISMATCH"]["Tax: GSTR-2B less books"] == 19.93 and rows["TAX_MISMATCH"]["Books file rows"] == "8"
    # One side only: the other side's cells and the differences stay empty.
    missing, extra = rows["MISSING"], rows["EXTRA_BOOK_ROW"]
    assert missing["GSTR-2B invoice date"] == datetime(2026, 4, 12) and missing["GSTR-2B invoice value"] == 77
    assert extra["Supplier"] == "Delta" and extra["Books voucher"] == "V4" and extra["Books invoice date"] == "not a date"
    assert not any(value for name, value in missing.items() if name.startswith("Books") or "less books" in name or name == "Posting date")
    assert not any(value for name, value in extra.items() if name.startswith("GSTR-2B") or "less books" in name)

    for title, frozen in (("Exceptions", "D2"), ("Matched", "B2")):
        sheet = book[title]
        assert sheet.freeze_panes == frozen and sheet.auto_filter.ref == sheet.dimensions
    formats = {cell.value: book["Matched"].cell(2, cell.column).number_format for cell in book["Matched"][1]}
    assert {formats[name] for name in formats if "date" in name} == {"dd-mmm-yyyy"} and formats["Books tax"] == "#,##0.00"


def test_a_gst_export_counts_an_invoice_with_two_lines_once():
    source = {"gstin": "27AAAAA0000A1Z5", "taxable_amount": "1000", "tax_amount": "180", "invoice_value": "1180"}
    books = {"gstin": "27AAAAA0000A1Z5", "taxable_amount": "1100", "tax_amount": "198", "invoice_value": "1298"}
    rows = _sheet_rows(_exported("gst_2b_purchases", [
        {**source, "row_id": "s1", "invoice_number": "1"},
        {**source, "row_id": "s2", "invoice_number": "2", "tax_rate": "18"},
        {**source, "row_id": "s3", "invoice_number": "3"},
    ], [
        {**books, "row_id": "b1", "invoice_number": "1", "voucher_number": "V1"},
        {**books, "row_id": "b2", "invoice_number": "2", "tax_amount": "180", "tax_rate": "12"},
        {"row_id": "b3", "gstin": "27AAAAA0000A1Z5", "invoice_number": "3", "taxable_amount": "1100", "invoice_value": "1298"},
    ])["Exceptions"])
    figures = {(row["GSTR-2B invoice number"], row["Code"]): [row[f"GSTR-2B {name}"] for name in ("taxable value", "tax", "invoice value")] for row in rows}
    other = "See other line"
    assert figures == {
        ("1", "TAX_MISMATCH"): [other, 180, 1180], ("1", "TAXABLE_MISMATCH"): [1000, other, other],
        ("2", "TAXABLE_MISMATCH"): [1000, 180, 1180], ("2", "RATE_MISMATCH"): [other, other, other],
        ("3", "TAXABLE_MISMATCH"): [1000, 180, 1180],  # one line keeps every figure
    }
    assert [(row["Books taxable value"], row["Books voucher"], row["Taxable value: GSTR-2B less books"]) for row in rows if row["GSTR-2B invoice number"] == "1"] == [(other, "V1", other), (1100, "V1", -100)]
    for name, total in (("GSTR-2B taxable value", 3000), ("GSTR-2B tax", 540), ("GSTR-2B invoice value", 3540), ("Books taxable value", 3300), ("Books tax", 378), ("Books invoice value", 3894)):
        assert sum(row[name] for row in rows if isinstance(row[name], (int, float))) == total  # as Excel's SUM, which skips text


def test_each_line_of_an_invoice_is_explained_apart_and_a_rematch_clears_both():
    headers = _register()
    engagement_id = _entity_and_engagement(headers)
    numbers = [str(i) for i in range(1, 11)]  # enough rows, and a long enough explanation, for Postgres to move the row it updates
    created = client.post(f"/engagements/{engagement_id}/reconciliations", headers=headers, json={
        "kind": "gst_2b_purchases",
        "source_rows": [{"row_id": f"s{n}", "gstin": "27AAAAA0000A1Z5", "invoice_number": n, "taxable_amount": "1000", "tax_amount": "180", "total_amount": "1180"} for n in numbers],
        "book_rows": [{"row_id": f"b{n}", "gstin": "27AAAAA0000A1Z5", "invoice_number": n, "taxable_amount": "1100", "tax_amount": "198", "total_amount": "1298"} for n in numbers],
    }).json()
    url = f"/engagements/{engagement_id}/reconciliations/{created['id']}"
    lines = [(f"s{n}", code) for n in numbers for code in ("TAX_MISMATCH", "TAXABLE_MISMATCH")]
    assert [(item["source_row_ids"][0], item["code"]) for item in created["exceptions"]] == lines

    tax, explanation = created["exceptions"][0], "The supplier will raise a credit note. " * 50
    assert client.patch(f"{url}/exceptions/{tax['id']}", headers=headers, json={"status": "resolved", "explanation": explanation}).status_code == 200
    after = client.get(url, headers=headers).json()
    # The invoice's other line stays open and keeps its place under the first.
    assert after["status"] == "exceptions"
    assert [(item["source_row_ids"][0], item["code"]) for item in after["exceptions"]] == lines
    assert [item["status"] for item in after["exceptions"]] == ["resolved", *["open"] * 19]
    assert after["exceptions"][0]["explanation"] == explanation and after["exceptions"][1]["explanation"] == after["exceptions"][1]["rule_explanation"]

    rerun = client.post(f"{url}/run", headers=headers).json()
    assert [(item["source_row_ids"][0], item["code"]) for item in rerun["exceptions"]] == lines
    assert all(item["status"] == "open" and item["explanation"] == item["rule_explanation"] for item in rerun["exceptions"])
    assert rerun["conservation_ok"] and rerun["exception_total"] == created["exception_total"] == "11800.00"


def test_a_gst_export_of_an_older_row_leaves_what_it_lacks_empty():
    book = _exported("gst_2b_purchases", [{"row_id": "s1", "invoice_number": 45, "amount": "118", "igst": "18"}], [{"row_id": "b1", "invoice_number": "45", "amount": "118", "sheet_rows": 7}])
    match, = _sheet_rows(book["Matched"])
    assert {name: value for name, value in match.items() if value is not None} == {
        "GSTR-2B invoice number": "45", "Books invoice number": "45", "GSTR-2B tax": 18, "GSTR-2B invoice value": 118, "Books invoice value": 118, "Invoice value: GSTR-2B less books": 0}


def test_a_gst_export_names_every_books_row_an_invoice_could_be():
    rows = [{"row_id": f"b{i}", "gstin": "27AAAAA0000A1Z5", "invoice_number": "A", "voucher_number": f"V{i}", "invoice_date": "2026-04-10", "taxable_amount": 100 + i, "total_amount": "118"} for i in (1, 2)]
    exception, = [row for row in _sheet_rows(_exported("gst_2b_purchases", [{"row_id": "s1", "gstin": "27AAAAA0000A1Z5", "invoice_number": "A", "taxable_amount": "100", "total_amount": "118"}], rows)["Exceptions"]) if row["Code"] == "DUPLICATE"]
    assert exception["Books voucher"] == "V1, V2" and exception["Books invoice date"] == datetime(2026, 4, 10)
    assert exception["Books taxable value"] is None and exception["Books invoice value"] == 118  # the two disagree on the first


def test_a_gstr1_export_names_the_customer_not_the_company():
    book = _exported("gstr1_sales", [], [{"row_id": "b1", "supplier_gstin": "27AAAAA0000A1Z5", "gstin": "", "customer": "Walk-in", "invoice_number": "S1", "invoice_value": "10"}])
    row, = _sheet_rows(book["Exceptions"])
    assert row["Customer"] == "Walk-in" and row["GSTIN"] is None and row["Books invoice value"] == 10 and "GSTR-1 invoice number" in row
