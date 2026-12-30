from datetime import date, timedelta
from decimal import Decimal

import pytest

from app.audit.analytics import (
    AnalyticsRow,
    build_account_rollforward,
    build_ageing,
    build_lead_schedule,
    build_schedule_iii,
)


@pytest.fixture
def dataset():
    return {
        "entity_id": 1,
        "financial_year": 2025,
        "dataset_fingerprint": "d" * 64,
        "accounts": [
            {"id": 1, "external_code": "1000", "name": "Cash", "group_name": "Bank Accounts"},
            {"id": 2, "external_code": "4000", "name": "Sales", "group_name": "Sales Accounts"},
            {"id": 3, "external_code": "1200", "name": "Customer A", "group_name": "Sundry Debtors"},
        ],
        "mappings": [
            {"id": 1, "ledger_account_id": 1, "financial_year": 2025, "review_state": "APPROVED", "statement_section": "balance_sheet", "line_item": "Bank Accounts"},
            {"id": 2, "ledger_account_id": 2, "financial_year": 2025, "review_state": "APPROVED", "statement_section": "profit_loss", "line_item": "Revenue"},
            {"id": 3, "ledger_account_id": 3, "financial_year": 2025, "review_state": "APPROVED", "statement_section": "balance_sheet", "line_item": "Trade receivables"},
        ],
        "snapshots": [
            {
                "ledger_account_id": 1,
                "opening_balance": "100.00",
                "total_debits": "50.00",
                "total_credits": "20.00",
                "closing_balance": "130.00",
                "period_start": "2025-04-01",
                "period_end": "2026-03-31",
            },
            {
                "ledger_account_id": 2,
                "opening_balance": "0.00",
                "total_debits": "0.00",
                "total_credits": "75.00",
                "closing_balance": "-75.00",
                "period_start": "2025-04-01",
                "period_end": "2026-03-31",
            },
            {
                "ledger_account_id": 3,
                "opening_balance": "200.00",
                "total_debits": "0.00",
                "total_credits": "25.00",
                "closing_balance": "175.00",
                "period_start": "2025-04-01",
                "period_end": "2026-03-31",
            },
        ],
    }


def test_rollforward_uses_canonical_balance_identity(dataset):
    row = build_account_rollforward(dataset)[0]

    assert row.closing_balance == row.opening_balance + row.period_movement
    assert row.source_refs[0]["kind"] == "trial_balance_snapshot"


def test_lead_schedule_groups_balance_sheet_and_profit_loss(dataset):
    balance_sheet = build_lead_schedule(dataset, statement="balance_sheet")
    profit_loss = build_lead_schedule(dataset, statement="profit_loss")

    assert {row.line_item for row in balance_sheet} == {"Bank Accounts", "Trade receivables"}
    assert [row.closing_balance for row in profit_loss] == [Decimal("-75.00")]


def test_ageing_uses_due_dates_and_buckets(dataset):
    rows = [
        {"account": "Customer A", "amount": "100", "due_date": date(2026, 3, 1), "source_ref": "JL-1"},
        {"account": "Customer A", "amount": "200", "due_date": date(2025, 10, 1), "source_ref": "JL-2"},
    ]

    result = build_ageing(rows, as_of=date(2026, 3, 31))

    assert result["status"] == "ready"
    assert result["buckets"]["0-30"] == Decimal("100")
    assert result["buckets"]["151-365"] == Decimal("200")


def test_ageing_explicitly_reports_missing_due_date():
    result = build_ageing([{"account": "Customer A", "amount": "100"}], as_of=date(2026, 3, 31))

    assert result["status"] == "unsupported"
    assert "due_date" in result["missing_inputs"]


def test_ageing_uses_the_journal_lines_due_date_over_its_voucher_date():
    source = _journal((date(2025, 6, 1), 1, "debit", "125"))
    source["journal_entries"][0]["lines"][0].update(customer="Customer A", due_date=date(2026, 3, 1))

    result = build_ageing(source, as_of=AS_OF, kind="receivables", rollforward=[_party(1, "Trade receivables", "125")])

    assert result["status"] == "ready" and result["basis"] == "due_date_fifo"
    assert result["buckets"]["0-30"] == Decimal("125.00")
    assert result["rows"][0]["aged_from"] == date(2026, 3, 1)


