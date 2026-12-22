import assert from "node:assert/strict";
import test from "node:test";
import { columnLetter, columnRoles, toDraft, toMapping } from "./src/lib/live/trial-balance.ts";

const mapping = { header_row: 2, name: 0, code: null, groups: [1, 2], opening: {}, closing: { dr: 3, cr: 4 }, movement: { dr: 5, cr: 6 } };

test("a detected mapping survives the form unchanged", () => {
  assert.deepEqual(toMapping(toDraft(mapping)), mapping);
});

test("nothing is sent until the ledger and closing columns are chosen", () => {
  const draft = toDraft(null);
  assert.equal(toMapping(draft), null);
  assert.equal(toMapping({ ...draft, name: 0 }), null);
  assert.deepEqual(toMapping({ ...draft, name: 0, closing: { ...draft.closing, net: 2 } })?.closing, { net: 2 });
  assert.equal(toMapping({ ...toDraft(mapping), opening: { layout: "split", net: null, dr: 7, cr: null } }), null);
  assert.equal(toMapping({ ...toDraft(mapping), movement: { layout: "split", net: null, dr: 5, cr: null } }), null);
});

test("columns are lettered as in Excel and named by role", () => {
  assert.deepEqual([0, 25, 26, 701, 702].map(columnLetter), ["A", "Z", "AA", "ZZ", "AAA"]);
  assert.deepEqual([...columnRoles(toDraft(mapping))], [[0, "Ledger"], [1, "Group"], [2, "Group"], [3, "Closing Dr"], [4, "Closing Cr"], [5, "During the year Dr"], [6, "During the year Cr"]]);
});
