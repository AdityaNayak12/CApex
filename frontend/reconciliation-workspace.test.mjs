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

test("reconciliations page exposes loading and empty states", () => {
  const source = readFileSync(new URL("./src/pages/reconciliations.tsx", import.meta.url), "utf8");
  assert.match(source, /Loading reconciliations/);
  assert.match(source, /No reconciliation imports for this engagement/);
});

test("bank reconciliation import sends the bank adapter, date window and ledger", async () => {
  let body;
  const authFetch = async (_url, options) => {
    body = options.body;
    return new Response(JSON.stringify({ id: 9 }), { status: 200, headers: { "Content-Type": "application/json" } });
  };
  const statement = new File(["Date,Narration,Withdrawal Amt.,Deposit Amt.,Closing Balance"], "statement.csv", { type: "text/csv" });
  await importReconciliation("https://api.example", authFetch, 11, "bank", statement, null, "k", 42);
  assert.equal(body.get("adapter"), "bank_statement");
  assert.equal(body.get("date_tolerance_days"), "3");
  assert.equal(body.get("book_ledger_id"), "42");
  assert.equal(body.get("book_file"), null);
  assert.equal(isReconciliationKind("bank"), true);
});
