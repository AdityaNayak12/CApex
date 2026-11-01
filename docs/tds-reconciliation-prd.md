# TDS reconciliation and Clause 34 — product requirements

Status: draft for review · Owner: TBD · Date: 2026-10-28

Source brief: "Automating TDS Reconciliation in an Audit Tool" (6 Oct 2026).
This document turns that brief into a buildable spec for this codebase. It
fixes scope, constraints, and architecture. Where it departs from the brief,
the reason is stated.

## 1. Problem

During a tax audit the CA must report under Form 3CD Clause 34 whether the
client deducted TDS where required, deposited it, filed complete statements,
and paid interest on defaults. Today this is a manual spreadsheet exercise:
export ledgers, guess which expenses attract which section, eyeball challans
and returns, and hand-compute interest. It is slow, inconsistent between
staff, and weak as evidence.

The hard, high-value part is not matching a return to 26AS. It is
establishing from the books what TDS *should* have been deducted, because only
that surfaces `NOT_DEDUCTED` defaults and the expense disallowance risk under
section 40(a)(i)/(ia). A tool that starts from the return cannot see them.

## 2. Users and jobs

| User | Job |
| --- | --- |
| Audit article / staff | Load sources, confirm the ledger-to-nature mapping, clear routine exceptions. |
| Audit manager | Review exceptions, approve write-offs and overrides, review Clause 34 draft. |
| Partner | Approve the TDS workpaper and the Clause 34 schedule before issue and lock. |

Roles map to the existing engagement roles; no new role is introduced.

## 3. Goals and non-goals

### Goals (v1)

1. Compute TDS liability per deductee, section, and quarter from the books.
2. Reconcile that liability to challans and quarterly statements (four-way:
   books liability, books deduction, challan, return).
3. Classify every difference into a fixed variance code with an owner.
4. Compute interest under 201(1A) and fee under 234E.
5. Produce the Clause 34(a), 34(b), and 34(c) schedules and a source-backed
   TDS workpaper.
6. Keep every rate, threshold, due date, and section number in versioned,
   effective-dated rule packs, so a Budget or a new Act needs a data change,
   not an engine change.

### Non-goals (v1)

- **TCS (206C, 27EQ).** It is the same shape and will reuse the engine later.
- **Salary TDS computation (192).** 24Q data is reconciled, but slab
  computation is not done; payroll output is accepted as the liability.
- **Non-resident liability under 195.** It depends on DTAA and certificates.
  27Q statements are reconciled, but the liability is not recomputed. Those
  rows are flagged for manual review.
- **Live portal access.** No TRACES, OLTAS, e-filing, or AIS login, scraping,
  or credential storage. Portal files are uploaded by the user.
- **Filing.** No correction-return generation, FVU creation, or Form 16A
  issue. Exports give the data a correction needs.
- **Scheduled monthly runs.** The product is used per engagement. The brief's
  monthly cadence belongs to a client-side compliance product, not this one.
- **Deductee-side 26AS credit check.** It moves to phase 4, under the existing
  M7 "26AS / AIS fetch" module.

## 4. Constraints (decided)

These follow the existing non-negotiable principles in [`prd.md`](prd.md) and
[`architecture.md`](architecture.md).

1. **Deterministic, no LLM or ML.** The same inputs, rule pack version, and
   config must give a byte-identical result fingerprint. Fuzzy matching uses a
   fixed, in-repo string-normalization and similarity function with fixed
   thresholds, and its output is always "review", never "matched".
2. **Law is data.** No rate, threshold, due date, interest rate, or section
   number appears as a literal in engine code. Engine code may only contain
   *mechanisms* (see §7.3).
3. **Effective dating everywhere.** Every rule row carries `effective_from` and
   `effective_to`. The rule that applies to a transaction is chosen by the
   date of the triggering event (credit or payment, whichever is earlier),
   not by the date the engine runs.
