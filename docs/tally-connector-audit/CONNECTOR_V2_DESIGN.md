# Tally Connector v2: design

Status: proposed 2026-12-18, from the Tally Probe 0.6.1 run on Ayaan Finserve (UP branch) CFY 26-27. This was the last probe run: every check the connector needs from now on runs inside the connector on each sync.

## 1. What the two real runs proved

| Fact | Evidence (0.6.0 on 2026-12-17, 0.6.1 on 2026-12-18) |
|---|---|
| **Voucher date filters can't be trusted.** They work only when the window starts on a 1st and ends on a 31st. | 7 formula variants, with and without static dates, all failed the same windows. 1–31 Oct gave exactly October (3,053). 1–15, 1–28, 1–30 and 10–20 Oct gave **0**. 16–31 Oct gave **41,818**: every voucher from 1 Apr to 23 Oct. Feb (1–28) gave 0. Same bug in 0.2 and 0.3. |
| A request with static dates on a 1st and a 31st reaches that period, even in an earlier year | Oct 2025 (1st to 31st) gave 5,086 vouchers, all in October 2025 |
| With no static dates, the voucher collection is the current year only | Every no-date request (and the 16–31 one) returned nothing before 1 Apr 2026, though the books begin 1 Apr 2025 |
| **AlterID ranges are exact** | `$AlterID > lo` and `$AlterID <= hi` as two filters: 648 vouchers in (146040, 146960], every reference voucher present, halves 449 + 199 = 648 |
| **Ledger balances follow the requested dates**, opening and closing, including a 30th | 2,834 of 22,476 closings differ between 31 Aug and 31 Oct; the 30 Sep request was honoured; 3,296 openings differ between from-dates 1 Apr 2025 and 1 Apr 2026. (0.6.0's Q4 FAIL was the date bug: its early date was a 30th and October ends on the 23rd.) |
| Canary and company identity work | Q0 in 0.03 s; Q1 exactly one company, GUID and `AltVchID` 148,468 |
| Speed | Masters (66 groups, 22,476 ledgers, identity): 4.2 s, 20 MB. Slim vouchers: about 2,425 bytes and 1–2.5 ms each. A request that filters on AlterID costs a fixed ~3.8 s (Tally scans the year). |
| Cancelled and optional vouchers | 0 of 3,053 in October; the collection includes them when they exist |

Still unknown, and not worth another run: rupee sign in UTF-16 (no ₹ in these narrations), GST type filter (this company has no sales or purchase vouchers), slim-versus-full parity (covered at runtime by check 4 below).

## 2. Design

One sync = one company, one financial year (`1-Apr-YYYY` to `31-Mar-YYYY+1`). The year's boundaries are always a 1st and a 31st, so static dates are safe for it. Nothing ever filters vouchers on a date.

```
1. Canary        Group collection, 30 s. Fail: "Tally is not answering for <company>..."
2. Masters       groups + ledgers + Company identity, static dates = the year       (1 request, ~4 s, ~20 MB)
3. Census        vouchers of the year, FETCH GUID, AlterID, Date only               (1 request, ~1.3 KB/voucher)
4. Chunks        vouchers with AlterID in (lo, hi], slim fetch, static dates = year (n requests)
                 ranges cut from the census so each chunk holds <= 8,000 vouchers (~20 MB)
5. Verify        each chunk's GUID/AlterID set == the census's set for that range
                 company AltVchID re-read: unchanged
6. Upload        part 0 = masters + census summary, parts 1..n = chunks (each <= 24 MiB, no split_export)
7. Server        stage parts; on the last: identity, counts, roll-forward check, import as a background job
```

### Why AlterID chunks, and why a census

- AlterID is the only filter Tally applied exactly. Every voucher has one, and ranges don't overlap.
- AlterIDs are not dates: a 2025 voucher edited last week has a high AlterID. So ranges span the whole `(0, AltVchID]`, and the census is what tells us how many vouchers fall in each range. Ranges are cut so each chunk holds up to 8,000 vouchers, never more than the upload cap.
- The census is the proof of completeness. Tally has returned silent empties for three probe versions. A chunk that comes back short is caught on the CA's machine and retried, before anything is uploaded.
- Cost here: census of ~42,000 vouchers ≈ 13–20 s and 55 MB (kept on disk, never uploaded), about 6 chunks × (3.8 s + up to 20 s) ≈ 2.5 min. About 3 minutes a year in total, against one 2–5 min request today that fails as a whole.

### Runtime checks (replace the probe)

| # | Check | Where | On failure |
|---|---|---|---|
| 1 | Canary answers within 30 s, before the sync and after any timeout | Connector | Stop with the Tally-screen message. Never send a second request to a busy Tally. |
| 2 | Identity collection names exactly the bound company (GUID) | Server, part 0 | Reject the upload: wrong company open in Tally |
| 3 | Every census date lies inside the year; every chunk equals its census range | Connector | Retry the chunk once, then fail. If `AltVchID` moved, someone is editing: restart once, then fail with "vouchers are being edited in Tally; try again when it is idle". |
| 4 | **Roll-forward:** for every ledger, opening + vouchers = closing, except the reserved `Profit & Loss A/c` | Server, before import | Reject the import, and list the ledgers that differ. This catches a missing voucher, a missing ledger line, or a wrong period. |
| 5 | Optional vouchers skipped, cancelled vouchers skipped | Server | n/a (they don't move balances, so check 4 needs this) |

Check 4 is new. An earlier probe measured it on real data (TALLY_SCHEMA_FINDINGS §6: 78 of 79 ledgers, the exception being `Profit & Loss A/c`), and now that Q4 passes, Tally's opening and closing for the year can be trusted.

## 3. What changes, in PRs

| PR | Scope |
|---|---|
| A. Server | Upload v2: part kinds `masters` / `vouchers`, census summary (count, max AlterID) in part 0's metadata, identity check, count check across parts, roll-forward check (4), skip optional/cancelled (5). The current single-file and `ledger_vouchers_part` paths keep working until connector 0.3 is out. |
| B. Connector 0.3 | Canary, masters request with identity, census, AlterID chunking, check 3, upload v2. `split_export` goes. Slim fetch gains `IsCancelled, IsOptional`. |
| C. Async import | The last part enqueues the import (`app/jobs`); the connector polls the batch status. Today the last part's HTTP request runs the whole import. |
| D. Phase 2 | Incremental sync: `AlterID > last` (Q8) for edits, census GUID diff for deletions. |

Order: A, then B (the server must accept v2 before a connector sends it), then C. D after a CA has used v2 for real.

## 4. Decisions needed

1. **Census or not.** The census costs one extra request (~13–20 s here) and gives per-chunk proof plus chunk sizing. Without it: fixed-width AlterID ranges, and only the server's roll-forward check (4) catches a gap, after upload. Recommended: keep it.
2. **Roll-forward on failure: reject or warn.** Rejecting is safe but blocks a CA whose books have a real Tally quirk. Warning imports possibly incomplete data. Recommended: reject, with a list of the ledgers that differ, and an admin override.
3. **Async import (C) now or later.** Needed if Railway times out a long last-part request. Recommended: in this round, right after B.
4. **One year per sync, or a range of years.** Recommended: one year; the server asks for each year it needs.
