# Draft financial statements — what is left after Phase 3

Status: approved 2026-11-24 with the recommended defaults. P4.1 (management approval) built. Builds on P1–P3 (PRs #12–#24).

## Where the feature stands

All PRD phases (P1, P2, P3) are built and merged to `main` (#12–#23). #24
added bill-wise ageing from Tally, which covers item 6 below.

## Left to build

### Needed before the pilot (P4)

| # | Item | Why | Size |
| --- | --- | --- | --- |
| 1 | **Management approval on a released draft.** Record who adopted the statements (board meeting or partners' meeting, date, approver names). The draft banner drops from that version's PDF; the approval is logged and pinned. | PRD §8 (Section 144): the banner stays until management approval is recorded. Today it never goes away. | S |
| 2 | **Prior-year figures for first-year clients.** Upload last year's signed balance sheet and P&L (Excel template keyed by line code) as the comparatives source when there is no prior release; the comparatives check then runs against it. | PRD check 6 ("or the uploaded signed statements"). Every client is first-year on the platform, so today the check is "not applicable" for all of them. | M |
| 3 | **Golden-set harness.** A test fixture folder for anonymised client trial balances with their signed statements, and a test that drafts each one and diffs it line by line to the rupee. Packs get `approved_by` only when their golden set passes. | PRD §8 and every phase's exit criterion. The packs are unsigned until this runs on real data. The CA supplies the data. | S code, data from CA |
| 4 | **One mapping screen.** Move the analytics mapping UI under Financial statements and migrate old free-text `line_item` values to line codes where they match exactly (the rest stay unmapped). | PRD §6.1 and §7. Today two screens map the same ledgers. | M |
| 5 | **CI runs the PDF checks.** Add `pypdf` to the backend test requirements. | The PDF text assertions are skipped when `pypdf` is missing. | XS |

### Worth doing after the pilot starts (P5)

| # | Item | Notes |
| --- | --- | --- |
| 6 | Bill-wise ageing from Tally | Connector change to pull bill allocations; FIFO stays the fallback. |
| 7 | Carry reclassification switch-offs to next year | Offered as suggestions, like mappings. |
| 8 | Success metrics | Time from final TB to approved draft, share of suggestions accepted unchanged, release-gate failures by check (PRD §10). Most events are already in the activity log; this is a report. |
| 9 | Export agreed adjustments as a Tally import file | PRD open question 6; a file, not a write-back. |
| 10 | Rupee sign in the PDF | Bundle a font with the ₹ glyph; captions say "Rs." today. |
| 11 | Netting rules | Only when a pack needs them. |

### Not planned (PRD non-goals)

Ind AS (Division II), XBRL, consolidation, auditor's report and CARO.

## Delivery

P4 as five small PRs in the order above, each independent of #18. Item 3's
code can land before the CA's data arrives.

## Decisions (2026-11-24)

1. Management approval is recorded per released draft version.
2. Prior-year figures come from an Excel template keyed by line code.
3. Free-text mappings that do not match a line exactly stay unmapped for
   review.

## P4.1 as built

- `fs_draft_approvals` (migration `20261124_fs_draft_approvals`): one row per
  released draft with the meeting (board, partners, proprietor), the date,
  who approved and an optional reference. Drafts themselves stay immutable.
- `POST`/`DELETE …/drafts/{id}/approval`: manager, partner or admin only.
  The date must fall between the draft's release and today. Withdrawing is
  logged alongside the original entry.
- An approved version's PDF replaces the red draft banner with "Approved by
  the Board of Directors on …" (or the partners, or the proprietor), and its
  cover says "Version" instead of "Draft". The live preview always stays a
  draft.
- Release tab: a "Management approval" column with an inline form.

## P4.2 as built

- Excel template built from the format pack, one row per line code. The CA
  fills in last year's signed balance sheet and P&L in rupees.
- Upload accepts commas, the rupee sign and brackets for negatives. It rejects
  unknown or duplicate codes and a balance sheet that does not balance. The
  figures are stored per engagement (in `fs_disclosures` under the reserved
  code `prior_year_figures`, so no migration) and can be replaced or removed.
- The comparatives check uses these figures when last year has no released
  draft here. A released draft still takes precedence.
- Release tab: a "Last year's signed figures" card.

## P4.3 as built

- `backend/tests/test_golden_set.py` drafts every folder in
  `backend/tests/golden/` through `engine.build` and compares each face code
  (top-level, group and line; current and prior year) with `expected.json`,
  rounded to the rupee. Whole-dict equality, so an added or dropped line fails.
  It also requires the TB, balance sheet and mapping checks to pass. No
  folders: the test is skipped.
- `golden/README.md` describes the folder format for the CA's data.
  `synthetic_pvt_ltd` is made-up and only shows the format.
- Later addition: optional `notes`, `cash_flow` and `ratios` sections in
  `expected.json`, compared only for what is listed, and an optional
  `disclosures` input. A test also fails if a pack has `approved_by` set but no
  golden client other than a `synthetic_*` one. Pack `approved_by` stays null
  until the CA's real clients pass.

## P4.4 as built

- Migration `20261125_fs_mapping_line_codes`: an account mapping with no
  `line_code` whose `line_item` equals a line label in its entity's pack
  (after trimming spaces) gets that line's code. Other rows stay unmapped for
  review. Existing codes and review states are untouched. No schema change.
- Analytics page: the free-text "Create mapping" and "Edit" forms are gone. A
  link sends the CA to the Financial statements mapping tab. Accepting a
  suggestion and Approve/Reject on existing rows stay.
- Later addition: `POST`/`PATCH …/analytics/mappings` resolve the head. When
  the entity's constitution has a format pack, `line_item` must equal a pack
  label (spaces trimmed) or the call returns 422 pointing to the Financial
  statements mapping tab. The code and statement come from the pack. Without a
  constitution there is no pack, so free text still saves.
- Not done: `line_item` is not dropped. Lead schedules and the analytics page
  still read it, and PRD §7 says to drop it one release later. The analytics
  mapping table stays read-mostly (Approve/Reject on existing rows).
