from datetime import date
from decimal import Decimal

from app.audit.reconciliations import (
    ReconciliationKind,
    match_gst,
    match_payroll_challan,
    match_tds,
)
import pytest


def test_gst_matches_normalized_invoice_and_reports_rate_and_gstin_mismatches():
    result = match_gst(
        [
            {
                "row_id": "2b-1",
                "invoice_number": " INV-001 ",
                "invoice_date": "2025-05-01",
                "gstin": "27abcd1234e1z5",
                "taxable_amount": "1000",
                "tax_amount": "180",
                "tax_rate": "18",
            },
            {
                "row_id": "2b-2",
                "invoice_number": "INV-002",
                "invoice_date": "2025-05-02",
                "gstin": "27abcd1234e1z5",
                "taxable_amount": "500",
                "tax_amount": "90",
                "tax_rate": "18",
            },
        ],
        [
            {
                "row_id": "book-1",
                "invoice_number": "inv-001",
                "invoice_date": "2025-05-01",
                "gstin": "27ABCD1234E1Z6",
                "taxable_amount": "1000",
                "tax_amount": "180",
                "tax_rate": "12",
            }
        ],
        kind=ReconciliationKind.GST_2B_PURCHASES,
    )

    assert not result.matches
    assert {item.code for item in result.exceptions} >= {"GSTIN_MISMATCH", "RATE_MISMATCH"}
    assert result.source_total == Decimal("1180") + Decimal("590")
    assert result.source_total == result.matched_total + result.exception_total
    assert all(item.source_row_ids and item.rule_explanation for item in result.exceptions)


def test_gst_missing_duplicate_and_tolerance_are_deterministic():
    result = match_gst(
        [
            {"row_id": "source-1", "invoice_number": "A", "invoice_date": "2025-05-01", "amount": "100"},
            {"row_id": "source-2", "invoice_number": "B", "invoice_date": "2025-05-01", "amount": "200"},
        ],
        [
            {"row_id": "book-1", "invoice_number": "A", "invoice_date": "2025-05-02", "amount": "100.50"},
            {"row_id": "book-2", "invoice_number": "A", "invoice_date": "2025-05-02", "amount": "100.50"},
        ],
        amount_tolerance=Decimal("1"),
        date_tolerance_days=2,
    )

    assert [item.code for item in result.exceptions if item.code != "EXTRA_BOOK_ROW"] == ["DUPLICATE", "MISSING"]
    assert not result.matches
    assert result.source_total == result.matched_total + result.exception_total


def test_gst_compares_selected_total_amount_even_when_invoice_identity_matches():
    result = match_gst(
        [{"row_id": "source-1", "invoice_number": "INV-1", "amount": "100"}],
        [{"row_id": "book-1", "invoice_number": "INV-1", "amount": "1000"}],
    )

    assert any(item.code == "AMOUNT_MISMATCH" for item in result.exceptions)
    assert result.status == "exceptions"


def test_identifier_miss_can_use_explicit_amount_and_date_tolerance():
    result = match_gst(
        [{"row_id": "source-1", "invoice_number": "INV-1", "invoice_date": "2025-05-01", "amount": "100"}],
        [{"row_id": "book-1", "invoice_number": "INV-OTHER", "invoice_date": "2025-05-02", "amount": "100.50"}],
        amount_tolerance=Decimal("1"),
        date_tolerance_days=2,
    )

    assert len(result.matches) == 1
    assert not result.exceptions


def test_consumed_identifier_does_not_fallback_to_unrelated_target():
    result = match_gst(
        [
            {"row_id": "source-1", "invoice_number": "A", "invoice_date": "2025-05-01", "amount": "100"},
            {"row_id": "source-2", "invoice_number": "A", "invoice_date": "2025-05-01", "amount": "100"},
        ],
        [
            {"row_id": "book-a", "invoice_number": "A", "invoice_date": "2025-05-01", "amount": "100"},
            {"row_id": "book-b", "invoice_number": "B", "invoice_date": "2025-05-01", "amount": "100"},
        ],
    )

    assert len(result.matches) == 1
    assert any(item.code == "MISSING" and item.source_row_ids == ("source-2",) for item in result.exceptions)
    extra = next(item for item in result.exceptions if item.code == "EXTRA_BOOK_ROW")
    assert extra.source_row_ids == ()
    assert extra.book_row_ids == ("book-b",)


