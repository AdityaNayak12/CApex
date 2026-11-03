import assert from "node:assert/strict";
import test from "node:test";
import { adjustmentLines, mappingCounts, statementRows } from "./src/lib/live/financials.ts";

test("mapping counts split bulk-acceptable suggestions from row-by-row ones", () => {
  const rows = [
    { line_code: "BS.CA.TR", suggested_code: "BS.CA.TR", suggestion_source: "reserved_group" },
    { line_code: null, suggested_code: "PL.IN.REV", suggestion_source: "carry_forward" },
    { line_code: null, suggested_code: "BS.CL.TP", suggestion_source: "reserved_group" },
    { line_code: null, suggested_code: "PL.EX.EMP", suggestion_source: "keyword" },
    { line_code: null, suggested_code: null, suggestion_source: "none" },
  ];
  assert.deepEqual(mappingCounts(rows), { unmapped: 4, bulkReady: 2, rowByRow: 2 });
});

test("statement rows flatten sections, groups, lines and totals in order", () => {
  const tree = [{
    code: "BS.AS", label: "ASSETS", lines: [], current: "155000.00", prior: null,
    groups: [{ code: "BS.CA", label: "Current assets", current: "155000.00", prior: null, lines: [{ code: "BS.CA.TR", label: "Trade receivables", current: "40000.00", prior: null, ledgers: [] }] }],
  }];
  const rows = statementRows(tree);
  assert.deepEqual(rows.map((r) => r.kind), ["section", "group", "line", "total"]);
  assert.equal(rows[2].current, 40000);
  assert.equal(rows[3].label, "Total assets");
  assert.equal(rows[3].prior, null);
  const empty = { code: "PL.BT", label: "Exceptional items and tax", lines: [], groups: [], current: "0.00", prior: "0.00" };
  assert.equal(statementRows([...tree, empty]).length, 4);
});

test("adjustment lines keep ledger and line-code targets and drop blank rows", () => {
  const lines = adjustmentLines([
    { target: "code:PL.EX.OEX", debit: "2000", credit: "" },
    { target: "ledger:7", debit: "", credit: "2000" },
    { target: "", debit: "5", credit: "" },
    { target: "ledger:8", debit: "", credit: "" },
  ]);
  assert.deepEqual(lines, [
    { ledger_account_id: null, line_code: "PL.EX.OEX", debit: "2000", credit: "0" },
    { ledger_account_id: 7, line_code: null, debit: "0", credit: "2000" },
  ]);
});
