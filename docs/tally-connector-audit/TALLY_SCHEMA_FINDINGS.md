# Tally data model: findings from the first real probe

Source: Tally Probe 0.1.0 dump from a CA's TallyPrime install (Windows 10/11, Python 3.11.9),
run 2026-10-26. One company (an LLP), period requested 20250401 to 20260331, books from 20240401.
24 requests, 0 transport failures, 17 MB raw. The raw dump is **client data**. It stays out of the
repo and is not quoted here. This file records structure only.

## 1. What each request returned

| Request | Result | Usable? |
|---|---|---|
| `List of Companies` report | `LINEERROR: Could not find Report 'List of Companies'!` | No. The report does not exist in TallyPrime. |
| Company collection | `COMPANY/NAME`, `BOOKSFROM`, `STARTINGFROM`, `GUID` (dates YYYYMMDD) | **Yes.** Use for preflight and the company picker. |
| `List of Accounts` + `ACCOUNTTYPE=All Masters` | 257 `TALLYMESSAGE`: 79 LEDGER, 43 GROUP, 24 VOUCHERTYPE, 94 INCOMETAXCLASSIFICATION, 10 INCOMETAXSLAB, 2 CURRENCY, 2 TAXUNIT, 1 COSTCATEGORY, 1 GODOWN, 1 COMPANY | Yes for hierarchy. **Opening balances are empty here.** |
| Ledger collection (`FETCH *`) | 79 LEDGER, `PARENT` on all, signed `OPENINGBALANCE` (18 non-zero) | **Yes** for opening balances. No closing balance (not fetched by `*`). |
| Group collection | 43 groups, `PARENT`, `ISREVENUE`, `ISDEEMEDPOSITIVE` | Yes. |
| Stock item collection | 0 items (service company) | No inventory in this company. |
| Voucher type collection | voucher type masters | Yes. |
| Trial Balance report | Screen-format `DSPACCNAME/DSPDISPNAME` + `DSPCLDRAMTA` / `DSPCLCRAMTA`, **group level only** | Only as a cross-check total. Not a data source. |
| Balance Sheet / P&L reports | Screen format `BSNAME/BSAMT/BSMAINAMT`, `PLAMT`, group level | Cross-check only. |
| **Day Book** (12 monthly requests + 1 date-format variant) | **All 13 byte-identical**: 1 voucher dated 20260331 | **Broken.** `SVFROMDATE`/`SVTODATE` ignored in both date formats. It returns one day (probably the current date set in Tally). |
| **Voucher collection** (`FETCH *`, April requested) | **576 vouchers covering the whole FY** (46 to 56 per month); 527 Journal, 49 Payment | Headers yes, but **no ledger lines** (see §2). The period filter was ignored. |

## 2. Critical findings

1. **`&#4;` breaks every real file in the current parser.** Tally prefixes "not applicable"
   style values with control character 4 (`<GSTOVRDNISREVCHARGEAPPL>&#4; Not Applicable</...>`).
   That is not legal XML 1.0, so `parse_tally_xml` (lxml `recover=False`,
   `backend/app/ingestion/tally_parser.py:360`) rejects every file: "TallyPrime returned invalid
   XML". Counts: 11 in a Day Book file, 1,040 in All Masters, 1,728 in the voucher collection.
   Removing `&#4;` (and other control-char refs) makes every file parse strictly.
   **The parser must sanitise before parsing.**
2. **`FETCH *` does not include sub-collections.** The voucher collection has every header field
   but zero `ALLLEDGERENTRIES.LIST`, so there are no ledger names and no amounts. The ledger lines
   must be fetched explicitly: `FETCH ..., AllLedgerEntries.*` (as `build_ledger_request` in
   `tally_http.py` already does). The same applies to `ClosingBalance` on ledgers.
