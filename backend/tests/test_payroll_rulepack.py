import json
from datetime import date
from decimal import Decimal

import pytest

from app.payroll import rulepack


def test_installed_packs_load_and_cover_both_years():
    packs = rulepack.all_packs()
    assert [(p.pack, p.version) for p in packs] == [("esi", "2025-26.1"), ("esi", "2026-27.1"), ("pf", "2025-26.2"), ("pf", "2026-27.2")]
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
    with pytest.raises(rulepack.RulePackError, match="admin_minimum"):
        rulepack.validate({**data, "admin_minimum": None}, "x")
    with pytest.raises(rulepack.RulePackError, match="open band"):
        rulepack.validate({**data, "damages": {"bands": [{"below_months": "2", "rate": "0.01"}]}}, "x")


def test_esi_packs_cap_damages_and_skip_the_pf_wage_rule():
    pack = rulepack.pack_for_date(date(2026, 4, 1), "esi")
    assert pack.ceiling("2026-09") == Decimal("21000")
    assert pack.rate("employee") == Decimal("0.0075") and pack.rate("employer") == Decimal("0.0325")
    assert pack.damages_capped and not rulepack.pack_for_date(date(2026, 4, 1)).damages_capped
    assert not pack.fifty_percent_rule("2026-04")
    old = rulepack.pack_for_date(date(2025, 4, 1), "esi")
    assert old.damages_rate(Decimal("5")) == Decimal("0.0125") and old.share_test["kind"] == "labour_due_date"


def test_validate_rejects_unknown_scheme_missing_rate_and_cap():
    data = json.loads((rulepack.PACK_DIR / "esi_fy2026-27.json").read_text())
    with pytest.raises(rulepack.RulePackError, match="registered scheme"):
        rulepack.validate({**data, "pack": "pt"}, "x")
    with pytest.raises(rulepack.RulePackError, match="rates.employer"):
        rulepack.validate({**data, "rates": {"employee": "0.0075"}}, "x")
    with pytest.raises(rulepack.RulePackError, match="damages cap"):
        rulepack.validate({**data, "damages": {**data["damages"], "cap": "double"}}, "x")
    pf = json.loads((rulepack.PACK_DIR / "pf_fy2026-27.json").read_text())
    with pytest.raises(rulepack.RulePackError, match="wages_50pct_rule_from"):
        rulepack.validate({key: value for key, value in pf.items() if key != "wages_50pct_rule_from"}, "x")


def test_employer_share_test_and_version_lookup():
    assert rulepack.pack_for_date(date(2025, 4, 1)).employer_test == {"date": "2026-10-31", "section": "43B(b)", "form": "Form 3CD clause 26"}
    assert rulepack.pack_by_version("esi", "2026-27.1").employer_test["form"] == "Form 26 clause 32(a)"
    with pytest.raises(rulepack.RulePackError, match="not installed"):
        rulepack.pack_by_version("pf", "1999-00.1")
