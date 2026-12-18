import copy
import hashlib
import json
from datetime import date
from decimal import Decimal

import pytest

from app.ingestion.source_common import AdapterValidationError
from app.tds import rulepack
from app.tds.challan import parse_challans
from app.tds.engine import compute, deductee_class

PACK = rulepack.pack_for_date(date(2025, 6, 1))
AS_OF = date(2026, 3, 31)

EXPENSE, TDS, BANK, VENDOR = 1, 2, 3, 4


def _accounts(vendor_details=None, expense_nature="Payment to Contractors"):
    return [
        {"id": EXPENSE, "name": "Contract Labour", "tax_details": {"nature_of_payment": expense_nature}},
        {"id": TDS, "name": "TDS Payable 194C", "tax_details": {"tax_type": "TDS", "nature_of_payment": "Payment to Contractors"}},
        {"id": BANK, "name": "HDFC Bank", "is_cash_bank": True, "tax_details": {}},
        {"id": VENDOR, "name": "Acme Builders", "is_party_group": True, "tax_details": {"pan": "AAACA1234A", "deductee_type": "Company - Resident", **(vendor_details or {})}},
    ]


_line_ids = iter(range(1000, 9999))


def _bill(entry_id, on, amount, tds=None):
    lines = [{"id": next(_line_ids), "ledger_account_id": EXPENSE, "amount": Decimal(amount)}]
    if tds is not None:
        lines.append({"id": next(_line_ids), "ledger_account_id": TDS, "amount": -Decimal(tds)})
    lines.append({"id": next(_line_ids), "ledger_account_id": VENDOR, "amount": -(Decimal(amount) - Decimal(tds or 0))})
    return {"id": entry_id, "posting_date": on, "source_document_id": f"PUR-{entry_id}", "lines": lines}


def _challan(on, amount, serial="00001", section="94C"):
    return {"cin": f"0510308{on.strftime('%d%m%Y')}{serial}", "deposit_date": on, "section_code": section, "tax_amount": Decimal(amount)}


def _codes(result):
    return sorted(e["code"] for e in result["exceptions"])


def test_shipped_pack_loads_and_is_marked_unsigned():
    assert PACK.version == "2025-26.2"
    assert PACK.signed_off is False
    assert PACK.nature_for_tally_name("  payment TO contractors ") == "CONTRACT_WORK"
    with pytest.raises(rulepack.RulePackError):
        rulepack.pack_for_date(date(2030, 1, 1))


def test_pack_rejects_unknown_mechanisms_and_bad_rates():
    data = copy.deepcopy(PACK.data)
    data["natures"]["CONTRACT_WORK"]["threshold"]["kind"] = "eval"
    with pytest.raises(rulepack.RulePackError, match="not a registered mechanism"):
        rulepack.validate(data, "x")
    data = copy.deepcopy(PACK.data)
    data["natures"]["CONTRACT_WORK"]["rates"] = {"individual_huf": "1"}
    with pytest.raises(rulepack.RulePackError, match="include 'other'"):
        rulepack.validate(data, "x")


def test_pack_hash_is_the_file_hash():
    path = rulepack.PACK_DIR / "itax1961_fy2025-26.json"
    assert PACK.sha256 == hashlib.sha256(path.read_bytes()).hexdigest()
    json.loads(path.read_text())


def test_due_dates_and_month_counting():
    assert PACK.deposit_due_date(date(2025, 6, 15)) == date(2025, 7, 7)
    assert PACK.deposit_due_date(date(2025, 12, 31)) == date(2026, 1, 7)
    assert PACK.deposit_due_date(date(2026, 3, 10)) == date(2026, 4, 30)
    assert PACK.months(date(2025, 6, 15), date(2025, 7, 8)) == 2
    assert PACK.months(date(2025, 6, 15), date(2025, 6, 15)) == 0


def test_deductee_classes():
    assert deductee_class({"deductee_type": "Individual/HUF - Resident"}) == "individual_huf"
    assert deductee_class({"deductee_type": "Company - Resident"}) == "company"
    assert deductee_class({"deductee_type": "Partnership Firm"}) == "other"
    assert deductee_class({"deductee_type": "Company - Non Resident"}) is None


