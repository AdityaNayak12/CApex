from datetime import date
from decimal import Decimal


from app.db.models import Entity, JournalEntry, JournalLine, LedgerAccount, TrialBalanceSnapshot
from app.rules.compliance import run_compliance_checks
from app.rules.forensics import run_forensic_checks

START = date(2025, 4, 1)
END = date(2026, 3, 31)

def test_sa_550_related_party_finding():
    entity = Entity(id=1, name="Example", materiality_threshold=Decimal("1000"))
    account = LedgerAccount(id=1, entity_id=1, name="Director Loan", group_name="Related Party", normal_balance="credit")
    
    # Below materiality
    line1 = JournalLine(id=1, journal_entry_id=1, ledger_account_id=1, source_row_number=1, amount=Decimal("500"), side="credit", ledger_account=account)
    entry1 = JournalEntry(id=1, entity_id=1, import_batch_id=1, source_document_id="DOC-1", posting_date=START, document_type="journal", narration="Loan", lines=[line1])
    
    # Above materiality
    line2 = JournalLine(id=2, journal_entry_id=2, ledger_account_id=1, source_row_number=1, amount=Decimal("1500"), side="credit", ledger_account=account)
    entry2 = JournalEntry(id=2, entity_id=1, import_batch_id=1, source_document_id="DOC-2", posting_date=START, document_type="journal", narration="Loan", lines=[line2])

    findings = run_forensic_checks(entity, [entry1, entry2], START, END, {})
    
    related_party_findings = [f for f in findings if f.rule_name == "SA-550-RELATED-PARTY"]
    assert len(related_party_findings) == 1
    assert related_party_findings[0].journal_entry_id == 2
    assert related_party_findings[0].professional_reference == "SA 550 Related Parties"


def test_sa_570_going_concern_finding():
    entity = Entity(id=1, name="Example", materiality_threshold=Decimal("10000"))
    
    accounts = [
        LedgerAccount(id=1, entity_id=1, name="Cash", group_name="Current Assets", normal_balance="debit"),
        LedgerAccount(id=2, entity_id=1, name="Short Term Loan", group_name="Current Liabilities", normal_balance="credit"),
    ]
    
    snapshots = [
        TrialBalanceSnapshot(entity_id=1, ledger_account_id=1, period_start=START, period_end=END, opening_balance=Decimal("0"), closing_balance=Decimal("50000"), total_debits=Decimal("0"), total_credits=Decimal("0")),
        TrialBalanceSnapshot(entity_id=1, ledger_account_id=2, period_start=START, period_end=END, opening_balance=Decimal("0"), closing_balance=Decimal("-150000"), total_debits=Decimal("0"), total_credits=Decimal("0")),
    ]
    
    # Working capital = 50k - 150k = -100k
    # This is < 0 and absolute value > materiality (10k)
    findings = run_compliance_checks(entity, accounts, snapshots, START, END)
    
    gc_findings = [f for f in findings if f.rule_name == "SA-570-GOING-CONCERN"]
    assert len(gc_findings) == 1
    assert gc_findings[0].severity == "critical"
    assert gc_findings[0].status == "open"
    assert "Negative working capital of -100000.00" in gc_findings[0].message
    assert gc_findings[0].professional_reference == "SA 570 Going Concern"

def test_sa_570_going_concern_passing():
    entity = Entity(id=1, name="Example", materiality_threshold=Decimal("10000"))
    
    accounts = [
        LedgerAccount(id=1, entity_id=1, name="Cash", group_name="Current Assets", normal_balance="debit"),
        LedgerAccount(id=2, entity_id=1, name="Short Term Loan", group_name="Current Liabilities", normal_balance="credit"),
    ]
    
    snapshots = [
        TrialBalanceSnapshot(entity_id=1, ledger_account_id=1, period_start=START, period_end=END, opening_balance=Decimal("0"), closing_balance=Decimal("150000"), total_debits=Decimal("0"), total_credits=Decimal("0")),
        TrialBalanceSnapshot(entity_id=1, ledger_account_id=2, period_start=START, period_end=END, opening_balance=Decimal("0"), closing_balance=Decimal("-50000"), total_debits=Decimal("0"), total_credits=Decimal("0")),
    ]
    
    # Working capital = 150k - 50k = 100k
    # This is positive, so it shouldn't flag
    findings = run_compliance_checks(entity, accounts, snapshots, START, END)
    
    gc_findings = [f for f in findings if f.rule_name == "SA-570-GOING-CONCERN"]
    assert len(gc_findings) == 0


def test_sa_570_reads_current_from_one_group_name_at_a_time():
    def findings(*groups):
        accounts = [
            LedgerAccount(id=1, entity_id=1, name="Ledger", group_name=groups[0], group_path=[{"name": group} for group in groups], normal_balance="debit"),
            LedgerAccount(id=2, entity_id=1, name="Short Term Loan", group_name="Current Liabilities", normal_balance="credit"),
        ]
        snapshots = [
            TrialBalanceSnapshot(entity_id=1, ledger_account_id=number, period_start=START, period_end=END, opening_balance=Decimal("0"), closing_balance=Decimal(closing), total_debits=Decimal("0"), total_credits=Decimal("0"))
            for number, closing in ((1, "150000"), (2, "-50000"))
        ]
        entity = Entity(id=1, name="Example", materiality_threshold=Decimal("10000"))
        return [f for f in run_compliance_checks(entity, accounts, snapshots, START, END) if f.rule_name == "SA-570-GOING-CONCERN"]

    assert not findings("Stock", "Current Assets", "Assets")
    for spelling in ("Non-Current Assets", "NON_CURRENT_ASSETS", "NonCurrentAssets", "Non  Current Assets"):
        assert len(findings("Machinery", spelling, "Assets")) == 1, spelling
    assert len(findings("Current Projects", "Assets")) == 1
