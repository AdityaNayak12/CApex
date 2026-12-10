import datetime as dt
import hashlib
import os

import pytest

from tally_connector import tally
from tally_connector.tally import (Company, CompanyNotLoadedError, TallyError, assert_read_only,
                                   build_ledger_request, list_companies, preflight, pull_ledger_vouchers,
                                   verify_company_loaded)
from tally_connector.tests import fake_tally as ft

FIX = ("Fix: open Tally, press F1 (Help) > Settings > Connectivity, set 'TallyPrime acts as' to Server or "
       "Both, port {port}, then restart Tally and open the company you want to export.")


def test_assert_read_only_blocks_writes():
    assert_read_only("<ENVELOPE><HEADER><TALLYREQUEST>Export</TALLYREQUEST></HEADER></ENVELOPE>")
    assert_read_only(b"<ENVELOPE><HEADER><TALLYREQUEST>EXPORT</TALLYREQUEST></HEADER></ENVELOPE>")
    for body in ("<ENVELOPE><HEADER><TALLYREQUEST>Import</TALLYREQUEST></HEADER></ENVELOPE>",
                 "<ENVELOPE><HEADER><TALLYREQUEST>Import Data</TALLYREQUEST></HEADER></ENVELOPE>",
                 "<ENVELOPE><HEADER/></ENVELOPE>",
                 '<ENVELOPE><TALLYREQUEST>Export</TALLYREQUEST><X ACTION="Delete"/></ENVELOPE>'):
        with pytest.raises(TallyError):
            assert_read_only(body)


def test_post_refuses_import_before_any_network(free_port):
    with pytest.raises(TallyError, match="non-Export|write request"):
        tally.post("127.0.0.1", free_port, "<TALLYREQUEST>Import</TALLYREQUEST>", 1)
    with pytest.raises(TallyError):
        tally.post_to_file("127.0.0.1", free_port, "<ENVELOPE/>", 1, "unused.xml")


def test_post_connection_refused_gives_exact_fix(free_port):
    with pytest.raises(TallyError) as info:
        tally.post("127.0.0.1", free_port, tally.company_collection_request(), 3)
    assert FIX.format(port=free_port) in str(info.value)


def test_post_returns_raw_bytes(fake_tally):
    raw = tally.post("127.0.0.1", fake_tally.port, tally.company_collection_request(), 10)
    assert raw == ft.DEFAULT_COMPANIES
    assert "<TALLYREQUEST>Export</TALLYREQUEST>" in fake_tally.bodies[0]


def test_tcp_open_and_banner(fake_tally, free_port):
    assert tally.tcp_open("127.0.0.1", fake_tally.port)
    assert not tally.tcp_open("127.0.0.1", free_port, timeout=1)
    assert "TallyPrime Server is Running" in tally.server_banner("127.0.0.1", fake_tally.port)
    assert tally.server_banner("127.0.0.1", free_port).startswith("unavailable")


def test_preflight_closed_port_has_exact_fix(make_cfg, free_port):
    result = preflight(make_cfg(free_port))
    assert result.reachable is False
    assert result.companies == []
    assert result.fix_hint == FIX.format(port=free_port)


def test_preflight_no_companies_hint(make_cfg, fake_tally):
    fake_tally.companies = ft.EMPTY_COMPANIES
    result = preflight(make_cfg(fake_tally.port))
    assert result.reachable is True
    assert "TallyPrime Server is Running" in result.banner
    assert result.companies == []
    assert result.fix_hint == "Open the company in Tally, then run check again."


def test_preflight_ok(make_cfg, fake_tally):
    result = preflight(make_cfg(fake_tally.port))
    assert result.reachable and result.fix_hint == ""
    assert [c.name for c in result.companies] == ["ABC & Sons Pvt Ltd", "Zed Traders"]


def test_list_companies_parses_name_guid_books_from(make_cfg, fake_tally):
    companies = list_companies(make_cfg(fake_tally.port))
    assert companies == [
        Company("ABC & Sons Pvt Ltd", "a64a1111-2222-3333-4444-555566667777", "20240401"),
        Company("Zed Traders", "b77b0000-aaaa-bbbb-cccc-ddddeeeeffff", "20230401"),
    ]