3. **Period filters are ignored** by the Day Book report and by the voucher collection.
   The collection returns the company's whole current period. Date filtering has to be done
   with a TDL `FILTER` on `$Date`, or client-side on `DATE`.
4. **Non-ASCII characters are lost at the source.** "₹" and "–" arrive as a literal `?` (0x3F)
   in the UTF-8 response. The bytes are already lost, so no decoding fix can recover them.
   Next probe: request with `Content-Type: text/xml;charset=utf-16` (UTF-16 body), which makes
   Tally answer in UTF-16 and keep the characters.
5. **Responses carry no period.** The Day Book echoes only `SVCURRENTCOMPANY`, and collections
   echo nothing. After `&#4;` cleaning the parser still fails: "omitted the financial period
   start or end date" / "omitted the company/entity name". Company and period must come from
   the request (connector metadata), not the response.

## 3. Data model observed

**Voucher** (`ENVELOPE/BODY/DATA/COLLECTION/VOUCHER`, or `.../DATA/TALLYMESSAGE/VOUCHER` in reports)
- Attributes: `REMOTEID`, `VCHKEY`, `VCHTYPE`, `OBJVIEW` (and `ACTION="Create"` in report output; not a write).
- Identifiers: `GUID`, `MASTERID`, `ALTERID`, `VOUCHERKEY`, `VOUCHERNUMBER`. All present and unique for 576 of 576.
- `DATE`, `EFFECTIVEDATE`, `VCHSTATUSDATE`: `YYYYMMDD`.
- `VOUCHERTYPENAME`, `PARTYNAME`, `PARTYMAILINGNAME`, `NARRATION`, `NUMBERINGSTYLE`, `PERSISTEDVIEW`.
- Flags (`Yes`/`No`): `ISCANCELLED`, `ISOPTIONAL`, `ISDELETED`, `ISINVOICE`, `ISONHOLD`, `AUDITED`, … (all `No` here).
- GST context: `GSTREGISTRATION`, `GSTREGISTRATIONTYPE`, `CMPGSTSTATE`, `VCHGSTCLASS`, `VCHGSTSTATUS*`.
- ~1,000 element paths per voucher, ~250 non-empty. Most are empty legacy VAT/excise fields.

