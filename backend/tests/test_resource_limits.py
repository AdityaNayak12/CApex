import io
import zipfile

import pytest
from starlette.datastructures import Headers
from starlette.datastructures import UploadFile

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
    assert MAX_XLSX_COMPRESSION_RATIO == 10


def _zip_bytes(content: bytes) -> bytes:
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("xl/workbook.xml", content)
    return output.getvalue()


@pytest.mark.anyio
async def test_read_upload_limited_rejects_after_limit_without_materializing_more():
    limit = 4
    upload = UploadFile(
        io.BytesIO(b"12345"),
        filename="upload.bin",
        headers=Headers({"content-type": "application/octet-stream"}),
    )

    with pytest.raises(UploadTooLargeError, match="maximum allowed size"):
        await read_upload_limited(upload, limit)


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
