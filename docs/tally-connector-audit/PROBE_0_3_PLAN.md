# Tally Probe 0.3: what each request tests

Probe 0.3 replaces the 0.2 per-month voucher loop with targeted experiments. Background: `TALLY_SCHEMA_FINDINGS.md` sections 6-9 (voucher `FETCH *` skips ledger lines; the 0.2 date filter returned empty for 30/28-day months; non-ASCII arrived as `?`). Months below are `month_ranges(from, to)` indexes 0, 1, 2 (April, May, June for an Apr-Mar FY). Read each response's manifest entry: `voucher_count`, `bytes_per_voucher`, `voucher_date_range`, `has_rupee_sign`, `lineerror`.

| Request | What it tests | Works when | Decision it feeds |
|---|---|---|---|
| `backend_ledger_request` | Backend's own pull request (`AllLedgerEntries.*`), full period | Returns vouchers with ledger lines, `voucher_count` > 0 | Baseline for the slim comparison |
| `slim_ledger_request` | Same structure, named voucher sub-fields (`AllLedgerEntries.LedgerName/Amount/IsDeemedPositive/BillAllocations.*`) | `voucher_count` equals the backend request's, parser output equals the full fetch, and `bytes_per_voucher` is lower | Slim fetch adopted in the connector's request builder (otherwise keep the full fetch) |
| `filter_isbetween_YYYYMM` (April, June, May) | `$$IsBetween:$Date:##SVFromDate:##SVToDate` with YYYYMMDD static dates | `voucher_date_range` stays inside the month and `voucher_count` > 0 for April and June (May too if it has vouchers) | First working filter variant, in the order isbetween, longdates, literals, becomes the connector's monthly chunk filter |
| `filter_longdates_YYYYMM` (April, June, May) | The 0.2 formula (`$Date >= ##SVFromDate AND $Date <= ##SVToDate`) with static dates sent as `1-Apr-2025` | Same test as `filter_isbetween_YYYYMM` | Same decision; also shows whether long-form dates fix the 0.2 empty result for 30-day months |
| `filter_literals_YYYYMM` (April, June, May) | Formula with dates embedded as `$$Date:"1-Apr-2025"` literals, YYYYMMDD static dates | Same test as `filter_isbetween_YYYYMM` | Same decision; fallback if the `##SV` variable comparison is the 0.2 problem |
| `utf16_month2` | May request (31-day month) sent as UTF-16, long-form dates | `has_rupee_sign` true (or narration text intact, no `?` substitution) and `voucher_count` > 0 | Rupee sign survives: connector sends its requests as UTF-16. Not: keep UTF-8 and handle `?` downstream |
| `vouchers_fullperiod_unfiltered` | No-filter voucher fetch, full period | Returns vouchers with ledger lines | Fallback: fetch the full period and filter by date in the connector if no filter variant works |

Unchanged from 0.2 (kept for cross-checks): `companies_collection`, `masters_all`, `masters_ledgers`, `masters_groups_collection`, `masters_stockitems_collection`, `masters_vouchertypes_collection`, `trial_balance`, `balance_sheet`, `profit_and_loss`.

Reading the nine filter responses together: 0.2 worked for a 31-day month and returned nothing for 30/28-day months. A variant that returns vouchers for April and June (30 days each) and May (31 days) fixes that. A variant that fails for all three means the formula itself is wrong, not the month length.

## Probe 0.5 additions (issue #110, step 2)

Probe 0.5 keeps every 0.3/0.4 request above and adds the checks the pull profiles in #110 depend on. The small requests that decide the design now run first. The five full-period pulls (`backend_ledger_request`, `slim_ledger_request`, `bills_collection`, `ledger_bills_request`, `vouchers_fullperiod_unfiltered`) run last, so a timeout on a large company does not cost the decisive results. Each voucher response's manifest entry now also has `voucher_types` (count per voucher type name).

Run it on a company with vouchers in April, June and February. Ideally use the large company that timed out, so the full-period pulls give real timings. Run it with a full April-March year.

| Request | What it tests | Works when | Decision it feeds |
|---|---|---|---|
| `filter_{isbetween,longdates,literals}_YYYY02` | The three date-filter variants on February (28 or 29 days) | Same test as the other months: dates inside February and `voucher_count` > 0 | The chosen variant must pass April, June and February, not just the 31-day months |
| `core_isbetween`, `core_longdates`, `core_literals` | The planned `core` profile exactly as the connector would send it: groups, ledgers and vouchers in one request, long-form static dates, slim voucher lines without bill allocations (`CORE_VOUCHER_FETCH`), and a date filter on the voucher collection only. The period runs from the start to the end of the third month, so it ends on the 30th | `voucher_date_range` inside the period, `voucher_count` > 0 and equal to Day Book for those three months, ledgers and groups present | The variant that passes becomes the `core` filter (step 3). If a variant works alone but not inside the combined request, the filter has to move to its own request |
| `gst_vouchers_YYYYMM` (first 31-day month) | Two filters together: the 0.2 date formula, which worked for 31-day months, and `$$IsSales/IsPurchase/IsDebitNote/IsCreditNote:$VoucherTypeName`, with the GST fetch (`PartyGSTIN`, `PlaceOfSupply`, `Reference`, `ReferenceDate`, `AllLedgerEntries.GSTClass`, `AllLedgerEntries.RateDetails.*`) | `voucher_types` has only sales, purchase and note types, including custom types under them, and the count equals those types in `filter_*_YYYYMM`/Day Book for that month. The GST fields are present | The `gst` profile can filter by voucher type in Tally. If it can't, it pulls all vouchers for the period and drops the others in the connector |
| `ledger_balances_fullperiod`, `ledger_balances_partyear`, `ledger_balances_prior_year` | Ledger `OpeningBalance` and `ClosingBalance` for the full year, the part-year period ending on the 30th, and the year before, all with long-form dates | Closing balances differ between full year and part year, and opening balances differ between this year and the prior year (for ledgers that moved) | Balances follow the dates: a period pull can trust them. They don't: they are the loaded period's balances, and the server must derive period balances from vouchers |

Also from this run:

- **Slim fetch.** `slim_ledger_request` against `backend_ledger_request`: the backend parser must give the same vouchers and lines for both, and `bytes_per_voucher` must drop. This check needs both response files and runs locally with the backend parser. The data stays out of the repo.
- **Timing.** `seconds` and `bytes` for the full-period pulls on the large company give the per-request budget for the profiles. A `TimeoutError` after 600 s is itself a result.
