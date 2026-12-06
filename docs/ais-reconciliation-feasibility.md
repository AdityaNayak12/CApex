# AIS reconciliation: scope and feasibility

Review of *PRD: AIS Reconciliation* (v0.1 draft, 22 Nov 2026) against the codebase on `main` (6a6ce44) and public information about the AIS download formats. Written 6 Dec 2026.

## Verdict

**Feasible, with four changes to the PRD.** The matching, variance codes, findings mirror, workpaper and feedback export all fit patterns the TDS module already uses, and nothing needs `_reconcile` or the TDS engine to change. Two things are not feasible as written:

1. **A1 (AIS JSON as the primary format) should not ship.** The JSON download is encrypted for the department's offline utility. Reading it means embedding a key-derivation secret taken from that utility. Make the PDF the primary format.
2. **The ≥80% auto-match target is a year-2 number.** Most AIS lines in a business entity's AIS are TDS lines from customers. They carry the deductor's name and TAN, and Tally ledgers hold neither TAN nor (usually) the customer's PAN. In year 1 most party links will be name-similarity suggestions, which the PRD makes review-only.

Three schema gaps also need closing first (entity PAN, ledger GSTIN, an AIS source table). Details follow.

## 1. Findings from research

### 1.1 The AIS JSON is encrypted (answers open question 1)

