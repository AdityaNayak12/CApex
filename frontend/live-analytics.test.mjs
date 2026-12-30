import assert from "node:assert/strict";
import test from "node:test";
import {
  ageingView,
  asAtLabel,
  analyticsStats,
  deltaPct,
  mappingExceptionRows,
  ratioCards,
  monthlyTrendRows,
  movementVsPriorYear,
  profitLossRows,
  rollforwardRows,
  scheduleIII,
  varianceItems,
} from "./src/lib/live/analytics.ts";

const lead = (item, opening, closing, ids) => ({
  line_item: item, opening_balance: opening, period_movement: String(Number(closing) - Number(opening)), closing_balance: closing, account_ids: ids,
});
const rf = (id, name, line, closing) => ({
  account_id: id, account_code: `A${id}`, account_name: name, line_item: line, opening_balance: "0.00", total_debits: "10.00", total_credits: "0.00",
  period_movement: "10.00", closing_balance: closing, mapping_review_state: line ? "APPROVED" : "unmapped",
});
const report = (extra = {}) => ({
  status: "partial", entity_id: 1, financial_year: 2026, dataset_fingerprint: "x", missing_inputs: [], unsupported: [],
  mapping_exceptions: [{ account_id: 3, ledger_account_id: 3, message: "no mapping" }], variance_findings: [], rollforward: [
    rf(1, "Plant", "Property, plant and equipment", "1000.00"), rf(2, "Share capital", "Equity share capital", "-500.00"), rf(3, "Suspense", null, "20.00"),
    rf(4, "Sales", "Revenue from operations", "-900.00"),
  ],
  balance_sheet: [lead("Property, plant and equipment", "800.00", "1000.00", [1]), lead("Equity share capital", "-500.00", "-500.00", [2])],
  profit_and_loss: [lead("Revenue from operations", "0.00", "-900.00", [4])],
  lead_schedules: {},
  prior_period_comparison: { status: "ready", rows: [
    { account_id: 1, account_name: "Plant", prior_closing: "800.00", variance: "200.00", variance_percentage: "25.00" },
    { account_id: 2, account_name: "Share capital", prior_closing: "-500.00", variance: "0.00", variance_percentage: "0.00" },
  ] },
  monthly_trends: { status: "ready", rows: [{ period: "2026-01", net_movement: "0.00" }, { period: "2026-02", net_movement: "5.00" }] },
  quarterly_trends: {}, receivables_ageing: { status: "unsupported", buckets: {}, rows: [] }, payables_ageing: {}, fixed_assets: {}, bank_reconciliation: {}, related_party: {}, loans_advances: {}, contingent_liabilities: {},
  ...extra,
});

test("scheduleIII splits balance sheet by sign and joins prior closing", () => {
  const s = scheduleIII(report());
  assert.deepEqual(s.assets.map((r) => [r.head, r.cy, r.py, r.accounts]), [["Property, plant and equipment", 1000, 800, 1]]);
  assert.deepEqual(s.liabilities.map((r) => [r.head, r.cy, r.py]), [["Equity share capital", 500, 500]]);
  assert.equal(s.totalAssets, 1000);
  assert.equal(s.totalAssetsPy, 800);
});

test("scheduleIII leaves prior year null without comparison", () => {
  const s = scheduleIII(report({ prior_period_comparison: { status: "unsupported", rows: [] } }));
  assert.equal(s.assets[0].py, null);
  assert.equal(s.totalAssetsPy, null);
});

test("deltaPct", () => {
  assert.equal(deltaPct(110, 100), 10);
  assert.equal(deltaPct(5, 0), null);
  assert.equal(deltaPct(5, null), null);
});

test("analyticsStats derives real figures", () => {
  const s = analyticsStats(report());
  assert.equal(s.totalAssets, 1000);
  assert.equal(s.revenue, 900);
  assert.equal(s.receivablesOver180, null);
  assert.equal(s.mappedPct, 75);
  assert.equal(s.unmapped, 1);
  const none = analyticsStats(report({ rollforward: [], balance_sheet: [], profit_and_loss: [], mapping_exceptions: [] }));
  assert.equal(none.totalAssets, null);
  assert.equal(none.revenue, null);
  assert.equal(none.mappedPct, null);
});

test("ageingView buckets, over-180 total and top parties", () => {
  const block = {
    status: "ready", total: "300.00",
    buckets: { "0-30": "100.00", "31-60": "0.00", "366+": "200.00" },
    rows: [
      { account: "Acme", amount: "100.00", age_days: 10, bucket: "0-30" },
      { account: "Beta", amount: "150.00", age_days: 400, bucket: "366+" },
      { account: "Beta", amount: "50.00", age_days: 380, bucket: "366+" },
    ],
  };
  const v = ageingView(block);
  assert.equal(v.ready, true);
  assert.equal(v.total, 300);
  assert.deepEqual(v.buckets.map((b) => [b.bucket, b.amount, b.count]), [["0–30", 100, 1], ["31–60", 0, 0], ["366+", 200, 2]]);
  assert.equal(v.over180, 200);
  assert.deepEqual(v.parties, [{ name: "Beta", amount: 200, days: 400 }, { name: "Acme", amount: 100, days: 10 }]);
  const stats = analyticsStats(report({ receivables_ageing: block }));
  assert.equal(stats.receivablesOver180.amount, 200);
  assert.equal(stats.receivablesOver180.pct, 66.7);
});

