import assert from "node:assert/strict";
import test from "node:test";
import {
  DEFAULT_WORKPAPER_TYPE,
  availability,
  defaultGenerateType,
  missingInputHint,
  missingInputHints,
  readinessByType,
} from "./src/lib/live/workpapers.ts";

const row = (workpaper_type, status, extra = {}) => ({ workpaper_type, title: workpaper_type, status, missing_inputs: [], obtainable: true, ...extra });

test("availability: unknown rows never block, missing rows split on obtainable", () => {
  assert.equal(availability(undefined), "ready");
  assert.equal(availability(row("a", "ready")), "ready");
  assert.equal(availability(row("a", "missing_inputs")), "needs_data");
  assert.equal(availability(row("a", "missing_inputs", { obtainable: false })), "no_source");
  // A type that became ready stays selectable even if it was once flagged as having no source.
  assert.equal(availability(row("a", "ready", { obtainable: true })), "ready");
});

test("defaultGenerateType picks the first ready type, never one that would save nothing", () => {
  assert.equal(defaultGenerateType([]), DEFAULT_WORKPAPER_TYPE);
  const rows = [row("schedule_iii_balance_sheet", "missing_inputs"), row("risk_assessment", "missing_inputs"), row("engagement_planning", "ready"), row("evidence_index", "ready")];
  assert.equal(defaultGenerateType(rows), "engagement_planning");
  assert.equal(defaultGenerateType([row("x", "missing_inputs")]), "engagement_planning");
});

test("readinessByType indexes rows by type", () => {
  const map = readinessByType([row("a", "ready"), row("b", "missing_inputs")]);
  assert.equal(map.get("b")?.status, "missing_inputs");
  assert.equal(map.get("zzz"), undefined);
});

test("missingInputHint names the next action for known sources and falls back to the raw key", () => {
  assert.match(missingInputHint("planning.risks"), /Planning/);
  assert.match(missingInputHint("analytics.balance_sheet"), /Import a ledger/);
  assert.match(missingInputHint("analytics.fixed_assets"), /PPE movement disclosure/);
  assert.match(missingInputHint("analytics.contingent_liabilities"), /not applicable/);
  assert.match(missingInputHint("analytics.loans_advances"), /Loans & Advances \(Asset\)/);
  assert.match(missingInputHint("analytics.bank_reconciliation"), /bank reconciliation/);
  assert.match(missingInputHint("reconciliations.gst_2b_purchases"), /reconciliation/);
  assert.match(missingInputHint("tds.clause34"), /TDS/);
  assert.equal(missingInputHint("findings"), "Run scrutiny for this period.");
  assert.equal(missingInputHint("something.new"), "Needs something.new.");
});

test("missingInputHints removes duplicates and keeps order", () => {
  assert.deepEqual(missingInputHints(["analytics.a", "analytics.b", "findings"]), ["Import a ledger and baseline for this period first.", "Run scrutiny for this period."]);
});