4. **Pinned reproducibility.** Each TDS run stores the rule pack ID, version,
   and SHA-256, the config, and the input fingerprint. A locked engagement
   always re-renders with its pinned pack, even after newer packs ship.
5. **Explicit identity wins.** If a challan CIN, certificate number, or
   statement row reference is present, amount or name similarity can never
   override it. This matches the current rule in
   `backend/app/audit/reconciliations.py`.
6. **Source-agnostic core.** Parsers emit canonical TDS rows. The engine never
   sees Tally XML, FVU layout, or TRACES column names.
7. **Synchronous processing.** No job queue, as today. Target: 50,000 book
   lines plus 50,000 source rows reconciled in under 30 s on a developer
   laptop. If that target fails, optimize first; add a queue only by a
   separate decision.
8. **Organization scoping and immutability.** All TDS records are engagement
   children. They follow the existing 404-on-foreign-org rule and the
   locked-engagement guards in `backend/app/audit/immutability.py`.
9. **PAN data is personal data.** PANs are stored once on the party record,
   masked in list views and logs (`ABCDE****F`), and never put in URLs.
10. **Separate engine.** The TDS engine lives in `backend/app/tds/` and does
    not change `_reconcile`, which GST, PF, PT, and ESI rely on.

## 5. Source inputs (v1)

| Source | How it arrives | Carries | Notes |
| --- | --- | --- | --- |
| Books: journal lines | Existing Tally connector or GL upload | Party, ledger, amount, date, voucher | Already canonical. |
| Books: party statutory details | Tally connector extension, else party master CSV | PAN, deductee type, residency, TDS applicability, nature of payment | New. Most SME Tally files lack this, so the CSV fallback is required. |
| Ledger-to-nature mapping | Suggested by rules, confirmed by user | Expense ledger to canonical nature code | New. Stored per entity and reused next year. |
| Challans | OLTAS / TRACES challan export (CSV/XLSX) | CIN (BSR + date + serial), section or minor head, amount, date, consumed and balance | Replaces the generic challan adapter for TDS. |
| Quarterly statements | FVU `.txt` per the Protean (NSDL) file format; XLSX template as fallback | Deductee rows, challan links, section, dates, amounts | FVU is the one format every TDS tool produces. |
| TRACES justification / default report | User upload | Short deduction, late deduction, late filing, interest demands | Used as a cross-check, never as the liability source. |
| Lower deduction certificates (197) | Party master CSV or user entry | Certificate number, rate, limit, validity window | Applied by date and cumulative limit. |
| PAN status | Party master column or TRACES bulk PAN verification file | Operative, inoperative, invalid, as-of date | No live API. The value is stale past its as-of date and is shown as such. |
| Form 26AS / AIS | User upload (phase 4) | Deductee-side credits | Not on the v1 path. |

Every upload becomes an immutable `ImportBatch` (or `ReconciliationSource`)
with raw bytes, SHA-256, parser version, and an `as_of` date.

## 6. Functional requirements

### 6.1 Liability engine (books to liability)

- **Population.** It covers all debit postings to mapped expense, capitalised
  cost, advance, and provision ledgers in the period, plus credits to partner
  capital accounts (for 194T).
- **Trigger.** The trigger is the earlier of the credit to the party and the
  payment, per rule pack trigger kind.
- **Threshold.** The threshold is evaluated per party, per nature, per FY,
  using the pack's threshold kind (single, aggregate, or per month). When the
  threshold is crossed, liability arises on the whole aggregate if the pack
  says so.
- **Rate.** The rate is resolved in this order:
  1. a valid 197 certificate within its limit;
  2. 206AA when the PAN is missing or inoperative;
  3. the pack rate for nature, deductee type, and residency.
- **GST component.** It is excluded when the GST is shown separately, per the
  pack flag.
- **Output.** Each output row carries party, nature, section label, quarter,
  `amount_liable`, `rate`, `tds_liable`, the rule IDs used, and lineage to
  journal lines.
