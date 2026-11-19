import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

test("global account mappings are read-only in the engagement workspace", () => {
  const source = readFileSync(new URL("./src/pages/analytics.tsx", import.meta.url), "utf8");
  assert.match(source, /mapping\.engagement_id === null/);
  assert.match(source, /Global · read-only/);
  assert.match(source, /!isGlobal && canWrite && mapping\.review_state/);
});

test("mapping exceptions offer the engine's suggestions, gated on write access", () => {
  const source = readFileSync(new URL("./src/pages/analytics.tsx", import.meta.url), "utf8");
  assert.match(source, /getFsMapping/);
  assert.match(source, /acceptFsSuggestions\(BASE_URL, authFetch, engagementId, \["carry_forward", "reserved_group"\]\)/);
  assert.match(source, /canWrite && bulkReady > 0/);
  assert.match(source, /Suggested:/);
});
