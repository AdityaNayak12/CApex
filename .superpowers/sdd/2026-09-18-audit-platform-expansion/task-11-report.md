# Task 11: Phase 9 canonical source adapters

Status: complete.

## Delivered

- Added validated, source-preserving Zoho and SAP CSV/XLSX journal adapters that emit the existing `JournalEntryRecord`/`JournalLineRecord` contract with signed canonical amounts, explicit debit/credit sides, stable source row numbers, source-row metadata, coverage dates, and content hashes.
- Added bank-statement and generic challan CSV/XLSX adapters that emit typed reconciliation-source results with normalized dates/amounts, unique stable row IDs, source references, row hashes at the persisted reconciliation boundary, media type, filename, and content hashes.
- Added strict tabular validation for UTF-8 CSV, workbook/header integrity, duplicate headers, malformed dates/amounts/identifiers, out-of-period rows, unbalanced journal documents, and non-empty XLSX columns without headers. Validation completes before canonical children are written.
- Added `/entities/{entity_id}/upload-source` for organization-scoped Zoho/SAP imports. The route stages immutable raw `ImportBatch` provenance, activates only after full canonical validation, preserves failed batches and safe retry metadata, replays exact active duplicates without adding rows, and rejects unsupported live-provider/API claims explicitly.
- Reused existing batch lifecycle, source-family/year conflict checks, dataset resolution, canonical journal persistence, and reconciliation-source boundaries. No source-adapter discriminator was added to rules, no portal integration was claimed, and no migration was needed because the existing string source-family column accommodates these adapters.

## Verification

- `PYTHONPATH=. .venv/bin/pytest -q tests/test_additional_adapters.py` — 11 passed.
- `PYTHONPATH=. .venv/bin/pytest -q tests/test_additional_adapters.py tests/test_tally_ingestion.py tests/test_xlsx_ingestion.py tests/test_baseline_ingestion.py` — 102 passed.
- `PYTHONPATH=. .venv/bin/pytest -q` — 431 passed, 9 existing deprecation warnings.
- `python3 -m compileall -q backend/app backend/tests` — passed.
- `git diff --check` — passed.

## Deliberate limits

Zoho/SAP support is limited to documented CSV/XLSX file exports; no provider API or live sync is implemented. Bank statements and challans remain reconciliation sources and are not promoted to ledger journals. PDF extraction and government-portal integration remain unsupported and truthful.

## Review-fix round

- Upload activation now uses `replace=False`; scope-mismatched retries are rejected.
- Source account codes are authoritative; name/code collisions fail closed.
- XLSX ZIP/worksheet bounds, strict CSV shape/quoting, strict dates/periods, and `Numeric(20,2)` limits are enforced before persistence.
- Failures conserve input rows, and direct journal normalization rolls back atomically.
- Bank/challan rows now use canonical semantic keys and persist raw evidence, content hashes, and source-row hashes through reconciliation ingestion; unkeyed statutory rows fail closed.
- Explicit challan/payment identifiers never fall back to amount/date matches when target identifiers differ; direct journal persistence is savepoint-atomic and validates requested period/coverage on replay.
- Generic reconciliation uploads now use bounded reads, strict CSV parsing, XLSX ZIP/resource limits, and reject `.xlsm`.
- Active overlap conflicts are rejected before candidate batch creation and return the existing active batch identity/status.
- Hash-identical active Zoho/SAP uploads replay idempotently only after the parser/persistence scope checks; mismatched metadata is rejected without activating or replacing data. Bank references are authoritative identifiers too.
- Active hash-identical replay scope mismatches now return `active_replay_scope_mismatch`, preserve the stored report, and return its readiness unchanged.

Verification: adapter/reconciliation 30 passed; ingestion regressions 102 passed; pipeline/fixtures 32 passed; full backend 439 passed; compileall and diff checks passed.
