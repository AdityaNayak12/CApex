# Draft financial statements (balance sheet, P&L, notes) — product requirements

Status: P1 implemented (`backend/app/financials/`, `/app/financials`); P2 in progress, see `financial-statements-p2-plan.md` · Owner: TBD · Date: 2026-11-02

This document specifies a feature that drafts a client's financial statements
from the audited trial balance: the balance sheet, the statement of profit and
loss, and the notes, in the format the law prescribes. It fixes scope,
constraints, and architecture, and lists the decisions still open (§12).

The working name "balance sheet creation" is too narrow. A balance sheet is
never filed alone: Schedule III and the ICAI non-corporate format both require
the P&L and the notes with it, and the balance sheet cannot balance without
the year's profit flowing in from the P&L. The feature therefore drafts the
full set, and the balance sheet is its first output.

## 1. Problem

After fieldwork the CA (or the article) builds the client's final accounts by
hand. They export the trial balance from Tally into Excel, then map each
ledger to a Schedule III head. Next they hand-post audit adjustments and
reclassify debit-balance creditors and overdrawn banks. Finally they build
about 20–30 notes, re-key last year's figures as comparatives, and fix the
sheet until it balances. The work repeats every year for every client. The
mapping is rebuilt from scratch, and a late adjustment means re-doing every
linked note.

This codebase already holds most of what that spreadsheet needs. It has the
period trial balance (`TrialBalanceSnapshot`), the Tally group hierarchy with
reserved names (`LedgerAccount.group_path`), journal lines for ageing, the
prior-year dataset, and a reviewed ledger-to-Schedule-III mapping table
(`AccountMapping`). It also has a first lead schedule built from that mapping
(`build_schedule_iii` in `backend/app/audit/analytics.py`). What is missing is
everything between "ledgers grouped under a free-text line item" and "a set
of statements a partner can sign".

## 2. Users and jobs

| User | Job |
| --- | --- |
| Audit article / staff | Confirm the ledger mapping, post adjustments, fill disclosure inputs, clear tie-out failures. |
| Audit manager | Review mapping changes from last year, review reclassifications and notes, approve adjustments. |
| Partner | Review the draft set and approve it before it goes to the client. |
| Client management | Receives the draft, approves it (outside the tool in v1). |

Roles map to the existing engagement roles; no new role is introduced.

## 3. Goals and non-goals

### Goals (v1)

1. Draft the balance sheet and the statement of profit and loss, with
   previous-year comparatives, from the final trial balance plus audit
   adjustments.
2. Draft the notes that books data can fill, and give a structured input form
   for the notes that need facts the books do not hold.
3. Suggest a mapping for every ledger, deterministically. Carry last year's
   reviewed mapping forward. Make the reviewer confirm every new or changed
   mapping.
4. Apply the standard presentation reclassifications automatically and show
   each one as a reviewable line.
5. Block release until the tie-out checks in §6.6 pass.
6. Export an editable, formula-linked XLSX and a print-ready PDF. Store each
   released draft as an immutable workpaper version.
7. Keep every format (line items, note templates, ageing buckets, ratio
   definitions, rounding rules) in versioned format packs. A Schedule III
   amendment then needs a data change, not an engine change.

### Non-goals (v1)

- **Ind AS (Schedule III Division II and III).** Most of this product's
  clients are SMEs on Indian Accounting Standards (AS). Division II adds OCI,
  statement of changes in equity, and fair-value notes; it is a later pack.
- **Cash flow statement.** It needs a cash/non-cash split of movements that
  the trial balance does not carry. It comes in phase 3 (indirect method,
  AS 3).
- **Consolidation.** Single-entity statements only.
- **Accounting policies text authoring.** The tool offers an editable
  standard policy library; it does not write policies from the books.
- **Auditor's report and CARO.** The existing audit pack covers the opinion.
  CARO is a separate feature.
- **XBRL / MCA AOC-4 filing.** Exports give the data a filing needs. No
  taxonomy tagging or portal upload in v1.
- **Generative text.** No LLM writes figures, mappings, or notes (§4.1).

## 4. Constraints (decided)

These follow the principles in [`prd.md`](prd.md) and
[`architecture.md`](architecture.md), and the TDS feature's precedent in
[`tds-reconciliation-prd.md`](tds-reconciliation-prd.md).

1. **Deterministic, no LLM or ML.** Mapping suggestions come from fixed rules:
   Tally reserved group, then prior-year mapping, then a keyword table in the
   format pack. The same TB, adjustments, mappings, inputs, and pack version
   must give a byte-identical statement fingerprint.
