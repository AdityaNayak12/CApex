import time
from datetime import date, timedelta
from decimal import Decimal

import pytest

from app.audit.reconciliations import match_gst, ReconciliationKind
from app.db.models import Entity, JournalEntry, JournalLine, LedgerAccount
from app.rules.forensics import run_forensic_checks

START = date(2025, 4, 1)
END = date(2026, 3, 31)

def _generate_journal_entries(count: int):
    entries = []
    # Create some accounts
    accounts = {
        1: LedgerAccount(id=1, entity_id=1, name="Expense", group_name="Expenses", normal_balance="debit"),
        2: LedgerAccount(id=2, entity_id=1, name="Bank", group_name="Assets", normal_balance="debit")
    }
    
    current_date = START
    days_in_year = (END - START).days + 1
    
    for i in range(1, count + 1):
        # distributed evenly across the year
        posting_date = START + timedelta(days=(i % days_in_year))
        
        amount = Decimal("100.00")
        if i % 100 == 0:
            amount = Decimal("1000.00") # round numbers for forensic rules
            
        line1 = JournalLine(id=i*2-1, journal_entry_id=i, ledger_account_id=1,
                           source_row_number=1, amount=amount, side="debit", text="Test",
                           reference=f"REF-{i}", ledger_account=accounts[1])
        line2 = JournalLine(id=i*2, journal_entry_id=i, ledger_account_id=2,
                           source_row_number=2, amount=amount, side="credit", text="Test",
                           reference=f"REF-{i}", ledger_account=accounts[2])
                           
        entry = JournalEntry(id=i, entity_id=1, import_batch_id=1,
                            source_document_id=f"DOC-{i}", posting_date=posting_date,
                            document_date=posting_date, document_type="invoice",
                            narration=f"Entry {i}", lines=[line1, line2])
        entries.append(entry)
    return entries

@pytest.fixture
def scale_entity():
    return Entity(id=1, name="ScaleTestEntity", materiality_threshold=Decimal("100"))

@pytest.fixture
def scale_journal_entries():
    # 5000 entries * 2 lines = 10000 lines
    return _generate_journal_entries(5000)

@pytest.fixture
def scale_gst_data():
    source = []
    book = []
    for i in range(1, 5001):
        # 10% exceptions, rest matches
        if i % 10 == 0:
            source.append({
                "row_id": f"s-{i}",
                "invoice_number": f"INV-{i}",
                "invoice_date": "2025-05-01",
                "gstin": "27abcd1234e1z5",
                "taxable_amount": "1000",
                "tax_amount": "180",
                "tax_rate": "18",
            })
            # No book entry (MISSING) or altered amount (AMOUNT_MISMATCH)
            if i % 20 == 0:
                book.append({
                    "row_id": f"b-{i}",
                    "invoice_number": f"INV-{i}",
                    "invoice_date": "2025-05-01",
                    "gstin": "27abcd1234e1z5",
                    "taxable_amount": "1000",
                    "tax_amount": "190", # diff amount
                    "tax_rate": "18",
                })
        else:
            source.append({
                "row_id": f"s-{i}",
                "invoice_number": f"INV-{i}",
                "invoice_date": "2025-05-01",
                "gstin": "27abcd1234e1z5",
                "taxable_amount": "1000",
                "tax_amount": "180",
                "tax_rate": "18",
            })
            book.append({
                "row_id": f"b-{i}",
                "invoice_number": f"INV-{i}",
                "invoice_date": "2025-05-01",
                "gstin": "27abcd1234e1z5",
                "taxable_amount": "1000",
                "tax_amount": "180",
                "tax_rate": "18",
            })
    return source, book


def test_forensic_rules_scale(scale_entity, scale_journal_entries):
    start_time = time.time()
    
    findings = run_forensic_checks(
        scale_entity, 
        scale_journal_entries, 
        START, 
        END, 
        {"period_end_days": 3, "backdated_days": 30, "round_value_min": "1000", "round_value_divisor": "1000"}
    )
    
    duration = time.time() - start_time
    # Should complete within a reasonable time, e.g. 5 seconds
    assert duration < 30.0, f"Forensics took {duration:.2f}s, exceeding limits"
    assert len(findings) > 0


def test_reconciliation_scale(scale_gst_data):
    source, book = scale_gst_data
    
    start_time = time.time()
    result = match_gst(source, book, kind=ReconciliationKind.GST_2B_PURCHASES)
    duration = time.time() - start_time
    
    # Should complete within a reasonable time
    assert duration < 30.0, f"Reconciliation took {duration:.2f}s, exceeding limits"
    
    # Ensure totals are correct
    assert result.source_total == Decimal("1180") * 5000
    assert result.source_total == result.matched_total + result.exception_total
