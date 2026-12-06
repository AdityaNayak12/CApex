"""M9: the declared media type comes from the client, so the bytes have to agree with it."""
import io
import uuid
import zipfile

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook

from app.audit.evidence import XLSX_MEDIA_TYPE, sniff_media_type, validate_evidence_bytes
from app.main import app
from conftest import sign_up

client = TestClient(app)

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 16
EXE = b"MZ\x90\x00\x03\x00\x00\x00" + b"\x00" * 64
PDF = b"%PDF-1.7\n1 0 obj\n<<>>\nendobj\n"
OLE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 32
SVG = b'<svg xmlns="http://www.w3.org/2000/svg"><rect width="1" height="1"/></svg>'


def _xlsx() -> bytes:
    out = io.BytesIO()
    Workbook().save(out)
    return out.getvalue()


def _plain_zip() -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("hello.txt", "hi")
    return out.getvalue()


@pytest.mark.parametrize(
    "data, expected",
    [
        (PNG, "image/png"), (JPEG, "image/jpeg"), (b"GIF89a....", "image/gif"), (PDF, "application/pdf"), (OLE, "application/vnd.ms-excel"),
        (b"RIFF\x00\x00\x00\x00WEBPVP8 ", "image/webp"), (_xlsx(), XLSX_MEDIA_TYPE), (SVG, "image/svg+xml"),
        (b'<?xml version="1.0"?><root/>', "application/xml"), (b"a,b\n1,2\n", "text/csv"),
        (EXE, None), (_plain_zip(), None),
    ],
)
def test_sniff_recognises_content_not_names(data, expected):
    assert sniff_media_type(data) == expected


@pytest.mark.parametrize(
    "data, media_type",
    [
        (PNG, "image/png"), (JPEG, "image/jpeg"), (PDF, "application/pdf"), (OLE, "application/vnd.ms-excel"), (_xlsx(), XLSX_MEDIA_TYPE),
        (SVG, "image/svg+xml"), (b"<root><a/></root>", "text/xml"), (SVG, "application/xml"), (b"a,b\n1,2", "text/csv"), (b"a,b\n1,2", "application/csv"),
    ],
)
def test_content_that_matches_its_declared_type_is_accepted(data, media_type):
    validate_evidence_bytes(data, media_type)


@pytest.mark.parametrize(
    "data, media_type",
    [
        (EXE, "image/png"),                      # an executable sent as a picture
        (EXE, "text/csv"),                       # or as a spreadsheet export
        (EXE, "application/pdf"),
        (PNG, "image/jpeg"),                     # real image, wrong claim
        (JPEG, "application/pdf"),
        (PDF, "image/png"),
        (_plain_zip(), XLSX_MEDIA_TYPE),         # a zip that is not a workbook
        (b"PK\x03\x04 not really a zip", XLSX_MEDIA_TYPE),
        (SVG, "image/png"),
        (b"a,b\n1,2", "image/svg+xml"),          # text that is not an SVG
        (b"MZ\x00\x00" + b"\x00" * 20, "text/csv"),
    ],
)
def test_content_that_contradicts_its_declared_type_is_refused(data, media_type):
    with pytest.raises(ValueError, match="does not match"):
        validate_evidence_bytes(data, media_type)


@pytest.mark.parametrize(
    "svg",
    [
        b'<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"/>',
        b'<svg xmlns="http://www.w3.org/2000/svg"><rect onclick = "x()"/></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg"><foreignObject><iframe src="x"/></foreignObject></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg"><a href="javascript:alert(1)"><rect/></a></svg>',
        b'<!DOCTYPE svg [<!ENTITY x "y">]><svg xmlns="http://www.w3.org/2000/svg"/>',
        b'<SVG xmlns="http://www.w3.org/2000/svg" ONLOAD="alert(1)"/>',
    ],
)
def test_active_svg_is_refused(svg):
    with pytest.raises(ValueError, match="Active"):
        validate_evidence_bytes(svg, "image/svg+xml")


def _register() -> dict[str, str]:
    response = sign_up(client, {"organization_name": f"Firm {uuid.uuid4().hex}", "email": f"{uuid.uuid4().hex}@example.com", "password": "Password123!"})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _engagement(headers) -> int:
    entity = client.post("/entities", headers=headers, json={"name": "Evidence Co", "materiality_threshold": "1000"}).json()["id"]
    return client.post("/engagements", headers=headers, json={"entity_id": entity, "name": "FY25", "period_start": "2025-04-01", "period_end": "2026-03-31"}).json()["id"]


