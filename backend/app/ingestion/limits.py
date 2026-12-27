"""Resource limits for untrusted uploads and external ingestion responses."""

import io
from zipfile import BadZipFile, ZipFile, is_zipfile

from fastapi import UploadFile


MAX_UPLOAD_BYTES = 32 * 1024 * 1024
MAX_SIGNED_PDF_BYTES = 16 * 1024 * 1024
MAX_TALLY_RESPONSE_BYTES = 32 * 1024 * 1024
MAX_XLSX_UNCOMPRESSED_BYTES = 128 * 1024 * 1024
# Ordinary ledgers repeat dates, accounts and voucher types and reach 12x; a zip bomb is near 1000x.
MAX_XLSX_COMPRESSION_RATIO = 100
# Per-member ratio applies only above this size: small XML boilerplate (GST portal exports) compresses >10x but cannot exhaust memory.
MIN_XLSX_RATIO_CHECK_BYTES = 1024 * 1024
MAX_XLSX_ROWS = 100_000
MAX_XLSX_COLUMNS = 1_024
MAX_XLSX_CELLS = 1_000_000
MAX_CSV_ROWS = 100_000
MAX_CSV_COLUMNS = 1_024
MAX_CSV_FIELD_BYTES = 1 * 1024 * 1024
MAX_CSV_AGGREGATE_BYTES = 64 * 1024 * 1024
_READ_CHUNK_BYTES = 1024 * 1024


class UploadTooLargeError(ValueError):
    """Raised when an uploaded part exceeds its materialization limit."""


def read_upload_limited(file: UploadFile, limit: int) -> bytes:
    """Read an upload while never materializing more than ``limit + 1`` bytes.

    Synchronous on purpose: callers are plain `def` routes running in the thread pool.
    """
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = file.file.read(min(_READ_CHUNK_BYTES, limit - total + 1))
        if not chunk:
            return b"".join(chunks)
        total += len(chunk)
        if total > limit:
            raise UploadTooLargeError(f"Upload exceeds the maximum allowed size of {limit // (1024 * 1024)} MiB.")
        chunks.append(chunk)


def validate_xlsx_zip(file_bytes: bytes) -> None:
    """Reject ZIP members whose expansion can exhaust parser memory or disk."""
    if not is_zipfile(io.BytesIO(file_bytes)):
        return

    total_uncompressed = 0
    total_compressed = 0
    try:
        with ZipFile(io.BytesIO(file_bytes)) as archive:
            for member in archive.infolist():
                if member.file_size > MAX_XLSX_UNCOMPRESSED_BYTES:
                    raise ValueError("XLSX ZIP member exceeds the maximum allowed uncompressed size.")
                total_uncompressed += member.file_size
                total_compressed += member.compress_size
                if total_uncompressed > MAX_XLSX_UNCOMPRESSED_BYTES:
                    raise ValueError("XLSX ZIP contents exceed the maximum allowed uncompressed size.")
                if member.file_size > MIN_XLSX_RATIO_CHECK_BYTES and (
                    not member.compress_size
                    or member.file_size > member.compress_size * MAX_XLSX_COMPRESSION_RATIO
                ):
                    raise ValueError("XLSX ZIP member exceeds the maximum allowed compression ratio.")
            if total_uncompressed and (
                not total_compressed
                or total_uncompressed > total_compressed * MAX_XLSX_COMPRESSION_RATIO
            ):
                raise ValueError("XLSX ZIP contents exceed the maximum allowed compression ratio.")
    except BadZipFile:
        return
