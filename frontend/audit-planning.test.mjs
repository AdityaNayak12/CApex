import test from "node:test";
import assert from "node:assert/strict";

import { nextPlanningActions } from "./src/audit-api.ts";

test("planning actions expose only allowed next states", () => {
  assert.deepEqual(nextPlanningActions("draft", "preparer"), ["prepared"]);
  assert.deepEqual(nextPlanningActions("under_review", "partner"), ["approved", "draft"]);
});
