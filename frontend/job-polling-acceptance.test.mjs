import test from "node:test";
import assert from "node:assert/strict";

import { runScrutiny, waitForJob } from "./src/audit-api.ts";

const jsonResponse = (body, status = 200) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
const job = (over) => ({ id: 7, kind: "scrutiny_run", status: "queued", result: null, error: null, created_at: "2026-11-11T00:00:00", started_at: null, finished_at: null, ...over });

test("waitForJob waits about a second between polls", async () => {
  const stamps = [];
  const replies = [job({ status: "running" }), job({ status: "succeeded", result: { ok: true } })];
  const authFetch = async () => {
    stamps.push(Date.now());
    return jsonResponse(replies.shift());
  };
  await waitForJob("https://api.example", authFetch, 7);
  assert.equal(stamps.length, 2);
  const gap = stamps[1] - stamps[0];
  assert.ok(gap >= 950 && gap < 2500, `expected about 1000 ms between polls, saw ${gap} ms`);
});

test("the abort signal is handed to authFetch so an in-flight poll can be cancelled", async () => {
  const controller = new AbortController();
  let seen = null;
  let calls = 0;
  const authFetch = (_url, options) => {
    calls += 1;
    seen = options?.signal ?? null;
    return new Promise((_resolve, reject) => {
      options.signal.addEventListener("abort", () => reject(options.signal.reason), { once: true });
      setTimeout(() => controller.abort(), 10);
    });
  };
  await assert.rejects(waitForJob("https://api.example", authFetch, 7, controller.signal), { name: "AbortError" });
  assert.equal(seen, controller.signal);
  assert.equal(calls, 1);
});

test("an already aborted signal makes no request", async () => {
  const controller = new AbortController();
  controller.abort();
  let calls = 0;
  const authFetch = async () => {
    calls += 1;
    return jsonResponse(job({ status: "succeeded", result: {} }));
  };
  await assert.rejects(waitForJob("https://api.example", authFetch, 7, controller.signal), { name: "AbortError" });
  assert.equal(calls, 0);
});

test("a 404 from GET /jobs rejects with the server detail", async () => {
  await assert.rejects(
    waitForJob("https://api.example", async () => jsonResponse({ detail: "Job not found" }, 404), 7),
    { message: "Job not found" },
  );
});

test("runScrutiny POSTs the scrutiny-run route and its job id feeds waitForJob", async () => {
  const requests = [];
  const authFetch = async (url, options) => {
    requests.push({ url, method: options?.method ?? "GET" });
    if (options?.method === "POST") return jsonResponse(job({ id: 12, status: "queued" }), 202);
    return jsonResponse(job({ id: 12, status: "succeeded", result: { status: "success", exceptions_count: 0, scrutiny_run_id: 4 } }));
  };
  const res = await runScrutiny("https://api.example", authFetch, 3, "2025-04-01", "2026-03-31", 9);
  assert.equal(res.status, 202);
  const queued = await res.json();
  assert.deepEqual(requests, [{
    url: "https://api.example/entities/3/scrutiny-run?period_start=2025-04-01&period_end=2026-03-31&engagement_id=9",
    method: "POST",
  }]);
  const result = await waitForJob("https://api.example", authFetch, queued.id);
  assert.deepEqual(result, { status: "success", exceptions_count: 0, scrutiny_run_id: 4 });
  assert.equal(requests.at(-1).url, "https://api.example/jobs/12");
});

test("a failed job with no error still reports the failure without a made-up HTTP status", async () => {
  await assert.rejects(
    waitForJob("https://api.example", async () => jsonResponse(job({ status: "failed", error: null })), 7),
    (err) => {
      assert.match(err.message, /Job 7 failed/);
      assert.doesNotMatch(err.message, /HTTP 200/);
      return true;
    },
  );
});

test("an unreadable error object or array names the job and gives no HTTP status", async () => {
  for (const error of [{ code: 7 }, [{ loc: [] }], [], 42, true]) {
    await assert.rejects(
      waitForJob("https://api.example", async () => jsonResponse(job({ status: "failed", error })), 7),
      (err) => {
        assert.equal(err.message, "Job 7 failed", `error ${JSON.stringify(error)}`);
        return true;
      },
    );
  }
});

test("an empty string error still names the job", async () => {
  await assert.rejects(
    waitForJob("https://api.example", async () => jsonResponse(job({ status: "failed", error: "" })), 7),
    (err) => {
      assert.notEqual(err.message.trim(), "");
      assert.match(err.message, /Job 7 failed/);
      return true;
    },
  );
});

test("a string error and a {message} error still render as before", async () => {
  await assert.rejects(
    waitForJob("https://api.example", async () => jsonResponse(job({ status: "failed", error: "Dataset is locked." })), 7),
    { message: "Dataset is locked." },
  );
  await assert.rejects(
    waitForJob("https://api.example", async () => jsonResponse(job({ status: "failed", error: { message: "Blocked." } })), 7),
    { message: "Blocked." },
  );
});
