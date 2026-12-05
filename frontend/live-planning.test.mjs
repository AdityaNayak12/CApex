import assert from "node:assert/strict";
import test from "node:test";
import {
  buildChecklistPayload,
  buildMaterialityPayload,
  buildRiskPayload,
  buildSamplingPayload,
  buildTaskPayload,
  checklistProgress,
  formStateFromMateriality,
  formStateFromSampling,
  historyLabel,
  initialMateriality,
  initialSampling,
  isPlanningActivity,
  materialityAmount,
  materialityBand,
  memberLabel,
  memberPillState,
  replaceById,
  riskBarValue,
  scrutinyMateriality,
  stateLabel,
  transitionLabel,
  transitionNoteError,
  upsertChecklist,
  utcDate,
} from "./src/lib/live/planning.ts";

test("stateLabel and transitionLabel match the old workspace wording", () => {
  assert.equal(stateLabel("under_review"), "under review");
  assert.equal(transitionLabel("under_review"), "Submit for review");
  assert.equal(transitionLabel("draft"), "Return to draft");
  assert.equal(transitionLabel("prepared"), "Mark prepared");
  assert.equal(transitionLabel("locked"), "Mark locked");
});

test("transitionNoteError requires a note only when returning to draft", () => {
  assert.match(transitionNoteError("draft", "  "), /rejection note/i);
  assert.equal(transitionNoteError("draft", "bad"), null);
  assert.equal(transitionNoteError("approved", ""), null);
});

test("checklist payload requires key and title, trims, never completes on create", () => {
  assert.equal(buildChecklistPayload({ item_key: " ", title: "x", notes: "" }), null);
  assert.deepEqual(buildChecklistPayload({ item_key: " k ", title: " T ", notes: " n " }), { item_key: "k", title: "T", is_complete: false, notes: "n" });
  assert.deepEqual(buildChecklistPayload({ item_key: "k", title: "T", notes: "" }), { item_key: "k", title: "T", is_complete: false, notes: undefined });
});

test("upsertChecklist replaces by item_key and appends new", () => {
  const a = { id: 1, item_key: "a", title: "A", is_complete: false };
  const b = { id: 2, item_key: "b", title: "B", is_complete: false };
  const a2 = { ...a, is_complete: true };
  assert.deepEqual(upsertChecklist([a, b], a2).map((x) => x.id), [2, 1]);
  assert.deepEqual(upsertChecklist([a], b).map((x) => x.id), [1, 2]);
});

test("replaceById swaps matching entry", () => {
  assert.deepEqual(replaceById([{ id: 1, v: "a" }, { id: 2, v: "b" }], { id: 2, v: "z" }), [{ id: 1, v: "a" }, { id: 2, v: "z" }]);
});

test("checklistProgress", () => {
  assert.deepEqual(checklistProgress([]), { done: 0, total: 0, pct: 0 });
  assert.deepEqual(checklistProgress([{ is_complete: true }, { is_complete: false }, { is_complete: true }, { is_complete: false }]), { done: 2, total: 4, pct: 50 });
});

test("risk payload and bar value", () => {
  assert.equal(buildRiskPayload({ risk_area: " ", risk_rating: "", response: "", rationale: "" }), null);
  assert.deepEqual(buildRiskPayload({ risk_area: " Cut-off ", risk_rating: "high", response: " r ", rationale: "" }), { risk_area: "Cut-off", risk_rating: "high", response: "r", rationale: undefined });
  assert.deepEqual(buildRiskPayload({ risk_area: "A", risk_rating: "", response: "", rationale: "" }), { risk_area: "A", risk_rating: undefined, response: undefined, rationale: undefined });
  assert.equal(riskBarValue("high"), 80);
  assert.equal(riskBarValue("Medium"), 55);
  assert.equal(riskBarValue("low"), 30);
  assert.equal(riskBarValue(null), 0);
});

test("materiality form <-> payload", () => {
  assert.equal(initialMateriality.benchmark, "profit_before_tax");
  assert.deepEqual(buildMaterialityPayload({ benchmark: "revenue", benchmark_value: "", percentage: "5", performance_percentage: "", trivial_error_percentage: "5" }), {
    benchmark: "revenue",
    benchmark_value: undefined,
    percentage: "5",
    performance_percentage: undefined,
    trivial_error_percentage: "5",
  });
  const form = formStateFromMateriality(initialMateriality, { benchmark: "assets", benchmark_value: "100", percentage: null, performance_percentage: "70", trivial_error_percentage: "4" });
  assert.deepEqual(form, { benchmark: "assets", benchmark_value: "100", percentage: initialMateriality.percentage, performance_percentage: "70", trivial_error_percentage: "4" });
  assert.deepEqual(formStateFromMateriality(initialMateriality, null), initialMateriality);
});

