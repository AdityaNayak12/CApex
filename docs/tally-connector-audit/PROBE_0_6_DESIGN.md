# Tally Probe 0.6: design

Status: built in `tally_probe/tally_probe.py` 0.6.0 (2026-12-16), run on a real company 2026-12-17 (results below). 0.6.1 adds the checks that run left open (see the end). It is the last probe run before the connector redesign. Replaces the 0.5 request list.

## Why 0.5 is the wrong shape

The 0.5 run on a real company (Ayaan Finserve, UP branch, CFY 26-27, 2026-12-15) shows the failure mode:

- The company list came back in 0.03 s. Every company request after it timed out at 600 s, including the group list, which is a few KB.
- One request took 20 min 38 s against a 600 s timeout. Tally handles one request at a time and keeps working on a request after the client gives up, so each abandoned request delays the next one.
- The run asked for 2025-04-01 to 2026-03-31 on a company named "CFY 26-27". That company probably holds no 2025-26 data.
- 0.5 has 35 requests with up to 600 s each and five full-period pulls. On a stuck Tally that is about 6 hours, and it produces nothing.

0.5 was built to collect raw XML for offline study. What we need now is answers to a fixed set of connector design questions, decided on the CA's machine, in minutes.

## Design rules

1. **Answer questions, not dump data.** Every request exists to decide one row in the table below. The probe evaluates the result itself and writes a verdict.
2. **No request grows with company size.** No full-period voucher pull. Voucher requests are a day, a week or a month, and a month is only sent after a smaller window shows it will fit the time limit.
3. **Fail fast.** A tiny company-scoped canary with a 30 s limit runs first. If it fails, the run stops within a minute with a message about the Tally screen.
4. **Never stack requests on a busy Tally.** After any timeout, poll the canary every 20 s for up to 5 min before sending anything else. If Tally doesn't recover, stop.
5. **Short limits.** Canary 30 s, masters 90 s, voucher windows 90 s, sizing month 180 s. No 600 s limit anywhere.
6. **Total budget.** The target is 10 minutes on any company, with a hard stop at 20 minutes. Requests the budget can't cover are marked "not run", never left half-done.
7. **Always produce a zip.** The zip is written in a `finally` block after a stop, an error or a closed window. The manifest is saved after every request.
8. **Pick valid dates automatically.** Read the company's `BooksFrom` and `StartingFrom` first. Test windows are chosen inside the books, never from a default year.
9. **Data the user opts into.** Verdicts and numbers are always in the zip. Raw replies are included only when the "Include Tally replies" box is ticked; it is ticked by default and only windows of up to one week are kept.

## The questions, and the test for each

The order is the order they run in. Tier 1 decides the connector redesign. Tier 2 sizes it. Tier 3 runs only if time is left.

