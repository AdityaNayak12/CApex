import io
import json
import zipfile
from decimal import Decimal


from app.audit.exports import export_evidence_zip, export_pdf, export_xlsx, preview_sheets


def _workpaper():
    return {
        "id": 12,
        "workpaper_type": "account_rollforward",
        "name": "Cash roll-forward",
        "status": "prepared",
        "version": 1,
        "prepared_by_user_id": 7,
        "reviewed_by_user_id": 8,
        "payload_json": {"rows": [{"account": "Cash", "closing_balance": Decimal("1250.50")}]},
        "source_references": {"dataset_fingerprint": "b" * 64, "source_batch_ids": [11]},
        "evidence_links": [{"id": 31, "target": "bank-statement.pdf"}],
        "finding_links": [{"id": 32, "target": "FOR-ROUND"}],
        "review_notes": [{"id": 33, "body": "Reviewed"}],
        "audit_trail": [{"action": "workpaper.generated", "actor_id": 7}],
    }


def test_pdf_contains_lineage_workflow_and_audit_text():
    content = export_pdf(_workpaper())
    assert content.startswith(b"%PDF")
    # ReportLab's uncompressed content stream gives a dependency-free
    # readability/lineage smoke check; downstream readers can extract it.
    for label in (b"Source data", b"bank-statement.pdf", b"Status", b"prepared", b"Preparer", b"Reviewer", b"Audit trail"):
        assert label in content


def test_xlsx_keeps_numeric_cells_numeric():
    content = export_xlsx(_workpaper())
    from openpyxl import load_workbook

    workbook = load_workbook(io.BytesIO(content), data_only=False)
    values = [cell.value for row in workbook["Rows"].iter_rows() for cell in row]
    assert 1250.5 in values
    assert workbook.sheetnames[0] == "Summary"
    assert workbook["Rows"]["A1"].value == "Account" and workbook["Rows"].freeze_panes == "A2"
    assert workbook["Rows"]["B2"].number_format == "#,##0.00"
    assert any(cell.data_type == "n" for row in workbook["Rows"].iter_rows() for cell in row if cell.value == 1250.5)


def test_xlsx_formula_text_stays_inert():
    from openpyxl import load_workbook

    wp = _workpaper() | {"payload_json": {"rows": [{"account": "=HYPERLINK(\"x\")", "closing_balance": 1}]}}
    sheet = load_workbook(io.BytesIO(export_xlsx(wp)))["Rows"]
    assert sheet["A2"].data_type == "s"


def test_evidence_zip_manifest_hashes_each_member():
    content = export_evidence_zip(_workpaper(), [{"filename": "bank-statement.pdf", "content": b"evidence"}])
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["files"][0]["filename"] == "bank-statement.pdf"
        assert manifest["files"][0]["sha256"]
        assert archive.read("bank-statement.pdf") == b"evidence"


def test_preview_sheets_mirror_the_xlsx_and_cap_rows():
    rows = [{"account": f"A{i}", "closing_balance": float(i)} for i in range(700)]
    sheets = {sheet["name"]: sheet for sheet in preview_sheets(_workpaper() | {"payload_json": {"rows": rows}})}
    assert sheets["Rows"]["rows"][0] == ["Account", "Closing balance"]
    assert len(sheets["Rows"]["rows"]) == 501 and sheets["Rows"]["total_rows"] == 700 and sheets["Rows"]["truncated"]
    assert not sheets["Summary"]["truncated"] and not sheets["Summary"]["has_header"] and sheets["Rows"]["has_header"]
