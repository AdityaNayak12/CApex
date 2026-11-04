# Draft financial statements — Phase 3 spec and plan

Status: approved 2026-11-04 with the recommended defaults. P3a (ratios) built; P3b–P3e to follow. Builds on P1 and P2 (PRs #12–#17,
`backend/app/financials/`). Parent PRD:
[financial-statements-prd.md](financial-statements-prd.md); P2 plan:
[financial-statements-p2-plan.md](financial-statements-p2-plan.md).

## Goal

A CA in the pilot drafts the full set (face, notes, ratios, cash flow and the
additional regulatory information) in under 2 hours, against a baseline of
about 1–2 days today (PRD §9 exit criterion).

## Scope

| # | Item | PRD ref |
| --- | --- | --- |
| 1 | Schedule III ratios with variance explanations over 25%. | §6.1, §6.5 |
| 2 | Remaining additional regulatory information (Schedule III Div I, Part I, para 6). | §6.5 |
| 3 | Cash flow statement, indirect method (AS 3). | §3 non-goals, §9 |
| 4 | `icai_llp` pack for LLPs. | §6.1 |
| 5 | Version comparison between released drafts. | §6.7 |
| 6 | Schedule III workpapers fed from the released draft; new notes workpaper. | §6.7 |

Out of scope: Ind AS (Division II), XBRL, consolidation, auditor's report and
CARO, bill-wise ageing from Tally, depreciation computation.

## Design

### 1. Ratios (P3a)

- Pack key `ratios`: each ratio has a code, label, numerator and denominator
  as expressions over line codes and named inputs, an `average` flag (opening
  and closing average for balance sheet terms), and the explanation
  threshold (25%). Div I only; the NCE Guidance Note does not require them.
- The eleven Schedule III ratios: current ratio, debt-equity, debt service
  coverage, return on equity, inventory turnover, trade receivables turnover,
  trade payables turnover, net capital turnover, net profit ratio, return on
  capital employed, return on investment. Definitions follow the ICAI
  Guidance Note on Division I.
- Terms the books cannot give come from a `ratio_inputs` form: principal
  repaid during the year (debt service), the credit share of sales and
  purchases (default 100%), income from investments.
- Previous-year values come from the prior column. Where last year's opening
  balances are missing, averages fall back to the closing balance and the
  ratio says so.
- A `ratio_explanations` form holds one reason per ratio. New check
  `RATIO_EXPLANATIONS` fails while a ratio moved more than 25% without a
  reason.
- Output: a ratios note (screen, PDF, Excel) with current, previous, change %
  and reason.

### 2. Additional regulatory information (P3c)

- One form per Schedule III item, mostly "applicable yes/no" plus a
  structured table where the item has one:
  - title deeds not held in the company's name (table);
  - revaluation of PPE (amount, valuer);
  - loans and advances to promoters, directors, KMP and related parties
    repayable on demand or without terms (table, with % of total);
  - CWIP and intangibles under development ageing (table by bucket; total
    must tie to the face, check 5);
  - benami property proceedings;
  - borrowings secured by current assets: quarterly returns agree with books
    (table by quarter with differences);
  - wilful defaulter; relationship with struck-off companies (table);
  - registration of charges pending; compliance with layers of companies;
    schemes of arrangement; utilisation of borrowed funds and share premium;
  - undisclosed income surrendered; CSR (amount required, spent, shortfall);
    crypto or virtual currency.
- Each form joins the Div I checklist (check 9). Most clients answer "not
  applicable" once and carry it forward each year.
- One combined "Additional regulatory information" note in the PDF.

### 3. Cash flow statement (P3b)

- Indirect method under AS 3, built from the two balance sheets and the P&L:
  - profit before tax, plus depreciation and finance costs, less interest and
    dividend income;
  - working capital: changes in receivables, inventories, loans and
    advances, other assets, payables, other liabilities and provisions;
  - investing: PPE additions and disposal proceeds (from `ppe_movement`),
    change in investments, interest and dividends received;
  - financing: change in borrowings and capital, finance costs paid,
    dividends or drawings.
- Pack key `cash_flow` assigns every line code a role (`cash`,
  `working_capital`, `investing`, `financing`, `non_cash`, `profit`), so the
  NCE and LLP packs reuse the engine.
- Items the books cannot split come from a `cash_flow_inputs` form: profit or
  loss on sale of assets, interest and dividend received, income tax paid,
  dividends paid. Each defaults to a book-derived estimate the user confirms.
