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
