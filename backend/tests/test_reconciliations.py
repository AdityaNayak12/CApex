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


def test_identifier_miss_falls_back_to_amount_at_any_date_in_the_year():
    result = match_gst(
        [{"row_id": "source-1", "invoice_number": "INV-1", "invoice_date": "2025-05-01", "amount": "100"}],
        [{"row_id": "book-1", "invoice_number": "INV-OTHER", "invoice_date": "2026-02-20", "amount": "100.50"}],
        amount_tolerance=Decimal("1"),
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


def test_exact_identifier_matches_whatever_the_invoice_dates():
    result = match_gst(
        [{"row_id": "source-1", "invoice_number": "INV-1", "invoice_date": "2025-05-01", "amount": "100"}],
        [{"row_id": "book-1", "invoice_number": "INV-1", "invoice_date": "2025-06-01", "amount": "100"}],
    )

    assert len(result.matches) == 1
    assert not result.exceptions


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


def test_tds_checks_pan_section_rate_and_payable_but_not_timing():
    result = match_tds(
        [{"row_id": "26as-1", "pan": "abcde1234f", "section": "194C", "tds_amount": "100", "tds_rate": "5", "deduction_date": "2025-05-01"}],
        [{"row_id": "book-1", "pan": "ABCDE1234G", "section": "194J", "tds_amount": "90", "tds_rate": "10", "deduction_date": "2025-05-10"}],
    )

    assert {item.code for item in result.exceptions} == {"PAN_MISMATCH", "SECTION_MISMATCH", "RATE_MISMATCH", "PAYABLE_MISMATCH"}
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


S1, S2 = "09AAACS1111A1Z5", "27AAACT2222B1Z6"


def _row(row_id, gstin, number, amount):
    return {"row_id": row_id, "gstin": gstin, "invoice_number": number, "amount": amount}


def _pairs(result):
    return {match.source_row_ids[0]: match.book_row_ids[0] for match in result.matches}


def test_the_same_number_from_another_supplier_is_not_paired():
    result = match_gst([_row("s1", S1, "12", "100"), _row("s2", S2, "12", "900")], [_row("b2", S2, "12", "900")])
    assert _pairs(result) == {"s2": "b2"}
    assert [(item.code, item.source_row_ids) for item in result.exceptions] == [("MISSING", ("s1",))]


def test_leading_zeros_do_not_matter_for_one_supplier_and_an_exact_number_comes_first():
    result = match_gst([_row("s1", S1, "001", "100"), _row("s2", S1, "1", "200")], [_row("b1", S1, "1", "200"), _row("b2", S2, "1", "100")])
    assert _pairs(result) == {"s2": "b1"}
    result = match_gst([_row("s1", S1, "INV/001", "100")], [_row("b1", S1, "INV/1", "100")])
    assert _pairs(result) == {"s1": "b1"}


def _named(row_id, gstin, name, number, amount):
    return {**_row(row_id, gstin, number, amount), "supplier_name" if gstin else "supplier": name}


def _codes(result):
    return {(item.code, item.source_row_ids, item.book_row_ids) for item in result.exceptions}


def test_a_short_invoice_number_does_not_pair_a_supplier_with_rows_that_have_no_gstin():
    # One supplier's invoice 12 is not every other supplier's invoice 12.
    result = match_gst(
        [_named("s1", S1, "Alpha Mills", "12", "1180")],
        [_named("b1", "", "", "12", "40000"), _named("b2", "", "Beta Carriers", "12", "70000")],
    )
    assert _codes(result) == {("MISSING", ("s1",), ()), ("EXTRA_BOOK_ROW", (), ("b1",)), ("EXTRA_BOOK_ROW", (), ("b2",))}


def test_without_a_gstin_the_name_comes_first_then_the_number_then_the_amount():
    result = match_gst(
        [_named("amount", S1, "Third Party", "77", "500"), _named("number", S2, "Second Party", "12", "500"), _named("name", S1, "First Party Pvt. Ltd.", "12", "500")],
        [_named("b1", "", "Someone Else", "99", "500"), _named("b2", "", "", "12", "500"), _named("b3", "", "M/s First Party Private Limited", "12", "500")],
    )
    assert _pairs(result) == {"name": "b3", "number": "b2", "amount": "b1"} and not result.exceptions
    # Only the pair that rests on the amount carries a note, and the note names both sides.
    notes = {match.source_row_ids[0]: match.comparison.get("note") for match in result.matches}
    assert notes["name"] is None and notes["number"] is None
    assert all(text in notes["amount"] for text in ("Third Party", "77", "Someone Else", "99"))


def test_a_named_row_without_a_gstin_still_shows_its_difference():
    result = match_gst([_named("s1", S1, "Gamma Tools", "87", "1180")], [_named("b1", "", "GAMMA TOOLS", "87", "1080")])
    assert _codes(result) == {("AMOUNT_MISMATCH", ("s1",), ("b1",))}


def test_a_row_with_the_same_gstin_is_taken_before_one_without():
    result = match_gst([_named("s1", S1, "First Party", "12", "500")], [_named("b1", "", "First Party", "12", "500"), _named("b2", S1, "First Party", "12", "500")])
    assert _pairs(result) == {"s1": "b2"} and "note" not in result.matches[0].comparison


@pytest.mark.parametrize(("source", "book"), [
    (["500"], ["500", "500"]),
    (["500", "500"], ["500"]),
    (["0"], ["0"]),
])
def test_an_amount_that_is_not_the_only_one_left_pairs_nothing(source, book):
    result = match_gst(
        [_named(f"s{i}", S1, "Supplier", f"A{i}", amount) for i, amount in enumerate(source)],
        [_named(f"b{i}", "", "Other", f"B{i}", amount) for i, amount in enumerate(book)],
    )
    assert not result.matches and {item.code for item in result.exceptions} == {"MISSING", "EXTRA_BOOK_ROW"}


def test_an_amount_alone_does_not_pair_when_the_tax_differs():
    source = {**_named("s1", S1, "Supplier", "A1", "1180"), "taxable_amount": "1000", "tax_amount": "180"}
    book = {**_named("b1", "", "Other", "B1", "1180"), "taxable_amount": "1123.81", "tax_amount": "56.19"}
    assert not match_gst([source], [book]).matches


def test_an_amount_alone_leaves_a_row_that_has_another_gstin():
    result = match_gst([_row("s1", S1, "A1", "500")], [_row("b1", S2, "B1", "500")])
    assert not result.matches


def _taxed(row_id, gstin, number, taxable, tax, total=None, **more):
    return {**_row(row_id, gstin, number, total or str(Decimal(taxable) + Decimal(tax))), "taxable_amount": taxable, "tax_amount": tax, **more}


@pytest.mark.parametrize(("book", "codes"), [
    (_taxed("b1", S1, "7", "15000", "2790"), ["TAX_MISMATCH"]),
    (_taxed("b1", S1, "7", "15500", "2700"), ["TAXABLE_MISMATCH"]),
    (_taxed("b1", S1, "7", "15500", "2790"), ["TAX_MISMATCH", "TAXABLE_MISMATCH"]),  # the total is wrong too, but adds no third line
    (_taxed("b1", S1, "7", "15000", "2700", "17900"), ["AMOUNT_MISMATCH"]),
    ({**_row("b1", S1, "7", "17900"), "taxable_amount": "15000"}, ["AMOUNT_MISMATCH"]),  # no tax in the books: the total still compares
])
def test_tax_and_taxable_value_are_separate_differences_and_the_total_only_without_them(book, codes):
    result = match_gst([_taxed("s1", S1, "7", "15000", "2700")], [book])
    assert [(item.code, item.source_row_ids, item.book_row_ids) for item in result.exceptions] == [(code, ("s1",), ("b1",)) for code in codes]
    # The invoice's amount is on its first line only, so two lines do not count it twice.
    assert [item.source_amount for item in result.exceptions] == [Decimal("17700"), Decimal("0")][:len(codes)]
    assert result.exception_total == result.source_total == Decimal("17700")


def test_an_invoice_value_that_includes_the_reverse_charge_tax_is_not_a_difference():
    result = match_gst([_taxed("s1", S1, "9", "4050", "202.50", "4252.50", reverse_charge="Yes")], [_taxed("b1", S1, "9", "4050", "202.50", "4050", reverse_charge="YES")])
    assert len(result.matches) == 1 and not result.exceptions
    assert result.matches[0].amount_difference == Decimal("202.50")


def test_a_reverse_charge_invoice_compares_the_tax_only_where_the_books_give_it():
    source = [_taxed("s1", S1, "9", "4050", "202.50", "4252.50", reverse_charge="Yes")]
    without_tax = {**_row("b1", S1, "9", "4100"), "taxable_amount": "4100"}
    assert [item.code for item in match_gst(source, [without_tax]).exceptions] == ["TAXABLE_MISMATCH"]
    assert [item.code for item in match_gst(source, [_taxed("b1", S1, "9", "4100", "205", "4100", reverse_charge="YES")]).exceptions] == ["TAX_MISMATCH", "TAXABLE_MISMATCH"]


def test_books_in_whole_rupees_are_allowed_their_own_rounding_only():
    rounding = {"taxable_amount": "0.5", "tax_amount": "1"}
    source = [_taxed("s1", S1, "1", "7560.57", "1360.90")]
    assert match_gst(source, [_taxed("b1", S1, "1", "7561", "1360", rounding=rounding)]).matches
    assert _codes(match_gst(source, [_taxed("b1", S1, "1", "7561", "1359", rounding=rounding)])) == {("TAX_MISMATCH", ("s1",), ("b1",))}
    # Each figure has its own allowance: 1 on the tax does not excuse 1 on the taxable value.
    assert _codes(match_gst(source, [_taxed("b1", S1, "1", "7562", "1360", rounding=rounding)])) == {("TAXABLE_MISMATCH", ("s1",), ("b1",))}


def test_the_same_supplier_and_amounts_pair_although_another_supplier_uses_the_number():
    books = [_taxed("b1", S1, "AP/26-27/16", "1350", "243"), _taxed("b2", S2, "16", "900", "162")]
    result = match_gst([_taxed("s1", S1, "16", "1350", "243"), _taxed("s2", S2, "16", "900", "162")], books)
    assert _pairs(result) == {"s1": "b1", "s2": "b2"} and not result.exceptions
    # A credit note is not the invoice of the same amount.
    assert not match_gst([_taxed("s1", S1, "16", "1350", "243", document_type="Credit Note")], [*books[1:], {**books[0], "document_type": "Invoice"}]).matches


def test_reverse_charge_purchases_without_a_gstin_are_one_exception_on_a_gstr2b():
    books = [_taxed(f"b{i}", "", f"X{i}", "100", "5", "100", reverse_charge="YES") for i in range(3)]
    books += [_taxed("b8", "", "X8", "100", "5", reverse_charge="NO"), _taxed("b9", S1, "X9", "100", "5", "100", reverse_charge="YES")]
    result = match_gst([], books)
    assert _codes(result) == {("NOT_IN_GSTR2B", (), ("b0", "b1", "b2")), ("EXTRA_BOOK_ROW", (), ("b8",)), ("EXTRA_BOOK_ROW", (), ("b9",))}
    # A 2B that does list the purchase still pairs with it.
    assert _pairs(match_gst([_taxed("s1", S1, "X1", "100", "5", "100", reverse_charge="Yes")], books[:3])) == {"s1": "b1"}
