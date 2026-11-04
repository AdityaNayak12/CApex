# Draft financial statements — Phase 2 spec and plan

Status: approved 2026-11-03. All four slices built (P2b, P2a, P2c, P2d).
Builds on P1 (PR #12, `backend/app/financials/`).
Parent PRD: [financial-statements-prd.md](financial-statements-prd.md).

## Goal

Produce a full draft set (face and notes) for one company (Schedule III Div I)
and one partnership firm (ICAI NCE Guidance Note) that a partner accepts with
only typographical edits.

## Scope

| # | Item | PRD ref |
| --- | --- | --- |
| 1 | Entity constitution drives the format pack. Ships `icai_nce_2024`. | §6.1 |
| 2 | Profit to partners' capital by profit-sharing ratio (NCE). | §6.4 |
| 3 | Reclassification engine: current maturities of long-term debt, pack-allowed netting, reviewer switch-off with reason. | §6.4 |
| 4 | Disclosure inputs: structured forms, carry-forward, "confirm for this year". | §6.5 |
| 5 | Notes engine: book-fed breakdown notes, books-plus-input notes, input-only notes. | §6.5 |
| 6 | Disclosure checklist per pack (filled, not applicable with reason, missing). | §6.5 |
| 7 | Schedule III ageing for trade receivables and trade payables. | §6.1 |
| 8 | Release checks 5, 6, 8 and 9. | §6.6 |
| 9 | Rounding with a pack-defined plug line. | §6.1, §6.6 |
| 10 | PDF output with banner and signature blocks. XLSX gains notes sheets, and face cells become formulas. | §6.7 |

Out of scope (P3 or later): ratios and variance explanations, cash flow
statement, LLP pack, version comparison, uploaded signed statements for
check 6, workpaper feed from released drafts, depreciation computation.

## What exists today (relevant to P2)

- P1 engine already reclassifies per ledger. Tally parties are separate
  ledgers, so "party-level detail" for the three sign rules already works.
- `JournalEntry` / `JournalLine` are populated by the Tally normalizer, with
  `posting_date` per voucher. No bill-wise allocations or due dates are
  imported (`build_ageing` returns `unsupported` for this reason).
- `app/audit/exports.py` already renders PDF with reportlab.
- Every engagement uses `schedule_iii_div1` (shortcut comment in
  `routers/financials.py`). `Entity` has no constitution field.

## Design

### 1. Constitution and pack selection

- Add `Entity.constitution`: `company | partnership | proprietorship | llp | trust | aop`, nullable.
- Pack resolution: `company` maps to `schedule_iii_div1`. `partnership`,
  `proprietorship`, `trust`, `aop` map to `icai_nce_2024`. `llp` and null are
  blocked with "Set the entity's constitution" (LLP pack is P3).
- The setting appears in the entity settings and on the Financial statements
  page header. Changing it after a draft release is allowed. The next draft
  pins the new pack.

### 2. Pack schema v2

Added keys, validated in `formatpack._build` like P1 keys:

- `notes`: ordered list. Each note has `code`, `title`, `lines` (face line
  codes it explains) and `rows`. A row is one of:
  - `{"kind": "ledgers", "line": "<code>"}`: one row per mapped ledger.
  - `{"kind": "input", "form": "<form code>", "field": "<path>"}`.
  - `{"kind": "computed", "fn": "<name>"}`, from a fixed whitelist (for
    example `ageing_receivables`, `ageing_payables`, `partners_capital`).
- `forms`: input forms. Each field has `name`, `type` (`text | money | percent | date | bool | enum | party | table`), `required`, and for tables the column fields. Validation is in Python, not JSON Schema, to stay dependency-free.
- `checklist`: note codes required for the pack, each with `applies_when`
  (`always`, or a line code that must be non-zero).
- `ageing`: bucket sets and category splits from PRD §6.1.
- `netting`: pairs of line codes the pack allows to net (for example GST
  input and output). Default: none.
- `rounding`: allowed units by total-income band, and `plug_line`.
- `profit_carried_to`: becomes `{"mode": "line", "code": ...}` or
  `{"mode": "partners", "form": "partners"}`.

### 3. `icai_nce_2024` pack

- Face per ICAI Guidance Note on Financial Statements of Non-Corporate
  Entities (periods from 1 April 2024): Owners' funds (capital, current
  accounts, reserves), non-current and current liabilities, assets mirroring
  Div I.
