import assert from "node:assert/strict";
import test from "node:test";
import { createEntity, listEntities, updateEntity } from "./src/audit-api.ts";

const entity = { id: 7, name: "Acme", financial_year_start: "2025-04-01", financial_year_end: "2026-03-31", materiality_threshold: 1000, rule_pack: null };
const ok = (body) => async () => new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });

test("entities are returned exactly as the API sent them, with no invented upload or scrutiny state", async () => {
  assert.deepEqual(await listEntities("http://api.test", ok([entity])), [entity]);
  assert.deepEqual(await createEntity("http://api.test", ok(entity), { name: "Acme", materiality_threshold: 1000 }), entity);
  assert.deepEqual(await updateEntity("http://api.test", ok(entity), 7, { name: "Acme" }), entity);
  for (const row of await listEntities("http://api.test", ok([entity]))) {
    assert.equal("has_uploaded" in row, false);
    assert.equal("scrutinized" in row, false);
  }
});
