# Task 8: Phase 6 workpaper engine and exports

Status: complete.

## Implementation

- Added a single typed registry with exactly 32 source requirements and deterministic `missing_inputs` results; no blank/fake schedules are generated.
- Added `Workpaper`, `WorkpaperVersion`, `WorkpaperEvidenceLink`, `WorkpaperFindingLink`, and `WorkpaperReviewNote` models with immutable locked rows and successor-version edits.
- Added organization/engagement-scoped workpaper APIs for list/create/read/update and PDF/XLSX/evidence ZIP exports.
- Added reportlab PDF lineage output, numeric-cell-preserving openpyxl XLSX output, and stdlib ZIP manifests with SHA-256 file hashes.
- Added the ordered `20260923_workpapers` migration and Alembic metadata wiring.
- Added a minimal accessible frontend workspace and authenticated API helpers.

## TDD evidence

- RED: `PYTHONPATH=. .venv/bin/pytest -q tests/test_workpapers.py tests/test_workpaper_exports.py` failed at collection because `app.audit.workpapers` and `app.audit.exports` did not exist.
- GREEN: `PYTHONPATH=. .venv/bin/pytest -q tests/test_workpapers.py tests/test_workpaper_exports.py` → `9 passed`.

## Verification

- Backend focused: 9 passed.
- Backend full suite: `PYTHONPATH=. .venv/bin/pytest -q` → `377 passed, 8 warnings`.
- Migration: `DATABASE_URL=sqlite:///... PYTHONPATH=. .venv/bin/alembic upgrade head` completed through `20260923_workpapers`.
- Frontend: `npm test` → 10 passed; `npm run build` and `npm run lint` passed.
- `git diff --check` and Python compileall passed.

## Files

Created: `backend/app/audit/workpapers.py`, `backend/app/audit/exports.py`, `backend/app/routers/workpapers.py`, `backend/alembic/versions/20260923_workpapers.py`, `backend/tests/test_workpapers.py`, `backend/tests/test_workpaper_exports.py`, `frontend/src/components/WorkpaperWorkspace.tsx`.

Modified: `backend/app/main.py`, `backend/alembic/env.py`, `backend/requirements.txt`, `frontend/src/App.tsx`, `frontend/src/audit-api.ts`, `frontend/src/types.ts`.

## Caveats

The type registry uses the phase's existing analytics/reconciliation names and keeps variable schedule payloads in JSON; optional source dimensions continue to return `missing_inputs`/unsupported source coverage. PDF export deliberately depends on the newly declared reportlab package.

Implementation commit: `cca02b2` (`feat: add source-backed workpapers`).

## Review fix round

- Analytics workpaper generation now resolves the complete engagement dataset before building Schedule III output and refuses fingerprint-only or empty source data.
- Registry extraction is source-path specific and rejects unrelated, empty, partial, or unsupported payloads with explicit `missing_inputs`.
- Workpaper lifecycle transitions are explicit and role-aware; only partners/admins can approve, issue, or lock, locked versions record `locked_at`, and locks append immutable activity events.
- Locked successors retain dataset fingerprints, source references, and professional references.
- Evidence, finding, and review-note links have organization/engagement-scoped service/API operations and preserve `version_id` in serialized/export data.
- Frontend generation handles the `Workpaper | missing_inputs` response union and renders missing source paths.

Review-fix verification:

- Focused backend: `PYTHONPATH=. .venv/bin/pytest -q tests/test_workpapers.py tests/test_workpaper_exports.py` → `13 passed`.
- Full backend: `PYTHONPATH=. .venv/bin/pytest -q` → `381 passed, 8 warnings`.
- Frontend: `npm test` → 10 passed; `npm run build` and `npm run lint` passed.
- Fresh SQLite migration through `20260923_workpapers` passed; Python compileall and `git diff --check` passed.

Round-2 commit: `8626189` (`fix: close workpaper lineage gaps`).

Review-fix commit: `eeaf194` (`fix: harden workpaper review controls`).

## Review fix round 2

- Findings source generation and finding links now require the workpaper engagement's exact entity and period dates.
- Evidence link operations validate every supplied file/version ID, enforce organization and engagement scope, and reject mismatched file/version pairs. File-only links require an available scoped version.
- ZIP export resolves version links directly and file-only links to the highest version number (then highest ID), preserving deterministic content inclusion.
- Locked workpaper and version rows now reject direct unlocks and any direct field/payload mutation; only the sanctioned successor-version path can transition the parent to draft. Successors retain reviewer identity.
- Added regressions for period scope, mismatched evidence IDs, file-only ZIP inclusion, reviewer propagation, and direct locked-row mutation.

Round-2 verification:

- Focused backend: `PYTHONPATH=. .venv/bin/pytest -q tests/test_workpapers.py tests/test_workpaper_exports.py` → `16 passed`.
- Full backend: `PYTHONPATH=. .venv/bin/pytest -q` → `384 passed, 8 warnings`.
- Frontend: `npm test` → 10 passed; `npm run build` and `npm run lint` passed.
- Fresh SQLite migration through `20260923_workpapers` passed; Python compileall and `git diff --check` passed.