- Tally reserved groups: `Capital Account` maps to owners' capital.
  Partner ledgers under it carry the partner name.
- Profit is shared by the profit-sharing ratio from the `partners` form.
  Interest on capital and remuneration to partners are P&L lines
  (keyword rules), as the Guidance Note requires.
- Proprietorship: one owner at 100%, no form needed.
- The pack ships with `approved_by: null`. The unsigned-pack banner stays
  until a CA signs it off.

### 4. Reclassification engine

- Current maturities of long-term debt: the `borrowings` form has
  "payable within 12 months" per loan ledger. The engine moves that amount
  from `BS.NCL.LTB` to `BS.CL.STB` as an engine RJE.
- Netting: only pack `netting` pairs, per the pack. Div I and NCE ship none.
- Switch-off: new table `fs_reclass_overrides` (engagement, rule code,
  ledger, reason, user, time). An overridden reclass is listed as "switched
  off" with its reason and not applied. Carries forward to the next year's
  engagement as a suggestion, not automatically.

### 5. Disclosure inputs

- New table `fs_disclosures`: engagement, entity, form code, payload JSON,
  status (`draft | confirmed | not_applicable`), reason, `carried_from_id`,
  updated_by, confirmed_by, timestamps. Unique per (engagement, form).
- On first read for an engagement, each form is seeded from the prior
  engagement's confirmed payload, with status `draft`. The UI shows
  "Confirm for this year".
- Confirming needs a write role. `not_applicable` needs a reason.
- Cross-validation in Python per form. P2 set:
  - Promoter and over-5% holdings must not exceed the shares in the share
    capital form.
  - The partners' profit-sharing ratio must total 100%.
  - The current maturity of a loan must not exceed its balance.
- Locked engagements reject writes through `engagement_id`, like P1 tables.

P2 forms:

| Pack | Forms |
| --- | --- |
| Div I | `general` (rounding unit, place, signatories, auditor FRN and membership number), `share_capital`, `borrowings`, `msme_parties`, `related_parties`, `contingent_liabilities`, `commitments`, `accounting_policies`, `ppe_movement`, `ageing_overrides` |
| NCE | `general`, `partners`, `borrowings`, `msme_parties`, `related_parties`, `contingent_liabilities`, `accounting_policies`, `ppe_movement`, `ageing_overrides` |

`accounting_policies` picks from a small library in the pack (text the user
can edit), not free-form only.

### 6. Notes engine

- New `app/financials/notes.py`. It takes the engine result, the
  disclosures and the journal-based ageing, and returns notes in pack order.
- Each note has `code`, `title`, `rows`, `total`, and `face_total` (the sum of
  its face lines). Check 5 compares `total` to `face_total`.
- PPE note: net block comes from books. Gross block, additions, disposals and
  depreciation come from the `ppe_movement` form. The form's closing net
  block must equal books, so check 5 catches a mismatch (PRD open question 3,
  "accept net block, user enters movement").

### 7. Ageing

- Method: FIFO on voucher dates. For each ledger mapped to `BS.CA.TR` (or
  `BS.CL.TP`), the closing balance is allocated against the most recent
  debits (credits for payables) in the journal, back to the opening balance.
  The opening balance is aged from the prior engagement's FIFO result when
  it exists, else bucketed as "more than 3 years" with a warning.
- Age is counted from the voucher date. Schedule III allows the transaction
  date where no due date is specified. The note says so.
- Categories come from the `msme_parties` form (MSME vs others) and the
  `ageing_overrides` form (disputed, doubtful).
- A ledger with no journal lines (TB-only import) needs a manual row in
  `ageing_overrides`, or check 8 fails.
- New pure function `schedule_iii_ageing` in `app/financials/ageing.py`. The
  existing `AGE_BUCKETS` audit ageing stays as is.

### 8. Release checks

| Check | Rule | Fails when |
| --- | --- | --- |
| 5 NOTES_TIE | Each note total equals its face lines. | Any difference over ₹0. |
| 6 COMPARATIVES | Prior-year column equals the prior engagement's latest released draft, line by line. | Any line differs and has no "regrouping" or "restatement" mark with a reason (stored in the `general` form). `not_applicable` when there is no prior released draft. |
| 8 AGEING_TIE | Ageing totals equal the TR and TP face lines. | Any difference. |
| 9 CHECKLIST | Every applicable checklist note is filled or not applicable. | Any is missing or still `draft`. |

