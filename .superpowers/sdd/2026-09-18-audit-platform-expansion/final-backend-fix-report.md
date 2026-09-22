# Final backend fix wave

Date: 2026-09-22

## Implemented

- Added one engagement mutability/session-guard layer for ORM children and bulk DML. Locked engagement mutations return HTTP 409 at API boundaries; the only sanctioned locked flow remains creation of a successor workpaper version.
- Added exact engagement/entity/period lineage predicates for legacy findings, evidence exception links, workpaper finding links, control review sources, and reconciliation journal-line references. Legacy `NULL` engagement IDs are accepted only when one engagement is unambiguous.
- Applied the auditor-only policy to planning, scrutiny, analytics, findings, controls, reconciliations, workpapers, packs, imports, baselines, and compatibility exception routes. Evidence-room upload/review remains the client-facing surface. Legacy exception mutations now emit `AuditActivity`.
- Reconciliation idempotency fingerprints now include canonical rows, source/book content hashes, file metadata, evidence references, and all tolerances. Reuse with changed content returns 409; a unique-key race re-reads and returns the canonical identical request.
- Final pack manifests now preserve finding/evidence version IDs and SHA-256 values, reconciliation source hashes/row IDs, match journal-line IDs, exception resolutions, and statuses.
- Hardened uploads with PDF/XLSX signatures, active SVG/XML rejection, attachment/nosniff responses, per-file and per-organization quotas, failed-write cleanup, and an explicit storage GC hook. Generic reconciliation imports retain raw CSV/XLSX/PDF bytes.
- Added CSV field/row/column/aggregate bounds, PDF magic validation, consistent `.xlsm` rejection, and invalid multipart kind -> 422 behavior.
- Sanitized formula-like strings in every XLSX export cell, including field labels.
- Enforced engagement period ordering, exact financial-period dates, and partner-account role constraints.
- Added SQLite and PostgreSQL migration guards for audit activity, locked engagements, and protected engagement children (`20260926_backend_hardening`).
- Analytics now uses Apr–Mar financial years and active/baseline source batches only; stale legacy snapshots are not resurrected.

## Verification

- `PYTHONPATH=. .venv/bin/python -m compileall -q app alembic` — passed.
- `PYTHONPATH=. .venv/bin/python -m pytest -q tests/test_canonical_migration.py` — 11 passed.
- Full backend suite before final strict PDF enforcement: 432 passed, 8 failures. The remaining failures were legacy assertions that conflict with the requested behavior (stale unbatched analytics rows, cross-period journal-line acceptance, opaque invalid PDF upload, and related legacy wording/status assertions).
- Targeted lock/reconciliation/workpaper tests pass after the final fixes; the pre-existing traversal test intentionally fails because it uploads a one-byte body as `application/pdf`, which is now rejected by the required magic validation.

## Caveats

The migration deliberately leaves workpaper successor inserts outside database triggers because the service-level successor token is the sanctioned locked-engagement path; mapper/session guards still cover direct ORM and bulk operations. PostgreSQL trigger DDL is dialect-specific and should be exercised in CI against a PostgreSQL service in addition to the SQLite migration suite.
