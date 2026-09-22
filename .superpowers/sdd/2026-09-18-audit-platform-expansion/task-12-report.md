# Task 12: End-to-end workflow, documentation, and release verification

Status: complete.

## Delivered

- Added `backend/tests/test_audit_journey.py`, a real public-API journey from
  canonical import through planning, accepted evidence, deterministic forensic
  findings, controls/review resolution, engagement sign-off, reconciliation
  approval, workpaper lifecycle, partner opinion, pack approval/issuance/lock,
  and engagement lock.
- Added role assertions for preparer/manager/partner/admin gates, including
  blocking review-point approval, legal review-point transitions, engagement
  approval/lock, and partner-only final-pack opinion/approval/issuance/lock;
  foreign-org `404` scoping remains covered for engagement, evidence, and
  final-pack reads.
- Added `docs/audit-platform-workflows.md` with verified endpoints, lifecycle
  states, roles, storage/lineage, all 32 workpaper keys, adapters, exports,
  phase ledger, simplifications, and explicit unsupported live portal/PDF
  extraction claims.
- Updated `docs/architecture.md` and `frontend/README.md` with the same
  truthful release boundaries.
- The journey consumes the existing public controls/review-queue and
  engagement sign-off endpoints; no production integration glue was required.
  The existing workpaper PATCH contract already delegates status-only updates
  to `WorkpaperService`.

## RED/GREEN evidence

- Initial journey run was red because the checked-in compatibility XML omits
  strict closing-balance tags. The existing canonical test helper was reused
  to normalize that fixture; no ingestion behavior was weakened.
- `PYTHONPATH=. .venv/bin/pytest tests/test_audit_journey.py -q` — 1 passed,
  4 pre-existing deprecation warnings after the Phase 7 and role-guard
  assertions were added.

## Release verification

- `PYTHONPATH=. .venv/bin/pytest -q` — **440 passed**, 9 pre-existing
  deprecation warnings.
- Fresh database:
  `PYTHONPATH=. DATABASE_URL=sqlite:////private/tmp/audit-platform-release-migration-20260922.db .venv/bin/alembic upgrade head` — passed.
- Migration round trip:
  `alembic downgrade 20260924_controls_review` then `alembic upgrade head` — passed.
- `npm test` — **12 passed**.
- `npm run build` — passed.
- `npm run lint` — passed.
- `PYTHONPATH=. .venv/bin/python -m compileall -q app tests` — passed.
- `git diff --check` — passed.

## Caveats

- Existing FastAPI/Starlette/HTTPX deprecation warnings remain; no new warning
  suppression or unrelated cleanup was added.
- Zoho/SAP support remains validated CSV/XLSX file import only. Bank/challan
  inputs remain reconciliation sources. Live provider/government portal sync,
  arbitrary PDF extraction/OCR, LLM/ML conclusions, background jobs, and
  automatic unmodified opinions remain unsupported.
- The frontend exposes Tally/GL/baseline and reconciliation file inputs;
  Zoho/SAP imports are documented API contracts rather than new UI screens.