All checks run before rounding, as in P1.

### 9. Rounding

- The `general` form picks the unit. The pack limits the choice by the total
  income band.
- Applied last, to rendered output only. Each line rounds half-up. The
  difference against the rounded total goes to `rounding.plug_line`. The
  draft JSON keeps both the exact and the rounded figures.

### 10. Output

- **PDF** (`render.to_pdf`, reportlab): cover with entity name and FY, face
  statements, notes, rounding unit, and the banner "Prepared from books of
  account; subject to management approval". Signature blocks for directors
  or partners, and for the auditor (FRN, membership number, place, date,
  UDIN placeholder) from the `general` form.
- **XLSX**: one sheet per note. Face cells become formulas that point at the
  note total cells.
- **Screen**: new Notes tab. Each note shows rows and, for input notes, its
  form inline. Checks tab gains the checklist.

## API additions

| Method and path | Purpose |
| --- | --- |
| `PATCH /entities/{id}` field `constitution` | Set constitution (existing route, new field). |
| `GET /engagements/{id}/financials/disclosures` | All forms with status, payload, carried-forward flag. |
| `PUT …/disclosures/{form}` | Save a draft payload (validated). |
| `POST …/disclosures/{form}/confirm` | Confirm, or mark not applicable with a reason. |
| `GET`/`POST`/`DELETE …/reclass-overrides` | Switch an engine reclass off or on. |
| `GET …/notes` | Notes and ageing, with check 5 and 8 detail. |
| `GET …/statements?format=pdf` and `GET …/drafts/{id}?format=pdf` | PDF output. |

## Migration

One Alembic revision: `entities.constitution`, `fs_disclosures`,
`fs_reclass_overrides`. Downgrade drops them. Existing drafts keep their
pinned P1 pack hash and are not re-rendered.

## Delivery slices (one PR each)

1. **P2a — Packs and constitution.** Pack schema v2, `constitution`,
   pack resolution, `icai_nce_2024`, profit to partners, rounding.
2. **P2b — Disclosures and notes.** `fs_disclosures`, forms and validation,
   carry-forward, notes engine, checklist, checks 5 and 9, Notes tab.
3. **P2c — Reclass, ageing, comparatives.** Current maturities, netting,
   switch-off, FIFO ageing, checks 6 and 8.
4. **P2d — Output.** PDF, XLSX notes and formulas.

Each slice ships with backend tests (pytest) and frontend helper tests
(`node --test`), and a browser check on the seeded demo engagement extended
with a partnership entity.

## Risks

- **NCE format correctness.** Built from the Guidance Note text, not from
  signed statements. Needs the CA golden set before the pack is signed.
- **FIFO ageing vs bill-wise.** It differs from Tally's bill-wise ageing when
  payments were set against specific older bills. Bill-wise import is a
  connector change and is left for later.
- **Scope.** P2 is about three times P1. The slices keep each PR reviewable.

## Decisions (2026-11-03)

1. Ageing uses FIFO on voucher dates. No bill-wise import in P2. Revisit in P2c.
2. Constitution is stored on `Entity`, not per engagement.
3. PPE note: books give the net block; the user enters the movement.
4. Slice order: P2b first, then P2a, P2c, P2d.

All four can be changed later without data loss; each only has to be settled
before the slice that uses it.

## P2b as built

Differences from the design above, decided while building:

- Notes ride on the statements response (`notes`, `note_refs`, `checklist`)
  instead of a separate `GET …/notes`. Released drafts therefore pin the notes
  and the disclosure inputs.
- The checklist is derived from the notes: each form a visible note uses is
  required. There is no separate `checklist` pack key.
- Notes are numbered in face order, and the pack loader rejects a note list
  that does not follow the face. Combined notes (loans and advances, other
  assets, investments, provisions, deferred tax) are split into one note per
  face line for that reason.
- Forms shipped for Div I: `accounting_policies` (with a default library),
  `share_capital`, `borrowings`, `msme_parties`, `related_parties`,
  `contingencies` (contingent liabilities and commitments), `ppe_movement`.
  `general` moves to P2d (it feeds the PDF), and `ageing_overrides` and the
  current-maturity column move to P2c.