@pytest.fixture(autouse=True)
def _storage(monkeypatch, tmp_path):
    monkeypatch.setenv("EVIDENCE_STORAGE_ROOT", str(tmp_path))


def test_upload_route_refuses_an_executable_declared_as_png_and_stores_nothing(tmp_path):
    headers = _register()
    engagement_id = _engagement(headers)
    refused = client.post(f"/engagements/{engagement_id}/evidence/files", headers=headers, files={"file": ("photo.png", EXE, "image/png")})
    assert refused.status_code == 415, refused.text
    assert list(tmp_path.rglob("*")) == []
    accepted = client.post(f"/engagements/{engagement_id}/evidence/files", headers=headers, files={"file": ("photo.png", PNG, "image/png")})
    assert accepted.status_code == 201, accepted.text


def test_upload_route_refuses_svg_with_an_event_handler():
    headers = _register()
    engagement_id = _engagement(headers)
    refused = client.post(f"/engagements/{engagement_id}/evidence/files", headers=headers, files={"file": ("logo.svg", b'<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"/>', "image/svg+xml")})
    assert refused.status_code == 415, refused.text


# --- review follow-ups: real-world files that must be accepted, and bypasses that must not be ---

BMP = b"BM" + b"\x3a\x00\x00\x00" + b"\x00\x00\x00\x00" + b"\x36\x00\x00\x00" + b"\x00" * 40
HTML_TABLE = b"<html><body><table><tr><td>Date</td><td>Amount</td></tr><tr><td>01-04-2025</td><td>1,200.00</td></tr></table></body></html>"
SPREADSHEET_ML = b'<?xml version="1.0"?><Workbook xmlns="urn:schemas-microsoft-com:office:spreadsheet"><Worksheet ss:Name="a" xmlns:ss="urn:schemas-microsoft-com:office:spreadsheet"/></Workbook>'


@pytest.mark.parametrize(
    "data",
    [b"Date,Amount\n01-04-2025,1200\n", HTML_TABLE, SPREADSHEET_ML, b"Date\tAmount\n01-04-2025\t1200\n", OLE],
)
def test_bank_and_windows_xls_downloads_declared_as_ms_excel_are_accepted(data):
    # Chrome on Windows with Excel declares a .csv as application/vnd.ms-excel; banks' "XLS" files are often HTML, XML or TSV.
    validate_evidence_bytes(data, "application/vnd.ms-excel")


@pytest.mark.parametrize("data", [EXE, PNG, PDF, _plain_zip()])
def test_ms_excel_still_refuses_files_that_are_not_spreadsheets(data):
    with pytest.raises(ValueError):
        validate_evidence_bytes(data, "application/vnd.ms-excel")


def test_html_xls_with_script_is_refused_but_a_clean_one_is_not():
    validate_evidence_bytes(HTML_TABLE, "application/vnd.ms-excel")
    for dirty in (b"<html><body><script>alert(1)</script></body></html>", b'<html><body><td onclick="x()">1</td><br></body></html>', b'<html><a href="jav&#x61;script:alert(1)">x</a><br></html>'):
        with pytest.raises(ValueError, match="Active"):
            validate_evidence_bytes(dirty, "application/vnd.ms-excel")


def test_utf16_exports_from_excel_are_read_as_text():
    csv = "Date,Amount\n01-04-2025,1200\n".encode("utf-16")
    assert sniff_media_type(csv) == "text/csv"
    validate_evidence_bytes(csv, "text/csv")
    validate_evidence_bytes('<?xml version="1.0"?><root><a/></root>'.encode("utf-16"), "application/xml")
    with pytest.raises(ValueError, match="Active"):
        validate_evidence_bytes('<svg xmlns="http://www.w3.org/2000/svg" onload="x()"/>'.encode("utf-16"), "image/svg+xml")


def test_a_csv_that_starts_with_bm_is_text_and_a_real_bmp_is_an_image():
    assert sniff_media_type(b"BMW,Amount\n1,2\n") == "text/csv"
    validate_evidence_bytes(b"BMW,Amount\n1,2\n", "text/csv")
    assert sniff_media_type(BMP) == "image/bmp"
    validate_evidence_bytes(BMP, "image/bmp")