def test_list_companies_caps_timeout_so_pair_is_not_blocked(make_cfg, monkeypatch):
    seen = []
    monkeypatch.setattr(tally, "post", lambda host, port, body, timeout: seen.append(timeout) or b"<ENVELOPE/>")
    cfg = make_cfg(9000)
    cfg.tally_timeout_s = 300.0
    list_companies(cfg)
    assert seen == [tally.COMPANY_LIST_TIMEOUT_S]


def test_list_companies_ignores_cmpinfo_counts_and_control_refs():
    # CMPINFO's <COMPANY>0</COMPANY> must not become a company; &#4;/&#x1F; must not break parsing.
    raw = ft.COMPANY_REPLY_TEMPLATE.format(
        companies="<COMPANY><NAME>X&#x1F;Y</NAME><GUID>g1</GUID><BOOKSFROM>20250401</BOOKSFROM></COMPANY>"
    ).encode()
    assert tally.parse_companies(raw) == [Company("XY", "g1", "20250401")]


@pytest.mark.parametrize("codec", ["utf-16", "utf-16-le", "utf-16-be"])
def test_list_companies_parses_utf16_with_and_without_bom(make_cfg, fake_tally, codec):
    text = ft.COMPANY_REPLY_TEMPLATE.format(companies=ft.COMPANY_A + ft.COMPANY_B + "<!-- ₹ -->")
    fake_tally.companies = text.encode(codec)  # "utf-16" adds a BOM; -le/-be do not
    assert [c.name for c in list_companies(make_cfg(fake_tally.port))] == ["ABC & Sons Pvt Ltd", "Zed Traders"]


def test_parse_companies_xml_declaration_and_lineerror():
    decl = '<?xml version="1.0" encoding="UTF-16"?>' + ft.COMPANY_REPLY_TEMPLATE.format(companies=ft.COMPANY_B)
    assert [c.name for c in tally.parse_companies(decl.encode("utf-16"))] == ["Zed Traders"]
    with pytest.raises(TallyError, match="Could not find"):
        tally.parse_companies(b"<ENVELOPE><LINEERROR>Could not find Report</LINEERROR></ENVELOPE>")
    with pytest.raises(TallyError):
        tally.parse_companies(b"<<<not xml")


def test_verify_company_loaded_by_name_and_guid(make_cfg, fake_tally):
    cfg = make_cfg(fake_tally.port)
    assert verify_company_loaded(cfg, "Zed Traders").guid.startswith("b77b")
    assert verify_company_loaded(cfg, "A64A1111-2222-3333-4444-555566667777").name == "ABC & Sons Pvt Ltd"


def test_verify_company_loaded_wrong_company_raises(make_cfg, fake_tally):
    with pytest.raises(CompanyNotLoadedError, match="Other Co"):
        verify_company_loaded(make_cfg(fake_tally.port), "Other Co")
    assert issubclass(CompanyNotLoadedError, TallyError)
    with pytest.raises(CompanyNotLoadedError):
        verify_company_loaded(make_cfg(fake_tally.port), "")


def test_build_ledger_request_shape():
    body = build_ledger_request("A & B <Co>", dt.date(2025, 4, 1), dt.date(2026, 3, 31)).decode("utf-8")
    assert "<SVCURRENTCOMPANY>A &amp; B &lt;Co&gt;</SVCURRENTCOMPANY>" in body
    assert '<SVFROMDATE TYPE="Date">1-Apr-2025</SVFROMDATE>' in body
    assert '<SVTODATE TYPE="Date">31-Mar-2026</SVTODATE>' in body
    # Named line fields only: AllLedgerEntries.* made Tally build ~27 KB per voucher (issue #110).
    assert "AllLedgerEntries.*" not in body
    assert "AllLedgerEntries.LedgerName, AllLedgerEntries.Amount, AllLedgerEntries.IsDeemedPositive" in body
    assert_read_only(body)


def test_pull_streams_large_reply_to_file(make_cfg, fake_tally, tmp_path):
    payload = ft.voucher_xml(20000)  # about 20 MB
    assert len(payload) > 19 * 1024 * 1024
    fake_tally.ledger_reply = payload
    dest = tmp_path / "spool" / "pull.xml"
    result = pull_ledger_vouchers(make_cfg(fake_tally.port), Company("ABC & Sons Pvt Ltd"),
                                  dt.date(2025, 4, 1), dt.date(2026, 3, 31), str(dest))
    assert result.path == str(dest)
    assert result.bytes == len(payload) == os.path.getsize(dest)
    assert result.sha256 == hashlib.sha256(payload).hexdigest()
    assert result.voucher_count == 20000 and result.line_count == 20000
    assert dest.read_bytes() == payload
    assert not os.path.exists(str(dest) + ".part")
    sent = fake_tally.bodies[-1]
    assert "<SVCURRENTCOMPANY>ABC &amp; Sons Pvt Ltd</SVCURRENTCOMPANY>" in sent


