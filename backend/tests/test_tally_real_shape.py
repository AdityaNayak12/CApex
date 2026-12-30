"""Parser and normalizer behaviour on the TallyPrime collection-export shape.

tests/fixtures/tally_prime_collection_synthetic.xml is synthetic (invented names and
amounts) but mirrors a real TallyPrime response: DESC/CMPINFO object counts, &#4;
control-character references, TYPE attributes, "&#4; Primary" parents, RESERVEDNAME
attributes, custom sub-groups, a renamed reserved group, a custom primary group, and
unsuffixed signed balances where negative means debit.
"""

import os
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db.base import Base
from app.db.models import LedgerAccount, TrialBalanceSnapshot
from app.ingestion.tally_normalizer import normalize_tally_data
from app.ingestion.tally_parser import TallyConnectorError, _repair_stray_bytes, parse_tally_xml
from app.rules.account_groups import UnrecognizedAccountGroupError, resolve_normal_balance

FIXTURE = os.path.join(os.path.dirname(__file__), "fixtures", "tally_prime_collection_synthetic.xml")
PERIOD = {"fallback_period_start": date(2025, 4, 1), "fallback_period_end": date(2026, 3, 31)}


def _raw() -> bytes:
    with open(FIXTURE, "rb") as handle:
        return handle.read()


def _parse(raw: bytes | None = None, **kwargs):
    options = {"fallback_entity_name": "Synthetic Traders LLP", **PERIOD, "balance_sign": "tally", **kwargs}
    return parse_tally_xml(_raw() if raw is None else raw, **options)


def test_collection_export_parses_after_removing_control_chars_and_cmpinfo():
    parsed = _parse()
    assert parsed["entity"] == {
        "name": "Synthetic Traders LLP",
        "financial_year_start": date(2025, 4, 1),
        "financial_year_end": date(2026, 3, 31),
    }
    # CMPINFO's <GROUP>0</GROUP>, <LEDGER>0</LEDGER>, <VOUCHER>0</VOUCHER> are counts, not objects
    assert len(parsed["groups"]) == 18
    assert len(parsed["ledgers"]) == 12
    assert len(parsed["vouchers"]) == 7
    groups = {group["name"]: group for group in parsed["groups"]}
    assert groups["Capital Account"]["parent_name"] == "Primary"


def test_control_char_reference_alone_makes_strict_xml_invalid():
    raw = _raw()
    assert b"&#4;" in raw
    from lxml import etree
    with pytest.raises(etree.XMLSyntaxError):
        etree.fromstring(raw)


def test_collection_export_needs_company_and_period_from_request_metadata():
    with pytest.raises(TallyConnectorError, match="company/entity name"):
        parse_tally_xml(_raw(), balance_sign="tally")
    with pytest.raises(TallyConnectorError, match="financial period"):
        parse_tally_xml(_raw(), fallback_entity_name="Synthetic Traders LLP", balance_sign="tally")


def test_tally_sign_convention_makes_balances_reconcile():
    parsed = _parse()
    ledgers = {ledger["name"]: ledger for ledger in parsed["ledgers"]}
    assert ledgers["Petty Cash"]["opening_balance"] == Decimal("20000.00")  # debit
    assert ledgers["Partner A Capital"]["opening_balance"] == Decimal("-300000.00")  # credit
    movement = {name: Decimal("0") for name in ledgers}
    for voucher in parsed["vouchers"]:
        for entry in voucher["entries"]:
            movement[entry["ledger_name"]] += entry["amount"] if entry["type"] == "debit" else -entry["amount"]
    for name, ledger in ledgers.items():
        if name == "Profit & Loss A/c":
            continue  # Tally reports current-year profit here, not voucher movements
        assert ledger["opening_balance"] + movement[name] == ledger["closing_balance"], name


def test_default_sign_convention_is_unchanged_for_unsuffixed_balances():
    parsed = _parse(balance_sign="debit_positive")
    ledgers = {ledger["name"]: ledger for ledger in parsed["ledgers"]}
    assert ledgers["Petty Cash"]["opening_balance"] == Decimal("-20000.00")


@pytest.mark.parametrize("encoding", ["utf-16", "utf-16-le", "utf-16-be"])
def test_utf16_responses_parse_like_utf8(encoding):
    text = _raw().decode("utf-8")
    assert _parse(text.encode(encoding)) == _parse()


def test_stray_windows_1252_bytes_parse_as_their_characters():
    # TallyPrime asked for UTF-8 still writes a no-break space as the single byte 0xA0.
    parsed = _parse(_raw().replace(b"Customer One", b"Customer\xa0One"))
    assert "Customer\u00a0One" in {ledger["name"] for ledger in parsed["ledgers"]}
    # Real UTF-8 beside a stray byte keeps its meaning.
    assert _repair_stray_bytes(b"<A>\xe2\x82\xb9\xa0</A>") == "<A>\u20b9\u00a0</A>".encode("utf-8")


