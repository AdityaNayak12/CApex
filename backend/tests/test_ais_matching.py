"""AIS matching passes M001-M004/M009, variance codes and the run fingerprint (AIS M3)."""

from datetime import date
from decimal import Decimal

from app.ais import classify
from app.ais.matching import config_hash, load_config, reconcile

FY = {"fy_start": date(2025, 4, 1), "fy_end": date(2026, 3, 31)}


def _ais(row_id, key, value, *, category="RECEIPT_TDS", modified=None, on=date(2025, 9, 30), source_key=None):
    return {"row_id": row_id, "category": category, "key": key, "source_key": source_key, "txn_date": on, "quarter": None, "reported_value": value, "modified_value": modified}


def _book(line_id, key, amount, *, category="RECEIPT_TDS", on=date(2025, 9, 30), gst="0"):
    return {"journal_line_id": line_id, "category": category, "key": key, "posting_date": on, "amount": amount, "gst_amount": gst}


def _by_key(result):
    return {(m["category"], m["key"]): m for m in result["matches"]}


def test_config_defaults_are_versioned_data_and_overridable():
    config = load_config()
    assert config == {"version": "ais-config-v1", "rounding_tolerance": Decimal("10.00"), "cutoff_days": 15}
    assert load_config({"cutoff_days": 30})["cutoff_days"] == 30
    assert config_hash(config) != config_hash(load_config({"rounding_tolerance": "5"}))


def test_each_pass_and_its_code():
    ais = [
        _ais("a1", "exact", "100000"),
        _ais("a2", "round", "50004"),
        _ais("a3", "gst", "118000"),
        _ais("a4", "late", "30000"),
        _ais("a5", "missing", "75000"),
        _ais("a6", "partial", "90000"),
    ]
    books = [
        _book(1, "exact", "100000"),
        _book(2, "round", "50000"),
        _book(3, "gst", "100000", gst="18000"),
        _book(4, "late", "30000", on=date(2026, 4, 8)),  # booked next year, inside the 15-day window
        _book(5, "partial", "60000"),
        _book(6, "books_only", "40000"),
    ]
    result = reconcile(ais, books, config=load_config(), **FY)
    m = _by_key(result)
    assert (m[("RECEIPT_TDS", "exact")]["rule_id"], m[("RECEIPT_TDS", "exact")]["code"]) == ("AIS-M001", None)
    assert (m[("RECEIPT_TDS", "round")]["rule_id"], m[("RECEIPT_TDS", "round")]["code"]) == ("AIS-M002", "ROUNDING")
    assert (m[("RECEIPT_TDS", "gst")]["rule_id"], m[("RECEIPT_TDS", "gst")]["code"]) == ("AIS-M003", "GST_COMPONENT")
    late = m[("RECEIPT_TDS", "late")]
    assert (late["rule_id"], late["status"], late["code"], late["timing_adjustment"]) == ("AIS-M004", "review", "TIMING", Decimal("30000.00"))
    assert late["books_total"] == 0 and late["journal_line_ids"] == []  # next-year line explains, never counts
    assert m[("RECEIPT_TDS", "missing")]["code"] == "NOT_IN_BOOKS"
    assert m[("RECEIPT_TDS", "partial")]["code"] == "AMOUNT_DIFF"
    assert m[("RECEIPT_TDS", "books_only")]["code"] == "NOT_IN_AIS"

    exceptions = {(e["key"], e["code"]): e for e in result["exceptions"]}
    assert exceptions[("missing", "NOT_IN_BOOKS")]["amount"] == Decimal("75000.00")
    assert exceptions[("missing", "NOT_IN_BOOKS")]["owner"] == "client"
    assert exceptions[("partial", "AMOUNT_DIFF")]["amount"] == Decimal("30000.00")
    assert exceptions[("books_only", "NOT_IN_AIS")]["amount"] == Decimal("40000.00")
    assert exceptions[("round", "ROUNDING")]["owner"] == "manager"
    assert exceptions[("gst", "GST_COMPONENT")]["state"] == "resolved"
    assert ("exact", None) not in exceptions
    # Every difference gets exactly one code from the enum.
    assert all(e["code"] in classify.VARIANCE_CODES for e in result["exceptions"])
    assert len(result["exceptions"]) == len([g for g in result["matches"] if g["delta"] != 0])