| # | Connector question | Test | Pass rule (checked by the probe) | Connector change it unlocks |
|---|---|---|---|---|
| Q0 | Is Tally answering for this company right now? | Canary: `Group` collection, `FETCH Name`, `SVCURRENTCOMPANY` set, 30 s limit | Reply within 30 s with at least one group | Connector does the same check before every sync, and between chunks |
| Q1 | Can the server verify which company the data came from? | `Company` collection filtered `$Name = ##SVCurrentCompany`, `FETCH Name, GUID, BooksFrom, StartingFrom, AltVchID, AltMstID` | Exactly 1 company, GUID equal to the picked company | Put this collection in every pull, so the server rejects a wrong-company export (REPORT.md open item 7) |
| Q2 | Does a TDL date filter return exactly the requested window, for any window? | **Census** requests: `Voucher` collection with `FETCH Date, VoucherTypeName, AlterID` only, three formula variants (`isbetween`, `longdates`, `literals`). Reference: one full 31-day month (worked in 0.2). Then a 30-day month, February if the books have one, and windows ending on the 15th, 28th and 30th. | For each variant and window: every date inside the window, and the count equals the reference census vouchers in that window. A 30-day month must equal its two halves added together. | Pull vouchers month by month (or week by week) with the winning variant, instead of one full-period request |
| Q3 | Can a filter reach vouchers outside Tally's current (loaded) period? | Census of one month before `StartingFrom`, when `BooksFrom` is earlier | Non-empty, with dates inside the window | Pull any financial year without the CA changing the period in Tally. If it fails, the connector checks the period and tells the CA to change it. |
| Q4 | Do ledger opening and closing balances follow the requested dates? | `Ledger` collection, `FETCH Name, OpeningBalance, ClosingBalance`, sent twice with different `SVFROMDATE`/`SVTODATE` (books start to month 1 end, books start to month 3 end) | The probe counts ledgers whose closing balance differs between the two. Above 0 means balances follow the dates. | Follows: trust Tally's balances for a period pull. Doesn't: the server derives period balances from opening balance plus vouchers. |
| Q5 | Is the slim fetch complete? | The smallest window that has vouchers (one day from the census), pulled with the connector's slim fetch and with `AllLedgerEntries.*` | Same vouchers, same line count per voucher, same amount total per voucher | Keep the slim fetch (already in production), or add the fields it misses |
| Q6 | Can Tally filter GST vouchers by type? | `VoucherType` collection (`Name, Parent`) plus one census-sized window with `$$IsSales/IsPurchase/IsDebitNote/IsCreditNote` added | Count equals that window's census vouchers whose type comes from those four (custom types resolved through `Parent`) | Separate `gst` pull filtered in Tally, or filter in the connector |
| Q7 | How fast is this Tally? | Slim connector fetch on growing windows: 1 day, then 7 days, then a full month. Each is sent only if the time estimated from the previous one fits its limit. | Records the fixed seconds per request, seconds per voucher and bytes per voucher | Chunk size and timeout for the connector, and an ETA shown to the CA |
| Q8 | Can the connector sync only what changed? | `Voucher` collection filtered `$AlterID > (AltVchID - 50)` | Returns 1 to 50 vouchers, all with `AlterID` above the cutoff | Incremental sync: re-pull only altered vouchers, instead of the whole year (phase 2) |
| Q9 | Does the rupee sign survive? | The Q5 window sent as a UTF-16 request | `₹` present where the UTF-8 reply has `?` | Send connector requests as UTF-16 |
| Q10 | Bill-wise data (receivables/payables ageing) | `Bills` collection as at a month end, 90 s limit | Reply within the limit | Whether a `bills` profile is possible |
| Q11 | Can vouchers be chunked without any date filter? (0.6.1) | Three requests on up to 400 reference-month AlterIDs: the range `(lo, hi]` and its two halves, each as two filters `$AlterID > lo`, `$AlterID <= hi`, no dates | Every AlterID inside the range, every reference voucher in the range present, halves add up to the whole | Fallback chunking by AlterID range if no date filter works |
| Q12 | Does the collection include cancelled and optional vouchers? (0.6.1) | `IsCancelled`, `IsOptional` added to the census fetch; no extra request | INFO: counts in the reference month | Whether the import must skip or flag them |

Tier 1: Q0–Q4. Tier 2: Q5–Q7, Q11, Q12. Tier 3: Q8–Q10.

### Why the census

The census fetches three scalar fields and no ledger lines. It shows which days have vouchers, and how many, at a fraction of the cost of a slim pull. That lets the probe:

- test the date filter cheaply (Q2, Q3),
- pick a day with vouchers for the parity check (Q5),
- size the growing windows (Q7),
- compute the expected GST count (Q6).

The first census also measures the fixed cost of a filtered request. If Tally scans every voucher in the period for each filtered request, that cost appears on a one-day window too, and it sets the smallest sensible chunk for the connector.

### Pruning

- A formula variant that fails any window is dropped from the remaining windows.
- If the first census takes over 30 s, Q2 runs only the first variant, in `FILTER_VARIANTS` order, that returns the reference month, and Q8–Q10 are skipped.
- If Q0 fails, nothing else runs. If Q1 shows a different company, nothing else runs.

## Run flow

```
Connect      company list (no company scope), 30 s
Pick         CA picks the company. The probe reads BooksFrom, StartingFrom, AltVchID (Q1)
             and chooses test months inside [BooksFrom, today]
Canary       Q0. Fail: stop, "Tally is not answering for <company>. Look at the Tally
             window for an open message or prompt, close it, then press Start again."
Tier 1       Q1 to Q4, about 2 min
Tier 2       Q5 to Q7, about 3 to 5 min
Tier 3       Q8 to Q10, if time is left
Verdicts     RESULTS.txt + verdict.json, zip
```

Between any two requests: if the last request timed out, run the recovery loop (canary every 20 s, up to 5 min). Record how long Tally took to recover; that is itself a result (it shows whether Tally keeps working on abandoned requests).

## Output

The zip holds:

- `RESULTS.txt`: one line per question, readable without us:
  `Q2 date filter: PASS (literals), any window. Connector can pull by month.`
- `verdict.json`: the same, plus numbers (counts, seconds, bytes, recovery times) for us.
- `manifest.json`: every request with timing, size, status and reason (as now).
- `requests/`: every request body.
- `responses/`: raw replies, only when the box is ticked, and only windows of up to one week plus masters.
- `probe.log`.