def test_group_flags_and_reserved_names_reach_hierarchy_records():
    parsed = _parse()
    customer = next(ledger for ledger in parsed["ledgers"] if ledger["name"] == "Customer One")
    assert customer["group_hierarchy"] == ["Trade Receivables", "Current Assets", "Primary"]
    record = customer["group_hierarchy_records"][0]
    assert record["reserved_name"] == "Sundry Debtors"
    assert record["is_deemed_positive"] is True
    assert record["is_revenue"] is False
    assert record["affects_gross_profit"] is False


def test_normalizer_classifies_ledgers_by_hierarchy_and_flags():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        entity = normalize_tally_data(_parse(), session)
        session.commit()
        accounts = {a.name: a for a in session.query(LedgerAccount).filter_by(entity_id=entity.id)}
        assert {name: account.normal_balance for name, account in accounts.items()} == {
            "Partner A Capital": "credit",  # custom sub-group of Capital Account
            "Petty Cash": "debit",  # Cash-in-Hand (real casing)
            "Example Bank Current A/c": "debit",
            "Fixed Deposit 001": "debit",  # custom Term Deposits under Current Assets
            "Broker Fees": "debit",  # custom Broker Charges under Direct Expenses
            "Consulting Income": "credit",  # Direct Incomes (real plural name)
            "Interest Income": "credit",  # Indirect Incomes
            "Office Rent": "debit",
            "Customer One": "debit",  # renamed Sundry Debtors, via RESERVEDNAME
            "Partner Loan": "credit",  # Unsecured Loans
            "Partner Funds Pool": "credit",  # custom primary group, via ISDEEMEDPOSITIVE=No
            "Profit & Loss A/c": "any",  # reserved ledger under Primary
        }
        assert accounts["Fixed Deposit 001"].group_name == "Term Deposits"
        snapshots = {
            s.ledger_account.name: s
            for s in session.query(TrialBalanceSnapshot).filter_by(entity_id=entity.id)
        }
        cash = snapshots["Petty Cash"]
        assert (cash.opening_balance, cash.total_debits, cash.total_credits, cash.closing_balance) == (
            Decimal("20000.00"), Decimal("0"), Decimal("15000.00"), Decimal("5000.00"),
        )
    finally:
        session.close()


def test_resolve_normal_balance_order():
    renamed = [{"name": "Trade Receivables", "reserved_name": "Sundry Debtors"},
               {"name": "Current Assets", "reserved_name": "Current Assets"}, {"name": "Primary"}]
    assert resolve_normal_balance(renamed) == "debit"
    # A custom group whose name collides with a reserved one does not override the reserved chain
    misleading = [{"name": "Provisions", "reserved_name": ""},
                  {"name": "Current Assets", "reserved_name": "Current Assets"}, {"name": "Primary"}]
    assert resolve_normal_balance(misleading) == "debit"
    custom_primary = [{"name": "Partner Funds", "reserved_name": "", "is_deemed_positive": False}, {"name": "Primary"}]
    assert resolve_normal_balance(custom_primary) == "credit"
    assert resolve_normal_balance(["Cash-in-Hand", "Current Assets"]) == "debit"
    assert resolve_normal_balance([], "Sundry Creditors") == "credit"
    assert resolve_normal_balance(["Primary"]) == "any"
    with pytest.raises(UnrecognizedAccountGroupError):
        resolve_normal_balance([{"name": "Mystery Group"}, {"name": "Primary"}])


# --- Rules match groups through the stored hierarchy -------------------------

from app.db.models import Entity  # noqa: E402
from app.rules.account_groups import account_group_path, account_in_group  # noqa: E402
from app.rules.compliance import tds_liability_check  # noqa: E402
from app.rules.engine import (  # noqa: E402
    check_normal_balance,
    current_account_credit_balance,
    debtor_credit_balance,
    negative_cash_balance,
    suspense_account_nonzero,
)

START, END = date(2025, 4, 1), date(2026, 3, 31)
CURRENT_ASSETS = {"name": "Current Assets", "reserved_name": "Current Assets"}


def _account(account_id, name, path, normal="debit", group_name=None):
    return LedgerAccount(
        id=account_id, entity_id=1, name=name, normal_balance=normal,
        group_name=group_name or (path[0]["name"] if path else None), group_path=path,
    )


def _snapshot(account_id, closing):
    return TrialBalanceSnapshot(
        entity_id=1, ledger_account_id=account_id, period_start=START, period_end=END,
        opening_balance=Decimal("0"), total_debits=Decimal("0"), total_credits=Decimal("0"),
        closing_balance=Decimal(closing),
    )


def _entity():
    return Entity(id=1, name="Synthetic Traders LLP", materiality_threshold=Decimal("0"))


def test_normalizer_stores_group_path_with_reserved_names():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        entity = normalize_tally_data(_parse(), session)
        session.commit()
        accounts = {a.name: a for a in session.query(LedgerAccount).filter_by(entity_id=entity.id)}
        assert accounts["Customer One"].group_path == [
            {"name": "Trade Receivables", "reserved_name": "Sundry Debtors"}, CURRENT_ASSETS,
        ]
        assert accounts["Fixed Deposit 001"].group_path == [
            {"name": "Term Deposits", "reserved_name": ""}, CURRENT_ASSETS,
        ]
        assert accounts["Profit & Loss A/c"].group_path is None
        assert account_in_group(accounts["Customer One"], "Sundry Debtors")
        assert account_in_group(accounts["Petty Cash"], "Cash-in-hand")
        assert account_in_group(accounts["Fixed Deposit 001"], "Current Assets")
        assert not account_in_group(accounts["Fixed Deposit 001"], "Term Deposits")  # user-created, not reserved
    finally:
        session.close()