- **Needs review.** Parties without PAN or nature data produce a
  `NEEDS_REVIEW` row, not a silent zero.

### 6.2 Matching engine

The engine runs passes in order. Each source row stops at the first
confident match. The pass list and parameters are config.

| Pass | Key | Result |
| --- | --- | --- |
| 1 Deterministic | TAN + PAN + section + quarter + exact amount, or explicit CIN / statement reference | `matched`, score 1.00 |
| 2 Tolerance | Same key, amount within band (default ₹10, per engagement) | `matched`, records the difference as `ROUNDING` |
| 3 Many-to-one | Several deductions to one CIN; split deductions to several statement rows. Subset-sum is bounded to 12 rows per group. | `matched` |
| 4 Fuzzy | Relax one of: party name (normalized similarity ≥ 0.90), certificate number, or quarter ±1 | `review`, score below 1.00 |

- **Chain.** Matching runs on four links: liability to books deduction, books
  deduction to statement row, statement row to challan, and challan
  consumption to challan deposit.
- **Scoring.** Each candidate gets a deterministic score from fixed weights.
- **Thresholds.** Auto-match at ≥ 0.98 and auto-flag at < 0.70; everything
  between goes to review. Both thresholds are engagement config with pack
  defaults.

### 6.3 Variance taxonomy

The engine assigns exactly one primary code per exception. Codes are a
versioned enum; adding a code is a minor version change and never repurposes
an old code.

| Code | Meaning | Owner | Resolution |
| --- | --- | --- | --- |
| `NOT_DEDUCTED` | Liable per books, no TDS in books | Client | Deduct and deposit, or disclose; 40(a)(ia) 30% (resident) or 40(a)(i) 100% (non-resident) disallowance risk |
| `SHORT_DEDUCTION` | Deducted below the required rate or base | Client | Shortfall plus 201(1A) interest |
| `EXCESS_DEDUCTION` | Deducted above the required rate | Client | Note; refund or adjustment |
| `LATE_DEDUCTION` | Deducted after the trigger date | Client | 201(1A) at the pack rate (1% per month or part, FY 2025-26) |
| `NOT_DEPOSITED` | Deducted, no challan | Client | Deposit plus 201(1A) (1.5% per month or part, FY 2025-26) |
| `LATE_DEPOSIT` | Deposited after the due date | Client | 201(1A) |
| `NOT_REPORTED` | Deducted and deposited, missing from statement | Client | Correction statement |
| `PAN_MISMATCH` | PAN differs between books and statement | Client | Correction statement |
| `SECTION_MISMATCH` | Section differs | Client | Correction; may change rate |
| `QUARTER_ERROR` | Reported or deposited in the wrong quarter | Client | Correction statement |
| `UNCONSUMED_CHALLAN` | Challan balance not used in any statement | Client | Use in correction, or refund |
| `LATE_FILING` | Statement filed after the due date | Client | 234E fee, capped at the TDS amount |
| `LDC_EXCEEDED` | 197 certificate limit or validity breached | Client | Normal rate on the excess |
| `PAN_INOPERATIVE` | 206AA rate applied, or should have been | Client | Verify status as of the transaction date |
| `TIMING` | Source not yet reflecting (portal lag) | System | Auto-recheck on next upload; becomes `NOT_DEPOSITED` or `NOT_REPORTED` after the pack ageing limit (default 15 days after period end) |
| `ROUNDING` | Within tolerance | Manager | Write-off with recorded rationale |
| `NEEDS_REVIEW` | Missing PAN, nature, or ambiguous fuzzy match | Staff | Complete data or decide |

Each exception carries its amount, its interest or fee impact, lineage to
every row involved, its state (the existing finding states), and an ageing
date.

### 6.4 Gates

A TDS run reaches `reconciled` only when all five gates pass or every
exception behind a failing gate has a disposition:

1. The books liability population equals the Clause 34(a) column 4 population.
2. For each row, column 5 equals column 6 + column 8 + the amount not
   deducted.
