import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

test("global account mappings are read-only in the engagement workspace", () => {
  const source = readFileSync(new URL("./src/pages/analytics.tsx", import.meta.url), "utf8");
  assert.match(source, /mapping\.engagement_id === null/);
  assert.match(source, /Global · read-only/);
  assert.match(source, /!isGlobal && canWrite && mapping\.review_state/);
});

test("suggested heads are mapped on opening the page, for a writer on an open engagement, with no accept button", () => {
  const source = readFileSync(new URL("./src/pages/analytics.tsx", import.meta.url), "utf8");
  assert.match(source, /canMap = canWrite && activeEngagement\?\.status !== "locked"/);
  assert.match(source, /if \(canMap && [^\n]*hasOpenSuggestions/);
  assert.match(source, /acceptFsSuggestions\(BASE_URL, authFetch, engagementId\)/);
  assert.doesNotMatch(source, /Accept/);
});
