# Architecture

## Release ingestion pipeline

```text
Tally HTTP or GL XLSX + signed prior-year TB
                    |
              source adapter
                    |
       canonical journal and balance records
                    |
       validation, reconciliation, readiness
                    |
        atomic active dataset and audit trail
                    |
                scrutiny rules
```

Tally and GL upload are the two user-facing ingestion surfaces. The signed
trial balance is an account-level baseline artifact inside the GL workflow,
not a third accounting source. Source adapters preserve raw artifacts and map
both sources into the same source-agnostic records before scrutiny rules run.

## GL upload contract

The first supported GL profile is the supplied transaction workbook. Required
headers are fixed and case-sensitive in the release contract:

- `Document Number`
- `G/L Account`
- `Posting Date`
- `Amount in local currency`

Account name/group, document type/date, posting key, invoice/reference,
clearing document, profit centre, cost centre, text, supplier/vendor, WBS,
purchasing document, and customer fields are retained when present. An
explicit source group is validated through `account_groups.py` to derive the
normal balance; a workbook without account classification leaves those fields
unknown. The parser reads cached formula values (`data_only=True`) and warns
when a formula has no cached result; it does not evaluate formulas. Missing
required headers or values, invalid dates or decimals, and rows outside
declared coverage are hard failures.

The supplied workbook is expected to contain 59,168 data rows, 10,914
documents, and 445 G/L accounts. Every accepted document must balance to zero
within `₹0.01`; no row may disappear without a recorded skip or rejection
reason. Compact release fixtures live under
`backend/tests/fixtures/`: `golden_gl.xlsx` and `golden_tally.xml`.

## Signs, currency, and baseline

Canonical amounts use `Decimal` with debit-positive and credit-negative signs.
Positive signed GL local-currency amounts become debit lines; negative amounts
become credit lines. Tally values are normalized to the same convention. No
scrutiny rule re-interprets source signs after normalization.

An entity has one configured functional currency. `Amount in local currency`
means that configured currency because the GL source has no currency-code
column. P0 does not consolidate multiple currencies.

When establishing a financial year, GL ingestion also requires a structured,
machine-readable prior-year closing trial balance with one signed balance per
G/L account code at a stated balance date. That checkpoint becomes the
current-year opening baseline. A high-level balance-sheet or profit-and-loss
total cannot seed account-level openings. Duplicate account codes,
non-balanced signed totals, or incomplete account-level baseline coverage are
hard failures. A signed PDF may be retained as evidence but is not an
ingestible baseline without the structured account schedule.

## Period and dataset rules

- An entity has one active source family per financial year: Tally or GL
  upload.
- GL coverage is one full-year workbook or non-overlapping Q1-Q4 workbooks.
- A full-year workbook explicitly replaces the quarterly set; replaced batches
  remain `SUPERSEDED`.
- A corrected period is validated before its previous active batch is replaced.
- Gaps may remain staged, but a dataset is not `READY` until baseline and
  required coverage are complete.
- Active journal coverage may not overlap. The GL workflow validates rows
  against their declared coverage dates.

## Lifecycle and reconciliation

Every source follows preflight, stage, validate, reconcile, activate, and
report steps. Lifecycle statuses are `STAGED`, `ACTIVE`, `FAILED`, and
`SUPERSEDED`. A failed replacement leaves the previous active dataset
untouched. Re-uploading the same SHA-256 is an idempotent duplicate, not a
second accounting import.

Each batch report includes input, accepted, skipped, and rejected row counts;
debit, credit, and net totals; document and unbalanced-document counts;
account and unmapped-account counts; posting-date min/max; baseline coverage;
active batch IDs; and the dataset fingerprint. For each account and period:

```text
derived closing = signed opening checkpoint + cumulative signed journal movement
```

Readiness is `INVALID`, `PARTIAL`, `READY`, or `READY_WITH_WARNINGS`.
`INVALID` means parse or accounting validation failed. `PARTIAL` means valid
staged data is missing baseline or period coverage. Only `READY` and
`READY_WITH_WARNINGS` datasets may be passed to scrutiny rules.

## Tally contract

The Tally adapter uses the supported XML-over-HTTP response and fetches ledger
or account master data with group hierarchy, opening and closing balances,
voucher headers, every voucher ledger line, and stable Tally identifiers when
available. Connector errors become actionable typed ingestion errors. Request
bodies, raw XML, and credentials are never logged.

The compatibility response keeps this shape until it enters the shared
pipeline:

```python
{
    "entity": {
        "name": str,
        "financial_year_start": date,
        "financial_year_end": date,
    },
    "ledgers": [
        {
            "name": str,
            "external_id": str | None,
            "group_name": str,
            "group_hierarchy": list[str],
            "group_hierarchy_records": [
                {"name": str, "external_id": str | None, "parent_name": str | None},
            ],
            "opening_balance": Decimal,
            "closing_balance": Decimal,
        },
    ],
    "vouchers": [
        {
            "date": date,
            "document_date": date | None,
            "voucher_type": str,
            "voucher_number": str | None,
            "source_voucher_id": str,
            "narration": str | None,
            "entries": [
                {
                    "ledger_name": str,
                    "type": "debit" | "credit",
                    "amount": Decimal,
                    "source_row_number": int,
                    "source_line_id": str | None,
                },
            ],
        },
    ],
}
```