3. TDS per books equals TDS per statements, for each quarter and form.
4. TDS per statements equals challans consumed, for each quarter.
5. Identified defaults equal the Clause 21(b) disallowance inputs. A default
   does not disappear because no portal demand exists yet.

### 6.5 Interest and fees

- **201(1A).** The interest is computed per exception from the pack formula
  kinds (§7.3).
- **234E.** The fee is computed from the statement due date and the filing
  date taken from the statement upload.
- **271H.** The penalty is shown as a range note only. It is discretionary,
  so it is not computed.

### 6.6 Outputs

- **Clause 34(a).** One row per TAN and section, in the Form 3CD column
  order. It exports to XLSX, plus JSON for the e-filing utility.
- **Clause 34(b).** One row per statement: form, due date, filing date, and
  whether all transactions are reported, with the missing details listed.
- **Clause 34(c).** Interest under 201(1A): payable, paid, and the date of
  payment.
- **TDS workpaper.** It plugs into the existing workpaper registry
  (`backend/app/audit/workpapers.py`) and links findings and evidence.
- **Correction data export.** Per variance code, the fields a correction
  statement needs.

### 6.7 Decision log

Every match override, write-off, mapping confirmation, disposition, and gate
waiver is appended to `AuditActivity`. Each entry records the actor,
timestamp, before and after values, and a required rationale. Entries are
never edited. After approval, changes need a reopen action, which is also
logged.

## 7. Architecture

### 7.1 Module layout

```text
backend/app/tds/
  packs/                       rule packs: data only, reviewed like code
    itax1961/fy2025-26/pack.yaml
    itax1961/fy2025-26/vectors.yaml
    itax2025/fy2026-27/pack.yaml
    itax2025/fy2026-27/vectors.yaml
  rulepack.py                  schema, loader, validation, hashing, resolution by date
  natures.py                   canonical nature codes (law-neutral)
  parsers/                     challan, fvu, traces_justification, party_master, ldc
  canonical.py                 TdsRow dataclass and roles
  liability.py                 books -> liability (6.1)
  matching/                    passes; each pass is a pure function
  classify.py                  variance taxonomy (6.3)
  gates.py                     five gates (6.4)
  interest.py                  formula kinds (7.3)
  clause34.py                  output builders (6.6)
  service.py                   run orchestration, persistence, activity log
backend/app/routers/tds.py     engagement-scoped API
```

### 7.2 Pipeline

```text
uploads / Tally ──> parsers ──> canonical TdsRow (role = BOOKS | PARTY | CHALLAN | STATEMENT | JUSTIFICATION)
                                   │
          rule pack (resolved per row by trigger date) + engagement config
                                   │
              liability ──> matching passes ──> classify ──> interest ──> gates
                                   │
                    TdsRun (pinned pack hash, config, input fingerprint)
                                   │
                Clause 34 schedules · workpaper · findings · exports
```

Each stage is a pure function of its inputs plus the resolved rules. Only
`service.py` touches the database. This keeps every stage testable from
fixtures, and reproducible.

### 7.3 Rule packs: how changing law is absorbed

The one idea that makes this survive rule changes is splitting **what the
law says** (data) from **how a kind of rule behaves** (code).

**Canonical nature codes are law-neutral.** Examples are `CONTRACT_WORK`,
`PROFESSIONAL_FEES`, `TECHNICAL_FEES`, `RENT_PLANT`, `RENT_LAND_BUILDING`,
`COMMISSION`, `INTEREST_OTHER`, `PARTNER_REMUNERATION`, and `ECOMMERCE`.
Ledger mappings, party data, and engine logic refer only to nature codes. A
pack maps each nature code to a section label for its law. Renumbering under
the Income-tax Act 2025 is therefore a new pack, not a remap of every client.

**Pack content (data):**

