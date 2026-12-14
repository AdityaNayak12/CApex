"""Unbilled revenue gets a request for its working, never a balance confirmation."""

from app.audit.checklist import checklist_items
from test_client_checklist import _entity, _ledger


def test_unbilled_revenue_asks_for_the_working_not_a_balance_confirmation():
    snapshots = [_ledger("Unbilled Revenue", "Sundry Debtors", 50000), _ledger("Big Debtor", "Sundry Debtors", 9000), _ledger("Unbilled Income", "Current Assets")]
    items = {item.key: item for item in checklist_items(_entity(), snapshots, None)}
    assert items["ledger:unbilled:Unbilled Revenue"].title == "Working of unbilled revenue: Unbilled Revenue"
    assert "Working of unbilled revenue as at the year end" in items["ledger:unbilled:Unbilled Revenue"].description
    assert "ledger:debtor:Unbilled Revenue" not in items and "ledger:debtor:Big Debtor" in items
    assert "ledger:unbilled:Unbilled Income" not in items  # no balance: nothing to ask
