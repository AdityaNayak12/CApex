# Task 10: Phase 8 final audit pack

Status: complete.

## Delivered

- Added organization- and engagement-scoped `AuditPack` snapshots with monotonically increasing versions, explicit completeness/missing-input/blocking state, unresolved findings/review/reconciliation items, and source/evidence/professional/audit lineage.
- Added explicit `AuditException.engagement_id` scope with a nullable, safely backfilled migration; ambiguous legacy rows are not silently assigned and are excluded from exact engagement snapshots. Findings, analytics persistence, workpaper sources, and pack collection enforce that scope.
- Added questionnaire/control/test/deficiency sections, status counts, control evidence lineage, and blocking reasons for open deficiencies and incomplete control tests, including material/control deficiency distinctions.
- Preserved each frozen workpaper version's preparer and reviewer IDs in the pack snapshot.
- Added canonical manifest JSON with SHA-256 hashing, partner-authored opinion plus SA 700/705/706 and UDIN metadata, immutable approved/issued/locked transitions, append-only activity records, and explicit no-opinion issuance blocking.
- Protected approved/issued/locked packs against ORM, `Session.execute(update/delete)`, and `bulk_*_mappings` DML with portable SQLite/PostgreSQL database guards while leaving one-use, service-authorized transitions available; database insert/update scope checks prevent cross-engagement rows and audit activity snapshots include timestamps and organization/entity/engagement scope.
- Added scoped list/build/read/opinion/approve/issue/lock/export APIs and an accessible frontend workspace for pack generation, blocking reasons, partner opinion, sign-off, issuance, and locking.
- Reused existing PDF/XLSX/ZIP exporters; exports retain readable PDF text, numeric XLSX values, canonical manifest/hash content, evidence SHA-256 manifests, and byte-level determinism for a frozen pack. Added authenticated PDF/XLSX/ZIP download helpers and error-aware accessible controls.
- Added ordered `20260925_audit_packs` migration with downgrade support and Alembic metadata wiring.
- Scrutiny generation now accepts explicit `engagement_id`; duplicate same-period or periodless engagements return an explicit 409 scope error instead of dropping findings, and periodless packs only include explicitly bound findings.
- Large manifest/source fields are chunked across PDF rows/pages; locked/issued PDF text remains extractable and deterministic. Migration backfills a pre-existing `exceptions.engagement_id` column as well as a newly added one with NULL-safe unique matching, repairs a missing foreign key/index safely, and preserves ambiguous NULLs.

## Verification

- Focused backend: `PYTHONPATH=. .venv/bin/pytest tests/test_audit_packs.py tests/test_canonical_migration.py -q` — 28 passed.
- Full backend: `PYTHONPATH=. .venv/bin/pytest -q` — 420 passed, 9 existing deprecation warnings.
- Migration: fresh SQLite `alembic upgrade head`; `alembic downgrade 20260924_controls_review`; `alembic upgrade head` — passed; the new foreign-key constraint is explicitly named for SQLite batch-alter compatibility.
- Frontend: `npm test` (12 passed), `npm run build`, and `npm run lint` — passed.
- `PYTHONPATH=. .venv/bin/python -m compileall -q app alembic` and `git diff --check` — passed.

## Deliberate limits

Partner opinion text and statutory metadata remain explicitly authored inputs; the pack never fabricates an unmodified opinion. Variable Phase 8 sections remain typed JSON snapshots, and no live UDIN/government connector is claimed.

The repository's full `alembic downgrade base` remains blocked by a pre-existing `20260920_forensic_findings` downgrade that recreates an index on the already-removed `journal_entry_id` column; the Task 10 migration's own down/up cycle is clean.