def test_ageing_with_empty_active_batches_does_not_use_stale_journal_lines():
    result = build_ageing(
        {
            "active_batch_ids": [],
            "journal_entries": [{"lines": [{"id": 99, "customer": "Stale", "amount": "500", "dimensions": {"due_date": "2026-03-01"}}]}],
        },
        as_of=date(2026, 3, 31),
        kind="receivables",
    )

    assert result["status"] == "unsupported"
    assert "active_source_batches" in result["missing_inputs"]
    assert result["rows"] == []


def test_mapping_precedence_ignores_older_year_mapping(dataset):
    dataset["engagement_id"] = 77
    dataset["mappings"] = [
        {"id": 1, "ledger_account_id": 1, "engagement_id": None, "financial_year": 2024, "review_state": "APPROVED", "statement_section": "profit_loss", "line_item": "Old year"},
        {"id": 2, "ledger_account_id": 1, "engagement_id": 88, "financial_year": 2025, "review_state": "APPROVED", "statement_section": "balance_sheet", "line_item": "Foreign engagement"},
        {"id": 3, "ledger_account_id": 1, "engagement_id": 77, "financial_year": None, "review_state": "APPROVED", "statement_section": "balance_sheet", "line_item": "Yearless engagement"},
        {"id": 4, "ledger_account_id": 1, "engagement_id": None, "financial_year": 2025, "review_state": "APPROVED", "statement_section": "balance_sheet", "line_item": "Global current year"},
        {"id": 5, "ledger_account_id": 1, "engagement_id": 77, "financial_year": 2025, "review_state": "APPROVED", "statement_section": "balance_sheet", "line_item": "Engagement current year"},
    ]

    rows = build_account_rollforward(dataset)

    assert rows[0].line_item == "Engagement current year"
    dataset["mappings"] = [dataset["mappings"][0], dataset["mappings"][1], dataset["mappings"][2]]
    assert build_account_rollforward(dataset)[0].line_item is None


def test_mapping_lookup_matches_by_code_and_stays_linear_on_a_fully_mapped_book():
    import time

    n = 3000
    dataset = {
        "engagement_id": 77,
        "financial_year": 2025,
        "accounts": [{"id": i, "external_code": f"L{i}", "name": f"Ledger {i}"} for i in range(n)],
        "snapshots": [{"ledger_account_id": i, "opening_balance": 0, "total_debits": 1, "total_credits": 0, "closing_balance": 1} for i in range(n)],
        # Matched by code, not id: the lookup must keep both routes the scan had.
        "mappings": [{"id": i, "ledger_account_id": None, "account_code": f"L{i}", "engagement_id": 77, "financial_year": 2025, "review_state": "APPROVED", "statement_section": "balance_sheet", "line_item": f"Item {i}"} for i in range(n)],
    }

    started = time.perf_counter()
    rows = build_account_rollforward(dataset)

    assert time.perf_counter() - started < 2  # the per-ledger scan took about 8 s here
    assert {row.account_id: row.line_item for row in rows} == {i: f"Item {i}" for i in range(n)}


def test_legacy_group_name_requires_reviewed_mapping(dataset):
    dataset.pop("mappings")

    report = build_schedule_iii(dataset)

    assert report["balance_sheet"] == []
    assert len(report["mapping_exceptions"]) == 3
    assert "account_mappings" in report["missing_inputs"]


def test_trend_missing_inputs_are_propagated_to_top_level(dataset):
    report = build_schedule_iii(dataset)

    assert "journal_entries" in report["missing_inputs"]
    assert report["monthly_trends"]["status"] == "unsupported"
    assert report["quarterly_trends"]["status"] == "unsupported"


def test_schedule_iii_exposes_missing_mapping_without_inventing_group(dataset):
    dataset["accounts"].append({"id": 4, "external_code": "9999", "name": "Unmapped", "group_name": None})
    dataset["snapshots"].append(
        {
            "ledger_account_id": 4,
            "opening_balance": "10",
            "total_debits": "0",
            "total_credits": "0",
            "closing_balance": "10",
        }
    )

    report = build_schedule_iii(dataset)

    assert report["status"] == "partial"
    assert report["missing_inputs"]
    assert report["mapping_exceptions"][0]["account_id"] == 4


