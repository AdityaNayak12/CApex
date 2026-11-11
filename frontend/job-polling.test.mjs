import test from "node:test";
import assert from "node:assert/strict";

import { waitForJob } from "./src/audit-api.ts";

const jsonResponse = (body, status = 200) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
const job = (over) => ({ id: 7, kind: "scrutiny_run", status: "queued", result: null, error: null, created_at: "2026-11-11T00:00:00", started_at: null, finished_at: null, ...over });

test("waitForJob polls GET /jobs/{id} until the job succeeds and returns its result", async () => {
  const urls = [];
  const replies = [job({ status: "running" }), job({ status: "succeeded", result: { status: "success", exceptions_count: 3, scrutiny_run_id: 9 } })];
  const authFetch = async (url) => {
    urls.push(url);
    return jsonResponse(replies.shift());
  };
  const result = await waitForJob("https://api.example/", authFetch, 7);
  assert.deepEqual(result, { status: "success", exceptions_count: 3, scrutiny_run_id: 9 });
  assert.deepEqual(urls, ["https://api.example/jobs/7", "https://api.example/jobs/7"]);
});

test("waitForJob rejects with the job's error, structured or plain", async () => {
  await assert.rejects(
    waitForJob("https://api.example", async () => jsonResponse(job({ status: "failed", error: "This period has no active import batch." })), 7),
    { message: "This period has no active import batch." },
  );
  await assert.rejects(
    waitForJob("https://api.example", async () => jsonResponse(job({ status: "failed", error: { message: "Dataset is not ready for scrutiny.", readiness: "PARTIAL" } })), 7),
    { message: "Dataset is not ready for scrutiny. Readiness: PARTIAL" },
  );
});

test("waitForJob stops polling when the signal aborts", async () => {
  let calls = 0;
  const controller = new AbortController();
  const authFetch = async () => {
    calls += 1;
    setTimeout(() => controller.abort(), 10);
    return jsonResponse(job({ status: "running" }));
  };
  await assert.rejects(waitForJob("https://api.example", authFetch, 7, controller.signal), { name: "AbortError" });
  assert.equal(calls, 1);
  await assert.rejects(waitForJob("https://api.example", authFetch, 7, controller.signal), { name: "AbortError" });
  assert.equal(calls, 1);
});
