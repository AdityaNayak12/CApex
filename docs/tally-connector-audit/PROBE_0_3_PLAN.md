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