2. **Format is data.** No line-item code, note number, ageing bucket, ratio
   formula, or rounding threshold appears as a literal in engine code.
3. **Every figure has lineage.** Each number on a statement or note links
   down to the ledger balances and adjustment lines that make it up. A
   reviewer can click any figure and see its build-up.
4. **Books are never changed.** Audit adjustments live in this product as a
   separate layer over the trial balance. Nothing is written back to Tally.
5. **Review gate stays.** Only `APPROVED`/`REVIEWED` mappings classify a
   ledger, as `_classification` does today. Unreviewed suggestions show as
   suggestions, never as statement figures.
6. **Pinned reproducibility.** A released draft stores the dataset
   fingerprint, adjustment set hash, mapping set hash, input hash, and format
   pack ID and SHA-256. A locked engagement re-renders with its pinned pack.
7. **Organization scoping and immutability.** Everything is an engagement
   child and follows the existing 404-on-foreign-org rule and the locked
   engagement guards in `backend/app/audit/immutability.py`.
8. **Synchronous.** A 5,000-ledger TB drafts in under 5 s on a developer
   laptop. No job queue.

## 5. Inputs

| Input | Source | Status today |
| --- | --- | --- |
| Final trial balance (opening, Dr, Cr, closing per ledger) | Tally connector, GL/TB upload | Exists: `TrialBalanceSnapshot`. |
| Group hierarchy with Tally reserved names | Tally connector | Exists: `LedgerAccount.group_path`. |
| Prior-year closing balances and mapping | Prior FY dataset in the product | Exists for clients audited here last year. |
| Prior-year audited statements | Upload of last year's signed FS (XLSX template) | New. It is needed in a client's first year here, and when last year was restated. |
| Audit adjustments | Entered in the product, or promoted from a finding | New (§6.2). |
| Party-wise balances for reclassification and ageing | Journal lines and party ledgers | Partly exists: `build_ageing` uses the wrong buckets for Schedule III. |
| Closing stock | TB if inventory is integrated, else user entry with valuation basis | New input. With non-integrated inventory, Tally keeps closing stock outside the TB. |
| Fixed asset register (gross block, additions, disposals, depreciation) | XLSX upload, else derived from ledgers with a warning | New. Ledgers often hold only net values, but the PPE note needs the movement. |
| Disclosure facts | Structured form per note (§6.5) | New. |
| Entity facts | Entity settings: legal form, AS/Ind AS, SMC status, rounding unit | Partly exists on `Entity`. |

Every upload becomes an immutable `ImportBatch` with raw bytes, SHA-256, and
parser version, as today.

## 6. Functional requirements

### 6.1 Format packs

A format pack is versioned, effective-dated data under
`backend/app/financials/packs/`, loaded and validated like the TDS rule packs.

| Pack | Applies to | Phase |
| --- | --- | --- |
| `schedule_iii_div1` | Companies under AS (non-Ind AS) | 1 |
| `icai_nce_2024` | Proprietorships, partnerships, trusts, AOPs (ICAI Guidance Note on financial statements of non-corporate entities, periods from 1 April 2024) | 2 |
| `icai_llp` | LLPs (ICAI Guidance Note for LLPs) | 3 |
| `schedule_iii_div2` | Ind AS companies | Later |

A pack defines:

- **Line-item tree.** Each line item has a stable code (for example
  `BS.NCL.LTB` for long-term borrowings), a label, a statement, a side, a
  current/non-current class, its parent, its display order, and the note it
  links to.
- **Note templates.** Each note lists its rows. A row is fed by mapped
  ledgers, by a disclosure input, or by a computed value.
- **Suggestion rules.** These map Tally reserved groups and keywords to line
  codes (§6.3).
- **Reclassification rules** (§6.4).
- **Ageing bucket sets.**
  - Trade receivables: less than 6 months, 6 months to 1 year, 1–2 years,
    2–3 years, more than 3 years.
  - Trade payables: less than 1 year, 1–2 years, 2–3 years, more than
    3 years.
  - Each table also splits by category: undisputed or disputed, good or
    doubtful for receivables, and MSME or others for payables.
- **Ratio definitions.** The pack defines each ratio's numerator and
  denominator, with the explanation threshold for a change from last year.
