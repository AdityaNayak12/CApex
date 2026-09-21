# Task 9 implementation report

## Delivered

- Added organization- and engagement-scoped controls models for questionnaires, assertions/risks, control tests, deficiencies/remediation, and review points.
- Added role-gated control/review services with review-point transitions, reviewer decisions, activity records, admin-or-partner approval, unresolved blocking-point checks, and admin-or-partner engagement lock.
- Added direct ORM guards requiring sanctioned engagement lock transitions, preventing mutation/insertion/deletion of controls and other mutable engagement children after lock; locked workpapers and prior versions remain immutable while sanctioned successor versions remain available.
- Added the `20260924_controls_review` Alembic migration with downgrade support and registered the models/router in the application and migration environment.
- Added controls/review queue/approval API endpoints and accessible frontend Review Queue and Partner Approval workspaces.

## Verification

- `PYTHONPATH=. .venv/bin/pytest -q tests/test_controls_review.py tests/test_workpapers.py` — 21 passed.
- `PYTHONPATH=. .venv/bin/pytest -q` — 392 passed, 8 warnings.
- `npm run build` — passed.
- `npm run lint` — passed.
- `npm test` — 10 passed.
- Fresh SQLite Alembic `upgrade head`, `downgrade 20260923_workpapers`, `upgrade head` — passed.
- `PYTHONPATH=. .venv/bin/python -m compileall -q app tests` and `git diff --check` — passed.

## Review-round fixes

- Enforced a service-marked engagement lock boundary, including same-flush child mutations and locked engagement deletes, while preserving the sanctioned Task 8 successor-version lifecycle.
- Added organization/engagement validation for direct control, deficiency, review-point, source, owner, and assignee IDs; review-point waivers now require a resolution and the queue exposes only legal next actions.
- Allowed administrators as well as partners to approve/lock in the API and frontend, and hardened WorkpaperVersion ORM guards so prior locked versions cannot be mutated or deleted after successor creation.
- Added regressions covering lock bypasses, foreign IDs, waiver semantics, successor edits, and prior-version immutability.
- Focused review suite (`tests/test_controls_review.py tests/test_workpapers.py tests/test_engagement_planning.py`) — 35 passed.
- Full backend suite — 399 passed, 9 warnings.
- Fresh SQLite Alembic `upgrade head`, `downgrade 20260923_workpapers`, `upgrade head` — passed.
- Review-fix feature commit: `aa7d232` (`fix: harden controls lock and successor invariants`).
- Nested questionnaire serialization now requires matching organization, engagement, and questionnaire parent IDs; a same-organization cross-engagement/malformed-parent regression is covered.
- Full backend suite after the serializer fix — 400 passed, 9 warnings; compileall and `git diff --check` passed.
- Serializer fix commit: `69a83c0` (`fix: scope nested controls by questionnaire`).

## Commit

`638cf3b` (`feat: add controls and partner signoff`), followed by review fixes in `aa7d232` and `69a83c0`.

## Caveats

- Existing FastAPI/Starlette deprecation warnings remain unchanged; no test failures or new lint/build warnings were introduced.
