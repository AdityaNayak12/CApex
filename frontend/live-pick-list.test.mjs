import assert from "node:assert/strict";
import test from "node:test";
import { pickList } from "./src/lib/live/pick-list.ts";

test("every choice can be found by its own label, even when two share one", () => {
  const list = pickList("x", [{ key: "ledger:1", label: "Rent" }, { key: "code:A", label: "Head: Others" }, { key: "code:B", label: "Head: Others" }]);
  assert.deepEqual([...list.keys], [["Rent", "ledger:1"], ["Head: Others", "code:A"], ["Head: Others (code:B)", "code:B"]]);
  for (const [key, label] of list.labels) assert.equal(list.keys.get(label), key);
});
