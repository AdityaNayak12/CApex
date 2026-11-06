# Bill-wise ageing from Tally, and live ratios — implementation plan

Status: approved 2026-11-06 with the recommended defaults (merge PR #18; untied ledgers fall back to FIFO and show the difference). Branch: `feat/bill-wise-ageing-ratios` (from `main` @ `ffb6293`).

## Goal

1. Ageing of trade receivables and payables from Tally's own bill-by-bill
   outstanding data, aged from the due date, on both the Analytics page and the
   Schedule III ageing note. FIFO and the reviewer's "oldest unpaid bill" date
   stay as fallbacks.
2. The Analytics page gets a real Ratios tab (the mock one was deleted in
   `2b22c15`), fed by the Schedule III ratios engine from PR #18 (P3a).

## Where things stand (verified in code)

| Area | Today | File |
| --- | --- | --- |
| Tally request | Vouchers fetch `AllLedgerEntries.*`; ledger masters fetch no bill data; no bills collection | `tally_connector/tally.py:275`, `backend/app/ingestion/tally_http.py` (byte-identical, `backend/tests/test_connector_request_parity.py`) |
| Parser | Reads ledger name, amount, sign per entry; ignores `BILLALLOCATIONS.LIST` | `backend/app/ingestion/tally_parser.py:373` |
| Storage | `JournalLine.dimensions`/`source_metadata` are JSON; no bill table | `backend/app/db/models.py:313` |
| Analytics ageing | `build_ageing` needs `customer`/`supplier` + `due_date` on lines; Tally lines have neither, so it is always "unsupported" | `backend/app/audit/analytics.py:325-420` |
| Schedule III ageing note | FIFO over invoice-side postings, or the reviewer's `oldest_bill_date` | `backend/app/financials/ageing.py`, `engine.py:311`, `notes.py:66` |
| Analytics UI | Ageing tab wired to `build_ageing` (shows "needs due date"); no Ratios tab | `frontend/src/pages/analytics.tsx`, `frontend/src/lib/live/analytics.ts` |
| Ratios | 11 Schedule III ratios built in `app/financials/ratios.py` on branch `feat/fs-p3a-ratios` (PR #18, open, conflicting, waiting on CA for 3 definitions) | `git show e9533b9` |
| Tally bill shape | Never seen on real data: `docs/tally-connector-audit/TALLY_SCHEMA_FINDINGS.md:174` | — |

## Design

### Source of bills

Tally's `Bills` collection, exported as at `SVTODATE` (period end), gives each
outstanding bill with its party ledger (`PARENT`), bill name, bill date,
credit period / due date and closing amount. Tally does the New Ref / Agst Ref
matching across all years, so we do not rebuild bill matching from vouchers.

Candidate sub-collection (field names confirmed by the Task 1 probe before Task 2 starts):

```xml
<COLLECTION NAME="LedgerScrutinyBills" ISINITIALIZE="Yes">
  <TYPE>Bills</TYPE>
  <FETCH>Name, Parent, BillDate, ClosingBalance, BillCreditPeriod, IsAdvance</FETCH>
</COLLECTION>
```

Fallback if the probe shows `Bills` is unusable: voucher
`AllLedgerEntries.BillAllocations.*` plus ledger-master `BillAllocations.*`,
matched by (ledger, bill name). This fallback is a larger task and gets its own plan.

### Rules

- **Due date** = Tally due date if given; else bill date + credit period
  (days); else bill date. Schedule III ages "from the due date of payment"; where
  none is specified, the transaction date is allowed (same rule `ageing.py` uses today).
- **Tie-out per ledger**: the sum of a ledger's bills must equal its trial
  balance closing balance within ₹0.01. If it ties, age bill by bill (`basis: "bills"`).
  If it does not, age that ledger as today (FIFO) and report the difference
  (`basis: "fifo"`, `bill_difference`). A ledger with no bills is not bill-wise
  in Tally and uses FIFO. The note still totals to the face line.
- **Precedence**: the reviewer's `oldest_bill_date` override wins over bills, and bills win over FIFO.
- **Advances** (`IsAdvance` or opposite-sign bills) are netted inside the
  ledger's tie-out and shown as a separate "Advances / on account" amount, not aged.
- **Receivable or payable**: by the ledger's group (reserved name `Sundry
  Debtors` / `Sundry Creditors` in the hierarchy); else by balance sign.
- **Determinism**: bills join the draft's input fingerprint (`engine.py:483`).
  A changed bill set changes the draft hash. Old releases stay unchanged.
- Old XML uploads and older connectors send no bills. Parsing must accept that,
  and ageing falls back to FIFO without errors.

### Storage

New table `outstanding_bills`: `id, import_batch_id (FK cascade), entity_id,
ledger_account_id, as_of (date), name, bill_date, due_date (nullable),
credit_period_days (nullable), amount (Numeric 20,2, debit-positive), is_advance`.
One Alembic migration. It is scoped to the active batches, like `TrialBalanceSnapshot`.

### Ratios on Analytics

Bring PR #18 into this branch with `git merge feat/fs-p3a-ratios` (fix its
one-line test conflict). The Analytics Ratios tab reads the ratio rows that
the financial-statements draft already returns. It shows current, previous year,
change % and reason / "needs reason". Debtor, creditor and inventory days are
derived on screen as 365 ÷ the matching turnover ratio. No second ratio engine.

## Global constraints (bind every task)

- All subagents: `model: "sonnet"`, `effort: "medium"` (user instruction; this overrides the skill's "most capable" default for the final review).
- Read-only Tally: every request passes `assert_read_only`. The connector and the backend request builders stay byte-identical, and the parity test stays green.
- Money is `Decimal`, quantised to 0.01. Never use floats in the backend.
- No new dependencies.
- Imports without bills keep working, and their output is unchanged (existing tests stay green).
- Follow existing patterns: pack-driven financials, `AnalyticsResult` dicts, `lib/live/*` view helpers with `node --test` tests.
- Test commands: `cd backend && python -m pytest -q`; `cd frontend && npm test && npx tsc -b && npm run lint`.
- Known pre-existing failure: `test_compliance_preserves_tds_evidence[101-0-100-1]`. It is not ours; do not fix it.
- Commit per task; messages end with the repo's Co-Authored-By line.

## Tasks

### Task 1: Probe Tally's bill data (gate)

Goal: learn the real XML shape before building on it.
- In `tally_probe/tally_probe.py` add `bills_request(company, start, end)`
  (the `Bills` collection above) and `ledger_bills_request` (ledger master
  `BillAllocations.*` + voucher `AllLedgerEntries.BillAllocations.*`), wired
  into the probe's request list. Add unit tests in `tally_probe/tests/test_tally_probe.py` (read-only assert, well-formed XML).
- **User step:** run the probe against a real company that has bill-wise on (Sundry Debtors/Creditors), and share the output folder.
- Controller step: record the real field names, date formats, sign convention and
  credit-period format in `docs/tally-connector-audit/TALLY_SCHEMA_FINDINGS.md`. Build an anonymised fixture
  `backend/tests/fixtures/tally_bills_real_shape.xml` from it.
- Done when: the probe tests pass, and the fixture reflects real output (or the plan is re-cut to the voucher-allocation fallback).

### Task 2: Request and parser

- Add the `LedgerScrutinyBills` sub-collection to both `build_ledger_request`s (identical bytes). Update `test_connector_request_parity.py` and the connector's `tests/fake_tally.py` / `test_tally.py`.
- `tally_parser.py`: parse bill nodes into `parsed["bills"]`: `[{ledger_name, name, bill_date, due_date|None, credit_period_days|None, amount (Decimal, debit-positive), is_advance}]`. No bill nodes means `[]`. A bill whose ledger is unknown, or with a bad date or amount, raises `TallyConnectorError` with the ledger and bill name.
- Tests in `test_tally_real_shape.py`: the Task 1 fixture, an old fixture without bills (unchanged output), and credit-period parsing ("30 Days", a date, blank).
- Done when: the parity, connector and parser tests are green.

### Task 3: Persist bills

- Add the `OutstandingBill` model and an Alembic migration (`backend/alembic/versions/20261107_outstanding_bills.py`). `tally_normalizer.normalize_tally_data` writes the bills for the batch, with `as_of` = period end.
- Replay/idempotency: `_canonical_replay_complete` treats a changed bill set as not complete. A re-import of the same XML is still a no-op.
- `connector_upload.py` path covered.
- Tests: the import writes bills, a re-import makes no duplicates, the migration upgrades and downgrades, and an import without bills writes zero rows.

### Task 4: Bill ageing core

- New `backend/app/financials/bills.py` (pure functions plus one loader):
  - `load_bills(db, entity_id, batch_ids, as_of) -> dict[ledger_id, list[bill]]`
  - `due_date(bill) -> date` (the rule above)
  - `tie_out(bills, closing_balance) -> {"ties": bool, "difference": Decimal, "advances": Decimal}`
- Tests: each due-date branch, the ₹0.01 tie tolerance, advances netting, an empty list.

### Task 5: Schedule III ageing note uses bills

- `ageing.age(...)` gets `bills: Mapping[int, list]`. Per ledger, in order: the `oldest_bill_date` override, then bills when they tie, then FIFO, then unaged. Each `detail` row gains `basis` and, where relevant, `bill_difference`. Advances are shown, not aged.
- `engine.py`: load bills for the active batches and pass them through `_ageing_inputs`. Add bills to the draft fingerprint.
- Update the module docstring in `ageing.py` (it says Tally has no bill-wise data).
- Frontend `financials-notes.tsx` `AgeingTable` and `lib/live/financials.ts` `FsAgeing`: show the basis per ledger ("Bill-wise" / "FIFO" / "Reviewer date") and the untied difference.
- Tests: `test_financials.py` (bills tie, bills do not tie so FIFO plus difference, override beats bills, no bills keeps today's output exactly). Update `live-financials.test.mjs`.

### Task 6: Analytics ageing uses bills

- `routers/analytics.py` `_dataset_for_engagement`: add `receivables_ageing_rows` / `payables_ageing_rows` built from the tied bills (account = party ledger name, amount, `due_date` per the rule, `source_ref` = bill name). The ledgers that do not tie are listed under `not_bill_wise`.
- `build_ageing`: pass through `basis` and `not_bill_wise`. Status is `ready` when any bill rows exist.
- Frontend Analytics Ageing tab: the existing chart, table, top overdue parties and payables card now fill from real data. Add a small "Not bill-wise in Tally" list, and change the empty-state text to name the actual cause (no bills imported, or update the connector).
- Tests: `test_audit_analytics.py` (bill rows give the buckets; untied ledgers listed), `live-analytics.test.mjs` / `analytics-workspace.test.mjs`.

### Task 7: Ratios tab on Analytics

- Controller: `git merge feat/fs-p3a-ratios`, then resolve the one-line test conflict (this is a merge, not a subagent task).
- Subagent: add `"Ratios"` to `tabs` in `analytics.tsx`. Fetch the current draft's ratio rows through the existing financials API call in `audit-api.ts`. Add a `ratioCards(rows)` helper in `lib/live/analytics.ts` that returns cards with value, PY, change %, a tone (`needs_reason` = attention, `note` = monitor, else ok) and derived debtor/creditor/inventory days. Show an empty state when no draft exists or ratios are not applicable (NCE/LLP packs), with a link to Financial statements.
- Tests: `live-analytics.test.mjs` for `ratioCards` (days derivation, not-applicable, missing input).

### Task 8: Verify end to end

- Full backend and frontend suites, `tsc -b`, oxlint.
- Browser: start the dev servers, then import the Task 1 fixture through the connector upload path (or `e2e_server.py` fake Tally). Check: Analytics Ageing shows the buckets and parties, the Ratios tab shows the 11 ratios, and the Financials ageing note shows "Bill-wise" basis rows that total to the face line. Screenshots as proof.
- Final whole-branch review (sonnet, medium), one fix wave, then a PR to `main` noting that it includes #18's commit.

## Order and dependencies

Task 1 gates everything. Tasks 2, 3 and 4 run in sequence. Task 5 and Task 6 both need Task 4 and touch separate files, but they run one at a time (the skill does not run implementers in parallel). Task 7 needs only the merge and is independent of 2–6. Task 8 comes last.

## Decisions needed

1. Ratios: merge PR #18's branch into this one now (recommended), or build ageing only and do ratios after #18 merges.
2. A ledger whose bills do not tie to its TB balance: fall back to FIFO and show the difference (recommended), or show the bills plus an "unreconciled" row.
3. Task 1 needs a run on a real Tally company with bill-wise on. Who runs it, and on which company?