- **Rounding rules.** Below ₹100 crore total income, round to hundreds,
  thousands, lakhs, or millions. At ₹100 crore or more, round to lakhs,
  millions, or crores. The 2021 amendment moved the basis from turnover to
  total income; confirm the wording against the MCA notification before the
  pack ships.

`AccountMapping.line_item` (free text today) becomes a line code validated
against the engagement's pack. A migration maps existing free-text values to
codes where they match exactly, and marks the rest `PENDING`.

### 6.2 Audit adjustments

- An adjustment is a balanced journal: date, narration, type, lines (ledger,
  Dr/Cr, amount), and an optional link to the finding that raised it.
- Types:
  - **Proposed (PAJE):** shown on the statement only when its toggle is on.
  - **Agreed (AJE):** management accepted it, so it is always applied.
  - **Reclassification (RJE):** a presentation change only. The engine
    creates these (§6.4), and users can add them too.
  - **Passed / unadjusted (SUM):** it never changes the statements. It feeds
    a summary of unadjusted misstatements against materiality.
- Adjustments may create a new ledger, for example "Provision for audit fee".
  That ledger needs a mapping like any other.
- The adjusted TB view shows these columns: ledger, unadjusted closing, each
  adjustment, and adjusted closing. It exports as a workpaper.
- An adjustment can be posted from a finding, for example an unprovided
  expense or a 40(a)(ia) item from the TDS run. The finding then links to it.
- Approval follows the existing review flow. The manager approves AJEs.

### 6.3 Mapping

The engine proposes one line code per ledger, in this order:

1. The reviewed mapping for the same ledger in the prior FY (carry-forward).
2. A Tally reserved group anywhere in `group_path`, through the pack table.
   For example, `Sundry Debtors` maps to `BS.CA.TR` and `Duties & Taxes` to
   `BS.CL.OCL`.
3. Keyword rules on the ledger name within the group. For example, "TDS
   receivable" under Current Assets maps to `BS.CA.STLA`.
4. No match: the ledger stays unmapped and blocks release.

Rules for confirmation:

- Every suggestion carries its source and a confidence class: carry-forward,
  reserved group, keyword, or none.
- Every suggested head is mapped without a click: when a page that shows the
  mapping opens, and as the suggestion model answers. The source stays on the
  ledger and the activity log says the mapping was automatic. A saved head is
  never replaced, and a rejected one waits for a person. For ledgers with no
  suggestion the reviewer ticks them and maps them all to one head.
- The mapping review screen opens on what changed: new ledgers, changed
  groups, and ledgers whose sign flipped since last year. Unchanged
  carry-forwards come last.
- Some lines cannot be read from a group, such as loans from directors in
  Sundry Creditors or related-party balances. For these the reviewer can set a
  `substance_override` with a mandatory reason. The override carries forward
  to next year.

### 6.4 Presentation reclassifications

The engine applies these as engine-generated RJEs, and shows each one with the
party-level detail behind it:

| Rule | Example |
| --- | --- |
| Debit balances in creditors | Advance paid to a supplier moves to other current assets or advances. |
| Credit balances in debtors | Advance from a customer moves to other current liabilities. |
| Overdrawn bank | A credit bank balance moves to short-term borrowings. |
| Current maturities of long-term debt | The portion payable within 12 months moves to short-term borrowings. The user enters it, or it comes from a loan schedule. |
| Netting | Input and output GST net only where the pack allows it. |
| P&L to equity | Current-year profit goes to Reserves and Surplus (companies) or to partners' capital per the profit-sharing ratio (NCE). |

The reviewer can switch off a single reclassification only by giving a reason.

### 6.5 Notes and disclosures

Notes come in three kinds:

1. **Fully from books.** Examples: the line-item breakdown notes, the
   receivables and payables ageing tables, the PPE movement (when a fixed
   asset register is loaded), the ratios, and the comparatives.
2. **Books plus input.** Examples: share capital (books give the amount; the
   user enters shareholders above 5% and promoter holdings), MSME dues (books
   give the payables; the user flags MSME parties), related-party
   transactions under AS 18 (books give the amounts; the user tags the
   parties), and borrowings (books give the amounts; the user enters security
   and terms).
3. **Input only.** Examples: contingent liabilities, commitments, accounting
   policies (picked from a library and edited), title deeds not in the
   company's name, and the other additional regulatory information items.

Requirements for notes and disclosures:

- Each input-kind note has a structured form, not free text, so it carries
  forward and validates. For example, promoter shareholding percentages must
  agree with the share capital note.
