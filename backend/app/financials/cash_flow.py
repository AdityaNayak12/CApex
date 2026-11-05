"""Cash flow statement, indirect method (AS 3), from two balance sheets and the P&L.

Works on debit-positive line totals: a balance sheet line's cash effect is
minus its change (an asset that grew used cash; a liability that grew
brought it in). The pack gives every balance sheet line one role, so the
three sections add up to the change in cash and cash equivalents by
construction; CASH_FLOW_TIE guards that.

Some splits the books cannot make. Interest and dividend income, and profit
on sale of assets, come from the `cash_flow_inputs` form and move between
sections without changing the total. Income tax paid is taken as the tax
expense; any change in a tax provision stays in the working capital rows.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any, Mapping

from app.financials.formatpack import FormatPack

ZERO = Decimal("0")
ROLES = ("cash", "working_capital", "deferred_tax", "fixed_assets", "investments", "borrowings", "equity")


def _d(value: Any) -> Decimal:
    return Decimal(str(value)) if value not in (None, "") else ZERO


def required(pack: FormatPack, inputs: Mapping[str, Any] | None) -> bool:
    choice = (inputs or {}).get("required")
    return pack.cash_flow["default_required"] if choice in (None, "") else choice == "yes"


def build(
    pack: FormatPack,
    current: Mapping[str, Decimal],
    base: Mapping[str, Decimal],
    *,
    basis: str,
    inputs: Mapping[str, Any] | None,
    ppe_additions: Decimal | None,
) -> dict[str, Any]:
    """`current` and `base` are debit-positive totals by line code; `base` is last
    year's closing balance sheet, or this year's opening balances (`basis`)."""
    roles = pack.cash_flow
    inputs = inputs or {}
    label = lambda code: pack.line(code)["label"]
    cur = lambda code: current.get(code, ZERO)
    effect = lambda code: -(current.get(code, ZERO) - base.get(code, ZERO))
    total = lambda role: sum((effect(code) for code in roles[role]), ZERO)

    depreciation, finance, tax = cur("PL.EX.DEP"), cur("PL.EX.FIN"), cur("PL.BT.TAX")
    profit_carried = -sum((cur(code) for code, item in pack.line_items.items() if item["statement"] == "profit_loss"), ZERO)
    income = _d(inputs.get("interest_dividend_income"))
    gain = _d(inputs.get("profit_on_sale_of_assets"))

    def row(text: str, amount: Decimal) -> dict[str, Any]:
        return {"label": text, "amount": amount}

    operating = [
        row("Profit before tax", profit_carried + tax),
        row("Depreciation and amortisation", depreciation),
        row("Finance costs", finance),
        row("Interest and dividend income", -income),
        row("(Profit) / loss on sale of assets", -gain),
    ]
    for code in roles["working_capital"]:
        amount = effect(code)
        if amount:
            side = pack.line(code)["side"]
            operating.append(row(f"{'(Increase) / decrease' if side == 'debit' else 'Increase / (decrease)'} in {label(code).lower()}", amount))
    if total("deferred_tax"):
        operating.append(row("Deferred tax", total("deferred_tax")))
    operating.append(row("Income taxes paid", -tax))

    fixed = total("fixed_assets") - depreciation + gain
    if ppe_additions is not None:
        investing = [row("Purchase of property, plant and equipment and intangible assets", -ppe_additions), row("Proceeds from sale of assets", fixed + ppe_additions)]
    else:
        investing = [row("Purchase of fixed assets, net of disposals", fixed)]
    investing += [row("(Purchase) / sale of investments, net", total("investments")), row("Interest and dividends received", income)]

    financing = [row("Proceeds from / (repayment of) borrowings, net", total("borrowings"))]
    for code in roles["equity"]:
        amount = effect(code) - (profit_carried if code == pack.profit_carried_to else ZERO)
        if amount:
            financing.append(row(f"{label(code)}: movement other than profit for the year" if code == pack.profit_carried_to else f"Increase / (decrease) in {label(code).lower()}", amount))
    financing.append(row("Finance costs paid", -finance))

    sections = []
    for code, title, rows in (
        ("operating", "Cash flow from operating activities", operating),
        ("investing", "Cash flow from investing activities", investing),
        ("financing", "Cash flow from financing activities", financing),
    ):
        rows = [r for r in rows if r["amount"]]
        sections.append({"code": code, "label": title, "rows": rows, "total": sum((r["amount"] for r in rows), ZERO)})
    net = sum((s["total"] for s in sections), ZERO)
    opening_cash = sum((base.get(code, ZERO) for code in roles["cash"]), ZERO)
    closing_cash = sum((cur(code) for code in roles["cash"]), ZERO)
    return {
        "basis": basis,
        "sections": sections,
        "net_change": net,
        "opening_cash": opening_cash,
        "closing_cash": closing_cash,
        "difference": opening_cash + net - closing_cash,
    }
