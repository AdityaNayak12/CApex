# Task 6: Phase 4 Schedule III mapping and accounting analytics

## Outcome

Task 6 is complete. The slice adds a reviewer-owned `AccountMapping` model and ordered migration, canonical trial-balance roll-forwards and Schedule III lead schedules, prior-period comparison with lineage-backed variance findings, explicit unsupported/missing-input contracts for unavailable source dimensions, engagement-scoped analytics and mapping APIs, and a loading/error/empty-aware analytics workspace.

The implementation does not create a second ledger model. It derives balances from `TrialBalanceSnapshot`, account classification from `LedgerAccount` or reviewed `AccountMapping`, and optional analytics from canonical journal lines/dimensions.

## RED evidence

Before `backend/app/audit/analytics.py` existed:

```text
PYTHONPATH=. .venv/bin/pytest tests/test_audit_analytics.py -q
ERROR collecting tests/test_audit_analytics.py
ModuleNotFoundError: No module named 'app.audit.analytics'
```

## GREEN evidence

Focused analytics and API/organization-isolation tests:

```text
PYTHONPATH=. .venv/bin/pytest tests/test_audit_analytics.py -q
9 passed, 4 warnings
```

Full backend suite:

```text
PYTHONPATH=. .venv/bin/pytest -q
345 passed, 8 warnings in 64.71s
```

Frontend:

```text
npm test
9 tests passed

npm run build
TypeScript/Vite production build passed

npm run lint
oxlint passed
```

Additional gates:

```text
PYTHONPATH=. .venv/bin/python -m compileall -q app tests
exit 0

DATABASE_URL="sqlite:///..." PYTHONPATH=. .venv/bin/alembic upgrade head
exit 0; upgraded through 20260921_account_mapping; account_mappings schema inspected

git diff --check
exit 0
```

The only test output warnings are existing FastAPI/Starlette deprecations.

## Implementation

### Backend

- `backend/app/audit/analytics.py`: deterministic `build_account_rollforward`, `build_lead_schedule`, `build_ageing`, and `build_schedule_iii` services. Outputs include Schedule III grouping, roll-forward identity, prior-period comparison, monthly/quarterly trends, ageing, fixed assets, bank, related party, loans/advances, and contingent-liability payloads. Missing dimensions return `unsupported` and `missing_inputs`; no unsupported schedule is invented.
- `backend/app/db/models.py`: `AccountMapping` review state, classification, reviewer, confidence, notes, scope, and source-reference fields linked to the existing entity/account records.
- `backend/alembic/versions/20260921_account_mapping.py`: ordered schema migration with indexes and scoped uniqueness.
- `backend/app/routers/analytics.py`: organization/engagement-scoped report, lead schedule, roll-forward, ageing, mapping-exception, variance-finding, and account-mapping endpoints. Variance and mapping exceptions reuse `AuditException` with stable source lineage and deduplicated fingerprints.
- `backend/app/main.py`: analytics router registration.

### Frontend

- `frontend/src/components/AnalyticsWorkspace.tsx`: engagement analytics screen with loading, error/retry, no-selection, partial-input, lead-schedule, and unsupported-source states.
- `frontend/src/App.tsx`, `frontend/src/audit-api.ts`, and `frontend/src/types.ts`: analytics workspace tab, typed API wrapper, and report/mapping contracts.

### Tests

- `backend/tests/test_audit_analytics.py`: balance identity, Schedule III grouping, ageing buckets, missing due-date behavior, mapping exceptions, variance lineage, entity scope, organization isolation, report API, and mapping persistence.

## Self-review and concerns

- Canonical balance records remain authoritative; `AccountMapping` is classification/review metadata only.
- Optional reports deliberately remain unsupported until source dimensions are present (due dates, asset schedule, bank statement, related-party dimension, loan counterparty/dates, or contingency register).
- Analytics GET requests persist only deduplicated `AuditException` findings; no separate finding table is introduced.
- Existing FastAPI/Starlette deprecation warnings remain unrelated to this slice.

## Commit

`feat: add schedule iii analytics` (committed on the task branch)

## Fix round 1 evidence

- Corrected the P&L lead-schedule route to read the canonical `profit_and_loss` report key and added endpoint coverage.
- Ageing now flattens active canonical `JournalEntry`/`JournalLine` payloads, reads party and due-date dimensions/source metadata, preserves journal-line lineage, and filters entries to active/baseline source batches.
- Account mapping selection now scopes financial year and engagement with deterministic precedence: engagement/current year, global/current year, then explicitly documented yearless-global fallback. Older mappings cannot classify current balances.
- Legacy `group_name` is no longer a classification fallback; only reviewed (`APPROVED`/`REVIEWED`) mappings classify lead schedules.
- Analytics findings remain visible beside the latest completed scrutiny run in the shared findings inbox and can be transitioned through the existing review workflow without duplicate rows.
- Added typed create/update mapping API wrappers and accessible mapping review UI for list, edit, approve, reject, and pending-create flows with loading/error states.
- Monthly/quarterly trend `missing_inputs` and `unsupported` details now propagate to the top-level report.
- Focused backend tests: 14 passed. Full backend suite: 349 passed. Frontend tests: 9 passed; build and lint passed. Alembic head upgrade and `account_mappings` inspection passed; compileall and `git diff --check` passed.

## Fix round 2 evidence

- Mapping resolution now rejects foreign-engagement, yearless engagement-specific, and all non-current-year mappings before applying engagement-over-global precedence.
- Shared findings include/update only null-run analytics rows with the analytics rule version and rule IDs; stale/manual null-run exceptions remain excluded.
- Global mapping rows render as explicit read-only entries in the engagement workspace; edit/approve/reject actions remain available only for engagement-scoped rows. Added a frontend source contract test.
- Canonical ageing now refuses to consume journal lines when the active batch set is empty and reports `active_source_batches` as a missing input. API dataset materialization also avoids querying stale entries without active batches.
- Focused backend tests: 15 passed. Full backend suite: 350 passed. Frontend tests: 10 passed; build and lint passed. Alembic head upgrade and `account_mappings` inspection passed; compileall and `git diff --check` passed.

## Fix round 3 evidence

- `_finding_scope(None)` now returns the analytics-only predicate instead of disabling scope filtering, so engagements without a completed scrutiny run (or without period dates) cannot expose or update stale/manual null-run exceptions.
- Added no-run list/update coverage for an analytics mapping finding and a stale manual null-run finding.
- Focused analytics/findings tests: 15 passed. Full backend suite: 350 passed. Compileall and `git diff --check` passed.