```yaml
pack: itax1961
version: 2025-26.1
law: income_tax_act_1961
effective_from: 2025-04-01
effective_to: 2026-03-31
approved_by: "<CA name, membership no.>"
natures:
  PROFESSIONAL_FEES:
    section: "194J(b)"
    trigger: earlier_of_credit_or_payment
    threshold: { kind: aggregate_fy, amount: 50000 }
    rates:
      - { deductee: any, residency: resident, rate: "10" }
    gst_exclusion: when_separately_shown
inoperative_pan_rate: { kind: max_of, values: ["20", "2x_rate"] }
due_dates:
  deposit: { kind: day_of_next_month, day: 7, exceptions: [{ month: 3, due: "04-30" }] }
  statement: { Q1: "07-31", Q2: "10-31", Q3: "01-31", Q4: "05-31" }
interest:
  late_deduction: { kind: per_month_or_part, rate: "1" }
  late_deposit:   { kind: per_month_or_part, rate: "1.5" }
fees:
  late_filing:    { kind: per_day_capped, amount: 200, cap: tds_amount }
tolerances: { amount: 10, timing_days: 15 }
```

Values in this example are illustrative. Every shipped pack must be checked
against the Finance Act and CBDT notifications and signed off by a CA before
it merges.

**Mechanisms (code) are a closed, registered set:**

- **Trigger kinds:** `earlier_of_credit_or_payment`, `on_payment`,
  `on_credit_including_capital_account`.
- **Threshold kinds:** `single_txn`, `aggregate_fy`, `single_or_aggregate`,
  `per_month`.
- **Rate selectors:** by deductee type, residency, PAN status, 197
  certificate.
- **Formula kinds:** `per_month_or_part`, `per_day_capped`, `max_of`.
- **Due date kinds:** `day_of_next_month` with exceptions, `fixed_by_quarter`.

The pack loader rejects any kind it does not know. A new kind is a code
change with tests and a minor engine version bump. There is no expression
language or `eval`, so packs cannot run code.

**Which change is which:**

| Change | Type of change |
| --- | --- |
| Budget changes a rate or threshold | New pack version (data only) |
| Interest rate or due date changes | New pack version (data only) |
| New section with an existing trigger and threshold shape | New nature code plus pack entry (data only) |
| New section with a new mechanism (e.g. 194T credit to capital account) | New trigger kind (code), then data |
| New Income-tax Act numbering | New pack with a new `law`; nature codes unchanged; Clause 34 labels come from the pack |
| New audit form replacing 3CD | New output builder (code); engine unchanged |

**Governance:**

- **Packs live in the repo and change through pull requests.** v1 has no
  in-app pack editing. Engagement-level overrides (tolerances, score
  thresholds, nature mapping) live in the database and are logged.
- **Every pack ships with `vectors.yaml`.** These are worked examples with
  expected liability, interest, and codes. CI runs every vector against every
  pack; a pack without vectors fails CI.
- **Each pack records `approved_by`, and its SHA-256 is computed on load.**
  The engine refuses a pack whose hash differs from the recorded release
  hash.
- **Overlapping or gapped effective ranges for the same law fail
  validation.**
- **The law-transition year resolves per transaction date.** A run spanning
  the 1961/2025 boundary uses both packs, and the Clause 34 builder picks the
  form version from the engagement's assessment year.

### 7.4 Data model (new tables)

All tables are scoped by organization and engagement, and are immutable once
the engagement locks.

| Table | Purpose |
| --- | --- |
| `tds_party` | Entity-level deductee: name, PAN (encrypted at rest, masked hash for lookup), deductee type, residency, PAN status and its as-of date |
| `tds_ldc` | 197 certificates: party, number, nature, rate, limit, valid from and to |
| `tds_nature_mapping` | Ledger to nature code, with source (rule suggestion or user), confirmed by, and confirmed at |
| `tds_run` | Engagement, period, pack ID, version and hash, config, input fingerprint, status, gate results |
| `tds_row` | Canonical row: role, batch ID, source row number, TAN, PAN hash, nature, section label, quarter, dates, amounts, CIN, statement row reference |
| `tds_liability` | Liability output per party, nature and quarter, with rule IDs and journal-line lineage |
| `tds_match` | Match group: pass, score, state, plus member rows (n-ary) |
| `tds_exception` | Variance code, owner, amounts, interest or fee, ageing date, state, disposition and rationale; mirrored into `AuditException` as a finding |

