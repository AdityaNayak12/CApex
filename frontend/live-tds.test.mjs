import assert from "node:assert/strict";
import test from "node:test";
import { CHALLAN_CODES, FORM26AS_CODES, TDS_CODE_LABELS, exceptionTotals, gatePill, ledgerGaps, matchRateLabel, money, tdsCodeLabel, tdsView } from "./src/lib/live/tds.ts";

test("TDS helpers total open exceptions and interest from decimal strings", () => {
  const rows = [
    { state: "open", amount: "6000.00", interest: "540.00" },
    { state: "reviewed", amount: "100.00", interest: "15.00" },
  ];
  assert.deepEqual(exceptionTotals(rows), { open: 1, openAmount: 6000, interest: 555 });
  assert.equal(money(null), 0);
});

test("TDS ledger gaps count parties without PAN and unmapped expense ledgers", () => {
  const ledgers = [
    { role: "party", pan_missing: true },
    { role: "party", pan_missing: false },
    { role: "expense", nature_code: null, mapping_source: null },
    { role: "expense", nature_code: null, mapping_source: "user" },
    { role: "expense", nature_code: "CONTRACT_WORK", mapping_source: "tally" },
  ];
  assert.deepEqual(ledgerGaps(ledgers), { partiesWithoutPan: 1, unmappedExpenses: 1 });
});

test("TDS labels and match rate", () => {
  assert.equal(tdsCodeLabel("NOT_DEDUCTED"), "Not deducted");
  assert.equal(tdsCodeLabel("NEW_CODE"), "NEW_CODE");
  assert.equal(matchRateLabel(null), "—");
  assert.equal(matchRateLabel(0.9876), "98.8%");
});

test("TDS gate statuses map to pass/warn/fail pills and new codes have labels", () => {
  assert.deepEqual(["passed", "waived", "failed"].map(gatePill), ["pass", "warn", "fail"]);
  for (const code of ["NOT_REPORTED", "LATE_FILING", "CREDIT_NOT_IN_26AS", "TIMING"]) assert.notEqual(tdsCodeLabel(code), code);
});

test("TDS codes split into the 26Q, challans and 26AS tabs", () => {
  for (const code of [...FORM26AS_CODES, ...CHALLAN_CODES]) assert.ok(code in TDS_CODE_LABELS, code);
  const as26 = Object.keys(TDS_CODE_LABELS).filter((code) => tdsView(code) === "26as");
  assert.deepEqual(as26.sort(), ["CREDIT_NOT_IN_26AS", "CREDIT_NOT_IN_BOOKS", "TIMING"]);
  const challan = Object.keys(TDS_CODE_LABELS).filter((code) => tdsView(code) === "challans");
  assert.deepEqual(challan.sort(), ["LATE_DEPOSIT", "NOT_DEPOSITED", "PAYABLE_MISMATCH", "UNCONSUMED_CHALLAN"]);
  for (const code of ["NOT_REPORTED", "LATE_FILING", "NEEDS_REVIEW", "NOT_DEDUCTED"]) assert.equal(tdsView(code), "26q");
  assert.equal(tdsView("NEW_CODE"), "26q");
});