- The JSON download from the AIS tile is meant to be opened in the department's AIS offline utility. The utility asks for a password built from the PAN and the date of birth or incorporation (DDMMYYYY). [Income Tax Dept: steps to access AIS offline](https://wm.incometaxindia.gov.in/w/steps-to-access-ais-information-offline), [Vittsphere guide](https://one.vittsphere.com/blog/itr/how-to-download-ais-tis-fy-2025-26-step-by-step-guide/)
- An unofficial decryptor ([gist](https://gist.github.com/theamanbhargava/bded50e43ceec109925198aba9508b96)) shows the scheme: AES-256-CBC, PBKDF2-HMAC-SHA256 with 1,000 iterations, IV and salt as hex prefixes. The password is the PAN, plus a constant hard-coded in the official utility, plus the date of birth. Its own README warns that the construction "may change across AIS utility versions".
- Shipping that means CAPEX embeds a secret lifted from a government utility. That is a legal and reputational question for the firm, not an engineering one, and it can break silently whenever the utility updates. The PRD's "fail closed" mitigation would then block every upload until a new constant is found.

**Recommendation:** swap A1 and A2.
- **A1 (new): AIS PDF, primary.** The PDF uses standard PDF encryption. The user types the password in the upload form; CAPEX decrypts in memory with `pypdf` (already a dependency) and never stores the password. Extraction is text-only, as PR #109 did for the GSTR-3B and GSTR-1 PDFs.
- **A2 (new): plain JSON, optional.** Accept a JSON file only if it is already plain JSON (for example, exported by a tool the firm runs itself). Reject an encrypted file with a clear message. No decryption code in CAPEX.
- The PRD's acceptance line "both formats of the same AIS give identical rows" becomes a P1 check that runs only when a plain JSON is available.

The PDF's figures are formatted for display, so the PRD's concern about rounding still applies. A real file (section 1.5) confirmed it: rows are shown rounded to the rupee and block totals are not.

### 1.2 AIS law references (answers open question 4)

- Income-tax Act 1961: section 285BB, rule 114-I. This still governs FY 2025-26 (AY 2026-27).
- Income-tax Act 2025 (in force from 1 April 2026): section 510 per secondary mapping tables; rule 245 of the Income-tax Rules 2026 per the draft rules. [TaxSaral section map](https://www.taxsaral.org/section-mapping), [cagurujitax](https://cagurujitax.com/new-annual-tax-statement-replaces-form-26as-and-ais-under-the-income-tax-act-2025/). Both are secondary sources; check against the notified text before printing it on a workpaper.
- Pick the label by the engagement FY, the same way the TDS rule packs switch law by FY.

**Knock-on risk:** sources say Form 26AS is replaced by Form 168 ("Annual Tax Statement") from tax year 2026-27. The H1 cross-check and the existing 26AS parser (`backend/app/tds/form26as.py`) will both meet a new format for FY 2026-27 audits. That is outside this PRD but worth a ticket.

### 1.3 AIS information codes (feeds open question 2)

- GST turnover appears under code `EXC-GSTR3B` in the "Other information" part. [AIS FAQ](https://www.incometax.gov.in/iec/foportal/ais-faq)
- TDS and TCS lines use codes of the form `TDS-194C`, `TDS-194Q`, `TCS-206C…`. SFT lines use `SFT-0xx` codes.
- No authoritative public list of every code came up. Seed `ais_codes_v1.json` from the pilot clients' real files, as the PRD already says, and keep `UNMAPPED → NEEDS_REVIEW` as the safety net.
- The real file (section 1.5) had `TDS-194`, `TDS-194A`, `TDS-194C`, `TDS-194H`, `TDS-194J`, `SFT-005`, `SFT-015`, `SFT-016(TD)`, `EXC-GSTR3B` and `EXC-GSTR1(P)`, plus the Part B3 tax-payment and Part B4 refund tables. These seed `backend/app/ais/mappings/ais_codes_v1.json`.

### 1.4 GST in AIS amounts (affects AIS-M003)

TDS under 194C/194J and friends is deducted on the amount excluding GST when the invoice shows GST separately (CBDT Circular 23/2017), and 194Q follows the same rule (Circular 13/2021). So most AIS TDS lines are **net of GST**, matching books revenue directly. AIS is gross only when a deductor deducted on the gross amount. AIS-M003 must therefore test "AIS = books net + GST on the same vouchers", per party. The books side has to collect the GST ledger lines from the same vouchers as the revenue lines, which the journal model supports.

### 1.5 What a real AIS PDF showed (added 6 Dec 2026)

A real FY 2025-26 AIS for a company client (32 pages; generated June 2026) was parsed locally to build M1. Neither the file nor its data is in the repo; tests use a synthetic file laid out the same way.

- **Password:** the PAN in **lower case** plus the date of incorporation (DDMMYYYY). This contradicts the official guide's upper-case example, so the upload form should say lower case.
- **Text extraction works.** `pypdf` decrypts it and returns clean lines, with no OCR needed. 348 information blocks became 1,357 rows.
- **Structure:** each block is a header line (code, description, source with TAN or PAN, count, amount) and a detail table. There are six detail layouts, which depend on the code, and two plain tables (B3 tax payments, B4 refunds). Text order is not visual order: Part A prints after the first block, category labels print after a block's table, and page headers can fall inside a table.
- **Active and Inactive rows.** Every detail row has a status. The block count and amount cover only Active rows (19 Inactive rows in this file, mostly superseded TDS lines). Matching must ignore Inactive rows.
- **Counts always tie; amounts don't always.** Every block's count equalled its Active rows. GST blocks were off by ₹1–2 because each row is rounded to the rupee for display; the parser allows 50 paise per row. One SFT-016 block's header showed a different total from its rows, matching the TDS-194A total for the same bank, which suggests a processed value. The parser records SFT differences as warnings and rejects any other difference.
- **TDS and SFT report the same income twice.** The bank's deposit interest appears under TDS-194A and again under SFT-016, and dividends under TDS-194 and SFT-015. The PRD's `INTEREST` category ("TDS + SFT") would double count. Fix: SFT codes get their own categories (`INTEREST_SFT`, `DIVIDEND_SFT`), each reconciled against the same ledgers. That is a second independent check, not a duplicate. In this file the SFT dividends included one payer with no TDS line.
- **SFT rows have no transaction date,** only the date the reporter filed (after the year end). Quarter and cut-off checks can't use them; matching for SFT categories is FY-level only.
- **GST purchases are big.** `EXC-GSTR1(P)` (purchases from suppliers' GSTR-1) made up 322 of the 348 blocks and 1,126 rows. It is not in the PRD's category list. It is mapped to a new `PURCHASE_GST` category, keyed by supplier PAN and GSTIN, which party resolution can link by the PAN inside a ledger's GSTIN (M0).
- **No feedback columns appeared** because this client had given no feedback. How the PDF shows modified values is still unknown. A new column layout makes the parser reject the file, so the first AIS with feedback will need a parser update.
- **`TAX-PAYMENT` mixes heads.** Part B3 listed commodities transaction tax paid as a broker, not advance tax. The category `TAX_PAID` needs the major/minor head (kept in the row) to tell them apart.

## 2. Gaps found in the codebase

| # | Gap | Where | Fix | Size |
|---|---|---|---|---|
| G1 | Entities have no PAN, so A3 (PAN check) has nothing to compare | `Entity` in `backend/app/db/models.py:106` has `gstin` but no `pan` | Add nullable `entities.pan`; default it from `gstin[2:12]` when a GSTIN is set; the AIS upload asks for it if missing | S |
| G2 | Party-ledger GSTIN is never captured, so party resolution step 2 ("PAN in the GSTIN") cannot run | Tally emits `<PARTYGSTIN>` on ledger masters (see `sample_data/gst_synthetic/tally_synthetic_012026.xml`) but `_TAX_FIELDS` in `backend/app/ingestion/tally_parser.py:28` does not read it | Add `"PARTYGSTIN": "gstin"` to `_TAX_FIELDS`. Existing entities need a re-pull. Newer Tally versions may hold it in a GST registration sub-list; unverified | S |
| G3 | No TAN on any ledger. Tally does not store a customer's TAN | — | Accept it. TAN matching works only through `ais_party_link` (a confirmed link from an earlier run or year). Make TAN the link key for TDS lines | — |
| G4 | No home for the AIS file. `ReconciliationSource` belongs to a `Reconciliation` row, and `ImportBatch` is for journal ingestion with a unique (entity, sha) key. The TDS module uses its own `TdsSource` for the same reason | `backend/app/audit/reconciliations.py:134`, `backend/app/db/models.py:201`, `backend/app/tds/models.py:18` | Add an `ais_source` table modelled on `TdsSource` (raw bytes, SHA-256, parser version, `as_of`, FY). It is missing from the PRD's table list | S |
| G5 | Materiality has two homes, and the PRD doesn't say which F2 uses | `Entity.materiality_threshold`; `MaterialityAssessment.performance_materiality` in `backend/app/audit/planning.py:170` | Use performance materiality from planning; fall back to the entity threshold; record the value used in `config_hash` | S |
| G6 | `ais_row.counterparty_pan_hash` alone can't produce a masked PAN (`ABCDE****F`) for display or the feedback export | PRD §4 | Store the PAN the same way `ledger_accounts.tax_details` does today (plain JSON, masked in API output, flagged for encryption at rest), and reuse `mask_pan` from `backend/app/routers/tds.py:66` | S |
| G7 | Workpaper registry holds 34 types, not 33 | `backend/app/audit/workpapers.py:56` | None; `ais_reconciliation` makes 35 | — |

Reusable as-is: the findings mirror pattern (`_mirror_findings` in `backend/app/routers/tds.py:370`, fingerprinted `AuditException` with `rule_version`), the `client_query` finding state (`backend/app/audit/findings.py:23`), `append_activity` for F4, the idempotent run-on-input-fingerprint pattern (`create_run` in `backend/app/routers/tds.py:316`), the name similarity function (`_similar` in `backend/app/tds/engine.py:381`; import it, don't change it), and the workpaper review flow.

## 3. Scope recommendation for v1

Not every category has a books side that aggregates cleanly by party. Split them:

**Reconcile in v1 (P0):** `RECEIPT_TDS`, `SALE_TCS_194Q`, `PURCHASE_194Q`, `INTEREST`, `DIVIDEND`, `TAX_PAID`, `REFUND`, `UNMAPPED`. These have a party or a single ledger on the books side and carry most of the value for business entities.

**Parse and show totals only in v1 (informational, no matching):** `GST_TURNOVER` (link to `gstr3b_books`, as H2 already says), `CASH` (H3 already says no rule), `SECURITIES`, `PROPERTY`, `FOREIGN_REMIT`. For securities and property, the books side is cost on an asset ledger while AIS reports transaction value, so aggregate matching would mostly produce noise. Revisit after pilots.

**Keep the rest of the PRD as written:** matching passes M001–M004 and M009, the variance code enum, findings and workpaper (F1–F4), feedback export (G), the 26AS cross-check (H1).

## 4. Revised metrics

| Metric | PRD target | Realistic target |
|---|---|---|
| AIS lines auto-matched by value | ≥80% after mappings confirmed | Year 1: depends on how many links the preparer confirms; measure *after* party links are confirmed. Year 2: ≥80% |
| Mappings confirmed in under 15 minutes (M2 exit) | as written | Feasible only with a bulk-confirm control for name-similarity suggestions. Build it into M2 |
| Other metrics | as written | Unchanged |

## 5. Build plan

Same order as the PRD's milestones, with the changes above. Each milestone ships unit tests, a run-twice determinism test and API tests on fixtures, as the PRD says.

| # | Work | Files | Blocked on |
|---|---|---|---|
| M0 | G1 entity PAN, G2 ledger GSTIN, Alembic migration | `db/models.py`, `ingestion/tally_parser.py`, `alembic/versions/` | Nothing |
| M1 | `ais_sources`, canonical rows, PDF parser (password at upload, in memory), PAN and FY checks, `as_of` | `app/ais/{canonical,models}.py`, `app/ais/parsers/pdf_parser.py`, `routers/ais.py` | **Done.** Built against a real AIS PDF. The plain-JSON parser was dropped, since there is no sample of decrypted JSON |
| M2 | `ais_codes_v1.json`, category mapping, party resolution with bulk confirm, UI step | `app/ais/{parties,models}.py`, `app/ais/mappings/categories_v1.json`, `routers/ais.py`, `frontend/src/pages/ais.tsx` | **Done.** Mappings and party links are entity-scoped, so they carry to the next year. A party resolves by PAN on the ledger, then the PAN inside the ledger's GSTIN, then a confirmed link. A name match of 0.90 or more is only proposed. The API uses a hash of the PAN or TAN, never the number itself. Suggestions still need checking on a pilot client's Tally groups |
| M3 | Matching passes, variance codes, run fingerprint | `app/ais/{matching,classify}.py` | Nothing; pure functions on fixtures |
| M4 | Findings mirror, `ais_reconciliation` workpaper | `app/ais/service.py`, `audit/workpapers.py`, `routers/workpapers.py` | **Done.** Books lines come from the confirmed ledgers, in the category's direction and net of GST, keyed by the party ledger on the same voucher. Lines 15 days either side of the year are read for cut-off. Runs are stored with their exceptions; the same inputs return the same run, and a review decision carries to the next run while the difference is unchanged. Not in books and Amount differs become findings. Default ledger suggestions are tested on a Tally-shaped chart of accounts run through the real parser, not yet on a pilot client's books |
| M5 | Feedback export, 26AS and GST cross-checks | `app/ais/feedback.py` | A second AIS download after feedback, to prove the exceptions clear |

**Size:** comparable to the TDS work (`backend/app/tds/` plus `routers/tds.py`, about 1,700 lines, landed over PRs #8–#11), so roughly the same again for backend, plus one frontend page. M0, M3 and M4 can be built and tested now on synthetic data. M1 and M2 can only be verified with real files.

## 6. Open questions that remain

1. ~~Real AIS PDF for M1~~ Answered with one company AIS. Still needed: an AIS where the client has given feedback (to see how modified values print), and an individual's AIS (other codes).
2. Is the firm comfortable keeping JSON decryption out of CAPEX permanently, or should v2 revisit it, ideally through an ERI API instead (PRD open question 3)?
3. `NOT_IN_AIS` default: informational or a low-severity finding (PRD open question 5). Still needs a pilot partner.
4. Do the portal's feedback options differ by information category? The five in the PRD match public guides, but confirm them on the live portal before the export ships.