def test_timing_before_year_end_and_tolerance_boundary():
    # Books 31 Mar, AIS reports it next year: books exceed AIS by the window's entries.
    result = reconcile([_ais("a1", "p", "20000")], [_book(1, "p", "20000"), _book(2, "p", "5000", on=date(2026, 3, 25))], config=load_config(), **FY)
    assert _by_key(result)[("RECEIPT_TDS", "p")]["code"] == "TIMING"
    # Just outside the rounding tolerance is not ROUNDING.
    result = reconcile([_ais("a1", "p", "1010.01")], [_book(1, "p", "1000")], config=load_config(), **FY)
    assert _by_key(result)[("RECEIPT_TDS", "p")]["code"] == "AMOUNT_DIFF"


def test_modified_value_wins_and_reported_value_is_kept():
    result = reconcile([_ais("a1", "p", "150000", modified="100000")], [_book(1, "p", "100000")], config=load_config(), **FY)
    match = _by_key(result)[("RECEIPT_TDS", "p")]
    assert (match["code"], match["ais_total"], match["ais_reported_total"]) == (None, Decimal("100000.00"), Decimal("150000.00"))


def test_unmapped_and_unresolved_rows_need_review():
    ais = [
        _ais("a1", None, "5000", source_key="TAN:MUMA12345B"),
        _ais("a2", None, "7000", source_key="TAN:MUMA12345B"),
        _ais("a3", "p", "900", category="UNMAPPED", source_key="SFT-099"),
    ]
    result = reconcile(ais, [], config=load_config(), **FY)
    review = sorted((e["category"], e["amount"], tuple(e["ais_row_ids"])) for e in result["exceptions"] if e["code"] == "NEEDS_REVIEW")
    assert review == [("RECEIPT_TDS", Decimal("12000.00"), ("a1", "a2")), ("UNMAPPED", Decimal("900.00"), ("a3",))]


def test_quarters_and_summary():
    ais = [_ais("a1", "p", "100", on=date(2025, 5, 1)), _ais("a2", "p", "200", on=date(2026, 2, 1))]
    books = [_book(1, "p", "100", on=date(2025, 5, 2)), _book(2, "p", "200", on=date(2026, 1, 20))]
    result = reconcile(ais, books, config=load_config(), **FY)
    assert _by_key(result)[("RECEIPT_TDS", "p")]["quarters"] == {"Q1": {"ais": Decimal("100.00"), "books": Decimal("100.00")}, "Q4": {"ais": Decimal("200.00"), "books": Decimal("200.00")}}
    assert result["summary"]["RECEIPT_TDS"] == {"groups": 1, "ais_total": Decimal("300.00"), "books_total": Decimal("300.00"), "matched_ais_value": Decimal("300.00"), "exceptions": 0}


def test_rerun_gives_identical_fingerprint_in_any_input_order():
    ais = [_ais("a1", "p", "100"), _ais("a2", "q", "250"), _ais("a3", None, "9", source_key="X")]
    books = [_book(1, "p", "100.00"), _book(2, "q", 240), _book(3, "r", "7")]
    first = reconcile(ais, books, config=load_config(), **FY)
    again = reconcile(list(reversed(ais)), list(reversed(books)), config=load_config(), **FY)
    assert first["fingerprint"] == again["fingerprint"]
    assert first["fingerprint"] != reconcile(ais, books, config=load_config({"rounding_tolerance": "20"}), **FY)["fingerprint"]


def test_inactive_ais_rows_never_count():
    inactive = {**_ais("a2", "p", "500"), "status": "Inactive"}
    result = reconcile([_ais("a1", "p", "100"), inactive], [_book(1, "p", "100")], config=load_config(), **FY)
    match = _by_key(result)[("RECEIPT_TDS", "p")]
    assert (match["code"], match["ais_row_ids"]) == (None, ["a1"])