**Ledger line** (`VOUCHER/ALLLEDGERENTRIES.LIST`, seen in the Day Book voucher)
- `LEDGERNAME`, `AMOUNT`, `ISDEEMEDPOSITIVE`, `ISLASTDEEMEDPOSITIVE`, `NARRATION` (line-level), `GSTCLASS`, `RATEDETAILS.LIST` (per GST head).
- `AMOUNT` is a plain signed decimal (`-1319083.28`), not Dr/Cr suffixed. **Negative with `ISDEEMEDPOSITIVE=Yes` means debit.**
- `LEDGERENTRIES.LIST` (the parser's other accepted tag) was not seen.

**Ledger master** (All Masters: `TALLYMESSAGE/LEDGER NAME=... RESERVEDNAME=...`)
- `PARENT` (group name; 78 of 79 filled), `GUID`, `ALTERID`, `TAXTYPE`, `GSTTYPE`, `GSTDETAILS.LIST/...`, `LANGUAGENAME.LIST/NAME.LIST/NAME`.
- `OPENINGBALANCE` is empty in All Masters but populated in the ledger collection (signed decimal).

**Group master**: `NAME` attribute, `PARENT` (empty for the 15 primary groups), `ISREVENUE`, `ISDEEMEDPOSITIVE`, `GUID`.

**Company**: `NAME`, `BASICCOMPANYFORMALNAME`, `BOOKSFROM`, `STARTINGFROM`, `GUID`.

## 4. Fit with the current backend parser

| Parser expects | Real data | Gap |
|---|---|---|
| Strict XML | `&#4;` everywhere | **Must sanitise.** |
| Company + period in `COMPANY` / `STATICVARIABLES` | Not in responses | Pass from request metadata. |
| `VOUCHER` + `ALLLEDGERENTRIES.LIST` + `LEDGERNAME` / `AMOUNT` / `ISDEEMEDPOSITIVE` | Matches (when fetched) | Tag names match. |
| `LEDGER NAME=` + `PARENT` + `OPENINGBALANCE` / `CLOSINGBALANCE` | Matches, but balances need the collection with explicit fetch | Fetch strategy. |
| `GROUP NAME=` + `PARENT` | Matches | None. |
| Date `YYYYMMDD` | Matches | None. |
| Amount `Dr`/`Cr` suffix handling | Plain signed decimals | Already handled (suffix optional). |
| Identifier `GUID` / `VCHKEY` / `MASTERID` / `ALTERID` | All present | None. |

The tag vocabulary the parser already uses matches real TallyPrime output. The blockers are
transport-level: invalid char refs, missing metadata, and fetch/filter strategy.

## 5. Next probe (0.2) should request

1. Voucher collection with an explicit fetch:
   `GUID, MASTERID, ALTERID, VOUCHERKEY, VOUCHERNUMBER, DATE, EFFECTIVEDATE, VOUCHERTYPENAME, PARTYNAME, NARRATION, ISCANCELLED, ISOPTIONAL, AllLedgerEntries.*, AllInventoryEntries.*`, with a TDL date filter, one month per request.
2. Ledger collection with `Name, Parent, GUID, MasterID, AlterID, OpeningBalance, ClosingBalance`.
3. The backend's own `build_ledger_request` body, verbatim, to test the server-side pull shape.
4. UTF-16 request encoding, to check whether ₹ and other non-ASCII characters survive.
5. Drop: the `List of Companies` report, the Day Book report, and the `FETCH *` voucher collection.

---

# Probe 0.2 results (same company, same period, run 2026-10-27)

24 requests, 0 failures, 42 MB, 41 seconds. The run was on the same company as 0.1, so the
results could be checked against known counts.

## 6. What worked

| Request | Result |
|---|---|
| `vouchers_fullperiod_unfiltered` (explicit fetch + `AllLedgerEntries.*`) | **576 vouchers, 2,092 ledger lines**, 16 MB, 1.5 s. Every line has `LEDGERNAME` + `AMOUNT`. |
| `backend_ledger_request` (the backend's `build_ledger_request`, verbatim) | **Works on real TallyPrime**: 576 vouchers, 79 ledgers, 43 groups in one response. |
| `masters_ledgers` (explicit `OpeningBalance, ClosingBalance`) | 79 ledgers, 50 KB, closing balances present (26 non-zero). |

Integrity checks on the full-period pull:
- Every voucher balances (sum of signed `AMOUNT` = 0). GUID and MASTERID are unique. There are no duplicate (type, number) pairs.
- Sign convention holds on every line: `ISDEEMEDPOSITIVE=Yes` and negative = **debit** (1,046 lines); `No` and positive = credit (1,046 lines).
- Every ledger name used in vouchers exists in masters.
- **Opening + sum of movements = closing for 78 of 79 ledgers.** The exception is the reserved
  `Profit & Loss A/c` ledger. It differs by exactly the current-year profit shown on the
  Balance Sheet, because Tally computes that ledger's figure rather than posting it.
- Ledger closings rolled up to top-level groups **match the Trial Balance report** (8 of 8
  comparable rows). The TB report also uses negative = debit.

## 7. What did not work

1. **The TDL date filter works only for 31-day months.** May, Jul, Aug, Oct, Dec, Jan and Mar
   returned exactly the right vouchers. Every date stayed inside the month, and the counts match
   the 0.1 headers. Apr, Jun, Sep, Nov and Feb (to-date on the 28th/30th) returned **empty**
   collections. Cause unknown (Tally's date handling of `##SVToDate`). Decision: **pull the full
   period and filter on `DATE` after download** until this is understood.
2. **UTF-16 test inconclusive.** Tally answered in UTF-16 (no BOM), which proves it honours the
   request encoding. But the test month (April) was one of the empty months, so it is still unproven
   whether ₹ survives. All 576 narrations contain `?` in the UTF-8 pulls.
3. **`AllInventoryEntries.*` produces 576 empty lists.** This is a service company; harmless.

## 8. Backend parser and normalizer: exact blockers on real data

Run on `backend_ledger_request` (the real server-side shape):

| Step | Result | Fix needed |
|---|---|---|
| `parse_tally_xml(raw)` | `TallyPrime returned invalid XML.` | Strip control-char refs (`&#4;`: 7,605 here) before parsing. |
| + strip `&#4;` | `Tally response contains a group without a name.` | **Ignore `DESC/CMPINFO`.** Tally puts object *counts* there (`<GROUP>0</GROUP>`, `<LEDGER>0</LEDGER>`, `<VOUCHER>0</VOUCHER>`, …). `_descendants()` mistakes them for real objects. Every collection response has this block. |
| + drop `CMPINFO`, + `fallback_entity_name/period_*` | **Parses: 43 groups, 79 ledgers, 576 vouchers, Dr/Cr correct** | Company and period must come from connector metadata (already supported via the `fallback_*` args). |
| `normalize_tally_data` | `Unrecognized ledger account group: 'Zerodha Account Charges'` | See below. |

The normalizer only accepts a fixed list of 20 group names, and real Tally data breaks it in two ways:
- **Custom sub-groups:** 15 of the 43 groups are user-created (no `RESERVEDNAME`). Ledgers sit
  under them, e.g. `Zerodha Account Charges > Direct Expenses > Primary`. The parser already
  builds `group_hierarchy` (leaf first, ending in `Primary`). Classification should use the
  **top group (the element before `Primary`)**, not the direct parent.
- **Real reserved names differ from the list:** `Direct Incomes` / `Indirect Incomes` (plural),
  `Cash-in-Hand` (capital H), `Suspense A/c`, plus `Branch / Divisions` and
  `Misc. Expenses (ASSET)`, which are not in the list at all. Better still, classify by the group flags
  Tally exports on every group: `ISREVENUE` (P&L vs balance sheet) and `ISDEEMEDPOSITIVE` (debit-
  vs credit-natured), plus `AFFECTSGROSSPROFIT`. These need adding to the group `FETCH`
  in `build_ledger_request` (today: `Name, GUID, MasterID, Parent`).
- The reserved `Profit & Loss A/c` ledger has parent `Primary` and needs special handling.

## 9. Recommended pull for the connector (V1)

One request, `build_ledger_request` with these changes:
- Group fetch adds `ReservedName, IsRevenue, IsDeemedPositive, AffectsGrossProfit`.
- Ledger fetch keeps `OpeningBalance, ClosingBalance`.
- Voucher fetch adds `VoucherKey, EffectiveDate, PartyLedgerName, IsCancelled, IsOptional, AlterID`.
- Full period, no TDL filter. Monthly chunking needs a filter that also works for 30-day months (open item).
- Payload size is roughly 27 KB per voucher with `AllLedgerEntries.*`, because of hundreds of
  empty GST/VAT fields. For large companies, fetch named sub-fields (`AllLedgerEntries.LedgerName`,
  `.Amount`, `.IsDeemedPositive`, `.BillAllocations.*`) instead of `*`.

Server side: strip control-char refs, ignore `CMPINFO`, take company/period from metadata,
classify by top group / flags, special-case `Profit & Loss A/c`, filter vouchers by `DATE`.

Still unseen (needs a company with invoicing/inventory): `ALLINVENTORYENTRIES.LIST` contents,
`BILLALLOCATIONS.LIST`, `BANKALLOCATIONS.LIST`, Sales/Purchase/Receipt/Contra/Credit Note voucher shapes.
