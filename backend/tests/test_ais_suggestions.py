"""Default category-to-ledger suggestions on a chart of accounts shaped like a real TallyPrime company.

The masters go through the real Tally parser and normaliser, so the ledgers carry the group paths
and reserved names a Tally pull stores. The structure follows what real companies do and the
synthetic fixtures did not: a renamed reserved group ("Other Income" is Tally's Indirect Incomes),
user sub-groups under reserved ones, abbreviated names ("Int. on FDR", "Adv. Income Tax", "Div."),
and look-alike ledgers that must not be suggested (TDS receivable, GST refund, discount, round-off,
interest paid, salary). Names and amounts are invented.
"""

from datetime import date

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import app.main  # noqa: F401  (registers every model with Base)
from app.ais import parties
from app.db.base import Base
from app.db.models import LedgerAccount
from app.ingestion.tally_normalizer import normalize_tally_data
from app.ingestion.tally_parser import parse_tally_xml

# name, parent, reserved name ("" = user-created group)
GROUPS = [
    ("Sales Accounts", "\x04 Primary", "Sales Accounts"),
    ("Purchase Accounts", "\x04 Primary", "Purchase Accounts"),
    ("Direct Incomes", "\x04 Primary", "Direct Incomes"),
    ("Other Income", "\x04 Primary", "Indirect Incomes"),  # reserved group renamed by the company
    ("Direct Expenses", "\x04 Primary", "Direct Expenses"),
    ("Indirect Expenses", "\x04 Primary", "Indirect Expenses"),
    ("Current Assets", "\x04 Primary", "Current Assets"),
    ("Current Liabilities", "\x04 Primary", "Current Liabilities"),
    ("Loans & Advances (Asset)", "Current Assets", "Loans & Advances (Asset)"),
    ("Sundry Debtors", "Current Assets", "Sundry Debtors"),
    ("Duties & Taxes", "Current Liabilities", "Duties & Taxes"),
    ("Income from Other Sources", "Other Income", ""),
    ("Tax Assets", "Loans & Advances (Asset)", ""),
    ("Admin Expenses", "Indirect Expenses", ""),
]

LEDGERS = {
    "Sales - Services @18%": "Sales Accounts",
    "Sales - Goods Local": "Sales Accounts",
    "Export Sales": "Sales Accounts",
    "Professional Fees Received": "Direct Incomes",
    "Commission Received": "Other Income",
    "Rent Received": "Other Income",
    "Discount Received": "Other Income",
    "Rounded Off": "Other Income",
    "Profit on Sale of Fixed Assets": "Other Income",
    "Foreign Exchange Gain": "Other Income",
    "Interest on IT Refund": "Other Income",
    "Dividend Received": "Other Income",
    "Interest on FD": "Income from Other Sources",
    "Int. on FDR - SBI": "Income from Other Sources",
    "Div. Income - Mutual Funds": "Income from Other Sources",
    "Advance Tax FY 2025-26": "Tax Assets",
    "Adv. Income Tax AY 2026-27": "Tax Assets",
    "Self Assessment Tax": "Tax Assets",
    "TDS Receivable FY 2025-26": "Tax Assets",
    "Income Tax Refund Receivable AY 2024-25": "Tax Assets",
    "Interest Accrued on FD": "Loans & Advances (Asset)",
    "GST Refund Receivable": "Loans & Advances (Asset)",
    "Purchases @18%": "Purchase Accounts",
    "Import Purchases": "Purchase Accounts",
    "Freight Inward": "Direct Expenses",
    "Rent": "Admin Expenses",
    "Professional Fees": "Admin Expenses",
    "Salary": "Indirect Expenses",
    "Depreciation": "Indirect Expenses",
    "Interest on Term Loan": "Indirect Expenses",
    "Bank Charges": "Indirect Expenses",
    "Output CGST": "Duties & Taxes",
    "TDS Payable": "Duties & Taxes",
    "Beta Fincare Pvt Ltd": "Sundry Debtors",
}

EXPECTED = {
    "RECEIPT_TDS": {"Sales - Services @18%", "Sales - Goods Local", "Export Sales", "Professional Fees Received", "Commission Received", "Rent Received"},
    "SALE_TCS_194Q": {"Sales - Goods Local"},
    "PURCHASE_194Q": {"Purchases @18%"},
    "PURCHASE_GST": {"Purchases @18%", "Import Purchases", "Freight Inward", "Rent", "Professional Fees"},
    "INTEREST": {"Interest on FD", "Int. on FDR - SBI", "Interest on IT Refund"},
    "INTEREST_SFT": {"Interest on FD", "Int. on FDR - SBI", "Interest on IT Refund"},
    "DIVIDEND": {"Dividend Received", "Div. Income - Mutual Funds"},
    "DIVIDEND_SFT": {"Dividend Received", "Div. Income - Mutual Funds"},
    "TAX_PAID": {"Advance Tax FY 2025-26", "Adv. Income Tax AY 2026-27", "Self Assessment Tax"},
    "REFUND": {"Income Tax Refund Receivable AY 2024-25"},
}


def _xml() -> bytes:
    def esc(text: str) -> str:
        return text.replace("&", "&amp;").replace("\x04", "&#4;")

    groups = "".join(f'<GROUP NAME="{esc(n)}" RESERVEDNAME="{esc(r)}"><PARENT>{esc(p)}</PARENT></GROUP>' for n, p, r in GROUPS)
    ledgers = "".join(f'<LEDGER NAME="{esc(n)}" RESERVEDNAME=""><PARENT>{esc(p)}</PARENT><OPENINGBALANCE>0</OPENINGBALANCE></LEDGER>' for n, p in LEDGERS.items())
    return f"<ENVELOPE><BODY><DATA><COLLECTION>{groups}{ledgers}</COLLECTION></DATA></BODY></ENVELOPE>".encode()


def _ledgers() -> list[LedgerAccount]:
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    parsed = parse_tally_xml(_xml(), fallback_entity_name="Pilot Shape Pvt Ltd", fallback_period_start=date(2025, 4, 1), fallback_period_end=date(2026, 3, 31), balance_sign="tally")
    entity = normalize_tally_data(parsed, session)
    session.commit()
    return session.query(LedgerAccount).filter_by(entity_id=entity.id).all()


def test_ledgers_keep_the_tally_group_path():
    ledgers = {l.name: l for l in _ledgers()}
    assert set(ledgers) == set(LEDGERS)
    assert ledgers["Int. on FDR - SBI"].group_path == [
        {"name": "Income from Other Sources", "reserved_name": ""},
        {"name": "Other Income", "reserved_name": "Indirect Incomes"},
    ]


def test_suggestions_on_a_tally_shaped_chart_of_accounts():
    ledgers = _ledgers()
    names = {l.id: l.name for l in ledgers}
    got = {category: {names[i] for i in parties.suggest_ledgers(category, ledgers)} for category in EXPECTED}
    assert got == EXPECTED


def test_user_group_named_like_a_reserved_one_is_not_mistaken_for_it():
    """With reserved names present, only they count: a user group called "Indirect Incomes" under expenses is not income."""
    ledger = {"id": 1, "name": "Interest Paid", "group_name": "Indirect Incomes", "group_path": [
        {"name": "Indirect Incomes", "reserved_name": ""}, {"name": "Indirect Expenses", "reserved_name": "Indirect Expenses"},
    ]}
    assert parties.suggest_ledgers("INTEREST", [ledger]) == []
