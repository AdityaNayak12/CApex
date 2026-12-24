import { test } from "node:test";
import assert from "node:assert/strict";
import { nextStep, setupSteps } from "./src/lib/live/getting-started.ts";

const FY = { period_start: "2025-04-01", period_end: "2026-03-31" };
const LAST_FY = { period_start: "2024-04-01", period_end: "2025-03-31" };
const staff = (n) => Array.from({ length: n }, () => ({ role: "preparer", is_active: true }));
const empty = { isAdmin: true, engagement: null, team: staff(1), materiality: undefined, periods: [], activePeriod: null, readiness: null, findings: null, requests: null };
const started = { ...empty, engagement: FY, materiality: null, findings: [], requests: [] };
const complete = {
  ...started,
  team: staff(2),
  materiality: { overall_materiality: "500000" },
  periods: [FY],
  activePeriod: FY,
  readiness: "READY",
  findings: [{}],
  requests: [{ source: "Standard", status: "requested", published_at: "2026-05-01" }],
};
const done = (data) => setupSteps(data).filter((s) => s.done).map((s) => s.id);
const step = (data, id) => setupSteps(data).find((s) => s.id === id);

test("an empty workspace starts at adding a client", () => {
  assert.deepEqual(done(empty), []);
  assert.equal(nextStep(setupSteps(empty)).id, "client");
  assert.equal(setupSteps(empty).some((s) => s.done === null), false);
  assert.ok(step(empty, "import").lock);
});

test("a part-done engagement points at the first open step", () => {
  const data = { ...started, team: staff(3), materiality: { overall_materiality: "500000" } };
  assert.deepEqual(done(data), ["client", "team", "materiality"]);
  assert.equal(nextStep(setupSteps(data)).id, "import");
  assert.equal(step(data, "import").lock, null);
  assert.equal(step(data, "ready").lock, "Opens after the books are imported");
  assert.equal(step(data, "client").fact, "FY 2025-26");
});

test("a complete engagement has every step done", () => {
  assert.equal(done(complete).length, 7);
  assert.equal(nextStep(setupSteps(complete)), null);
  assert.equal(setupSteps(complete).some((s) => s.lock), false);
});

test("only an admin gets the team step, and clients or inactive users do not count", () => {
  assert.equal(step({ ...complete, isAdmin: false }, "team"), undefined);
  assert.equal(setupSteps({ ...complete, isAdmin: false }).length, 6);
  const team = [{ role: "admin", is_active: true }, { role: "client", is_active: true }, { role: "manager", is_active: false }];
  assert.equal(step({ ...complete, team }, "team").done, false);
});

test("a figure that did not load is neither done nor next", () => {
  const data = { ...started, team: null, materiality: undefined, periods: null, findings: null, requests: null };
  assert.deepEqual(done(data), ["client"]);
  assert.equal(nextStep(setupSteps(data)), null);
});

test("books from another year do not tick this engagement's import", () => {
  const data = { ...started, periods: [LAST_FY], activePeriod: LAST_FY, readiness: "READY" };
  assert.equal(step(data, "import").done, false);
  assert.equal(step(data, "ready").done, false);
  assert.equal(step({ ...data, periods: [FY, LAST_FY] }, "ready").done, null);
});

test("an incomplete dataset keeps scrutiny locked; warnings do not", () => {
  const data = { ...complete, findings: [], requests: [], readiness: "PARTIAL" };
  assert.equal(step(data, "ready").done, false);
  assert.equal(step(data, "scrutiny").lock, "Opens when the data is ready");
  assert.equal(step({ ...data, readiness: "READY_WITH_WARNINGS" }, "scrutiny").lock, null);
});

test("clean books count as run once the standard list exists; a draft is not yet asked", () => {
  const data = { ...complete, findings: [], requests: [{ source: "Standard", status: "requested", published_at: null }] };
  assert.equal(step(data, "scrutiny").done, true);
  assert.equal(step(data, "documents").done, false);
  assert.equal(step({ ...data, requests: [{ source: "Standard", status: "not_applicable", published_at: null }] }, "documents").done, false);
});
