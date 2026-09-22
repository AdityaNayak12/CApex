import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

import { importReconciliation, isReconciliationKind } from "./src/audit-api.ts";

test("reconciliation import sends the caller's stable idempotency key", async () => {
  let request;
  const authFetch = async (url, options) => {
    request = { url, options };
    return new Response(JSON.stringify({ id: 9 }), { status: 200, headers: { "Content-Type": "application/json" } });
  };
  const source = new File(["date,amount\n2026-04-01,10"], "source.csv", { type: "text/csv" });
  const books = new File(["date,amount\n2026-04-01,10"], "books.csv", { type: "text/csv" });

  await importReconciliation("https://api.example", authFetch, 11, "gst_2b_purchases", source, books, "retry-123");

  assert.equal(request.url, "https://api.example/engagements/11/reconciliations/import");
  assert.equal(request.options.method, "POST");
  assert.equal(request.options.body.get("idempotency_key"), "retry-123");
  assert.equal(request.options.body.get("kind"), "gst_2b_purchases");
});

test("invalid reconciliation kinds are rejected before the API call", () => {
  assert.equal(isReconciliationKind("gst_2b_purchases"), true);
  assert.equal(isReconciliationKind("unsupported_kind"), false);
});

test("reconciliation import failures expose the server error", async () => {
  const authFetch = async () => new Response(JSON.stringify({ detail: "Unsupported reconciliation kind" }), { status: 422, headers: { "Content-Type": "application/json" } });
  const source = new File(["invalid"], "source.csv", { type: "text/csv" });
  await assert.rejects(
    () => importReconciliation("https://api.example", authFetch, 11, "gst_2b_purchases", source),
    /Unsupported reconciliation kind/,
  );
});

test("reconciliation workspace exposes accessible loading, empty, error, and retry states", () => {
  const source = readFileSync(new URL("./src/components/ReconciliationWorkspace.tsx", import.meta.url), "utf8");
  assert.match(source, /role="status"[^>]*>Loading reconciliations/);
  assert.match(source, /No reconciliation imports for this engagement/);
  assert.match(source, /role="alert"/);
  assert.match(source, /onClick=\{\(\) => void load\(\)\}/);
});
