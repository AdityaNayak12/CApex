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