The existing `Reconciliation*` tables stay as they are for two-way kinds. The
old `tds_26as` and `tds_deductor_deductee` kinds remain available and are
marked legacy in the UI once v1 ships.

### 7.5 API (engagement-scoped)

```text
POST  /engagements/{id}/tds/sources            upload challan | statement | justification | party_master | ldc
GET   /engagements/{id}/tds/parties            list, with missing-data flags
PUT   /engagements/{id}/tds/nature-mappings    confirm or override mappings
POST  /engagements/{id}/tds/runs               run with config; idempotent on input fingerprint
GET   /engagements/{id}/tds/runs/{run_id}      summary, gates, totals
GET   /engagements/{id}/tds/runs/{run_id}/exceptions?code=&owner=&state=
PATCH /engagements/{id}/tds/exceptions/{eid}   disposition (rationale required)
GET   /engagements/{id}/tds/runs/{run_id}/clause34?format=xlsx|json
GET   /tds/rule-packs                          available packs, versions, effective ranges
```

The frontend pages `tds-applicability.tsx` and `tds-challans.tsx` move off
`lib/mock-tax.ts` onto this API. A Clause 34 review page is added.

## 8. Phases and acceptance

Each phase ships independently and must pass its acceptance criteria before
the next starts.

| Phase | Scope | Acceptance |
| --- | --- | --- |
| **P0 Foundations** | Rule pack loader and validation, FY 2025-26 pack with vectors, nature codes, party master, nature mapping UI, Tally PAN and TDS details pull | Vectors pass in CI. A real client's parties and ledgers load, with every gap flagged. |
| **P1 Liability and challans** | Liability engine, OLTAS challan parser, passes 1–3 on books to challan, codes `NOT_DEDUCTED`, `SHORT_DEDUCTION`, `LATE_*`, `NOT_DEPOSITED`, 201(1A) interest | On one parallel-run engagement, liability and interest agree with the manual working within ₹1 per party and section. |
| **P2 Four-way** | FVU parser, statement and challan links, pass 4 fuzzy, remaining codes, five gates, 234E | Gates reproduce the manual tie-out for one full year of one client. |
| **P3 Clause 34 and workpaper** | 34(a)/(b)/(c) builders, workpaper registration, decision log views, exports | Partner signs off a Clause 34 produced by the tool on a live engagement. |
| **P4 Deductee side** | 26AS / AIS parser, TDS receivable reconciliation under M7, TRACES justification cross-check | Receivable matches 26AS, or every difference is coded. |
| **P5 New Act** | Income-tax Act 2025 pack and section mapping, transition-year handling, new audit form builder when notified | FY 2026-27 vectors pass. A mixed-year run resolves both packs correctly. |

## 9. Success metrics

- **Auto-match rate.** Measured both by count and by amount, on the
  parallel-run engagements. Targets: ≥ 85% by amount after P2, with a false
  auto-match rate below 0.5% on a manager-sampled 200-row check.
- **Staff time.** Hours to a reviewed Clause 34 should fall by half against
  the firm's recorded baseline for the same client.
- **Determinism.** Re-running a locked engagement gives the same result
  fingerprint 100% of the time.
- **Rule change cost.** A Budget rate or threshold change ships as a pack
  pull request with no engine diff.

## 10. Risks