- New check `CASH_FLOW_TIE`: net cash flow equals the change in cash and cash
  equivalents. Any residual shows as an unexplained line and fails the check.
- Applies when the general form says so. Default on for companies and off
  for others; small companies and OPCs are exempt under Section 2(40), and
  only Level I non-corporate entities must present it.
- Output: a third statement on screen, in the PDF and in Excel.

### 4. `icai_llp` pack (P3d)

- Derived from `icai_nce_2024`: partners' funds (partners' contribution,
  partners' current accounts, reserves and surplus), the same liabilities and
  assets, profit shared by the LLP agreement ratio through the existing
  partners form.
- Constitution `llp` starts resolving to this pack; the "not supported yet"
  message goes away.
- Built from the ICAI guidance for LLPs and the Form 8 headings. Ships
  unsigned, like the other packs.

### 5. Version comparison (P3e)

- `GET …/drafts/compare?from=<id>&to=<id>`: line-by-line differences on both
  faces and every note total, plus which checks and disclosures changed.
  Pure function over the two pinned draft JSONs; no new tables.
- Release tab: pick two versions; changed lines highlighted.

### 6. Workpaper feed (P3e)

- `schedule_iii_balance_sheet` and `schedule_iii_profit_loss` take the latest
  released draft as their source when one exists, else the current analytics
  as today.
- New `financial_statements_notes` workpaper from the released draft's notes.

## Delivery slices (one PR each)

1. **P3a — Ratios.** Pack ratios, inputs and explanations forms,
   `RATIO_EXPLANATIONS`, ratios note in screen, PDF and Excel.
2. **P3b — Cash flow.** Pack roles, inputs form, engine, `CASH_FLOW_TIE`,
   third statement in all outputs.
3. **P3c — Additional regulatory information.** Forms, checklist, ties,
   combined note.
4. **P3d — LLP pack.**
5. **P3e — Version comparison and workpaper feed.**

Each slice ships with backend tests, frontend helper tests and a browser
check on the demo engagement, as in P2.

## Risks

- **Cash flow from a trial balance is an estimate** where the books do not
  split cash and non-cash items. The input form and the tie check keep it
  honest, but a CA must review every cash flow before release.
- **Ratio definitions vary in practice** (for example, debt service coverage
  and capital employed). The pack follows the ICAI Guidance Note; a firm that
  uses other definitions needs a pack change.
- **LLP format** has no single prescribed layout like Schedule III. The pack
  needs the CA golden-set check before sign-off.
- **Packs stay unsigned** until a CA reviews them against real signed
  statements; that review gates the pilot, not this build.

## Decisions (2026-11-04)

Approved with the recommended defaults: cash flow derived from the books plus
an input form and a tie check; applicability as a general-form flag (on for
companies, off for others); ratios for companies only; LLP pack built now
from the NCE layout and Form 8 headings; slices in the order listed.

The questions as asked:

1. Cash flow derived from the books plus a small input form, with a tie
   check (recommended), or entered by hand?
2. Cash flow applicability stored as a flag in the general form, defaulting
   on for companies and off for others: yes or no?
3. Ratios for companies only (NCE Guidance Note does not require them): yes
   or no?
4. Build the LLP pack now from the NCE layout and Form 8 headings, or wait
   for your CA friend's preferred LLP format?
5. Slice order: P3a, P3b, P3c, P3d, P3e as listed?

## P3a as built

- `app/financials/ratios.py` computes the eleven ratios for both years from
  the pack's `ratios` terms (face lines, section totals, profit figures and
  `ratio_inputs` fields). Results show in a Ratios note on screen, in the PDF
  and in Excel.
- Averages use opening and closing balances for the current year. The
  previous year has no opening figure here, so its averaged ratios use the
  closing balance and say so.
- A ratio is "not applicable" when its base is zero (no inventory, no
  investments), before any missing input is reported. Otherwise a missing
  input (principal repaid, investment income) shows as "Input needed".
- Reasons for changes over 25% are rows in the `ratio_inputs` form, picked
  by ratio name. `RATIO_EXPLANATIONS` fails while any such change has none.
  `ratio_inputs` is on the Div I checklist.
- Approximations a CA should confirm: purchases for the payables turnover are
  purchases of stock-in-trade plus materials consumed; net capital turnover
  averages working capital; capital employed is shareholders' funds less
  intangible assets plus borrowings and deferred tax liability.
