import json
from datetime import date
from decimal import Decimal

import pytest

from app.npa import rulepack


def _data(lender="nbfc_base", **changes):
    return {**json.loads((rulepack.PACK_DIR / f"{lender}_fy2026-27.json").read_text()), **changes}


def test_one_unsigned_pack_per_lender_covers_the_year_and_no_more():
    packs = rulepack.all_packs()
    assert [p.pack for p in packs] == sorted(rulepack.LENDERS)
    assert all(not p.signed_off and len(p.sha256) == 64 for p in packs)
    for lender in rulepack.LENDERS:
        assert rulepack.pack_for_date(date(2026, 4, 1), lender) is rulepack.pack_for_date(date(2027, 3, 31), lender)
        for outside in (date(2026, 3, 31), date(2027, 4, 1)):  # banks move to expected credit loss on 1 April 2027
            with pytest.raises(rulepack.RulePackError, match="no NPA rule pack for"):
                rulepack.pack_for_date(outside, lender)


def test_rates_by_lender():
    base, middle, bank = (rulepack.pack_for_date(date(2027, 3, 31), lender) for lender in ("nbfc_base", "nbfc_middle", "commercial_bank"))
    assert [days for _, days in base.npa_days] == [180, 150, 120, 90]
    assert [p.substandard_months for p in (base, middle, bank)] == [18, 12, 12]
    assert [p.standard_rates["other"] for p in (base, middle, bank)] == [Decimal("0.0025"), Decimal("0.004"), Decimal("0.004")]
    assert (bank.substandard_rate, bank.substandard_rate_unsecured) == (Decimal("0.15"), Decimal("0.25"))
    assert [rate for _, rate in bank.doubtful_rates] == [Decimal("0.25"), Decimal("0.4"), Decimal("1")]
    assert [rate for _, rate in middle.doubtful_rates] == [Decimal("0.2"), Decimal("0.3"), Decimal("0.5")]
    assert bank.security_fall == (Decimal("0.5"), Decimal("0.1")) and base.security_fall is None


@pytest.mark.parametrize(("changes", "message"), [
    ({"pack": "housing_finance"}, "registered lender type"),
    ({"effective_to": "2026-03-31"}, "before effective_from"),
    ({"npa_days": [{"from": "2024-03-31", "days": 150}]}, "open step"),
    ({"npa_days": [{"from": None, "days": 180}, {"from": "2025-03-31", "days": 120}, {"from": "2024-03-31", "days": 90}]}, "date order"),
    ({"npa_days": [{"from": None, "days": 90}, {"from": "2024-03-31", "days": 180}]}, "fewer days"),
    ({"sma_days": [30, 90]}, "below the NPA limit"),
    ({"doubtful_rates": [{"up_to_months": 12, "rate": "0.20"}]}, "open band"),
    ({"doubtful_rates": [{"up_to_months": 36, "rate": "0.3"}, {"up_to_months": 12, "rate": "0.2"}, {"up_to_months": None, "rate": "0.5"}]}, "rising order"),
    ({"substandard_rate": {"secured": "10", "unsecured": "0.10", "unsecured_up_to": "0"}}, "substandard_rate.secured"),
    ({"loss_rate": 1}, "loss_rate"),
    ({"standard_rates": {"housing": "0.0025"}}, "'other' rate"),
    ({"security_fall": {"doubtful_below": "0.50"}}, "security_fall.loss_below"),
])
def test_validate_refuses_a_broken_pack(changes, message):
    with pytest.raises(rulepack.RulePackError, match=message):
        rulepack.validate(_data(**changes), "x")


def test_validate_names_a_missing_key():
    data = _data()
    del data["substandard_months"]
    with pytest.raises(rulepack.RulePackError, match="missing 'substandard_months'"):
        rulepack.validate(data, "x")


def test_packs_of_one_lender_may_not_overlap():
    first, second = rulepack.validate(_data(), "x"), rulepack.validate(_data(version="2", effective_from="2027-03-31", effective_to="2028-03-31"), "y")
    with pytest.raises(rulepack.RulePackError, match="overlap"):
        rulepack.in_order([second, first])
    assert len(rulepack.in_order([first, rulepack.validate(_data("nbfc_middle"), "z")])) == 2
