import assert from "node:assert/strict";
import test from "node:test";
import { adjustmentLines, applyMappings, applySuggestions, blankRow, bulkMappings, formDraft, headNeedsReason, ledgerIdFromKey, mappingCounts, openChecklist, packForConstitution, ratioText, statementRows, withComparativeMark, hasOpenSuggestions } from "./src/lib/live/financials.ts";

test("a page maps suggested heads on opening, but not one a person rejected", () => {
  const mapped = { line_code: "BS.CA.TR", suggested_code: "BS.CA.TR", suggestion_source: "reserved_group", review_state: "APPROVED" };
  const unmatched = { line_code: null, suggested_code: null, suggestion_source: "none", review_state: "UNMAPPED" };
  const unsure = { ...unmatched, suggestion_source: "model_unsure" };
  const rejected = { ...mapped, line_code: null, review_state: "REJECTED" };
  assert.equal(hasOpenSuggestions([mapped, unmatched, unsure, rejected]), false);
  for (const suggestion_source of ["carry_forward", "reserved_group", "keyword", "model"]) {
    assert.equal(hasOpenSuggestions([mapped, { ...unmatched, suggested_code: "PL.EX.EMP", suggestion_source }]), true);
  }
  assert.deepEqual(mappingCounts([mapped, unmatched, unsure, rejected]), { unmapped: 3, unasked: 1 });
});

test("a saved head updates its own row and flags a change from last year", () => {
  const row = (id, source, suggested) => ({ ledger_account_id: id, line_code: null, review_state: "UNMAPPED", reason: null, suggested_code: suggested, suggestion_source: source, changed_from_prior: false });
  const rows = [row(1, "carry_forward", "PL.EX.EMP"), row(2, "carry_forward", "PL.EX.EMP"), row(3, "keyword", "PL.EX.EMP"), row(4, "none", null)];
  const saved = applyMappings(rows, [{ ledger_account_id: 1, line_code: "PL.EX.OEX", reason: "Moved" }, { ledger_account_id: 2, line_code: "PL.EX.EMP" }, { ledger_account_id: 3, line_code: "PL.EX.OEX" }]);
  assert.deepEqual(saved.map((r) => [r.line_code, r.review_state, r.reason, r.changed_from_prior]), [
    ["PL.EX.OEX", "APPROVED", "Moved", true],
    ["PL.EX.EMP", "APPROVED", null, false],
    ["PL.EX.OEX", "APPROVED", null, false],
    [null, "UNMAPPED", null, false],
  ]);
  assert.equal(saved[3], rows[3]);
});

test("ticked ledgers take one head", () => {
  const rows = [{ ledger_account_id: 1, suggested_code: "PL.EX.EMP" }, { ledger_account_id: 2, suggested_code: null }];
  assert.deepEqual(bulkMappings(rows, "PL.EX.OEX", "")[0], { ledger_account_id: 1, line_code: "PL.EX.OEX", reason: undefined });
  assert.deepEqual(bulkMappings(rows, "PL.EX.OEX", " Office costs ").map((m) => [m.ledger_account_id, m.line_code, m.reason]), [[1, "PL.EX.OEX", "Office costs"], [2, "PL.EX.OEX", "Office costs"]]);
});

import { defaultComparison } from "./src/lib/live/financials.ts";

test("draft comparison defaults to the previous release against the latest", () => {
  assert.equal(defaultComparison([{ id: 4, version: 1 }]), null);
  assert.deepEqual(defaultComparison([{ id: 9, version: 3 }, { id: 4, version: 1 }, { id: 7, version: 2 }]), { from: 7, to: 9 });
});

import { parseApprovers } from "./src/lib/live/financials.ts";