def test_fully_compliant_contractor_has_no_exceptions():
    entries = [_bill(1, date(2025, 5, 10), "50000", "1000")]
    result = compute(PACK, _accounts(), entries, {}, [_challan(date(2025, 6, 5), "1000")], as_of=AS_OF)
    assert result["exceptions"] == []
    row = result["liabilities"][0]
    assert (row["section"], row["rate"], row["tds_required"], row["tds_deducted"]) == ("194C", Decimal("2"), Decimal("1000"), Decimal("1000"))
    assert result["summary"]["deposit_match_rate"] == 1.0


def test_below_threshold_is_not_liable():
    entries = [_bill(1, date(2025, 5, 10), "20000"), _bill(2, date(2025, 8, 10), "20000")]
    result = compute(PACK, _accounts(), entries, {}, [], as_of=AS_OF)
    assert result["exceptions"] == []
    assert result["liabilities"][0]["tds_required"] == 0


def test_aggregate_crossing_makes_earlier_bills_liable_and_not_deducted():
    entries = [_bill(i, date(2025, m, 10), "25000") for i, m in enumerate((4, 5, 6, 7, 8), 1)]
    result = compute(PACK, _accounts(), entries, {}, [], as_of=AS_OF)
    assert _codes(result) == ["NOT_DEDUCTED"]
    exc = result["exceptions"][0]
    assert exc["amount"] == Decimal("2500")  # 2% of 1,25,000 once the 1,00,000 aggregate is crossed in August
    assert exc["base_amount"] == Decimal("125000")
    assert exc["interest"] > 0


def test_short_late_and_individual_rate():
    entries = [_bill(1, date(2025, 5, 10), "40000", "200")]
    result = compute(PACK, _accounts({"deductee_type": "Individual/HUF - Resident"}), entries, {}, [_challan(date(2025, 6, 5), "200")], as_of=AS_OF)
    assert result["liabilities"][0]["rate"] == Decimal("1")
    assert _codes(result) == ["SHORT_DEDUCTION"]
    assert result["exceptions"][0]["amount"] == Decimal("200")


def test_no_pan_applies_206aa_rate():
    accounts = _accounts({"pan": None})
    result = compute(PACK, accounts, [_bill(1, date(2025, 5, 10), "50000", "10000")], {}, [_challan(date(2025, 6, 5), "10000")], as_of=AS_OF)
    assert result["liabilities"][0]["rate"] == Decimal("20")
    assert _codes(result) == ["PAN_INOPERATIVE"]


def test_late_and_missing_deposits_and_unconsumed_challan():
    entries = [_bill(1, date(2025, 5, 10), "50000", "1000"), _bill(2, date(2025, 9, 10), "50000", "1000")]
    challans = [_challan(date(2025, 8, 1), "1000", "00001"), _challan(date(2026, 1, 5), "500", "00002", section="194J")]
    result = compute(PACK, _accounts(), entries, {}, challans, as_of=AS_OF)
    by_code = {e["code"]: e for e in result["exceptions"]}
    assert sorted(by_code) == ["LATE_DEPOSIT", "NOT_DEPOSITED", "UNCONSUMED_CHALLAN"]
    assert by_code["LATE_DEPOSIT"]["interest"] == Decimal("60")  # 1000 x 1.5% x 4 months (May..Aug)
    assert by_code["NOT_DEPOSITED"]["period"] == "2025-09"
    assert by_code["UNCONSUMED_CHALLAN"]["lineage"]["challan_cins"] == [challans[1]["cin"]]


def test_override_mapping_and_unmapped_nature_review():
    accounts = _accounts(expense_nature="Some Custom Nature")
    result = compute(PACK, accounts, [_bill(1, date(2025, 5, 10), "50000")], {}, [], as_of=AS_OF)
    assert "NEEDS_REVIEW" in _codes(result)
    result = compute(PACK, accounts, [_bill(1, date(2025, 5, 10), "60000")], {EXPENSE: "PROFESSIONAL_FEES"}, [], as_of=AS_OF)
    assert _codes(result) == ["NOT_DEDUCTED"]
    assert result["exceptions"][0]["amount"] == Decimal("6000")


def test_result_is_deterministic():
    entries = [_bill(1, date(2025, 5, 10), "50000", "900")]
    first = compute(PACK, _accounts(), entries, {}, [], as_of=AS_OF)
    second = compute(PACK, _accounts(), entries, {}, [], as_of=AS_OF)
    assert first == second