test("materialityAmount formats rupees and falls back to a dash", () => {
  assert.equal(materialityAmount("1250000.00"), "₹12,50,000");
  assert.equal(materialityAmount(null), "—");
  assert.equal(materialityAmount("abc"), "—");
});

test("sampling form <-> payload", () => {
  assert.equal(buildSamplingPayload({ ...initialSampling, population_name: "", population_size: "10" }), null);
  assert.equal(buildSamplingPayload({ ...initialSampling, population_name: "AP", population_size: "" }), null);
  assert.deepEqual(buildSamplingPayload({ ...initialSampling, population_name: " AP ", population_size: "120" }), {
    population_name: "AP",
    population_size: 120,
    method: "random",
    confidence_level: "95",
    tolerable_error: "5",
    expected_error: "0",
  });
  const f = formStateFromSampling(initialSampling, { population_name: "X", population_size: 0, method: "systematic", confidence_level: "90", tolerable_error: "", expected_error: "1" });
  assert.equal(f.population_name, "X");
  assert.equal(f.population_size, "");
  assert.equal(f.method, "systematic");
  assert.equal(f.tolerable_error, initialSampling.tolerable_error);
});

test("task payload", () => {
  const base = { title: " ", description: "", priority: "normal", assigned_to_user_id: "", reviewer_user_id: "", due_date: "", notes: "" };
  assert.equal(buildTaskPayload(base), null);
  assert.deepEqual(buildTaskPayload({ ...base, title: " T ", assigned_to_user_id: "4", due_date: "2026-01-02", description: " d " }), {
    title: "T",
    description: "d",
    priority: "normal",
    assigned_to_user_id: 4,
    reviewer_user_id: undefined,
    due_date: "2026-01-02",
    notes: undefined,
  });
});

test("member helpers", () => {
  assert.equal(memberLabel({ user_id: 3, role: "manager" }), "User #3 (manager)");
  assert.equal(memberPillState("partner"), "ink");
  assert.equal(memberPillState("client"), "low");
  assert.equal(memberPillState("preparer"), "teal");
});

test("findings are banded against planned materiality, else the client threshold", () => {
  const planned = { overall_materiality: "10000.00", performance_materiality: "7500.00", trivial_error: "500.00" };
  assert.equal(materialityBand(10000, planned, "1000"), "Above materiality");
  assert.equal(materialityBand(-8000, planned, "1000"), "Above performance materiality");
  assert.equal(materialityBand(500, planned, "1000"), "Above clearly trivial threshold");
  assert.equal(materialityBand(499, planned, "1000"), "Clearly trivial");
  assert.equal(materialityBand(1000, null, "1000.00"), "Above materiality");
  assert.equal(materialityBand(999, { overall_materiality: null, performance_materiality: null, trivial_error: null }, "1000.00"), "Below materiality");
  assert.equal(materialityBand(999, null, undefined), null);
  // Performance materiality alone: scrutiny applies it, so the band uses it, not the client threshold.
  const performanceOnly = { overall_materiality: null, performance_materiality: "7500.00", trivial_error: null };
  assert.equal(materialityBand(7500, performanceOnly, "100000"), "Above performance materiality");
  assert.equal(materialityBand(7000, performanceOnly, "1000"), "Above clearly trivial threshold");
});

test("the threshold shown is the one scrutiny applies", () => {
  assert.equal(scrutinyMateriality({ overall_materiality: "10000", performance_materiality: "7500", trivial_error: null }, "1000"), "Performance materiality ₹7,500");
  assert.equal(scrutinyMateriality({ overall_materiality: "10000", performance_materiality: null, trivial_error: null }, "1000"), "Overall materiality ₹10,000");
  assert.equal(scrutinyMateriality(null, "1000.00"), "Client materiality ₹1,000");
  assert.equal(scrutinyMateriality(null, null), null);
});

test("planning history labels every recorded action and keeps only planning activity", () => {
  assert.equal(historyLabel("planning.materiality_saved"), "Materiality saved");
  assert.equal(historyLabel("engagement.planning_approved"), "Planning approved");
  assert.equal(historyLabel("engagement.planning_under_review"), "Planning under review");
  assert.equal(historyLabel("engagement.planning_draft"), "Planning returned to draft");
  assert.equal(historyLabel("planning.something_new"), "Planning something new");
  assert.equal(isPlanningActivity("planning.risk_added"), true);
  assert.equal(isPlanningActivity("workpaper.evidence_linked"), false);
});

test("naive activity timestamps are read as UTC", () => {
  assert.equal(utcDate("2026-12-05T10:00:00").toISOString(), "2026-12-05T10:00:00.000Z");
  assert.equal(utcDate("2026-12-05T10:00:00+05:30").toISOString(), "2026-12-05T04:30:00.000Z");
});
