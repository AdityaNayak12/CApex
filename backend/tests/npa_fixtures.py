"""Builders for made-up loan books."""

from datetime import date
from decimal import Decimal

from app.npa import rulepack

AS_OF = date(2027, 3, 31)


def pack(lender="nbfc_base"):
    return rulepack.pack_for_date(AS_OF, lender)


def loan(loan_id="L1", oldest_due=None, **changes):
    """A loan of Rs 10,00,000 with security of Rs 6,00,000 and nothing overdue."""
    return {
        "loan_id": loan_id, "borrower_id": f"B-{loan_id}", "outstanding": Decimal("1000000"), "oldest_due": oldest_due, "days_overdue": None,
        "client_class": None, "client_npa_date": None, "security_value": Decimal("600000"), "assessed_security_value": None, "category": "other", **changes,
    }