def test_challan_parser_builds_cin_and_skips_demands():
    csv = (
        "BSR Code,Date of Deposit,Challan Serial No,Section,Minor Head,TDS,Surcharge,Education Cess,Interest,Fee,Total\n"
        "0510308,05/06/2025,123,94C,200,1000,0,0,15,0,1015\n"
        "0510308,06/06/2025,124,94C,400,500,0,0,0,0,500\n"
    ).encode()
    rows = parse_challans(csv, "challans.csv")
    assert len(rows) == 1
    assert rows[0]["cin"] == "05103080506202500123"
    assert rows[0]["tax_amount"] == Decimal("1000")
    with pytest.raises(AdapterValidationError, match="duplicate challan"):
        parse_challans(csv.replace(b",400,", b",200,").replace(b"06/06/2025,124", b"05/06/2025,123"), "c.csv")


# --- P2: statements, four-way checks, gates -------------------------------------

from app.tds.statement import parse_statement, statement_due_date  # noqa: E402
from tds_fixtures import statement_26q  # noqa: E402


def _statement(quarter="Q1", deductees=(), challans=(), filed_on=date(2025, 7, 20)):
    parsed = parse_statement(statement_26q(quarter=quarter, challans=challans, deductees=deductees))
    return {**parsed, "filed_on": filed_on}


Q1_CHALLAN = ("1", "0510308", "00001", "05062025", "1000.00", "0.00")
ACME_Q1 = ("1", "AAACA1234A", "Acme Builders", "94C", "1000.00", "50000.00", "10052025", "10052025")


def test_statement_parser_reads_header_challans_and_deductees():
    st = _statement(challans=[Q1_CHALLAN], deductees=[ACME_Q1])
    assert (st["tan"], st["quarter"], st["financial_year"], st["due_date"]) == ("MUMA12345B", "Q1", "2025-26", date(2025, 7, 31))
    assert st["challans"][0]["cin"] == "05103080506202500001"
    row = st["deductees"][0]
    assert (row["pan"], row["section_code"], row["tds"], row["challan_cin"]) == ("AAACA1234A", "94C", Decimal("1000.00"), "05103080506202500001")
    assert statement_due_date(2025, "Q4") == date(2026, 5, 31)


def test_statement_parser_rejects_other_forms_and_orphans():
    with pytest.raises(AdapterValidationError, match="not a 26Q"):
        parse_statement(statement_26q().replace(b"NS1", b"SL1"))
    with pytest.raises(AdapterValidationError, match="missing"):
        parse_statement(statement_26q(deductees=[ACME_Q1]))


def test_matching_statement_passes_books_and_challan_gates():
    entries = [_bill(1, date(2025, 5, 10), "50000", "1000")]
    challans = [_challan(date(2025, 6, 5), "1000")]
    result = compute(PACK, _accounts(), entries, {}, challans, as_of=AS_OF, statements=[_statement(challans=[Q1_CHALLAN], deductees=[ACME_Q1])])
    assert result["exceptions"] == []
    gates = {g["key"]: g["passed"] for g in result["summary"]["gates"]}
    assert gates == {"books_population": True, "clause34_arithmetic": True, "books_vs_statements": True, "statements_vs_challans": True, "defaults_disallowance": True}


def test_four_way_codes():
    entries = [_bill(1, date(2025, 5, 10), "50000", "1000")]
    challans = [_challan(date(2025, 6, 5), "1000")]

    def codes(deductees, quarter="Q1"):
        result = compute(PACK, _accounts(), entries, {}, challans, as_of=AS_OF, statements=[_statement(quarter=quarter, challans=[Q1_CHALLAN], deductees=deductees)])
        return sorted(e["code"] for e in result["exceptions"])

    assert codes([]) == ["NOT_REPORTED"]
    assert codes([("1", "AAACA1234A", "Acme Builders", "94J", "1000.00", "50000.00", "10052025", "10052025")]) == ["SECTION_MISMATCH"]
    assert codes([("1", "AAACA9999Z", "ACME BUILDERS", "94C", "1000.00", "50000.00", "10052025", "10052025")]) == ["PAN_MISMATCH"]
    assert codes([ACME_Q1], quarter="Q2") == ["NEEDS_REVIEW", "QUARTER_ERROR"]  # also: no Q1 statement uploaded
    assert codes([("1", "AAACA1234A", "Acme Builders", "94C", "600.00", "30000.00", "10052025", "10052025")]) == ["NOT_REPORTED"]


