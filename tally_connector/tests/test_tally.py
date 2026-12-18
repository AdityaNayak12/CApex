import datetime as dt

import pytest

from tally_connector import tally
from tally_connector.tally import (Company, CompanyNotLoadedError, TallyError, assert_read_only,
                                   build_ledger_request, list_companies, preflight, verify_company_loaded)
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


def test_post_to_file_streams_large_reply(make_cfg, fake_tally, tmp_path):
    payload = ft.voucher_xml(20000)  # about 20 MB
    fake_tally.ledger_reply = payload
    dest = str(tmp_path / "pull.xml")
    tally.post_to_file("127.0.0.1", fake_tally.port, build_ledger_request("Co", dt.date(2025, 4, 1),
                       dt.date(2026, 3, 31)), 30.0, dest)
    assert open(dest, "rb").read() == payload


# --- year sync requests and replies ---

FY = (dt.date(2025, 4, 1), dt.date(2026, 3, 31))


def test_year_requests_are_read_only_and_scoped_to_the_year():
    for body in (tally.masters_request("A & B", *FY), tally.census_request("A & B", *FY),
                 tally.chunk_request("A & B", *FY, 10, 20)):
        text = body.decode("utf-8")
        assert_read_only(text)
        assert "<SVCURRENTCOMPANY>A &amp; B</SVCURRENTCOMPANY>" in text
        assert '<SVFROMDATE TYPE="Date">1-Apr-2025</SVFROMDATE>' in text
        assert '<SVTODATE TYPE="Date">31-Mar-2026</SVTODATE>' in text
    for body in (tally.canary_request("Co"), tally.identity_request("Co")):
        assert "SVFROMDATE" not in body.decode("utf-8")


def test_chunk_request_filters_on_alterid_only():
    text = tally.chunk_request("Co", *FY, 10, 20).decode("utf-8")
    assert '<FILTER>TCChunkF0, TCChunkF1</FILTER>' in text
    assert '<SYSTEM TYPE="Formulae" NAME="TCChunkF0">$AlterID &gt; 10</SYSTEM>' in text
    assert '<SYSTEM TYPE="Formulae" NAME="TCChunkF1">$AlterID &lt;= 20</SYSTEM>' in text
    assert "$Date" not in text  # date filters are wrong on real Tally (probe 0.6.1)
    assert "AllLedgerEntries.*" not in text


def test_identity_never_fetches_books_from():
    # The server reads a COMPANY's BOOKSFROM as the year start; the masters part must not carry one.
    text = tally.masters_request("Co", *FY).decode("utf-8")
    assert "BooksFrom" not in text and "StartingFrom" not in text
    assert "AltVchID" in text and "$Name = ##SVCurrentCompany" in text


def test_plan_chunks_covers_every_alterid_once():
    plan = tally.plan_chunks([9, 3, 4, 20, 7], 2)
    assert plan == [(0, 4, [3, 4]), (4, 9, [7, 9]), (9, 20, [20])]
    assert tally.plan_chunks([], 2) == []


CENSUS = (b"<ENVELOPE><BODY><DESC><CMPINFO><VOUCHER>0</VOUCHER></CMPINFO></DESC><DATA><COLLECTION>"
          b'<VOUCHER REMOTEID="g1"><GUID>g1</GUID><ALTERID> 5</ALTERID><DATE TYPE="Date">20250401</DATE></VOUCHER>'
          b'<VOUCHER><DATE TYPE="Date">20260331</DATE><ALTERID>9</ALTERID>'
          b"<ALLLEDGERENTRIES.LIST><LEDGERNAME>Cash</LEDGERNAME></ALLLEDGERENTRIES.LIST></VOUCHER>"
          b"</COLLECTION></DATA></BODY></ENVELOPE>")


@pytest.mark.parametrize("codec,chunk", [("utf-8", 7), ("utf-16", 7), ("utf-8", 1 << 20)])
def test_census_and_chunk_scans_stream_any_codec(tmp_path, monkeypatch, codec, chunk):
    monkeypatch.setattr(tally, "READ_CHUNK_BYTES", chunk)
    path = tmp_path / "r.xml"
    path.write_bytes(CENSUS.decode("utf-8").encode(codec))
    refs = tally.read_census(str(path))
    assert [(r.alter_id, r.date, r.guid) for r in refs] == [(5, "20250401", "g1"), (9, "20260331", "")]
    assert tally.scan_chunk(str(path)) == ([5, 9], 1)


def test_voucher_without_alterid_is_an_error(tmp_path):
    path = tmp_path / "r.xml"
    path.write_bytes(CENSUS.replace(b"<ALTERID> 5</ALTERID>", b""))
    with pytest.raises(TallyError, match="without an AlterID"):
        tally.read_census(str(path))


def test_parse_identity_reads_altvchid():
    raw = (b"<ENVELOPE><BODY><DATA><COLLECTION><COMPANY NAME=\"Co\"><GUID>g-1</GUID><ALTVCHID TYPE=\"Number\"> 148468"
           b"</ALTVCHID></COMPANY></COLLECTION></DATA></BODY></ENVELOPE>")
    found = tally.parse_identity(raw)
    assert (found.name, found.guid, found.alt_vch_id) == ("Co", "g-1", 148468)
    with pytest.raises(TallyError, match="2 companies"):
        tally.parse_identity(raw.replace(b"</COLLECTION>", b"<COMPANY NAME=\"X\"><GUID>g-2</GUID></COMPANY></COLLECTION>"))