The window shows the current question, elapsed time and a time-left estimate. **Stop** finishes the current request (at most 3 min), then writes the zip.

## What 0.5 requests are dropped, and why

| 0.5 request | Fate |
|---|---|
| `masters_all` (List of Accounts report) | Dropped. A report, not a collection, likely what blocked Tally on 2026-12-15, and the connector doesn't use it |
| `masters_ledgers_all_fields`, `masters_groups_collection`, `masters_stockitems_collection` (`FETCH *`) | Dropped. Schema exploration, already done in 0.1–0.3 |
| `trial_balance`, `balance_sheet`, `profit_and_loss` | Dropped. Reports, slow on large books. Q4 answers the balance question with collections |
| The five full-period pulls | Dropped. Q7 measures speed on bounded windows and projects a full year |
| `core_*` (masters and vouchers in one request) | Replaced. The connector design separates the masters request from the voucher chunks, so they are tested separately |
| `utf16_month2` | Replaced by Q9 on a small window |

## Connector design this feeds

Expected outcome, to be confirmed by the results:

1. A sync is one masters request (groups, ledgers, voucher types, plus the Q1 company collection) followed by voucher chunks sized from Q7, each with a limit of about 90 s.
2. Each chunk is spooled and uploaded on its own, so a failure costs one chunk, not the year. A rerun resumes from the first chunk not yet sent. This replaces `split_export`.
3. The connector checks Tally with the canary before the sync and after any timeout, and never sends a second request to a busy Tally.
4. The server checks the company from the Q1 collection, takes period balances from Tally or derives them (Q4), and imports in a background job.
5. Phase 2: incremental sync by `AlterID` (Q8), and the `gst` and `bills` profiles (Q6, Q10).

## Building and testing the probe

- Still one file, standard library only, same window and exe build.
- The fake Tally in the tests gains behaviours, each with a test:
  - a stuck company (only the company list answers),
  - a filter that returns nothing for windows ending on the 30th,
  - a slow reply that triggers the recovery loop,
  - balances that do and don't follow the dates,
  - a wrong company in the Q1 reply.
- Test: the probe finishes, or stops with a zip, within its budget against a fake Tally that answers nothing.
- Version 0.6.0; 0.6.1 adds the checks listed under "What 0.6.1 adds".

## Risks

- `AltVchID`/`AltMstID` on `Company` and the `##SVCurrentCompany` filter are not proven on this Tally. If they fail, Q1 and Q8 report it in a few seconds, and nothing else depends on them.
- If Tally scans the whole period for every filtered request, Q7's fixed cost may be large on big books. The probe reports it, and the connector picks chunk size from it.
- A company without February in its books (like CFY 26-27 until Feb 2027) tests windows ending on the 28th inside other months. That covers the same date logic, but not a 28-day month itself; the verdict says so.

## Results: 0.6.0 on Ayaan Finserve (UP branch) CFY 26-27, 2026-12-17

The whole run took 39 s. Tally answered every request; no timeouts and no recoveries. Books begin 2025-04-01. Vouchers in the reference month (October 2026) stop on 2026-10-23.

| # | Verdict | What it showed | Connector decision |
|---|---|---|---|
| Q0 | PASS | Canary answered in 0.02 s | Canary before every sync and after any timeout |
| Q1 | PASS | Company filter returned exactly the picked company, with `AltVchID` 148468 and `AltMstID` 87872. The masters request carries it too. | Send the identity collection in the masters request. The server rejects a different company. |
| Q2 | FAIL | `literals` and `longdates` returned all 3,053 October vouchers for 1–31 Oct, and **0** for 1–15, 1–28 and 1–30 Oct. `isbetween` returned 0 even for the whole month. Same bug as 0.2 and 0.3 (TALLY_SCHEMA_FINDINGS §7). | No date-filtered chunks yet. Probe 0.6.1 tests the cause (below). |
| Q3 | PASS | The October 2025 filter returned 5,086 vouchers, all inside the month, a year before the loaded period | Any year can be pulled without changing Tally's period, once a filter works |
| Q4 | FAIL | 22,476 ledgers; no closing balance changed between to-dates 2026-09-30 and 2026-10-31. The masters request took 3.2 s and returned 20 MB. | The server derives period balances from opening balance plus vouchers. It does not trust `ClosingBalance` for a part period. |
| Q5 | UNKNOWN | The one-day window came back empty: the Q2 bug | Rerun on 0.6.1 |
| Q6 | (PASS) | Vacuous: the 15-day window was empty for the same reason, so 0 = 0. 0.6.1 uses the whole reference month and reports UNKNOWN when there is nothing to compare. | Rerun on 0.6.1 |
| Q7 | INFO | Slim fetch, a whole month: 3,053 vouchers in 0.75 s, 7.8 MB, about 2,425 bytes a voucher. No fixed cost a request. | One month a request is fine on this Tally. October 2025 had 5,086 vouchers, so a year is roughly 50,000 to 60,000 vouchers, 120 to 150 MB, about 80 s. |
| Q8 | PASS | `$AlterID > 148418` returned 34 vouchers, all above the cutoff | Incremental sync by AlterID is possible (phase 2) |
| Q9 | UNKNOWN | The window was empty (Q2 bug) | Rerun on 0.6.1 |
| Q10 | PASS | 27 bills in 0.01 s | A `bills` profile is possible |

