import assert from "node:assert/strict";
import test from "node:test";
import {
  CONTROL_TEST_RESULTS,
  DEFICIENCY_STATUSES,
  buildControlPayload,
  buildControlTestPayload,
  buildDeficiencyPayload,
  controlCounts,
  deficiencyActionsFor,
} from "./src/lib/live/controls.ts";

test("control vocabularies mirror backend/app/audit/controls.py", () => {
  assert.deepEqual(CONTROL_TEST_RESULTS, ["not_started", "passed", "failed", "inconclusive"]);
  assert.deepEqual(DEFICIENCY_STATUSES, ["open", "remediated", "accepted", "closed"]);
});

test("buildControlPayload trims, drops blanks and needs code and title", () => {
  const blank = { code: "", title: "", description: "", risk: "", assertion: "", frequency: "" };
  assert.deepEqual(buildControlPayload({ ...blank, code: " P2P-01 ", title: " Three-way match ", frequency: " monthly " }), { code: "P2P-01", title: "Three-way match", frequency: "monthly" });
  assert.equal(buildControlPayload({ ...blank, code: "X" }), null);
  assert.equal(buildControlPayload({ ...blank, title: "X" }), null);
});

test("buildControlTestPayload parses sample size and rejects bad input", () => {
  assert.deepEqual(buildControlTestPayload({ procedure: " Inspect 25 POs ", result: "passed", sampleSize: "25", notes: "" }), { procedure: "Inspect 25 POs", result: "passed", sample_size: 25 });
  assert.deepEqual(buildControlTestPayload({ procedure: "Walkthrough", result: "not_started", sampleSize: " ", notes: " ok " }), { procedure: "Walkthrough", result: "not_started", notes: "ok" });
  assert.equal(buildControlTestPayload({ procedure: "", result: "passed", sampleSize: "", notes: "" }), null);
  assert.equal(buildControlTestPayload({ procedure: "X", result: "passed", sampleSize: "-1", notes: "" }), null);
  assert.equal(buildControlTestPayload({ procedure: "X", result: "maybe", sampleSize: "", notes: "" }), null);
});

test("buildDeficiencyPayload keeps the ISO due date and needs a title", () => {
  const form = { title: " No approval ", severity: "high", description: "", remediationPlan: " Add sign-off ", dueDate: "2026-06-30" };
  assert.deepEqual(buildDeficiencyPayload(form), { title: "No approval", severity: "high", remediation_plan: "Add sign-off", due_date: "2026-06-30" });
  assert.equal(buildDeficiencyPayload({ ...form, title: " " }), null);
  assert.equal(buildDeficiencyPayload({ ...form, dueDate: "30 Jun 2026" }), null);
});

test("deficiency status actions follow canWriteAudit", () => {
  assert.deepEqual(deficiencyActionsFor("open", "preparer"), ["remediated", "accepted", "closed"]);
  assert.deepEqual(deficiencyActionsFor("closed", "partner"), ["open", "remediated", "accepted"]);
  assert.deepEqual(deficiencyActionsFor("open", "client"), []);
  assert.deepEqual(deficiencyActionsFor("open", null), []);
});

test("controlCounts summarises questionnaires", () => {
  const control = (status, tests, deficiencies) => ({ status, tests, deficiencies });
  const counts = controlCounts([
    { controls: [control("effective", [{}], []), control("deficient", [{}], [{ status: "open" }, { status: "closed" }])] },
    { controls: [control("not_tested", [], [])] },
  ]);
  assert.deepEqual(counts, { controls: 3, tested: 2, deficient: 1, openDeficiencies: 1 });
});
