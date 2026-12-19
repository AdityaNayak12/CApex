import json
from datetime import date
from decimal import Decimal

import pytest

from app.payroll import rulepack


def test_installed_packs_load_and_cover_both_years():
    packs = rulepack.all_packs()
    assert [p.version for p in packs] == ["2025-26.1", "2026-27.1"]
    assert all(not p.signed_off for p in packs)
    assert rulepack.pack_for_date(date(2025, 4, 1)).law == "itax1961"
    assert rulepack.pack_for_date(date(2026, 4, 1)).law == "itax2025"
    with pytest.raises(rulepack.RulePackError):
        rulepack.pack_for_date(date(2024, 4, 1))


def test_ceiling_steps_up_from_september_2026_and_due_dates_roll_the_year():
    pack = rulepack.pack_for_date(date(2026, 4, 1))
    assert pack.ceiling("2026-08") == Decimal("15000")
    assert pack.ceiling("2026-09") == Decimal("25000")  # in force on the last day of the wage month
    assert pack.due_date("2026-12") == date(2027, 1, 15)
    assert pack.fifty_percent_rule("2026-04")
    old = rulepack.pack_for_date(date(2025, 4, 1))
    assert not old.fifty_percent_rule("2025-10") and old.fifty_percent_rule("2025-11")


def test_damages_bands():
    pack = rulepack.pack_for_date(date(2026, 4, 1))
    assert pack.damages_rate(Decimal("1.9")) == Decimal("0.0025")
    assert pack.damages_rate(Decimal("2")) == Decimal("0.005")
    assert pack.damages_rate(Decimal("6")) == Decimal("0.01")
    assert rulepack.pack_for_date(date(2025, 4, 1)).damages_rate(Decimal("0.5")) == Decimal("0.01")


def test_validate_rejects_unknown_mechanism_and_unordered_ceiling():
    data = json.loads((rulepack.PACK_DIR / "pf_fy2026-27.json").read_text())
    with pytest.raises(rulepack.RulePackError, match="not a registered mechanism"):
        rulepack.validate({**data, "employee_share_test": {"kind": "eval"}}, "x")
    with pytest.raises(rulepack.RulePackError, match="date order"):
        rulepack.validate({**data, "wage_ceiling": [{"from": "2026-04-01", "amount": "1"}, {"from": "2026-04-01", "amount": "2"}]}, "x")
    with pytest.raises(rulepack.RulePackError, match="open band"):
        rulepack.validate({**data, "damages": {"bands": [{"below_months": "2", "rate": "0.01"}]}}, "x")
