import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

test("the financials page offers the suggested constitution only while it is unset, and the user confirms it", () => {
  const source = readFileSync(new URL("./src/pages/financials.tsx", import.meta.url), "utf8");
  assert.match(source, /getConstitutionSuggestion/);
  assert.match(source, /suggestion && !constitution/);
  assert.match(source, /onClick=\{\(\) => setConstitution\(suggestion\.constitution\)\}/);
});
