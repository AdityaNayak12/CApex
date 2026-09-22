import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

import {
  engagementUpdatePayload,
  isLatestPlanningRequest,
  nextPlanningActions,
  updateFinding,
} from "./src/audit-api.ts";

test("planning actions expose only allowed next states", () => {
  assert.deepEqual(nextPlanningActions("draft", "preparer"), ["prepared"]);
  assert.deepEqual(nextPlanningActions("under_review", "partner"), ["approved", "draft"]);
});

test("stale planning responses cannot win the request race", () => {
  assert.equal(isLatestPlanningRequest(4, 4), true);
  assert.equal(isLatestPlanningRequest(3, 4), false);
});

test("cleared engagement dates are sent as explicit nulls", () => {
  assert.deepEqual(
    engagementUpdatePayload({ name: "FY25 audit", period_start: "", period_end: "" }),
    { name: "FY25 audit", period_start: null, period_end: null },
  );
});

test("forensic exception review uses the engagement findings endpoint", async () => {
  const appSource = readFileSync(new URL("./src/App.tsx", import.meta.url), "utf8");
  assert.match(appSource, /selectedException\?\.rule_name\.startsWith\("FOR-"\)/);
  assert.match(appSource, /updateFinding\(BASE_URL, authFetch, matchingEngagement\.id, exceptionId/);
  assert.match(appSource, /BASE_URL \+ "\/entities\/" \+ selectedEntityId \+ "\/exceptions\/"/);

  let request;
  const authFetch = async (url, options) => {
    request = { url, options };
    return new Response(JSON.stringify({ id: 4 }), { status: 200, headers: { "Content-Type": "application/json" } });
  };
  await updateFinding("https://api.example", authFetch, 11, 4, { status: "investigating", auditor_notes: "Reviewed" });
  assert.equal(request.url, "https://api.example/engagements/11/findings/4");
  assert.equal(request.options.method, "PATCH");
  assert.deepEqual(JSON.parse(request.options.body), { status: "investigating", auditor_notes: "Reviewed" });
});