### The date-filter bug, and what 0.6.1 tests

Every variant tried in 0.2, 0.3 and 0.6 has two things in common: both bounds sit in **one** formula (`A AND B`), and the request sets `SVFROMDATE`/`SVTODATE`. `literals` puts the dates in the formula as constants and still fails, so the bug is not in how `##SVToDate` is read. Either Tally evaluates the `AND` formula wrongly (TDL has no operator precedence), or a `SVTODATE` that is not a 31st empties the voucher collection.

## What 0.6.1 adds

This is the last probe run before the connector redesign, so it carries every open check.

**Q2, date filter.** Four new variants, tried first in this order:

| Variant | Formula | Static dates | Passing means |
|---|---|---|---|
| `split` | Two filters, `$Date >= $$Date:"1-Oct-2026"` and `$Date <= $$Date:"15-Oct-2026"` | Set | The `AND` formula is the bug |
| `split_nosv` | Same two filters | None | Works without static dates |
| `parens` | `($Date >= ...) AND ($Date <= ...)` | Set | Bracketing fixes the `AND` formula (TDL operator order) |
| `literals_nosv` | The `literals` `AND` formula | None | `SVTODATE` is the bug |

Q2 also tests two windows that start mid-month (16th to month end, 10th to 20th). Until now every window started on the 1st, but every chunk after the first starts on another day.

A collection with several filters keeps only the objects that pass all of them (Q6 already uses this). If `split` passes, the connector pulls month by month with it. If only a `nosv` variant passes, the connector sends no static dates on voucher requests. If none passes, the connector keeps the single full pull (multi-part upload already carries this company's year), and chunks by `AlterID` range next.

**Q4, balances.** The 0.6.0 FAIL may be the same bug. Its early to-date was 2026-09-30, and October's vouchers stop on the 23rd, so a Tally that ignores a 30th returns the same balances as on 31 October. 0.6.1:

- compares closing balances at two 31sts (the latest earlier 31st, against the reference month end),
- asks for balances to the day before the reference month (a 30th) and with no dates. If the 30th gives the undated balances and the 31st does not, the to-date was ignored (`not_31st_ignored`),
- asks for balances from the start of the reference month's financial year. If the opening balances differ from the books-start request, Tally gives a year's opening directly (`opening_differ`). If not, the server must add up earlier years' vouchers to get it.

**Q6** filters the whole reference month and reports UNKNOWN when there is nothing to compare. **Q11** and **Q12** are new (table above).

## What the 0.6.1 run decides

| Result | Connector design |
|---|---|
| A date variant passes Q2, including the mid-month windows | Month chunks (or smaller, from Q7) with that variant. Resumable, one upload a chunk. |
| No date variant passes, Q11 passes | Chunks by AlterID range from the company's `AltVchID`. The server filters by date after import. |
| Neither passes | Keep the single full pull and multi-part upload. Add the canary and identity check. |
| Q4 passes on 31sts | Take Tally's balances at month ends on the 31st only. Otherwise the server derives them. |
| `opening_differ` = 0 | The server needs vouchers from the books' start to get a later year's opening, or the CA's previous-year closing TB. |
| Q12 counts > 0 | The import skips cancelled vouchers and flags optional ones. |

## Results: 0.6.1, 2026-12-18 (last run)

528 s. Every date-filter variant failed the same way: only windows from a 1st to a 31st are exact; 16–31 Oct returned the whole year to 31 Oct (41,818 vouchers). AlterID ranges are exact (Q11 PASS). Ledger balances follow the dates, openings included (Q4 PASS; the 0.6.0 FAIL was the date bug). The connector design built on these results: [CONNECTOR_V2_DESIGN.md](CONNECTOR_V2_DESIGN.md).
