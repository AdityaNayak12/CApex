import io
import random
import zipfile

import pytest
from starlette.datastructures import Headers
from starlette.datastructures import UploadFile

from openpyxl import Workbook

import app.ingestion.limits as limits
from app.ingestion.limits import (
    MAX_SIGNED_PDF_BYTES,
    MAX_TALLY_RESPONSE_BYTES,
    MAX_UPLOAD_BYTES,
    MAX_XLSX_COMPRESSION_RATIO,
    MAX_XLSX_UNCOMPRESSED_BYTES,
    UploadTooLargeError,
    read_upload_limited,
    validate_xlsx_zip,
)


def test_resource_limits_match_pilot_contract():
    assert MAX_UPLOAD_BYTES == 32 * 1024 * 1024
    assert MAX_SIGNED_PDF_BYTES == 16 * 1024 * 1024
    assert MAX_TALLY_RESPONSE_BYTES == 32 * 1024 * 1024
    assert MAX_XLSX_UNCOMPRESSED_BYTES == 128 * 1024 * 1024
    assert MAX_XLSX_COMPRESSION_RATIO == 100


def _zip_bytes(content: bytes) -> bytes:
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("xl/workbook.xml", content)
    return output.getvalue()


def test_read_upload_limited_rejects_after_limit_without_materializing_more():
    limit = 4
    upload = UploadFile(
        io.BytesIO(b"12345"),
        filename="upload.bin",
        headers=Headers({"content-type": "application/octet-stream"}),
    )

    with pytest.raises(UploadTooLargeError, match="maximum allowed size"):
        read_upload_limited(upload, limit)


def test_validate_xlsx_zip_rejects_member_expansion_before_parser(monkeypatch):
    monkeypatch.setattr(limits, "MAX_XLSX_UNCOMPRESSED_BYTES", 100)
    content = b"x" * 101

    with pytest.raises(ValueError, match="maximum allowed uncompressed size"):
        validate_xlsx_zip(_zip_bytes(content))


def test_validate_xlsx_zip_rejects_compression_ratio_before_parser(monkeypatch):
    monkeypatch.setattr(limits, "MAX_XLSX_COMPRESSION_RATIO", 10)
    content = b"x" * 1001

    with pytest.raises(ValueError, match="compression ratio"):
        validate_xlsx_zip(_zip_bytes(content))


def _zip_members(members: dict[str, bytes]) -> bytes:
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, content in members.items():
            archive.writestr(name, content)
    return output.getvalue()


def test_validate_xlsx_zip_allows_small_highly_compressible_members():
    # GST portal exports carry ~5 KB boilerplate parts at >11x; the archive as a whole is ~5.6x.
    noise = random.Random(0).randbytes(100_000)
    validate_xlsx_zip(_zip_members({"[Content_Types].xml": b"<Types/>" * 700, "xl/worksheets/sheet1.xml": noise}))


def test_validate_xlsx_zip_still_rejects_large_member_ratio_inside_mixed_archive(monkeypatch):
    monkeypatch.setattr(limits, "MIN_XLSX_RATIO_CHECK_BYTES", 1000)
    noise = random.Random(0).randbytes(100_000)
    with pytest.raises(ValueError, match="member exceeds the maximum allowed compression ratio"):
        validate_xlsx_zip(_zip_members({"xl/worksheets/sheet1.xml": b"x" * 5000, "xl/media/blob.bin": noise}))


def test_validate_xlsx_zip_accepts_an_ordinary_large_ledger():
    # 14 columns of repeating dates, accounts and voucher types: about 11x, past the old 10x limit.
    book = Workbook(write_only=True)
    sheet = book.create_sheet()
    for row in range(8_000):
        sheet.append([f"JV-{row // 2:06d}", f"{4000 + row % 40}", "Office Expenses", "2026-04-15", "2026-04-15", 1500.0 + row % 90, "INR",
                      "Payment", "Head Office", "Being expenses paid", "Accounts", "Approved", "FY 2026-27", "Q1"])
    output = io.BytesIO()
    book.save(output)
    validate_xlsx_zip(output.getvalue())
