# Task 5: Phase 3 forensic rule pack and findings workflow

## Outcome

Task 5 is complete. The implementation adds deterministic forensic scrutiny over canonical journal entries and a scoped findings workflow, while retaining existing trial-balance rules and legacy exception behavior.

## RED evidence

The new regression tests were first run before recovery fixes:

```text
PYTHONPATH=. .venv/bin/pytest tests/test_forensic_rules.py tests/test_findings_api.py -q
3 failed, 11 passed
```

The failures identified three defects: balanced double-entry amounts were double-counted for round detection, distinct forensic journal references could collapse to one fingerprint, and a status-only update cleared omitted assignee/notes fields.

## GREEN evidence

Focused forensic, findings, and legacy rules/API regressions:

```text
PYTHONPATH=. .venv/bin/pytest tests/test_forensic_rules.py tests/test_findings_api.py tests/test_rules_engine.py tests/test_api_integration.py -q
79 passed, 5 warnings in 18.24s
```

Full backend suite:

```text
PYTHONPATH=. .venv/bin/pytest -q
334 passed, 8 warnings in 68.66s
```

Frontend:

```text
npm test && npm run build && npm run lint
8 tests passed; Vite production build passed; oxlint passed
```

Additional gates:

```text
PYTHONPATH=. .venv/bin/python -m compileall -q app tests
exit 0

fresh SQLite DATABASE_URL + PYTHONPATH=. .venv/bin/python -m alembic upgrade head
exit 0; migrations reached 20260920_forensic_findings

git diff --check
exit 0
```

The only test output warnings are existing FastAPI/Starlette deprecations, including the findings route's deprecated 422 alias. No test, compile, migration, or lint blocker remains.

## Implementation

### Backend

- `backend/app/rules/forensics.py`: pure deterministic rules for exact and near duplicates, round values, manual journals, period-end, post-close/backdated dates, weekends/configured holidays, voucher type, suspense, abnormal/negative balances, high value, user/account concentration and movement, reversals, and missing narration/reference. Rule IDs are stable `FOR-*` identifiers, with explicit settings and reproducible source-linked fingerprints.
- `backend/app/audit/findings.py`: stable fingerprinting, exact finding states and transition map, engagement/organization authorization, evidence-link filtering, response shaping, resolution metadata, review actions, and activity logging.
- `backend/app/routers/findings.py`: engagement-scoped list/detail/update endpoints with status, severity, and rule filters; latest completed scrutiny-run selection; invalid state transitions return 422 and foreign records return 404.
- `backend/app/db/models.py` and `backend/alembic/versions/20260920_forensic_findings.py`: forensic settings plus exception explanation/action/professional reference, assignee, journal/account/source/evidence links, materiality behavior, and resolution metadata. Named foreign keys support fresh SQLite batch migrations.
- `backend/app/rules/engine.py`, `backend/app/routers/scrutiny.py`, and `backend/app/main.py`: versioned forensic pack integration, canonical journal loading, source-linked fingerprint carry-forward, and router registration without changing legacy rule execution.

### Frontend

- `frontend/src/components/FindingsInbox.tsx`: engagement-scoped findings inbox with deterministic rule context, evidence-link visibility, empty/error states, and state updates.
- `frontend/src/components/ExceptionDrawer.tsx`, `frontend/src/App.tsx`, `frontend/src/audit-api.ts`, and `frontend/src/types.ts`: forensic explanation/action/reference display, exact workflow controls, API methods, and typed finding metadata while preserving legacy controls.

### Tests

- `backend/tests/test_forensic_rules.py`: table-driven reproducibility plus near-duplicate, source metadata, balanced amount, fingerprint identity, signed balance, period-end boundary, balanced reversal, and account concentration regressions.
- `backend/tests/test_findings_api.py`: evidence linkage, state transition rejection, and omission-preserving update regression.

## Self-review and concerns

- No fuzzy or ML matching is used; all rules and fingerprints are deterministic.
- Findings, assignees, and evidence links are organization/engagement scoped; entity ownership is enforced for finding access and updates.
- Exact workflow states are `open`, `assigned`, `investigating`, `client_query`, `resolved`, `accepted_risk`, and `false_positive`. Legacy `PENDING`, `REVIEWED`, and `CLEARED` storage values are mapped at the API boundary, preserving existing behavior.
- The final self-review covered rule identity, canonical-source linkage, authorization, migration constraints, frontend wiring, and legacy regressions. No separate reviewer was dispatched because the task explicitly prohibited subagents.
- Remaining concerns are limited to framework deprecation warnings noted above; there are no known functional blockers.

## Commit

Initial verified implementation commit: `8f28de9` (`feat: add deterministic forensic findings`). The report at this path is included in the amended final Task 5 commit.

## Review fix round 1

### Fixes

- Forensic ExceptionDrawer state changes now resolve the matching engagement by entity and selected period and call `PATCH /engagements/{engagement_id}/findings/{finding_id}`. Legacy `PENDING`/`REVIEWED`/`CLEARED` exception updates continue using the existing entity exception endpoint.
- Scrutiny rerun carry-forward now preserves status, auditor notes, assignee, and resolution metadata for matching fingerprints.
- Reversal detection now compares the exact per-account, side, and absolute-amount line multiset after side inversion; equal totals with 70/30 versus 30/70 account amounts are not treated as reversals.

### Fix-round verification

Targeted regressions:

```text
PYTHONPATH=. .venv/bin/pytest tests/test_forensic_rules.py::test_reversal_rejects_same_totals_with_different_account_amounts tests/test_forensic_rules.py::test_balanced_reversal_matches_inverted_side_multiset tests/test_api_integration.py::test_forensic_rerun_preserves_finding_workflow_metadata -q
3 passed, 4 warnings in 0.86s

npm test -- --test-name-pattern='forensic exception review'
3 tests passed
```

Covering backend/API regressions:

```text
PYTHONPATH=. .venv/bin/pytest tests/test_forensic_rules.py tests/test_findings_api.py tests/test_rules_engine.py tests/test_api_integration.py -q
81 passed, 5 warnings in 20.32s
```

Final gates:

```text
PYTHONPATH=. .venv/bin/pytest -q
336 passed, 8 warnings in 63.05s

npm test && npm run build && npm run lint
9 tests passed; Vite production build passed; oxlint passed

PYTHONPATH=. .venv/bin/python -m compileall -q app tests
exit 0

git diff --check
exit 0
```

The same pre-existing FastAPI/Starlette deprecation warnings remain; no fix-round blocker was observed.