def test_account_in_group_rules():
    custom_provisions = {"group_name": "Provisions", "group_path": [{"name": "Provisions", "reserved_name": ""}, CURRENT_ASSETS]}
    assert not account_in_group(custom_provisions, "Provisions")
    assert account_in_group(custom_provisions, "Current Assets")
    assert account_in_group({"group_name": "Suspense A/c", "group_path": None}, "Suspense Account")
    assert account_in_group({"group_name": "cash-in-hand"}, "Cash-in-hand")
    assert account_in_group({"group_name": "X", "group_path": [{"name": "Sundry Debtors"}, {"name": "Current Assets"}]}, "Sundry Debtors")
    assert not account_in_group({"group_name": "Sundry Debtors"}, "Sundry Creditors")
    assert account_group_path(["Cash-in-Hand", "Current Assets", "Primary"]) == [{"name": "Cash-in-Hand"}, {"name": "Current Assets"}]
    assert account_group_path(["Primary"]) is None


def test_rules_fire_on_real_tally_group_shapes():
    debtor = _account(1, "Customer One", [{"name": "Trade Receivables", "reserved_name": "Sundry Debtors"}, CURRENT_ASSETS])
    cash = _account(2, "Petty Cash", [{"name": "Cash-in-Hand", "reserved_name": "Cash-in-Hand"}, CURRENT_ASSETS])
    bank = _account(3, "Example Bank Current A/c", [
        {"name": "Bank A/C", "reserved_name": ""}, {"name": "Bank Accounts", "reserved_name": "Bank Accounts"}, CURRENT_ASSETS,
    ])
    suspense = _account(4, "Unclassified", [{"name": "Suspense A/c", "reserved_name": "Suspense A/c"}], normal="any")
    accounts = [debtor, cash, bank, suspense]
    snapshots = [_snapshot(1, "-500"), _snapshot(2, "-10"), _snapshot(3, "-20"), _snapshot(4, "5")]
    entity = _entity()

    assert [e.ledger_account_id for e in debtor_credit_balance(entity, accounts, snapshots, START, END)] == [1]
    assert [e.ledger_account_id for e in negative_cash_balance(entity, accounts, snapshots, START, END)] == [2]
    assert [e.ledger_account_id for e in current_account_credit_balance(entity, accounts, snapshots, START, END)] == [3]
    assert [e.ledger_account_id for e in suspense_account_nonzero(entity, accounts, snapshots, START, END)] == [4]
    # Cash, debtors and current bank accounts are left to their dedicated rules
    flagged = {e.ledger_account_id for e in check_normal_balance(entity, accounts, snapshots, START, END)}
    assert flagged == set()


def test_tds_check_counts_creditors_and_tds_under_custom_groups():
    creditor = _account(1, "Supplier One", [
        {"name": "Trade Payables", "reserved_name": "Sundry Creditors"},
        {"name": "Current Liabilities", "reserved_name": "Current Liabilities"},
    ], normal="credit")
    snapshots = [_snapshot(1, "-1000")]
    assert len(tds_liability_check(_entity(), [creditor], snapshots, START, END)) == 1
    tds = _account(2, "TDS Payable", [
        {"name": "Statutory Dues", "reserved_name": ""},
        {"name": "Duties & Taxes", "reserved_name": "Duties & Taxes"},
        {"name": "Current Liabilities", "reserved_name": "Current Liabilities"},
    ], normal="credit")
    assert tds_liability_check(_entity(), [creditor, tds], snapshots + [_snapshot(2, "-100")], START, END) == []


def _one_ledger(closing: bytes, report: bytes) -> bytes:
    return (b"<ENVELOPE><HEADER><STATUS>1</STATUS></HEADER><BODY><DATA>" + report
            + b'<LEDGER NAME="Cash"><PARENT>Cash-in-Hand</PARENT><OPENINGBALANCE>0.00</OPENINGBALANCE>'
            + closing + b"</LEDGER></DATA></BODY></ENVELOPE>")


@pytest.mark.parametrize("report", [b"", b"<REPORTNAME>Trial Balance</REPORTNAME>"])
def test_empty_closing_balance_element_is_a_zero_balance(report):
    (ledger,) = _parse(_one_ledger(b'<CLOSINGBALANCE TYPE="Amount"></CLOSINGBALANCE>', report))["ledgers"]
    assert ledger["closing_balance"] == 0


def test_missing_closing_balance_element_is_still_rejected_in_a_trial_balance_report():
    with pytest.raises(TallyConnectorError, match="missing CLOSINGBALANCE"):
        _parse(_one_ledger(b"", b"<REPORTNAME>Trial Balance</REPORTNAME>"))
    assert _parse(_one_ledger(b"", b""))["ledgers"][0]["closing_balance"] is None