The shared pipeline maps every entry to a canonical signed journal line and
retains the source document and line provenance. Voucher lines must balance
within `₹0.01`; no arbitrary debit/credit pairing may discard additional
lines.

## Canonical records and audit lineage

The canonical model contains one `JournalEntry` per source document, one
`JournalLine` per source row, and one `BalanceCheckpoint` per account at a
stated balance date. `JournalLine` retains source row number, signed amount,
derived side, posting key, quantity, currency, typed dimensions where useful,
and remaining source metadata. The source row number is the stable provenance
key within an immutable batch.

`ImportBatch` remains the provenance root. It retains raw source bytes,
content SHA-256, parser version, declared coverage, source family, validation
report, and lifecycle status. `ScrutinyRun` records the active dataset
fingerprint and ordered source-batch IDs; legacy single-batch lineage may
remain nullable during migration. Existing paired `Transaction` rows remain
for compatibility while consumers move to canonical journal lines.

## Trial-balance snapshot decision

The system adopts Option A: XLSX ingestion materializes
`TrialBalanceSnapshot` rows for every `READY` or `READY_WITH_WARNINGS` GL
dataset, matching the persisted shape already produced by canonical Tally
ingestion. The snapshot is the effective financial-year view: signed opening
balance from the structured baseline, cumulative journal movement, and signed
closing balance.

The GL journal and opening baseline arrive as separate uploads. Therefore the
materialization runs after either upload and writes only when both active
inputs form a ready dataset; it never writes a misleading zero-opening
snapshot for an incomplete dataset. Replacing either input rebuilds the
materialized rows for the active journal selection.

`BalanceCheckpoint` remains authoritative audit evidence for the supplied
signed opening schedule. It is not redundant: it preserves the exact
account-level source artifact, date, currency, and provenance, while
`TrialBalanceSnapshot` is the query-friendly effective-period projection.
The resolver remains responsible for selecting active batches and readiness;
the materialized snapshot makes the resulting ready dataset safe for direct
legacy snapshot consumers regardless of source family.

## Rules boundary

Scrutiny rules consume canonical records and period dates. They do not know
Tally XML, GL headers, source signs, provider details, or file parsing rules.

## Engagement audit platform

The canonical ingestion path feeds an organization-scoped engagement workflow:

```text
ImportBatch -> canonical journals/readiness -> engagement planning
          -> evidence requests/versions -> deterministic findings
          -> analytics/reconciliations -> source-backed workpapers
          -> controls/review -> partner-authored audit pack -> issued/locked
```

The workflow is synchronous. `AuditActivity` is the append-only activity
ledger for transitions, approvals, links, and exports. Engagement-owned
routers scope through the current user's organization and the engagement's
entity; a foreign organization's record is a `404`.

Planning states are `draft`, `prepared`, `under_review`, `approved`, and
`locked`. Evidence requests use `requested`, `uploaded`, `under_review`,
`accepted`, `rejected`, and `resubmitted`. Findings extend `AuditException`
with deterministic rule IDs, lineage, evidence links, and the states `open`,
`assigned`, `investigating`, `client_query`, `resolved`, `accepted_risk`, and
`false_positive`. Reconciliations use
`not_started`, `imported`, `matched`, `exceptions`, `reviewed`, and `approved`.
Workpapers use versioned `draft`, `prepared`, `manager_review`,
`partner_review`, `approved`, `issued`, and `locked` rows. Audit packs use
`draft`, `approved`, `issued`, and `locked`; engagement controls approval and
lock accept `admin` or `partner`, while final-pack opinion, approval, issuance,
and lock are partner-only. Issuance requires an explicit partner-authored
opinion and partner approval.

Evidence versions are stored below the configured local
`EVIDENCE_STORAGE_ROOT` using generated UUID keys. Raw accounting imports stay
on immutable `ImportBatch` provenance rows. Paths and storage keys never leave
the protected service. Relational tables hold identity, state, scope, and
links; variable analytics/workpaper/pack payloads use typed JSON. Final pack
exports are deterministic PDF, XLSX, or evidence ZIP artifacts with a
manifest SHA-256.

The complete endpoint, role, state, workpaper registry, adapter, export, and
unsupported-claim matrix is maintained in
[`audit-platform-workflows.md`](audit-platform-workflows.md). In particular,
Zoho/SAP support means validated CSV/XLSX exports only; bank/challan inputs are
reconciliation sources; arbitrary PDF extraction/OCR, live government/provider
portals, background jobs, and automatic audit opinions are not implemented.