test("approver names split on commas or lines and drop blanks", () => {
  assert.deepEqual(parseApprovers("Asha Rao, Ravi Shah\n  ,Meena "), ["Asha Rao", "Ravi Shah", "Meena"]);
  assert.deepEqual(parseApprovers("  "), []);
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

import { priorCashFlowAmount } from "./src/lib/live/financials.ts";

test("previous-year cash flow rows are matched by section and label", () => {
  const flow = { prior: { sections: [{ code: "operating", label: "", total: "10", rows: [{ label: "Profit before tax", amount: "12" }] }] } };
  assert.equal(priorCashFlowAmount(flow, "operating", "Profit before tax"), "12");
  assert.equal(priorCashFlowAmount(flow, "investing", "Profit before tax"), null);
  assert.equal(priorCashFlowAmount({ prior: null }, "operating", "Profit before tax"), null);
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

test("form drafts fill every field so inputs stay controlled, keeping saved rows", () => {
  const fields = [
    { name: "rights", label: "Rights", type: "longtext" },
    { name: "listed", label: "Listed", type: "bool" },
    { name: "issued", label: "Issued", type: "table", columns: [{ name: "class_name", label: "Class", type: "text" }, { name: "secured", label: "Secured", type: "bool" }] },
  ];
  assert.deepEqual(formDraft(fields, null), { rights: "", listed: false, issued: [] });
  assert.deepEqual(formDraft(fields, { issued: [{ class_name: "Equity" }], rights: null }), { rights: "", listed: false, issued: [{ class_name: "Equity", secured: false }] });
  assert.deepEqual(blankRow(fields[2].columns), { class_name: "", secured: false });
});

test("open checklist items are the missing and unconfirmed ones", () => {
  const items = ["filled", "not_applicable", "draft", "missing"].map((status, i) => ({ form: `f${i}`, title: `F${i}`, status, reason: null }));
  assert.deepEqual(openChecklist(items).map((i) => i.form), ["f2", "f3"]);
});

test("the entity's constitution picks its format pack, and LLPs have none yet", () => {
  const packs = [{ pack: "schedule_iii_div1", constitutions: ["company"] }, { pack: "icai_nce_2024", constitutions: ["partnership", "proprietorship"] }];
  assert.equal(packForConstitution(packs, "company").pack, "schedule_iii_div1");
  assert.equal(packForConstitution(packs, "proprietorship").pack, "icai_nce_2024");
  assert.equal(packForConstitution(packs, "llp"), null);
  assert.equal(packForConstitution(packs, null), null);
});

test("comparative marks replace an earlier mark for the same line and keep other general inputs", () => {
  const payload = { rounding_unit: "lakhs", comparative_marks: [{ line_code: "BS.CA.OCA", kind: "regrouping", reason: "old" }] };
  const next = withComparativeMark(payload, { line_code: "BS.CA.OCA", kind: "restatement", reason: "Prior-period error" });
  assert.equal(next.rounding_unit, "lakhs");
  assert.deepEqual(next.comparative_marks, [{ line_code: "BS.CA.OCA", kind: "restatement", reason: "Prior-period error" }]);
  assert.equal(ledgerIdFromKey("ledger:12"), 12);
  assert.equal(ledgerIdFromKey("code:BS.CL.STP"), null);
});

test("ratio text shows times or percent, or why the ratio is missing", () => {
  assert.equal(ratioText("4", "times", null), "4.00");
  assert.equal(ratioText("10.5", "percent", null), "10.50%");
  assert.equal(ratioText(null, "times", "needs principal_repaid"), "Input needed");
  assert.equal(ratioText(null, "times", "not applicable: base is zero"), "n/a");
});

test("the model's heads fill in without undoing a saved head, and overriding one needs no reason", () => {
  const rows = [
    { ledger_account_id: 1, line_code: "PL.EX.OEX", suggested_code: null, suggestion_source: "none" }, // saved while the model ran
    { ledger_account_id: 2, line_code: null, suggested_code: null, suggestion_source: "none" },
    { ledger_account_id: 3, line_code: null, suggested_code: null, suggestion_source: "none" },
    { ledger_account_id: 4, line_code: null, suggested_code: null, suggestion_source: "none" },
    { ledger_account_id: 5, line_code: null, suggested_code: null, suggestion_source: "none" },
  ];
  const fresh = [
    { ledger_account_id: 1, line_code: null, suggested_code: "PL.EX.EMP", suggestion_source: "model" },
    { ledger_account_id: 2, line_code: null, suggested_code: null, suggestion_source: "model_unsure" },
    { ledger_account_id: 4, line_code: "PL.IN.REV", suggested_code: "PL.IN.REV", suggestion_source: "model" }, // mapped as the run goes
    { ledger_account_id: 5, line_code: null, suggested_code: "PL.IN.OI", suggestion_source: "model" },
  ];
  const next = applySuggestions(rows, fresh);
  assert.deepEqual(next.map((r) => [r.line_code, r.suggested_code, r.suggestion_source]), [["PL.EX.OEX", "PL.EX.EMP", "model"], [null, null, "model_unsure"], [null, null, "none"], ["PL.IN.REV", "PL.IN.REV", "model"], [null, "PL.IN.OI", "model"]]);
  assert.deepEqual(mappingCounts(next), { unmapped: 3, unasked: 1 });

  assert.equal(headNeedsReason({ suggested_code: "PL.EX.EMP", suggestion_source: "model" }, "PL.EX.OEX"), false);
  assert.equal(headNeedsReason({ suggested_code: "PL.EX.EMP", suggestion_source: "reserved_group" }, "PL.EX.OEX"), true);
  assert.equal(headNeedsReason({ suggested_code: "PL.EX.EMP", suggestion_source: "keyword" }, "PL.EX.EMP"), false);
});
