from datetime import date
from decimal import Decimal

import pytest

from app.npa.engine import add_months, compute, npa_date
from npa_fixtures import AS_OF, loan, pack


def one(lender="nbfc_base", oldest_due=None, as_of=AS_OF, **changes):
    return compute(pack(lender), [loan(oldest_due=oldest_due, **changes)], as_of)[0]


def test_npa_date_follows_the_rbi_illustration():
    assert npa_date(pack("commercial_bank"), date(2021, 3, 31)) == date(2021, 6, 29)
    assert npa_date(pack("nbfc_middle"), date(2026, 12, 31)) == AS_OF


@pytest.mark.parametrize(("due", "expected"), [
    (date(2023, 1, 1), date(2023, 6, 30)),  # 180 days
    (date(2023, 10, 15), date(2024, 3, 31)),  # 168 days when the limit fell to 150
    (date(2024, 1, 1), date(2024, 5, 30)),  # 150 days
    (date(2024, 11, 15), date(2025, 3, 31)),  # 136 days when it fell to 120
    (date(2025, 7, 1), date(2025, 10, 29)),  # 120 days
    (date(2025, 12, 15), date(2026, 3, 31)),  # 106 days when it fell to 90
    (date(2026, 1, 1), date(2026, 4, 1)),  # 90 days
])
def test_base_layer_npa_date_follows_the_falling_limit(due, expected):
    assert npa_date(pack("nbfc_base"), due) == expected


@pytest.mark.parametrize(("due", "days", "sma"), [
    (None, None, None), (date(2027, 4, 5), None, None), (AS_OF, 0, 0), (date(2027, 3, 2), 29, 0),
    (date(2027, 3, 1), 30, 1), (date(2027, 1, 31), 59, 1), (date(2027, 1, 30), 60, 2), (date(2027, 1, 1), 89, 2),
])
def test_a_standard_loan_gets_its_sma_bucket(due, days, sma):
    result = one(oldest_due=due)
    assert (result["asset_class"], result["days_overdue"], result["sma"], result["npa_date"]) == ("standard", days, sma, None)


@pytest.mark.parametrize(("lender", "due", "since", "asset_class", "doubtful_from"), [
    ("nbfc_base", date(2026, 12, 31), AS_OF, "sub-standard", None),
    ("nbfc_base", date(2025, 7, 1), date(2025, 10, 29), "sub-standard", None),
    ("nbfc_middle", date(2025, 7, 1), date(2025, 9, 29), "doubtful", date(2026, 9, 29)),
    ("commercial_bank", date(2025, 12, 31), date(2026, 3, 31), "sub-standard", None),  # exactly twelve months is still sub-standard
    ("commercial_bank", date(2025, 12, 30), date(2026, 3, 30), "doubtful", date(2027, 3, 30)),
])
def test_an_npa_ages_from_its_npa_date(lender, due, since, asset_class, doubtful_from):
    result = one(lender, due)
    assert (result["npa_date"], result["asset_class"], result["doubtful_from"], result["sma"]) == (since, asset_class, doubtful_from, None)
    assert result["notes"] == [] and not result["npa_through_borrower"]


def test_add_months_stops_at_the_month_end():
    assert add_months(date(2025, 8, 31), 18) == date(2027, 2, 28)
    assert add_months(date(2026, 12, 15), 12) == date(2027, 12, 15)


def test_one_npa_makes_all_the_borrowers_loans_npas_from_the_earliest_date():
    book = [
        loan("L1", date(2027, 3, 1), borrower_id="B1"), loan("L2", date(2025, 7, 1), borrower_id="B1"),
        loan("L3", date(2026, 12, 1), borrower_id="B1"), loan("L4", date(2027, 3, 1), borrower_id="B2"),
        loan("L5", date(2025, 7, 1), borrower_id=None), loan("L6", borrower_id=None),
    ]
    results = compute(pack("nbfc_middle"), book, AS_OF)
    assert [r["loan_id"] for r in results] == ["L1", "L2", "L3", "L4", "L5", "L6"]
    assert [r["asset_class"] for r in results] == ["doubtful"] * 3 + ["standard", "doubtful", "standard"]  # no borrower: on its own
    assert {r["npa_date"] for r in results[:3]} == {date(2025, 9, 29)}
    assert [r["npa_through_borrower"] for r in results] == [True] + [False] * 5


def test_a_part_paid_npa_keeps_the_clients_earlier_date():
    result = one("nbfc_middle", date(2027, 2, 1), client_class="sub-standard", client_npa_date=date(2025, 6, 30))
    assert (result["asset_class"], result["npa_date"], result["notes"]) == ("doubtful", date(2025, 6, 30), [])
    later = one("nbfc_middle", date(2025, 7, 1), client_class="sub-standard", client_npa_date=date(2026, 6, 30))
    assert later["npa_date"] == date(2025, 9, 29)  # ours is earlier


def test_a_client_date_that_cannot_be_right_is_reported_not_used():
    cured = one(client_class="standard", client_npa_date=date(2024, 6, 30))
    assert (cured["asset_class"], cured["notes"]) == ("standard", ["CLIENT_DATE_NOT_USED"])
    future = one(client_class="sub-standard", client_npa_date=date(2027, 5, 1))
    assert (future["asset_class"], future["npa_date"], future["notes"]) == ("sub-standard", None, ["CLIENT_DATE_NOT_USED", "NO_NPA_DATE"])


def test_a_heavier_client_class_stands_and_says_what_is_unknown():
    result = one("commercial_bank", client_class="doubtful")
    assert (result["asset_class"], result["notes"]) == ("doubtful", ["NO_NPA_DATE", "DOUBTFUL_START_UNKNOWN"])
    assert one("commercial_bank", date(2026, 12, 1), client_class="loss")["asset_class"] == "loss"
    assert one("commercial_bank", date(2022, 7, 1), client_class="sub-standard")["asset_class"] == "doubtful"