- Inputs carry forward from last year as editable defaults. Each one is
  marked "confirm for this year" until a user confirms it.
- A disclosure checklist per pack lists every required note. Each note is
  marked filled, not applicable (with a reason), or missing. Missing notes
  block release.
- When a ratio moves by more than the pack threshold (25% for Schedule III),
  the user must enter an explanation.

### 6.6 Tie-out checks (release gates)

A draft can be released only when all of these pass:

1. The adjusted TB nets to zero.
2. Total assets equal total equity plus liabilities, to the rupee, before
   rounding.
3. Every ledger with a non-zero balance or movement has a reviewed mapping.
4. The P&L result equals the movement taken to Reserves and Surplus or to
   partners' capital.
5. Each note total equals its line on the face of the statement.
6. Prior-year comparatives equal last year's released draft, or the uploaded
   signed statements. Any difference must be marked as a regrouping or a
   restatement with a reason.
7. Opening balances equal prior-year closing balances. This reuses the
   existing continuity check.
8. Ageing table totals equal the trade receivables and trade payables lines.
9. No disclosure checklist item is missing.

Rounding happens last. The engine rounds the face of the statement and then
pushes any rounding difference into a fixed, pack-defined line, so the
displayed totals still foot.

### 6.7 Output

- **Screen.** The statements and notes render side by side, and each figure
  drills down to its ledgers and adjustments.
- **XLSX.** The workbook has sheets for the adjusted TB, the mapping, each
  statement, and each note. Statement cells are formulas that point at the
  note cells, so the CA can still edit the file in Excel after export.
- **PDF.** A print layout with the entity name, the rounding unit, and
  signature blocks for the directors or partners and for the auditor (with
  firm registration number, membership number, place, date, and UDIN
  placeholder).
- **Workpaper.** The existing `schedule_iii_balance_sheet` and
  `schedule_iii_profit_loss` workpapers are fed from the released draft. A
  new `financial_statements_notes` workpaper is added.
- **Versions.** Each release is an immutable version, and versions can be
  compared to show which figures changed between draft 1 and draft 2.

## 7. Architecture

The pipeline runs these stages in order:

1. `resolve_active_dataset`: the existing step that picks the TB snapshots.
2. Apply adjustments: AJE, toggled PAJE, and RJE.
3. Resolve mappings against the pack.
4. Run the engine reclassifications.
5. Aggregate line items.
6. Build the notes from books data and disclosure inputs.
7. Attach comparatives.
8. Run the tie-out checks.
9. Round.
10. Render the screen, XLSX, and PDF.

- New module `backend/app/financials/`, with `packs/`, `engine.py`,
  `adjustments.py`, `notes.py`, `render.py`, and `models.py`. It reuses
  `build_account_rollforward` for the per-ledger balances and
  `account_in_group` for reserved-group matching. `build_lead_schedule`
  stays for analytics and is not extended into the statement engine.
- New tables: `adjustments`, `adjustment_lines`, `disclosure_inputs`
  (engagement, note code, JSON payload, confirmed_by), and
  `financial_statement_drafts` (released versions with the pinned hashes).
- `AccountMapping` gains `line_code`, `format_pack`, and
  `substance_override_reason`. The free-text `line_item` stays readable for
  one release, then is dropped.
- Frontend: a new "Financial statements" page in the engagement shell, with
  tabs for Mapping, Adjustments, Statements, Notes, and Checks. The existing
  analytics mapping UI moves under it.

## 8. Professional and regulatory risk

- **Auditor independence.** Section 144 of the Companies Act bars a statutory
  auditor from providing accounting and bookkeeping services to the audit
  client. Preparing a company's financial statements can fall inside that
  bar. The product must frame its output as a draft for management to review
  and adopt. The draft carries a "Prepared from books of account; subject to
  management approval" banner until management approval is recorded. For
  non-corporate tax audit clients the constraint is weaker. Engagement
  letters still need to say who prepares the statements. Get this wording
  reviewed by a practising partner before launch.
- **Format correctness.** A wrong line item in a signed balance sheet is a
  professional failure. Each pack needs a golden set: about 5 real,
  anonymised client TBs with their signed statements, tested to the rupee.

## 9. Phases