def test_exact_identifier_still_reports_invoice_date_mismatch():
    result = match_gst(
        [{"row_id": "source-1", "invoice_number": "INV-1", "invoice_date": "2025-05-01", "amount": "100"}],
        [{"row_id": "book-1", "invoice_number": "INV-1", "invoice_date": "2025-06-01", "amount": "100"}],
    )

    assert any(item.code == "DATE_MISMATCH" for item in result.exceptions)


def test_matcher_carries_book_journal_line_lineage():
    result = match_gst(
        [{"row_id": "source-1", "invoice_number": "INV-1", "amount": "100"}],
        [{"row_id": "book-1", "invoice_number": "INV-1", "amount": "100", "journal_line_id": 17}],
    )

    assert result.matches[0].journal_line_id == 17


def test_unconsumed_book_rows_are_exceptions_without_breaking_conservation():
    result = match_gst(
        [{"row_id": "source-1", "invoice_number": "INV-1", "amount": "100"}],
        [
            {"row_id": "book-1", "invoice_number": "INV-1", "amount": "100"},
            {"row_id": "book-extra", "invoice_number": "INV-EXTRA", "amount": "200"},
        ],
    )

    assert any(item.code == "EXTRA_BOOK_ROW" for item in result.exceptions)
    assert result.status == "exceptions"
    assert result.source_total == result.matched_total + result.exception_total


def test_malformed_numeric_input_is_rejected():
    with pytest.raises(ValueError, match="Invalid numeric value"):
        match_gst([{"row_id": "source-1", "invoice_number": "INV-1", "amount": "not-a-number"}], [])
    with pytest.raises(ValueError, match="Invalid numeric value"):
        match_gst([{"row_id": "source-1", "invoice_number": "INV-1", "amount": "NaN"}], [])
    with pytest.raises(ValueError, match="Invalid numeric value"):
        match_gst(
            [{"row_id": "source-1", "invoice_number": "INV-1", "amount": "100"}],
            [{"row_id": "book-extra", "invoice_number": "INV-X", "amount": "not-a-number"}],
        )


def test_tds_checks_pan_section_rate_timing_and_payable():
    result = match_tds(
        [{"row_id": "26as-1", "pan": "abcde1234f", "section": "194C", "tds_amount": "100", "tds_rate": "5", "deduction_date": "2025-05-01"}],
        [{"row_id": "book-1", "pan": "ABCDE1234G", "section": "194J", "tds_amount": "90", "tds_rate": "10", "deduction_date": "2025-05-10"}],
        timing_tolerance_days=2,
    )

    assert {item.code for item in result.exceptions} == {"PAN_MISMATCH", "SECTION_MISMATCH", "RATE_MISMATCH", "TIMING_MISMATCH", "PAYABLE_MISMATCH"}
    assert result.source_total == result.matched_total + result.exception_total


def test_payroll_checks_employee_base_period_payment_and_late_challan():
    result = match_payroll_challan(
        [{"row_id": "payroll-1", "employee_id": "E-1", "period": "2025-05", "base": "10000", "liability": "1200"}],
        [{"row_id": "challan-1", "employee_id": "E-2", "period": "2025-06", "base": "9000", "payment": "1100", "payment_date": "2025-07-01", "due_date": "2025-06-15"}],
    )

    assert {item.code for item in result.exceptions} == {"EMPLOYEE_MISMATCH", "BASE_MISMATCH", "PERIOD_MISMATCH", "LIABILITY_MISMATCH", "LATE_PAYMENT"}
    assert result.source_total == result.matched_total + result.exception_total

def test_gst_three_way_reconciliation_gstr1_gstr3b_gstr2b():
    # Simulate a three-way recon by combining a couple of pairwise matches
    gstr1 = [{"row_id": "r1", "invoice_number": "INV-100", "amount": "5000", "itc": "ELIGIBLE"}]
    gstr2b = [{"row_id": "r2b", "invoice_number": "INV-100", "amount": "5000", "itc": "INELIGIBLE"}]
    gstr3b = [{"row_id": "r3b", "invoice_number": "INV-100", "amount": "5000", "itc": "ELIGIBLE"}]
    
    # GSTR-1 vs GSTR-3B
    res1 = match_gst(gstr1, gstr3b)
    assert not res1.exceptions
    assert len(res1.matches) == 1

    # GSTR-2B vs GSTR-3B
    res2 = match_gst(gstr2b, gstr3b)
    assert len(res2.exceptions) == 1
    assert res2.exceptions[0].code == "ITC_MISMATCH"