def test_days_overdue_alone_flags_only_the_day_on_the_limit():
    assert [(r["asset_class"], r["notes"]) for r in (one(days_overdue=days) for days in (0, 89, 90, 91))] == [
        ("standard", []), ("standard", []), ("sub-standard", ["DAY_COUNT"]), ("sub-standard", []),
    ]


@pytest.mark.parametrize(("lender", "security", "assessed", "asset_class"), [
    ("commercial_bank", "500000", "1000000", "sub-standard"),  # half is not below half
    ("commercial_bank", "499999", "1000000", "doubtful"),
    ("commercial_bank", "99999", "1000000", "loss"),
    ("commercial_bank", "20000", "90000", "sub-standard"),  # never had real security
    ("commercial_bank", "20000", None, "sub-standard"),
    ("nbfc_middle", "20000", "1000000", "sub-standard"),  # the NBFC directions set no such limits
])
def test_a_fall_in_security_makes_a_bank_npa_doubtful_or_loss(lender, security, assessed, asset_class):
    changes = {"security_value": Decimal(security), "assessed_security_value": assessed and Decimal(assessed)}
    assert one(lender, date(2026, 12, 1), **changes)["asset_class"] == asset_class
    assert one(lender, date(2027, 3, 1), **changes)["asset_class"] == "standard"  # security alone never makes an NPA


@pytest.mark.parametrize(("lender", "due", "security", "asset_class", "provision"), [
    ("nbfc_base", date(2027, 1, 1), 600000, "standard", "2500"),
    ("nbfc_base", date(2026, 12, 31), 600000, "sub-standard", "100000"),
    ("commercial_bank", date(2026, 12, 31), 600000, "sub-standard", "150000"),
    ("commercial_bank", date(2026, 12, 31), 0, "sub-standard", "250000"),
    ("nbfc_base", date(2025, 7, 1), 600000, "sub-standard", "100000"),
    ("nbfc_middle", date(2025, 7, 1), 600000, "doubtful", "520000"),
    ("commercial_bank", date(2025, 7, 1), 600000, "doubtful", "550000"),
    ("nbfc_middle", date(2022, 7, 1), 600000, "doubtful", "700000"),
    ("commercial_bank", date(2022, 7, 1), 600000, "doubtful", "1000000"),
])
def test_minimum_provision_agrees_with_the_answers_worked_out_in_the_plan(lender, due, security, asset_class, provision):
    result = one(lender, due, security_value=Decimal(security))
    assert (result["asset_class"], result["provision"], result["notes"]) == (asset_class, Decimal(provision), [])


@pytest.mark.parametrize(("npa_since", "rate"), [
    (date(2025, 3, 31), "0.25"),  # doubtful for exactly one year
    (date(2025, 3, 30), "0.40"),
    (date(2023, 3, 31), "0.40"),  # exactly three years
    (date(2023, 3, 30), "1"),
])
def test_the_doubtful_rate_steps_up_after_one_and_three_years(npa_since, rate):
    result = one("commercial_bank", client_class="doubtful", client_npa_date=npa_since)
    assert (result["rate"], result["covered"], result["rest_rate"]) == (Decimal(rate), Decimal("600000"), Decimal("1"))


def test_security_above_the_loan_covers_only_the_loan():
    result = one("nbfc_middle", date(2025, 7, 1), security_value=Decimal("5000000"))
    assert (result["covered"], result["provision"]) == (Decimal("1000000"), Decimal("200000"))


def test_missing_security_is_taken_as_none_and_noted_where_it_changes_the_rate():
    doubtful = one("nbfc_middle", date(2025, 7, 1), security_value=None)
    assert (doubtful["provision"], doubtful["notes"]) == (Decimal("1000000"), ["NO_SECURITY_VALUE"])
    bank = one("commercial_bank", date(2026, 12, 1), security_value=None)
    assert (bank["provision"], bank["notes"]) == (Decimal("250000"), ["NO_SECURITY_VALUE"])
    assert one("nbfc_middle", date(2026, 12, 1), security_value=None)["notes"] == []  # 10% either way


def test_an_unsecured_bank_loan_is_judged_by_its_first_security():
    def rate(security, assessed):
        return one("commercial_bank", date(2026, 12, 1), security_value=Decimal(security), assessed_security_value=assessed and Decimal(assessed))["rate"]
    assert rate("100000", None) == Decimal("0.25")  # ten per cent of the loan is unsecured
    assert rate("100001", None) == Decimal("0.15")
    assert rate("150000", "90000") == Decimal("0.25")


def test_loss_and_credit_balances():
    assert one(client_class="loss")["provision"] == Decimal("1000000")
    credit = one("nbfc_middle", date(2025, 7, 1), outstanding=Decimal("-500"))
    assert (credit["asset_class"], credit["provision"]) == ("doubtful", Decimal("0"))


def test_a_bank_rate_follows_the_kind_of_loan():
    def standard(lender, category):
        result = one(lender, category=category)
        return result["provision"], result["notes"]
    assert standard("commercial_bank", "housing") == (Decimal("2500"), [])
    assert standard("commercial_bank", "commercial_real_estate") == (Decimal("10000"), [])
    assert standard("commercial_bank", None) == (Decimal("4000"), ["CATEGORY_UNKNOWN"])
    assert standard("nbfc_middle", None) == (Decimal("4000"), [])  # one rate for every loan


def test_provision_is_rounded_to_the_paisa():
    assert one(outstanding=Decimal("1234.56"))["provision"] == Decimal("3.09")
