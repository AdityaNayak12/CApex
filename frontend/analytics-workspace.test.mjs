import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

test("global account mappings are read-only in the engagement workspace", () => {
  const source = readFileSync(new URL("./src/components/AnalyticsWorkspace.tsx", import.meta.url), "utf8");
  assert.match(source, /mapping\.engagement_id === null/);
  assert.match(source, /Global · read-only/);
  assert.match(source, /!isGlobal && canWrite && mapping\.review_state/);
});