def test_gst_itc_eligibility_flagging():
    result = match_gst(
        [{"row_id": "s1", "invoice_number": "INV-200", "amount": "1000", "itc": "ELIGIBLE"}],
        [{"row_id": "b1", "invoice_number": "INV-200", "amount": "1000", "itc": "INELIGIBLE"}],
    )
    assert result.exceptions
    assert any(e.code == "ITC_MISMATCH" for e in result.exceptions)


def test_gst_einvoice_irn_validation():
    # Valid IRN is 64 hex chars
    valid_irn = "a" * 64
    invalid_irn = "short-irn"
    
    # Test valid IRN on both sides
    res_valid = match_gst(
        [{"row_id": "s1", "invoice_number": "INV-300", "amount": "1000", "irn": valid_irn}],
        [{"row_id": "b1", "invoice_number": "INV-300", "amount": "1000", "irn": valid_irn}],
    )
    assert not res_valid.exceptions

    # Test missing IRN on one side
    res_missing = match_gst(
        [{"row_id": "s1", "invoice_number": "INV-300", "amount": "1000", "irn": valid_irn}],
        [{"row_id": "b1", "invoice_number": "INV-300", "amount": "1000"}],
    )
    assert any(e.code == "IRN_MISSING" for e in res_missing.exceptions)

    # Test invalid IRN
    res_invalid = match_gst(
        [{"row_id": "s1", "invoice_number": "INV-300", "amount": "1000", "irn": invalid_irn}],
        [{"row_id": "b1", "invoice_number": "INV-300", "amount": "1000"}],
    )
    assert any(e.code == "IRN_INVALID" for e in res_invalid.exceptions)


def test_gst_rounding_tolerance():
    """
    Test GST reconciliation with sub-rupee rounding differences.
    Values within tolerance should match, values outside should raise an exception.
    """
    result = match_gst(
        [
            # Within 1.00 tolerance (diff is 0.50)
            {"row_id": "src-1", "invoice_number": "INV-1", "invoice_date": "2025-05-01", "amount": "100.00"},
            # Outside 1.00 tolerance (diff is 1.50)
            {"row_id": "src-2", "invoice_number": "INV-2", "invoice_date": "2025-05-01", "amount": "200.00"},
        ],
        [
            {"row_id": "book-1", "invoice_number": "INV-1", "invoice_date": "2025-05-01", "amount": "100.50"},
            {"row_id": "book-2", "invoice_number": "INV-2", "invoice_date": "2025-05-01", "amount": "201.50"},
        ],
        amount_tolerance=Decimal("1.00")
    )

    # 1st pair matches perfectly despite diff 0.50 <= 1.00
    assert len(result.matches) == 1
    assert result.matches[0].source_row_ids == ("src-1",)
    assert result.matches[0].book_row_ids == ("book-1",)

    # 2nd pair fails because diff 1.50 > 1.00
    exception_codes = [exc.code for exc in result.exceptions]
    assert "AMOUNT_MISMATCH" in exception_codes
    assert any(exc.code == "AMOUNT_MISMATCH" and exc.source_row_ids == ("src-2",) for exc in result.exceptions)


def test_tds_rounding_tolerance():
    """
    Test TDS reconciliation with sub-rupee rounding differences.
    Values within tolerance should match, values outside should raise an exception.
    """
    result = match_tds(
        [
            # Within 0.50 tolerance (diff is 0.25)
            {"row_id": "src-1", "pan": "ABCDE1234F", "section": "194C", "tds_amount": "100.00", "deduction_date": "2025-05-01"},
            # Outside 0.50 tolerance (diff is 0.75)
            {"row_id": "src-2", "pan": "FGHIJ5678K", "section": "194J", "tds_amount": "200.00", "deduction_date": "2025-05-01"},
        ],
        [
            {"row_id": "book-1", "pan": "ABCDE1234F", "section": "194C", "tds_amount": "100.25", "deduction_date": "2025-05-01"},
            {"row_id": "book-2", "pan": "FGHIJ5678K", "section": "194J", "tds_amount": "200.75", "deduction_date": "2025-05-01"},
        ],
        amount_tolerance=Decimal("0.50")
    )

    # 1st pair matches
    assert len(result.matches) == 1
    assert result.matches[0].source_row_ids == ("src-1",)

    # 2nd pair fails
    assert any(exc.code == "PAYABLE_MISMATCH" and exc.source_row_ids == ("src-2",) for exc in result.exceptions)