| Risk | Mitigation |
| --- | --- |
| Clients' books lack PAN or nature data | Party master CSV, nature suggestions, a `NEEDS_REVIEW` path, and a data-completeness score shown before the run |
| A wrong value in a rule pack spreads to every client | CA sign-off, worked vectors, pinned hashes, and a pack version shown on every output |
| FVU file format revisions | Parser versioned per file-format version, with fixtures per version |
| Fuzzy matches hide real defaults | Fuzzy is review-only and never auto-matches; explicit identity always wins |
| Portal lag creates false defaults | `TIMING` code with a pack-defined ageing limit, plus an `as_of` date on every source |
| Law-transition year mistakes | Per-transaction pack resolution, and vectors that span the boundary |

## 11. Open questions

1. Which TDS software exports do target clients use? This decides whether the
   XLSX statement fallback is needed in P2 or can wait.
2. Should engagement-level rate overrides exist at all (for example a
   disputed nature)? Or should a dispute always be a disposition on the
   exception?
3. Retention period for uploaded PAN data after the engagement locks.

## 12. Implementation status (P0 + P1, branch `feat/tds-reconciliation`)

Built:

- **Rule packs.** `backend/app/tds/rulepack.py` loads JSON packs from
  `backend/app/tds/packs/`. It validates them against the closed set of
  mechanism kinds, hashes them, and resolves a pack by date.
  `itax1961_fy2025-26.json` is seeded from Finance Act 2025 with
  `approved_by: null`. The UI and every run show it as not signed off.
- **Engine.** `backend/app/tds/engine.py` covers:
  - books liability per deductee and nature;
  - thresholds (single, aggregate, and per month);
  - 206AA when PAN is missing;
  - the Tally lower-rate flag;
  - FIFO allocation of deductions and challans;
  - 201(1A) interest;
  - the variance codes in §6.3 except `PAN_MISMATCH`, `SECTION_MISMATCH`,
    `QUARTER_ERROR`, `NOT_REPORTED`, `LATE_FILING`, `LDC_EXCEEDED` and
    `TIMING`, which need statements or 26AS (P2/P4).
- **Challans.** `backend/app/tds/challan.py` parses OLTAS / TRACES CSV or
  XLSX exports and derives the CIN.
- **Tally.** The ledger fetch now requests `IncomeTaxNumber`,
  `IsTDSApplicable`, `TDSApplicable`, `TDSDeducteeType`, `TaxType`,
  `TDSDeducteeIsSpecialRate` and `TDSDeducteeSpecialRate`. These are stored
  as `ledger_accounts.tax_details`. The probe adds `masters_ledgers_all_fields`
  so a CA run can confirm the tag names on a TDS-enabled company. Until that
  run, the names come from the TallyPrime ledger schema and are unverified on
  real Tally (see the connector acceptance item AC-7).
- **API and UI.** `/tds/*` and `/engagements/{id}/tds/*` routes are in
  `backend/app/routers/tds.py`, and the `/app/tds` page is in
  `frontend/src/pages/tds.tsx`.

Deviations from this PRD:

- **Rule pack format.** Packs are JSON, not YAML, to avoid a new dependency.
  Worked vectors live in `backend/tests/test_tds_engine.py` instead of a
  per-pack `vectors.yaml`.
- **PAN storage.** PAN is stored in plain JSON and masked in API output.
  Encryption at rest is still open.
- **Party data source.** Party data comes from Tally only. There is no
  party-master CSV; this was a product decision.
- **Matching.** Matching is FIFO allocation with tolerance. Confidence
  scoring and the fuzzy pass come with P2, when statements give a second
  identity to match on.
- **Liability trigger.** The trigger is the booking date of the expense line.
  Advances paid before booking are not yet treated as a trigger.
- **Not in P1.** Exceptions are not mirrored into findings. The workpaper
  registry is not wired up yet (P3).

## 13. Plan for P2–P5 (branch `feat/tds-phases-2-5`)

Research done on 2026-11-01:

- **Statement file.** The 26Q statement text layout follows the published
  Protean file format (`^`-delimited `FH`/`BH`/`CD`/`DD` records).