def test_late_filing_fee_is_capped_at_tds_and_net_of_fee_paid():
    entries = [_bill(1, date(2025, 5, 10), "50000", "1000")]
    st = _statement(challans=[("1", "0510308", "00001", "05062025", "1000.00", "200.00")], deductees=[ACME_Q1], filed_on=date(2025, 8, 5))
    result = compute(PACK, _accounts(), entries, {}, [_challan(date(2025, 6, 5), "1000")], as_of=AS_OF, statements=[st])
    fee = next(e for e in result["exceptions"] if e["code"] == "LATE_FILING")
    assert (fee["base_amount"], fee["amount"]) == (Decimal("1000"), Decimal("800"))  # 5 days x 200 = 1000, 200 already paid
    late = _statement(challans=[Q1_CHALLAN], deductees=[ACME_Q1], filed_on=date(2025, 12, 31))
    fee = next(e for e in compute(PACK, _accounts(), entries, {}, [_challan(date(2025, 6, 5), "1000")], as_of=AS_OF, statements=[late])["exceptions"] if e["code"] == "LATE_FILING")
    assert fee["base_amount"] == Decimal("1000")  # 153 days x 200 capped at TDS of 1000


def test_statement_challan_not_uploaded_fails_gate_and_disallowance_rows():
    entries = [_bill(1, date(2025, 5, 10), "50000"), _bill(2, date(2025, 6, 10), "40000", "800")]
    result = compute(PACK, _accounts(), entries, {}, [], as_of=AS_OF, statements=[_statement(challans=[Q1_CHALLAN], deductees=[ACME_Q1[:4] + ("800.00", "40000.00", "10062025", "10062025")])])
    gates = {g["key"]: g for g in result["summary"]["gates"]}
    assert not gates["statements_vs_challans"]["passed"]
    reasons = sorted((d["reason"], d["disallowance"]) for d in result["disallowances"])
    assert reasons == [("not_deducted", Decimal("15000")), ("not_deposited", Decimal("12000"))]  # 30% of 50,000 and of 40,000
    assert gates["defaults_disallowance"]["passed"]


# --- P4: deductee side (26AS) ------------------------------------------------------

from app.tds.form26as import parse_form26as  # noqa: E402
from tds_fixtures import FORM26AS_TEXT  # noqa: E402

RECEIVABLE, CUSTOMER, SALES = 20, 21, 22


def _receivable_accounts():
    return _accounts() + [
        {"id": RECEIVABLE, "name": "TDS Receivable", "is_tds_receivable": True, "tax_details": {}},
        {"id": CUSTOMER, "name": "Acme Buyers Pvt Ltd", "is_party_group": True, "tax_details": {}},
        {"id": SALES, "name": "Sales", "tax_details": {}},
    ]


def _receipt(entry_id, on, gross, tds):
    return {"id": entry_id, "posting_date": on, "source_document_id": f"RCT-{entry_id}", "lines": [
        {"id": next(_line_ids), "ledger_account_id": BANK, "amount": Decimal(gross) - Decimal(tds)},
        {"id": next(_line_ids), "ledger_account_id": RECEIVABLE, "amount": Decimal(tds)},
        {"id": next(_line_ids), "ledger_account_id": CUSTOMER, "amount": -Decimal(gross)},
    ]}


def test_form26as_text_and_csv_parse_part_one_only():
    rows = parse_form26as(FORM26AS_TEXT, "26as.txt")
    assert [(r["deductor_name"], r["tan"], r["section"], r["status"], r["tax_deducted"]) for r in rows] == [
        ("ACME BUYERS PRIVATE LIMITED", "MUMA11111A", "194C", "F", Decimal("10000.00")),
        ("GLOBEX LTD", "DELG22222B", "194J", "U", Decimal("2000.00")),
    ]
    csv = b"Name of Deductor,TAN of Deductor,Section,Transaction Date,Status of Booking,Amount Paid / Credited,Tax Deducted,TDS Deposited\nAcme,MUMA11111A,194C,15-May-2025,F,500000,10000,10000\n"
    assert parse_form26as(csv, "26as.csv")[0]["transaction_date"] == date(2025, 5, 15)
    with pytest.raises(AdapterValidationError):
        parse_form26as(b"nothing here", "26as.txt")