| Phase | Scope | Exit criterion |
| --- | --- | --- |
| P1 | `schedule_iii_div1` pack: line items and suggestion rules. Adjustments layer. Mapping suggest and carry-forward. Balance sheet and P&L face with comparatives. Tie-out checks 1–4 and 7. XLSX export. | A golden-set client's balance sheet and P&L match its signed statements to the rupee. |
| P2 | Reclassification engine. Book-fed notes. Schedule III ageing. Disclosure input forms and checklist. Checks 5, 6, 8, and 9. PDF. `icai_nce_2024` pack. | A full draft set (face and notes) for one company and one partnership firm is accepted by a partner with only typographical edits. |
| P3 | Ratios with variance explanations. Remaining additional regulatory information. Cash flow statement (indirect method). LLP pack. Version comparison. | A CA in the pilot drafts the full set in under 2 hours, against a baseline of about 1–2 days today. |
| Later | Division II (Ind AS), XBRL export, consolidation. | — |

## 10. Success metrics

- The time from the final TB to a partner-approved draft. Measure the
  baseline with 3 pilot firms first.
- The share of ledgers whose suggested mapping is accepted unchanged.
  Targets: 95% or more for carry-forward clients, and 70% or more in a
  client's first year here.
- The number of manual edits made to the exported XLSX before signing. This
  is a proxy for what the draft got wrong.
- The release-gate failures per draft, by gate. These show where the format
  packs are weak.

## 11. Gaps in the current code this feature closes

- `AccountMapping.line_item` is free text, so two staff can name the same
  head two ways and split one line.
- Only reviewed mappings classify a ledger. That is correct, but there is no
  suggestion source today, so every ledger is mapped by hand.
- There is no adjustment layer. Statements always show the unadjusted books.
- There are no reclassifications. Debit-balance creditors show as negative
  liabilities.
- The P&L result does not flow to equity, so the balance sheet does not
  balance.
- The `_special_schedule` outputs (fixed assets, related party, contingent
  liabilities) return "unsupported" stubs.
- The `AGE_BUCKETS` constant uses audit buckets (0–30, 31–60 days, and so
  on), which differ from the Schedule III buckets.
- There is no rounding and no print format.

## 12. Open questions for discussion

1. **Which entity type comes first?** Most clients may be partnership firms
   and proprietorships on tax audit, which would favour the NCE pack, not
   Schedule III. If so, swap the packs between P1 and P2. This needs the
   client mix from pilot firms.
2. **Who uses it: the auditor or the client's accountant?** Section 144 (§8)
   may push the company use case toward the client's own accountant or a
   separate firm. That changes who has access and who signs off.
3. **Where does the fixed asset register come from?** We can require an
   upload, build a light register in the product, or accept net block only
   in P1.
4. **How do companies differ from NCE on depreciation?** Companies use
   Schedule II rates and NCEs often use Income-tax Act rates. Do we compute
   depreciation, or only present what the books and register say? The
   recommendation is to present only in v1.
5. **Is Tally's closing stock reliable?** With non-integrated inventory, do
   we pull the closing stock figure from the stock summary through the
   connector, or require user entry?
6. **Do we push adjustments back to Tally?** Exporting AJEs as a Tally import
   XML would save the client re-keying them. It conflicts with constraint
   4.4 only if we write directly, not if we hand over a file.
7. **Is the auditor's report in scope?** It could be generated alongside the
   statements, or stay in the existing audit pack only.

## Sources

- KPMG, [Schedule III to the Companies Act, 2013 (2021 amendments)](https://assets.kpmg.com/content/dam/kpmg/in/pdf/2021/05/chap-1-aau-schedule-III-to-the-companies-act-2013.pdf)
- Vinod Kothari, [MCA introduces additional disclosures in financial statements](https://vinodkothari.com/2021/03/mca-introduces-a-cartload-of-additional-disclosures-in-the-financial-statements/)
- TaxGuru, [Amendments to Schedule III effective 1 April 2021](https://taxguru.in/company-law/amendments-schedule-iii-companies-act-2013-effective-1st-april-2021.html)
- ICAI, [Guidance Note on financial statements of non-corporate entities](https://kb.icai.org/pdfs/PDFFile6659b3f9884904.59636829.pdf)
- Tally Solutions, [Financial statements for non-corporate entities](https://tallysolutions.com/accounting/icai-financial-statements-for-nces/)
- Tally Solutions, [Trial balance to Schedule III with TallyPrime](https://tallysolutions.com/smart-moves/expert-insights/trial-balance-to-schedule-iii-financial-statements/)
- ICAI AI use case, [NCE financial statements preparation tool](https://ai.icai.org/usecases_details.php?id=228)