- Unsaved forms are offered last year's confirmed input (or the pack
  default) without writing anything; saving or confirming persists them.
  There is no `carried_from_id` column.
- Ties shipped: paid-up capital to share capital, tangible net block to PPE,
  intangible net block to intangible assets. Splits: MSME creditors in trade
  payables, secured loans in borrowings.

## P2a as built

- `Entity.constitution` (migration `20261105_entity_constitution`), set from
  the Financial statements page or `PATCH /entities/{id}`. Each pack lists the
  constitutions it serves; financials endpoints answer 409
  `constitution_required` while it is unset or an LLP.
- `icai_nce_2024` reuses the Div I line codes where the heads match, so a
  mapping survives a change of constitution. New heads: owners' capital and
  current accounts, reserves, and interest and remuneration to partners.
- Profit goes to owners' capital account on the face. The owners note splits
  it by the `partners` form's profit-sharing ratio (must total 100%); the last
  owner takes the rounding paisa. Owners' ledgers left off the form show as a
  `NOTES_TIE` difference. A proprietor fills the same form with one row at
  100%, instead of skipping it as first planned.
- Rounding: the `general` form holds the unit (only field so far; P2d adds
  signatories). Each line rounds to two decimals of the unit and the
  difference goes to `rounding.plug_line` (other current liabilities). The
  draft keeps exact and rounded figures. New check `ROUNDING_UNIT` enforces
  the total-income bands (below ₹100 crore: up to millions; at or above:
  lakhs, millions or crores). Notes stay in rupees until P2d.
- Not built: crediting profit to current accounts instead of capital, and the
  P&L-to-capital check (4) as a separate gate; the engine already carries
  profit to the face line.

## P2c as built

- **Reclassification switch-off.** `fs_reclass_overrides` (migration
  `20261106_fs_reclass_overrides`) holds one row per rule and ledger with a
  mandatory reason. A switched-off reclassification stays listed with its
  reason and is not applied. Overrides do not carry forward yet.
- **Current maturities.** The borrowings form gained "Payable within 12
  months" per loan. The pack's `current_maturity` rule moves that amount from
  long-term to short-term borrowings for the current year only. A new
  `CURRENT_MATURITY` check fails when it exceeds the loan balance.
- **Ageing.** FIFO on voucher dates, as decided. Each party's balance is its
  latest invoices; the rest is aged from the opening date with a note that it
  may be older. Debtors use five buckets and four disputed/doubtful
  categories; creditors use four buckets and MSME/others by disputed. Credit
  balances on the line are shown, not aged. The optional `ageing_overrides`
  form (shown under both notes) flags disputed and doubtful parties and can
  give an oldest-unpaid-bill date that ages the whole balance. With a
  trial-balance-only import there are no vouchers, so every party needs that
  date or `AGEING_TIE` fails.
- **Comparatives.** `COMPARATIVES` compares this year's previous-year column,
  line by line, with the prior engagement's latest released draft. Each
  difference needs a regrouping or restatement mark with a reason, saved in
  the general form. Not applicable when there is no prior release.
- **Netting** is not built: neither pack allows any, so the code would be
  unused. Add it with the first pack that needs it.

## P2d as built

- **PDF** (`app/financials/pdf.py`, `?format=pdf` on statements and released
  drafts): cover, balance sheet, statement of profit and loss, notes, and
  signature blocks after each statement and after the notes. Every page
  carries the banner "DRAFT: prepared from the books of account, subject to
  approval and adoption by management." Signatories, place, date, audit firm,
  FRN, partner, membership number and UDIN come from the general form
  ("Signatures for the PDF" on the Statements tab); blanks print as lines.
- With a rounding unit, the face uses the engine's rounded figures and each
  note line rounds its ledgers to the unit, adding a "Rounding difference"
  row where they do not reach the face figure. Amounts use Indian digit
  grouping; the base PDF fonts have no rupee sign, so captions say "Rs.".
- Heading-and-wording tables (accounting policies) print as numbered
  paragraphs. A note whose form is still blank says so.
- **Excel**: one sheet per note with a SUM subtotal per line; the faces point
  at those subtotals and every total is a formula, so the workbook stays
  editable. The workbook is always in rupees; rounding applies to the PDF.
- Released drafts now pin `presentation` (the general form) and `period`, so
  a draft's PDF does not change when the form is edited later.
- Not built: the workpaper feed from released drafts and version comparison
  (P3).