test("ageingView unsupported", () => {
  const v = ageingView({ status: "unsupported", missing_inputs: ["due_date"], buckets: {}, rows: [] });
  assert.equal(v.ready, false);
  assert.deepEqual(v.missing, ["due_date"]);
  assert.equal(ageingView(undefined).ready, false);
});

test("movementVsPriorYear sorts by absolute change", () => {
  const rows = movementVsPriorYear(report());
  assert.deepEqual(rows.map((r) => [r.name, r.pct]), [["Plant", 25], ["Share capital", 0]]);
});

test("monthlyTrendRows", () => {
  assert.deepEqual(monthlyTrendRows(report()), [{ period: "2026-01", net: 0 }, { period: "2026-02", net: 5 }]);
  assert.deepEqual(monthlyTrendRows(report({ monthly_trends: { status: "unsupported" } })), []);
});

test("profit and loss, roll-forward, variance and mapping exception rows", () => {
  assert.deepEqual(profitLossRows(report()).map((r) => [r.head, r.closing]), [["Revenue from operations", -900]]);
  assert.equal(rollforwardRows(report()).length, 4);
  assert.equal(rollforwardRows(report())[2].lineItem, null);
  const v = varianceItems(report({ variance_findings: [{ message: "Plant variance", explanation: "Variance 200", severity: "warning", ledger_account_id: 1 }] }));
  assert.deepEqual(v, [{ message: "Plant variance", explanation: "Variance 200", severity: "warning" }]);
  assert.deepEqual(mappingExceptionRows(report()), [{ accountId: 3, name: "Suspense" }]);
});

test("asAtLabel formats engagement period end", () => {
  assert.equal(asAtLabel("2026-03-31"), "31 Mar 2026");
  assert.equal(asAtLabel("2026-03-31", 1), "31 Mar 2025");
  assert.equal(asAtLabel(null), null);
  assert.equal(asAtLabel("bad"), null);
});

const ratio = (code, current, extra = {}) => ({
  code, label: code, unit: "times", current, prior: null, change_percent: null, needs_reason: false, reason: null, note: null, prior_note: null, ...extra,
});

test("ratioCards derives days from turnover and handles missing or zero turnover", () => {
  const cards = ratioCards([
    ratio("INVENTORY_TURNOVER", "8.00", { prior: "4.00" }),
    ratio("RECEIVABLES_TURNOVER", "0.00"),
    ratio("PAYABLES_TURNOVER", null, { note: "needs purchases" }),
  ]);
  const byLabel = Object.fromEntries(cards.map((c) => [c.label, c]));
  assert.equal(byLabel["Inventory days"].current, "45.6");
  assert.equal(byLabel["Inventory days"].prior, "91.3");
  assert.equal(byLabel["Debtor days"].current, "n/a");
  assert.equal(byLabel["Creditor days"].current, "n/a");
  assert.equal(cards.length, 6);
});

test("ratioCards tones: needs_reason is attention, note is monitor, else ok", () => {
  const [a, b, c] = ratioCards([
    ratio("ROE", "12.00", { unit: "percent", needs_reason: true, change_percent: "40.00" }),
    ratio("DSCR", null, { note: "needs finance cost" }),
    ratio("CURRENT", "2.00"),
  ]);
  assert.equal(a.tone, "attention");
  assert.equal(a.current, "12.00%");
  assert.equal(a.change, "40.00%");
  assert.equal(b.tone, "monitor");
  assert.equal(b.current, "Input needed");
  assert.equal(c.tone, "ok");
});

test("review banner is short and uses plain words; details carry the advice", async () => {
  const { reviewInputsText, reviewInputsDetails, inputLabels } = await import("./src/lib/live/analytics.ts");
  assert.equal(reviewInputsText(["account_mappings", "due_date", "prior_snapshots"], 79), "79 accounts not mapped to Schedule III · 2 inputs missing");
  assert.equal(reviewInputsText(["account_mappings"], 1), "1 account not mapped to Schedule III");
  assert.equal(reviewInputsText([], 0), "");
  const d = reviewInputsDetails(["account_mappings", "due_date"], 2);
  assert.deepEqual(d.map((r) => r.title), ["2 accounts not mapped to Schedule III", "due dates on invoices or balances"]);
  assert.ok(d.every((r) => r.hint && !r.hint.includes("_")));
  assert.equal(inputLabels(["ageing_rows", "due_date"]), "outstanding party balances, due dates on invoices or balances");
});

test("ageingView carries the voucher-date basis note and nothing when due dates were used", () => {
  const note = "Aged from voucher dates.";
  const base = { status: "ready", buckets: { "0-30": 10 }, rows: [{ account: "A", amount: 10, age_days: 5, bucket: "0-30" }] };
  assert.equal(ageingView({ ...base, basis_note: note }).basisNote, note);
  assert.equal(ageingView(base).basisNote, null);
  assert.equal(ageingView(undefined).basisNote, null);
  assert.equal(ageingView({ ...base, opposite_side_balances: 12 }).oppositeSide, 12);
  assert.equal(ageingView(base).oppositeSide, 0);
  assert.equal(ageingView({ ...base, unidentified: "30.00" }).unidentified, 30);
  assert.equal(ageingView(base).unidentified, 0);
});