def test_schedule_iii_variance_finding_keeps_dataset_lineage(dataset):
    dataset["prior_snapshots"] = [
        {
            "ledger_account_id": 1,
            "opening_balance": "100",
            "total_debits": "0",
            "total_credits": "0",
            "closing_balance": "100",
        }
    ]
    dataset["variance_threshold"] = Decimal("1")

    report = build_schedule_iii(dataset)

    assert report["variance_findings"]
    finding = report["variance_findings"][0]
    assert finding["source_reference"]["dataset_fingerprint"] == "d" * 64
    assert finding["rule_name"] == "analytics_variance"


def test_schedule_iii_preserves_entity_scope(dataset):
    dataset["entity_id"] = 7

    report = build_schedule_iii(dataset, entity_id=7)

    assert report["entity_id"] == 7

    with pytest.raises(ValueError, match="entity"):
        build_schedule_iii(dataset, entity_id=8)


def test_analytics_route_is_organization_scoped(db_session_fixture):
    from conftest import TestingSessionLocal
    from app.auth.security import create_access_token, hash_password
    from app.audit.planning import Engagement
    from app.db.models import Entity, Organization, User
    from app.main import app
    from fastapi.testclient import TestClient

    db = TestingSessionLocal()
    first_org = Organization(name="First firm")
    second_org = Organization(name="Second firm")
    db.add_all([first_org, second_org])
    db.flush()
    first_user = User(
        organization_id=first_org.id,
        email="first-analytics@example.com",
        hashed_password=hash_password("password-123"),
        email_verified=True,
    )
    first_entity = Entity(organization_id=first_org.id, name="First client", materiality_threshold=Decimal("100"))
    second_entity = Entity(organization_id=second_org.id, name="Second client", materiality_threshold=Decimal("100"))
    db.add_all([first_user, first_entity, second_entity])
    db.flush()
    foreign_engagement = Engagement(organization_id=second_org.id, entity_id=second_entity.id, name="Foreign engagement")
    db.add(foreign_engagement)
    db.commit()
    token = create_access_token(first_user.id, first_org.id)
    response = TestClient(app).get(
        f"/engagements/{foreign_engagement.id}/analytics",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 404


def test_analytics_route_returns_source_backed_schedule_and_mapping(db_session_fixture):
    from conftest import TestingSessionLocal
    from app.auth.security import create_access_token, hash_password
    from app.audit.planning import Engagement
    from app.db.models import AuditException, Entity, FinancialPeriod, ImportBatch, LedgerAccount, Organization, ScrutinyRun, TrialBalanceSnapshot, User
    from app.main import app
    from fastapi.testclient import TestClient

    db = TestingSessionLocal()
    organization = Organization(name="Analytics firm")
    db.add(organization)
    db.flush()
    user = User(
        organization_id=organization.id,
        email="analytics@example.com",
        hashed_password=hash_password("password-123"),
        email_verified=True,
    )
    entity = Entity(organization_id=organization.id, name="Analytics client", materiality_threshold=Decimal("100"))
    db.add_all([user, entity])
    db.flush()
    engagement = Engagement(
        organization_id=organization.id,
        entity_id=entity.id,
        name="FY25 analytics",
        period_start=date(2025, 4, 1),
        period_end=date(2026, 3, 31),
    )
    account = LedgerAccount(entity_id=entity.id, external_code="1100", name="Cash", group_name="Bank Accounts")
    db.add_all([engagement, account])
    db.flush()
    period = FinancialPeriod(entity_id=entity.id, period_start=date(2025, 4, 1), period_end=date(2026, 3, 31), source="xlsx_trial_balance")
    db.add(period)
    db.flush()
    batch = ImportBatch(entity_id=entity.id, financial_period_id=period.id, source="xlsx_trial_balance", original_filename="analytics.xlsx", content_sha256="a" * 64, status="ACTIVE")
    db.add(batch)
    db.flush()
    db.add(TrialBalanceSnapshot(
        import_batch_id=batch.id,
        entity_id=entity.id,
        ledger_account_id=account.id,
        period_start=date(2025, 4, 1),
        period_end=date(2026, 3, 31),
        opening_balance=Decimal("100"),
        total_debits=Decimal("25"),
        total_credits=Decimal("5"),
        closing_balance=Decimal("120"),
    ))
    db.add(ScrutinyRun(entity_id=entity.id, financial_period_id=period.id, status="COMPLETED"))
    stale = AuditException(
        entity_id=entity.id,
        period_start=date(2025, 4, 1),
        period_end=date(2026, 3, 31),
        rule_name="MANUAL-NULL-RUN",
        rule_id="MANUAL-NULL-RUN",
        rule_version="1",
        severity="warning",
        message="stale null-run exception",
        status="open",
    )
    db.add(stale)
    # Rows an earlier version wrote per unmapped ledger: one untouched, one a reviewer picked up.
    untouched, worked = (
        AuditException(
            engagement_id=engagement.id, entity_id=entity.id, period_start=date(2025, 4, 1), period_end=date(2026, 3, 31), rule_name="analytics_mapping",
            rule_id="ANALYTICS-MAPPING", rule_version="analytics-v1", severity="warning", message="not mapped", ledger_account_id=account.id, status=state,
        )
        for state in ("open", "assigned")
    )
    db.add_all([untouched, worked])
    db.commit()
    untouched_id, worked_id = untouched.id, worked.id
    token = create_access_token(user.id, organization.id)
    client = TestClient(app)
    response = client.get(f"/engagements/{engagement.id}/analytics", headers={"Authorization": f"Bearer {token}"})

    assert response.status_code == 200
    assert response.json()["balance_sheet"] == []

    pnl_endpoint = client.get(f"/engagements/{engagement.id}/analytics/lead-schedule?statement=profit_loss", headers={"Authorization": f"Bearer {token}"})
    assert pnl_endpoint.status_code == 200
    assert pnl_endpoint.json()["rows"] == []

    findings = client.get(f"/engagements/{engagement.id}/findings", headers={"Authorization": f"Bearer {token}"})
    assert findings.status_code == 200
    assert all(row["rule_id"] != "MANUAL-NULL-RUN" for row in findings.json())
    # The unmapped ledger is a count, not a finding; only the row someone worked on is still listed.
    assert [row["id"] for row in findings.json() if row["rule_id"] == "ANALYTICS-MAPPING"] == [worked_id]
    assert client.get(f"/engagements/{engagement.id}/findings/{untouched_id}", headers={"Authorization": f"Bearer {token}"}).status_code == 404
    summary = client.get(f"/engagements/{engagement.id}/findings/summary", headers={"Authorization": f"Bearer {token}"}).json()
    assert (summary["total"], summary["unmapped_ledgers"]) == (1, 1)
    analytics_finding = findings.json()[0]
    reviewed = client.patch(
        f"/engagements/{engagement.id}/findings/{analytics_finding['id']}",
        headers={"Authorization": f"Bearer {token}"},
        json={"status": "investigating"},
    )
    assert reviewed.status_code == 200
    assert reviewed.json()["status"] == "investigating"
    findings_after_review = client.get(f"/engagements/{engagement.id}/findings", headers={"Authorization": f"Bearer {token}"})
    assert sum(row["id"] == analytics_finding["id"] for row in findings_after_review.json()) == 1
    assert next(row for row in findings_after_review.json() if row["id"] == analytics_finding["id"])["status"] == "investigating"
    stale_update = client.patch(
        f"/engagements/{engagement.id}/findings/{stale.id}",
        headers={"Authorization": f"Bearer {token}"},
        json={"status": "investigating"},
    )
    assert stale_update.status_code == 404

    mapping = client.post(
        f"/engagements/{engagement.id}/analytics/mappings",
        headers={"Authorization": f"Bearer {token}"},
        json={"ledger_account_id": account.id, "statement_section": "balance_sheet", "line_item": "Cash and cash equivalents", "review_state": "APPROVED"},
    )
    assert mapping.status_code == 201
    assert mapping.json()["review_state"] == "APPROVED"
    assert client.get(f"/engagements/{engagement.id}/findings/summary", headers={"Authorization": f"Bearer {token}"}).json()["unmapped_ledgers"] == 0
    refreshed = client.get(f"/engagements/{engagement.id}/analytics", headers={"Authorization": f"Bearer {token}"})
    assert refreshed.status_code == 200
    assert refreshed.json()["balance_sheet"][0]["closing_balance"] == 120.0

    # A repeat visit has nothing new to persist, so it must not write.
    from conftest import engine
    from sqlalchemy import event

    statements = []
    record = lambda conn, cursor, statement, *args: statements.append(statement)  # noqa: E731
    event.listen(engine, "before_cursor_execute", record)
    try:
        assert client.get(f"/engagements/{engagement.id}/analytics", headers={"Authorization": f"Bearer {token}"}).status_code == 200
    finally:
        event.remove(engine, "before_cursor_execute", record)
    assert not [q for q in statements if q.lstrip().upper().startswith(("INSERT", "UPDATE"))]

def test_opening_balance_continuity_mismatch_in_analytics(dataset):
    dataset["prior_snapshots"] = [
        {
            "ledger_account_id": 1,
            "opening_balance": "100",
            "total_debits": "0",
            "total_credits": "0",
            "closing_balance": "100", # Prior closing = 100
        }
    ]
    # Deliberate mismatch
    dataset["snapshots"] = [
        {
            "ledger_account_id": 1,
            "opening_balance": "90",  # Current opening = 90
            "total_debits": "10",
            "total_credits": "0",
            "closing_balance": "100",
        }
    ]
    
    # Run analytics
    report = build_schedule_iii(dataset)
    
    # It should flag the mismatch. Let's see if it outputs a finding for opening_balance_continuity.
    # Currently, `build_schedule_iii` generates `variance_findings` based on closing balance variance.
    # If the analytics module is supposed to flag opening balance mismatch, we need to assert it here.
    # Let's run this test to see if it fails.
    assert "continuity_findings" in report
    assert len(report["continuity_findings"]) == 1
    assert report["continuity_findings"][0]["rule_name"] == "opening_balance_continuity"


AS_OF = date(2026, 3, 31)


def _party(account_id, line_item, closing, name="Customer A"):
    return AnalyticsRow(account_id=account_id, account_name=name, line_item=line_item, closing_balance=Decimal(closing), source_refs=[{"kind": "trial_balance_snapshot", "id": 9}])


def _journal(*postings, **extra):
    return {
        "period_start": date(2025, 4, 1),
        "journal_entries": [{"posting_date": when, "lines": [{"ledger_account_id": account, "side": side, "amount": amount}]} for when, account, side, amount in postings],
        **extra,
    }


def test_ageing_falls_back_to_voucher_dates_for_mapped_trade_receivables():
    source = _journal((date(2026, 3, 20), 1, "debit", "100"), (date(2025, 6, 1), 1, "debit", "150"))

    result = build_ageing(source, as_of=AS_OF, kind="receivables", rollforward=[_party(1, "Trade receivables", "300")])

    assert result["status"] == "ready"
    assert result["basis"] == "voucher_date_fifo"
    # Newest 100 is 11 days old; 150 from 1 Jun is 303 days; the 50 brought forward is aged from 31 Mar 2025.
    assert result["buckets"]["0-30"] == Decimal("100.00")
    assert result["buckets"]["151-365"] == Decimal("200.00")
    assert result["total"] == Decimal("300.00")
    assert [row["from_opening"] for row in result["rows"]] == [False, False, True]
    assert [row["aged_from"] for row in result["rows"]] == [date(2026, 3, 20), date(2025, 6, 1), date(2025, 3, 31)]


def test_voucher_date_ageing_of_payables_uses_credit_postings_and_balances():
    source = _journal((date(2026, 3, 1), 2, "credit", "80"), (date(2026, 3, 5), 2, "debit", "500"))

    result = build_ageing(source, as_of=AS_OF, kind="payables", rollforward=[_party(2, "Trade payables", "-80", "Supplier B")])

    assert result["status"] == "ready"
    assert result["rows"][0]["age_days"] == 30
    assert result["buckets"]["0-30"] == Decimal("80.00")
    assert result["total"] == Decimal("80.00")


def test_voucher_date_ageing_leaves_balances_on_the_wrong_side_out():
    source = _journal((date(2026, 3, 20), 1, "debit", "100"))

    result = build_ageing(source, as_of=AS_OF, kind="receivables", rollforward=[_party(1, "Trade receivables", "-40")])

    assert result["status"] == "ready"
    assert result["total"] == Decimal("0.00")
    assert result["opposite_side_balances"] == Decimal("40.00")


def test_voucher_date_ageing_needs_a_reviewed_trade_mapping_and_active_batches():
    source = _journal((date(2026, 3, 20), 1, "debit", "100"))

    unmapped = build_ageing(source, as_of=AS_OF, kind="receivables", rollforward=[_party(1, None, "100")])
    no_batches = build_ageing({**source, "active_batch_ids": []}, as_of=AS_OF, kind="receivables", rollforward=[_party(1, "Trade receivables", "100")])

    assert unmapped["status"] == "unsupported"
    assert no_batches["status"] == "unsupported"


def _control(closing, *postings):
    """A payables control account (ledger 2) whose lines name their supplier."""
    source = _journal(*((when, 2, side, amount) for _, when, side, amount in postings))
    for entry, (supplier, *_) in zip(source["journal_entries"], postings):
        entry["lines"][0]["supplier"] = supplier
    return build_ageing(source, as_of=AS_OF, kind="payables", rollforward=[_party(2, "Trade payables", closing, "Creditors control")])


def _aged(result):
    return [(row["account"], row["amount"], row["aged_from"]) for row in result["rows"]]


APRIL, MARCH, PAID = date(2025, 4, 10), date(2026, 3, 10), date(2026, 3, 28)


def test_a_control_account_is_aged_supplier_by_supplier():
    # A's April bill is unpaid and B's March bill is paid. Pooled, the paid March bill would make the balance look new.
    result = _control("-100", ("Vendor A", APRIL, "credit", "100"), ("Vendor B", MARCH, "credit", "100"), ("vendor  b", PAID, "debit", "100"))

    assert _aged(result) == [("Vendor A", Decimal("100.00"), APRIL)]
    assert result["buckets"]["151-365"] == result["total"] == Decimal("100.00")
    assert result["unidentified"] == result["opposite_side_balances"] == Decimal("0.00")


def test_an_advance_to_one_supplier_is_not_netted_against_another():
    result = _control("-60", ("Vendor A", APRIL, "credit", "100"), ("Vendor B", PAID, "debit", "40"))

    assert _aged(result) == [("Vendor A", Decimal("100.00"), APRIL)]
    assert result["opposite_side_balances"] == Decimal("40.00") and result["unidentified"] == Decimal("0.00")


def test_an_opening_balance_the_books_do_not_split_by_supplier_is_shown_apart():
    # Closing 130 = opening 80 + A's 100 - 50 paid by B. B's payment clears opening, so 30 is left that names nobody.
    result = _control("-130", ("Vendor A", APRIL, "credit", "100"), ("Vendor B", PAID, "debit", "50"))

    assert _aged(result) == [("Vendor A", Decimal("100.00"), APRIL), ("Party not identified", Decimal("30.00"), date(2025, 3, 31))]
    assert result["unidentified"] == Decimal("30.00") and result["total"] == Decimal("130.00")


def test_invoices_and_payments_naming_no_supplier_are_shown_apart():
    named = (("Vendor A", APRIL, "credit", "100"), ("Vendor B", MARCH, "credit", "20"))
    invoice = _control("-190", *named, (None, MARCH, "credit", "70"))
    assert ("Party not identified", Decimal("70.00"), MARCH) in _aged(invoice)
    assert invoice["unidentified"] == Decimal("70.00") and invoice["total"] == Decimal("190.00")

    # The unnamed payment clears the oldest bill first and is still reported.
    payment = _control("-50", *named, (" ", PAID, "debit", "70"))
    assert _aged(payment) == [("Vendor A", Decimal("30.00"), APRIL), ("Vendor B", Decimal("20.00"), MARCH)]
    assert payment["unidentified"] == Decimal("70.00") and payment["opposite_side_balances"] == Decimal("0.00")

    # An unnamed invoice does not cancel out silently against another supplier's advance.
    both = _control("-20", ("Vendor A", APRIL, "debit", "100"), ("Vendor B", MARCH, "credit", "20"), (None, MARCH, "credit", "100"))
    assert both["unidentified"] == both["opposite_side_balances"] == Decimal("100.00")


def test_a_ledger_naming_one_supplier_is_that_suppliers_own_account():
    # The payment line has no name, as in many dumps, but the ledger holds a single supplier.
    result = _control("-100", ("Vendor A", APRIL, "credit", "500"), (None, PAID, "debit", "450"))

    assert _aged(result) == [("Creditors control", Decimal("100.00"), APRIL)]
    assert result["unidentified"] == Decimal("0.00")


def test_party_parts_always_add_up_to_the_balance():
    import random
    from app.financials.ageing import party_parts

    rng = random.Random(7)
    for _ in range(2000):
        postings = [(rng.choice(["A", "a ", "B", "C", None, ""]), date(2025, 4, 1) + timedelta(days=rng.randrange(365)), Decimal(rng.randrange(-300, 301))) for _ in range(rng.randrange(8))]
        balance = Decimal(rng.randrange(-500, 501))
        parts, unidentified, wrong_side = party_parts(balance, postings, date(2025, 3, 31))
        assert sum((part[2] for part in parts), Decimal("0")) - wrong_side == balance
        assert all(part[2] > 0 for part in parts) and unidentified >= 0 and wrong_side >= 0


def test_explicit_due_dates_win_over_the_voucher_date_fallback():
    source = {"receivables_ageing_rows": [{"account": "Customer A", "amount": "100", "due_date": date(2026, 3, 1)}], **_journal((date(2025, 6, 1), 1, "debit", "100"))}

    result = build_ageing(source, as_of=AS_OF, kind="receivables", rollforward=[_party(1, "Trade receivables", "100")])

    assert "basis" not in result
    assert result["buckets"]["0-30"] == Decimal("100.00")


@pytest.mark.parametrize("metadata, expected", [
    ({"due_date": "2025-07-01", "raw": "x" * 500}, date(2025, 7, 1)),
    ({"Net due date": "2025-07-01T00:00:00"}, date(2025, 7, 1)),  # SAP's header, a real Excel date
    ({"Due Date": "05/07/2025"}, date(2025, 7, 5)),  # day first
    ({"Due Date": "on receipt"}, None),
])
def test_dataset_keeps_due_date_but_not_line_metadata(db_session_fixture, metadata, expected):
    from conftest import TestingSessionLocal
    from app.audit.planning import Engagement
    from app.db.models import Entity, FinancialPeriod, ImportBatch, JournalEntry, JournalLine, LedgerAccount, Organization, TrialBalanceSnapshot
    from app.routers.analytics import _dataset_for_engagement

    db = TestingSessionLocal()
    organization = Organization(name="Dataset firm")
    db.add(organization)
    db.flush()
    entity = Entity(organization_id=organization.id, name="Dataset client", materiality_threshold=Decimal("100"))
    db.add(entity)
    db.flush()
    engagement = Engagement(organization_id=organization.id, entity_id=entity.id, name="FY25", period_start=date(2025, 4, 1), period_end=date(2026, 3, 31))
    account = LedgerAccount(entity_id=entity.id, external_code="1200", name="Debtor A", group_name="Sundry Debtors")
    period = FinancialPeriod(entity_id=entity.id, period_start=date(2025, 4, 1), period_end=date(2026, 3, 31), source="xlsx_trial_balance")
    db.add_all([engagement, account, period])
    db.flush()
    batch = ImportBatch(entity_id=entity.id, financial_period_id=period.id, source="xlsx_trial_balance", original_filename="d.xlsx", content_sha256="d" * 64, status="ACTIVE")
    db.add(batch)
    db.flush()
    db.add(TrialBalanceSnapshot(import_batch_id=batch.id, entity_id=entity.id, ledger_account_id=account.id, period_start=date(2025, 4, 1), period_end=date(2026, 3, 31), opening_balance=Decimal("0"), total_debits=Decimal("50"), total_credits=Decimal("0"), closing_balance=Decimal("50")))
    entry = JournalEntry(import_batch_id=batch.id, entity_id=entity.id, source_document_id="INV-1", posting_date=date(2025, 6, 1))
    entry.lines = [JournalLine(ledger_account_id=account.id, source_row_number=1, amount=Decimal("50"), side="debit", customer="Debtor A", dimensions={"due_date": ""}, source_metadata=metadata)]
    db.add(entry)
    db.commit()

    line = _dataset_for_engagement(db, engagement)["journal_entries"][0]["lines"][0]
    assert line["due_date"] == expected
    assert "source_metadata" not in line and "dimensions" not in line

    slim = _dataset_for_engagement(db, engagement, with_lines=False)
    assert slim["journal_entries"] == []
    assert [snap["closing_balance"] for snap in slim["snapshots"]] == [Decimal("50")]
    db.close()


def test_heavy_builds_run_one_at_a_time():
    import threading
    import time
    from app.routers.analytics import one_heavy_build_at_a_time

    running, peak = [0], [0]

    @one_heavy_build_at_a_time
    def build():
        running[0] += 1
        peak[0] = max(peak[0], running[0])
        time.sleep(0.05)
        running[0] -= 1

    threads = [threading.Thread(target=build) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert peak[0] == 1


def test_analytics_report_is_cached_until_its_inputs_change(db_session_fixture, monkeypatch):
    from conftest import TestingSessionLocal
    from app.auth.security import create_access_token, hash_password
    from app.audit.planning import Engagement
    from app.db.models import Entity, FinancialPeriod, ImportBatch, LedgerAccount, Organization, TrialBalanceSnapshot, User
    from app.main import app
    from app.routers import analytics as analytics_router
    from fastapi.testclient import TestClient

    db = TestingSessionLocal()
    organization = Organization(name="Cache firm")
    db.add(organization)
    db.flush()
    user = User(organization_id=organization.id, email="cache@example.com", hashed_password=hash_password("password-123"), email_verified=True)
    entity = Entity(organization_id=organization.id, name="Cache client", materiality_threshold=Decimal("100"))
    db.add_all([user, entity])
    db.flush()
    engagement = Engagement(organization_id=organization.id, entity_id=entity.id, name="FY25", period_start=date(2025, 4, 1), period_end=date(2026, 3, 31))
    account = LedgerAccount(entity_id=entity.id, external_code="1100", name="Cash", group_name="Bank Accounts")
    other = LedgerAccount(entity_id=entity.id, external_code="1200", name="Petty cash", group_name="Cash-in-Hand")
    period = FinancialPeriod(entity_id=entity.id, period_start=date(2025, 4, 1), period_end=date(2026, 3, 31), source="xlsx_trial_balance")
    db.add_all([engagement, account, other, period])
    db.flush()
    batch = ImportBatch(entity_id=entity.id, financial_period_id=period.id, source="xlsx_trial_balance", original_filename="tb.xlsx", content_sha256="a" * 64, status="ACTIVE")
    db.add(batch)
    db.flush()
    db.add(TrialBalanceSnapshot(
        import_batch_id=batch.id, entity_id=entity.id, ledger_account_id=account.id,
        period_start=date(2025, 4, 1), period_end=date(2026, 3, 31),
        opening_balance=Decimal("100"), total_debits=Decimal("25"), total_credits=Decimal("5"), closing_balance=Decimal("120"),
    ))
    db.commit()
    builds = []
    real_build = analytics_router.build_schedule_iii
    monkeypatch.setattr(analytics_router, "build_schedule_iii", lambda *a, **k: builds.append(1) or real_build(*a, **k))
    client = TestClient(app)
    auth = {"Authorization": f"Bearer {create_access_token(user.id, organization.id)}"}
    url = f"/engagements/{engagement.id}/analytics"

    first = client.get(url, headers=auth)
    assert first.status_code == 200
    etag = first.headers["ETag"]
    assert first.headers["Cache-Control"] == "private, no-cache"

    # Unchanged inputs: the browser's copy is still good, and nothing is rebuilt.
    unchanged = client.get(url, headers={**auth, "If-None-Match": etag})
    assert unchanged.status_code == 304
    assert unchanged.content == b""
    again = client.get(url, headers=auth)
    assert again.json() == first.json()
    assert client.get(f"{url}/rollforward", headers=auth).status_code == 200
    assert client.get(f"{url}/schedule-iii", headers=auth).json() == first.json()
    assert len(builds) == 1

    # A re-sync renames the ledger: the old ETag no longer matches and the report is rebuilt.
    account.name = "Cash at bank"
    db.commit()
    changed = client.get(url, headers={**auth, "If-None-Match": etag})
    assert changed.status_code == 200
    assert changed.headers["ETag"] != etag
    assert len(builds) == 2

    # So does a newly imported balance.
    db.add(TrialBalanceSnapshot(
        import_batch_id=batch.id, entity_id=entity.id, ledger_account_id=other.id,
        period_start=date(2025, 4, 1), period_end=date(2026, 3, 31),
        opening_balance=Decimal("0"), total_debits=Decimal("10"), total_credits=Decimal("0"), closing_balance=Decimal("10"),
    ))
    db.commit()
    assert client.get(url, headers={**auth, "If-None-Match": changed.headers["ETag"]}).status_code == 200
    assert len(builds) == 3
    db.close()
