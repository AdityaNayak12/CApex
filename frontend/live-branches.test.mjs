import assert from "node:assert/strict";
import test from "node:test";
import { branchEngagementId, branchesOf, orderEngagements } from "./src/lib/live/session.ts";

const entities = [
  { id: 1, name: "Group", parent_entity_id: null },
  { id: 2, name: "Head office", parent_entity_id: 1 },
  { id: 3, name: "Pune", parent_entity_id: 1 },
  { id: 4, name: "Solo", parent_entity_id: null },
];
const fy = (id, entity_id, year = 2025) => ({ id, entity_id, period_start: `${year}-04-01`, period_end: `${year + 1}-03-31` });

test("branches are listed under their group's engagement for the same period", () => {
  const order = orderEngagements([fy(10, 3), fy(11, 4), fy(12, 1), fy(13, 2), fy(14, 3, 2024)], entities);
  assert.deepEqual(order.map((r) => [r.engagement.id, r.depth]), [[11, 0], [12, 0], [10, 1], [13, 1], [14, 0]]);
});

test("branch helpers find children and the matching branch engagement", () => {
  assert.deepEqual(branchesOf(entities, 1).map((e) => e.id), [2, 3]);
  assert.deepEqual(branchesOf(entities, null), []);
  assert.equal(branchEngagementId([fy(10, 3), fy(14, 3, 2024)], 3, fy(12, 1)), 10);
  assert.equal(branchEngagementId([fy(14, 3, 2024)], 3, fy(12, 1)), null);
});
