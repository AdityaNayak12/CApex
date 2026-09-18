import test from "node:test";
import assert from "node:assert/strict";

import { nextEvidenceRequestActions } from "./src/audit-api.ts";

test("evidence requests expose the supported review path", () => {
  assert.deepEqual(nextEvidenceRequestActions("requested"), ["uploaded"]);
  assert.deepEqual(nextEvidenceRequestActions("uploaded"), ["under_review", "rejected"]);
  assert.deepEqual(nextEvidenceRequestActions("rejected"), ["resubmitted"]);
  assert.deepEqual(nextEvidenceRequestActions("accepted"), []);
});