- **26AS text file.** TRACES has no public spec for the 26AS text download.
  The parser accepts both that text file and its common CSV/XLSX conversion,
  and stays unverified until a real file is tested.
- **New Act.** From 1 Apr 2026, under the Income-tax Act 2025:
  - sections become `393(1) Table S.No …`;
  - the statement form becomes Form 140 and 26AS becomes Form 168;
  - challans use 4-digit payment codes (for example `1023`/`1024` for
    contractors and `1027` for professional fees).

| Phase | Build | Done when |
| --- | --- | --- |
| P2 | `tds/statement.py` parses 26Q `.txt`/`.fvu`. Statement upload with filing date. Four-way checks on books deduction, statement rows and challans: `NOT_REPORTED`, `PAN_MISMATCH` (difflib name match, review only), `SECTION_MISMATCH`, `QUARTER_ERROR`, `LATE_FILING` with the 234E fee capped at the TDS amount, and statement challans not found among uploaded challans. The five gates sit in the run summary; a gate counts as waived once every exception behind it is dispositioned. | Engine and API tests cover each code and gate. |
| P3 | `tds/clause34.py` builds the 34(a)/(b)/(c) schedules and the Clause 21(b) disallowance list (40(a)(ia) at 30%, 40(a)(i) at 100%). JSON and XLSX export. Open TDS exceptions are mirrored as findings. | Clause 34 export is checked against hand-computed totals. |
| P4 | `tds/form26as.py` reads the TRACES text or CSV/XLSX. Deductee-side check: TDS receivable in books (customer voucher lines) against 26AS Part I, by deductor and quarter. Codes: `CREDIT_NOT_IN_26AS`, `CREDIT_NOT_IN_BOOKS`, and `TIMING` when the 26AS as-of date is before the deductor's statement due date plus 15 days. | Receivable test cases pass. Real-file check is pending. |
| P5 | `itax2025_fy2026-27.json` pack: 393 labels, 4-digit challan codes, unsigned. A run whose period spans two packs is rejected with a clear error (FY-aligned engagements never span two). Clause 34 for FY 2026-27 keeps the 3CD layout and is labelled provisional until the new audit form is notified. | Pack vectors pass. A cross-pack period returns 422. |

Deferred, with reasons:

- **24Q/27Q statement parsing.** Their record layouts differ, and salary and
  non-resident computation are out of scope.
- **Form 140 file format.** Not published yet.
- **AIS JSON.** 26AS covers TDS credits.
- **`LDC_EXCEEDED`.** Tally has no certificate limit to check against.
- **Correction-return file generation.** Filing is a non-goal.

### P2–P5 status (2026-11-01)

All four phases are built on `feat/tds-phases-2-5`, and the page `/app/tds`
shows the new parts: gates, statements, 26AS, and Clause 34 export.

- **P2.** Built:
  - `backend/app/tds/statement.py`, which reads 26Q files only;
  - checks on statements against books and challans (`_statements` in the
    engine);
  - the 234E late-filing fee;
  - the five gates, with waivers.
- **P3.** Built:
  - `backend/app/tds/clause34.py`, with JSON and XLSX export;
  - TDS findings in the findings list (`rule_version tds-v1`);
  - the `tds_clause34` workpaper (the registry now has 33 types).
- **P4.** Built `backend/app/tds/form26as.py` and the receivable check
  (`_receivable` in the engine). The 26AS text parser is still unverified on
  a real file.
- **P5.** Built the `itax2025_fy2026-27.json` pack, which is not signed off.
  A run whose period spans two packs is rejected.

Other changes:

- **Rule pack version.** The FY 2025-26 pack is now `2025-26.2`. Version `.1`
  had no fee or disallowance blocks.
- **How deductions are matched.** A deduction now settles the bill in its own
  voucher first, then the oldest open bill.
- **Before release, check with real files:**
  - a 26AS text file;
  - a 26Q statement produced by an actual RPU;
  - the review notes in both rule packs.