def test_receivable_matches_26as_and_flags_gaps():
    rows = parse_form26as(FORM26AS_TEXT, "26as.txt")
    late = date(2025, 12, 1)

    def codes(entries, as_of=late):
        return sorted(e["code"] for e in compute(PACK, _receivable_accounts(), entries, {}, [], as_of=AS_OF, form26as=rows, form26as_as_of=as_of)["exceptions"])

    assert codes([_receipt(1, date(2025, 5, 20), "500000", "10000")]) == []  # Globex row is status U: not counted
    assert codes([_receipt(1, date(2025, 5, 20), "500000", "10000"), _receipt(2, date(2025, 8, 20), "100000", "2000")]) == ["CREDIT_NOT_IN_26AS"]
    assert codes([_receipt(1, date(2025, 5, 20), "500000", "10000"), _receipt(2, date(2025, 8, 20), "100000", "2000")], as_of=date(2025, 9, 1)) == ["TIMING"]
    assert codes([]) == ["CREDIT_NOT_IN_BOOKS"]
    summary = compute(PACK, _receivable_accounts(), [], {}, [], as_of=AS_OF, form26as=rows, form26as_as_of=late)["summary"]["receivable"]
    assert (summary["form26as"], summary["not_final"]) == (Decimal("10000.00"), Decimal("2000.00"))


# --- P5: Income-tax Act 2025 pack ----------------------------------------------------

def test_2025_act_pack_resolves_by_date_and_uses_new_labels_and_codes():
    pack = rulepack.pack_for_date(date(2026, 6, 1))
    assert (pack.law, pack.version, pack.signed_off) == ("income_tax_act_2025", "2026-27.1", False)
    assert rulepack.pack_for_date(date(2026, 3, 31)).law == "income_tax_act_1961"
    entries = [_bill(1, date(2026, 5, 10), "50000", "1000")]
    result = compute(pack, _accounts(), entries, {}, [_challan(date(2026, 6, 5), "1000", section="1024")], as_of=date(2027, 3, 31))
    assert result["exceptions"] == []
    assert result["liabilities"][0]["section"] == "393(1) T6(i)"
    for item in pack.natures.values():
        assert item["challan_codes"][0].isdigit() and len(item["challan_codes"][0]) == 4


def _with_payable(closing):
    return [{**a, "closing_balance": closing} if a["id"] == TDS else a for a in _accounts()]


def test_year_end_payable_agrees_with_challans_paid_in_april():
    entries = [_bill(1, date(2026, 3, 10), "50000", "1000")]
    result = compute(PACK, _with_payable("-1000.00"), entries, {}, [_challan(date(2026, 4, 20), "1000")], as_of=AS_OF, period_end=AS_OF)
    assert result["exceptions"] == []
    summary = result["summary"]["year_end_payable"]
    assert (summary["payable"], summary["challans"], summary["difference"]) == (Decimal("1000.00"), Decimal("1000"), Decimal("0.00"))
    assert (summary["from"], summary["to"], summary["ledgers"]) == ("2026-04-01", "2026-04-30", ["TDS Payable 194C"])


def test_year_end_payable_counts_only_challans_paid_1_to_30_april():
    entries = [_bill(1, date(2026, 2, 10), "50000", "1000"), _bill(2, date(2026, 3, 10), "75000", "1500")]
    challans = [_challan(date(2026, 3, 5), "1000"), _challan(date(2026, 4, 25), "1200", "00002"), _challan(date(2026, 5, 3), "300", "00003")]
    result = compute(PACK, _with_payable("-1500.00"), entries, {}, challans, as_of=AS_OF, period_end=AS_OF)
    mismatch = [e for e in result["exceptions"] if e["code"] == "PAYABLE_MISMATCH"]
    assert len(mismatch) == 1
    assert mismatch[0]["amount"] == Decimal("300")
    assert mismatch[0]["lineage"]["challan_cins"] == [_challan(date(2026, 4, 25), "1200", "00002")["cin"]]
    assert "300 more than the 1200" in mismatch[0]["explanation"]


def test_year_end_payable_is_skipped_without_balances_or_period_end():
    entries = [_bill(1, date(2026, 3, 10), "50000", "1000")]
    challans = [_challan(date(2026, 4, 20), "999")]
    no_balance = compute(PACK, _with_payable(None), entries, {}, challans, as_of=AS_OF, period_end=AS_OF)
    assert "PAYABLE_MISMATCH" not in _codes(no_balance)
    assert no_balance["summary"]["year_end_payable"]["missing_balance"] == ["TDS Payable 194C"]
    assert compute(PACK, _with_payable("-1000.00"), entries, {}, challans, as_of=AS_OF)["summary"]["year_end_payable"] is None