@pytest.mark.parametrize("codec", ["utf-16", "utf-16-le"])
def test_pull_counts_vouchers_in_utf16(make_cfg, fake_tally, tmp_path, codec):
    payload = ft.voucher_xml(7, 10).decode("utf-8").encode(codec)
    fake_tally.ledger_reply = payload
    result = pull_ledger_vouchers(make_cfg(fake_tally.port), "Co", dt.date(2025, 4, 1), dt.date(2025, 4, 30),
                                  str(tmp_path / "u.xml"))
    assert result.voucher_count == 7 and result.line_count == 7
    assert result.sha256 == hashlib.sha256(payload).hexdigest()


def test_pull_failure_leaves_no_partial_file(make_cfg, free_port, tmp_path):
    dest = tmp_path / "x.xml"
    with pytest.raises(TallyError):
        pull_ledger_vouchers(make_cfg(free_port), "Co", dt.date(2025, 4, 1), dt.date(2025, 4, 30), str(dest))
    assert not dest.exists() and not os.path.exists(str(dest) + ".part")


# --- split_export ---

CMPINFO_HEAD = (b"<ENVELOPE><HEADER><VERSION>1</VERSION><STATUS>1</STATUS></HEADER><BODY>"
                b"<DESC><CMPINFO><LEDGER>0</LEDGER><VOUCHER>0</VOUCHER></CMPINFO></DESC><DATA><COLLECTION>"
                b'<LEDGER NAME="Cash"><PARENT>Cash-in-Hand</PARENT></LEDGER>')


def _vouchers(xml: bytes) -> list:
    import re
    return re.findall(rb"<VOUCHER .*?</VOUCHER>", xml, flags=re.S)


def _write(tmp_path, data: bytes) -> str:
    path = str(tmp_path / "pull.xml")
    with open(path, "wb") as handle:
        handle.write(data)
    return path


def test_split_export_keeps_small_exports_whole(tmp_path):
    path = _write(tmp_path, ft.voucher_xml(3))
    assert tally.split_export(path, 10 * 1024 * 1024) == []
    assert os.listdir(str(tmp_path)) == ["pull.xml"]


@pytest.mark.parametrize("chunk", [7, 1024 * 1024])
def test_split_export_repeats_masters_and_keeps_every_voucher_once(tmp_path, monkeypatch, chunk):
    monkeypatch.setattr(tally, "READ_CHUNK_BYTES", chunk)
    original = ft.voucher_xml(10).replace(ft.VOUCHER_HEAD, CMPINFO_HEAD)
    path = _write(tmp_path, original)
    parts = tally.split_export(path, tally._SUFFIX_RESERVE_BYTES + 4000)  # about three vouchers per part
    assert len(parts) == 4
    texts = [open(part, "rb").read() for part in parts]
    for text in texts:
        assert text.startswith(CMPINFO_HEAD) and text.endswith(ft.VOUCHER_TAIL)
        assert len(text) <= tally._SUFFIX_RESERVE_BYTES + 4000
    assert b"".join(v for text in texts for v in _vouchers(text)) == b"".join(_vouchers(original))


def test_split_export_writes_utf8_from_a_utf16_reply(tmp_path):
    original = '<?xml version="1.0" encoding="UTF-16"?>' + ft.voucher_xml(6).decode("utf-8").replace(
        "xxxx", "₹xxx", 1)
    path = _write(tmp_path, original.encode("utf-16"))
    parts = tally.split_export(path, tally._SUFFIX_RESERVE_BYTES + 3000)
    assert len(parts) > 1
    joined = [open(part, "rb").read().decode("utf-8") for part in parts]
    assert all(text.startswith("<ENVELOPE>") for text in joined)
    assert "₹" in joined[0]


def test_split_export_refuses_a_voucher_larger_than_a_part(tmp_path):
    path = _write(tmp_path, ft.voucher_xml(3, narration_bytes=8000))
    with pytest.raises(TallyError, match="One voucher is too large"):
        tally.split_export(path, tally._SUFFIX_RESERVE_BYTES + 4000)
    assert os.listdir(str(tmp_path)) == ["pull.xml"]