@pytest.mark.parametrize(
    "xml",
    [b"<note>one = 1</note>", b"<r>only=cash</r>", b'<a online="1" session="x" region="y"/>', b'<svg xmlns="http://www.w3.org/2000/svg"><image href="data:image/png;base64,AAAA"/></svg>'],
)
def test_ordinary_xml_that_merely_looks_like_a_handler_is_accepted(xml):
    validate_evidence_bytes(xml, "application/xml")


@pytest.mark.parametrize(
    "svg",
    [
        b'<svg xmlns="http://www.w3.org/2000/svg"><a href="jav&#x61;script:alert(1)"><rect/></a></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg"><a href="javascript&#58;alert(1)"><rect/></a></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg"><a href=" java\tscript:x"><rect/></a></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink"><a xlink:href="javascript:alert(1)"><rect/></a></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg"><rect><set attributeName="onmouseover" to="alert(1)"/></rect></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg"><use href="data:image/svg+xml;base64,AAAA"/></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg"><![CDATA[x]]><script>alert(1)</script></svg>',
    ],
)
def test_encoded_and_animated_script_in_svg_is_refused(svg):
    with pytest.raises(ValueError, match="Active"):
        validate_evidence_bytes(svg, "image/svg+xml")


# --- review follow-ups on #74: a workbook is a package, and malformed HTML gets its URLs checked ---

CONTENT_TYPES = (
    '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/></Types>'
)
WORKBOOK = '<?xml version="1.0"?><workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheets/></workbook>'


def _package(**parts) -> bytes:
    """A zip holding the named parts; `content_types` and `workbook` default to valid ones, None leaves one out."""
    parts = {"content_types": CONTENT_TYPES, "workbook": WORKBOOK, **parts}
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        if parts.pop("content_types") is not None:
            archive.writestr("[Content_Types].xml", CONTENT_TYPES if parts.get("ct") is None else parts["ct"])
        if parts["workbook"] is not None:
            archive.writestr("xl/workbook.xml", parts["workbook"])
        for name, content in parts.get("extra", {}).items():
            archive.writestr(name, content)
    return out.getvalue()


def test_a_minimal_but_genuine_workbook_package_is_xlsx():
    assert sniff_media_type(_package()) == XLSX_MEDIA_TYPE


@pytest.mark.parametrize(
    "data",
    [
        _package(workbook="this is not xml"),                                              # right names, garbage inside
        _package(workbook="<notaworkbook/>"),                                              # well-formed but not a workbook
        _package(ct="<Types><Default Extension='xml' ContentType='text/xml'/></Types>"),   # never declares the workbook part
        _package(ct=CONTENT_TYPES.replace("sheet.main+xml", "sheet.macroEnabled.main+xml")),  # an .xlsm
        _package(extra={"xl/vbaProject.bin": b"\x00macro"}),                              # carries a macro project
        _package(workbook='<!DOCTYPE w [<!ENTITY a "b">]><workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"/>'),
        _package(workbook=None),
        _package(content_types=None),
    ],
)
def test_a_zip_with_the_right_file_names_but_not_a_workbook_is_refused(data):
    assert sniff_media_type(data) is None
    with pytest.raises(ValueError, match="does not match"):
        validate_evidence_bytes(data, XLSX_MEDIA_TYPE)


def test_a_workbook_saved_by_openpyxl_is_still_accepted():
    validate_evidence_bytes(_xlsx(), XLSX_MEDIA_TYPE)


@pytest.mark.parametrize(
    "html",
    [
        b'<html><body><a href="data:text/html;base64,PHNjcmlwdD5hbGVydCgxKTwvc2NyaXB0Pg==">x</a><br></body></html>',
        b"<html><body><a href='data:text/html,<b>x</b>'>x</a><br></body></html>",
        b"<html><body><iframe-free src=data:text/html;base64,AAAA>x<br></body></html>",
        b'<html><body><a href="&#100;ata:text/html,x">x</a><br></body></html>',
        b'<html><body><form action = "javascript:x()"><br></form></body></html>',
    ],
)
def test_malformed_html_with_a_script_carrying_url_is_refused(html):
    with pytest.raises(ValueError, match="Active"):
        validate_evidence_bytes(html, "application/vnd.ms-excel")


def test_malformed_html_with_an_image_data_url_or_a_plain_link_is_accepted():
    validate_evidence_bytes(b'<html><body><img src="data:image/png;base64,AAAA"><a href="https://bank.example/stmt">x</a><br></body></html>', "application/vnd.ms-excel")
