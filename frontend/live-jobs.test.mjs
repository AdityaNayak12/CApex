import assert from "node:assert/strict";
import test from "node:test";
import { settleJob, waitForJob } from "./src/lib/live/jobs.ts";

const json = (body, status = 200) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
const job = (status, extra = {}) => ({ job_id: "j1", status, result: null, error: null, ...extra });

function scripted(bodies) {
  const calls = [];
  const fetchPath = async (path) => {
    calls.push(path);
    return bodies.shift();
  };
  return { fetchPath, calls };
}

function fakeClock() {
  let t = 0;
  const slept = [];
  return { now: () => t, sleep: async (ms) => { slept.push(ms); t += ms; }, slept };
}

test("waitForJob polls with doubling, capped delays until the job finishes", async () => {
  const { fetchPath, calls } = scripted([json(job("queued")), json(job("running")), json(job("running")), json(job("running")), json(job("succeeded", { result: { ok: 1 } }))]);
  const clock = fakeClock();
  const done = await waitForJob(fetchPath, "/jobs/j1", { ...clock, initialDelayMs: 100, maxDelayMs: 300 });
  assert.equal(done.status, "succeeded");
  assert.deepEqual(done.result, { ok: 1 });
  assert.deepEqual(clock.slept, [100, 200, 300, 300]);
  assert.deepEqual(calls, Array(5).fill("/jobs/j1"));
});

test("waitForJob returns a failed job rather than throwing", async () => {
  const { fetchPath } = scripted([json(job("failed", { error: { status_code: 409, detail: "Locked" } }))]);
  const done = await waitForJob(fetchPath, "/jobs/j1", fakeClock());
  assert.equal(done.status, "failed");
});

test("waitForJob gives up after the timeout", async () => {
  const forever = { fetchPath: async () => json(job("running")) };
  await assert.rejects(waitForJob(forever.fetchPath, "/jobs/j1", { ...fakeClock(), initialDelayMs: 1000, timeoutMs: 5000 }), /still processing/);
});

test("waitForJob defaults to a 35 minute timeout, longer than the 30 minute job timeout", async () => {
  const clock = fakeClock();
  const forever = { fetchPath: async () => json(job("running")) };
  await assert.rejects(waitForJob(forever.fetchPath, "/jobs/j1", { ...clock, initialDelayMs: 60_000, maxDelayMs: 60_000 }), /still processing/);
  assert.equal(clock.now(), 35 * 60_000);
});

test("waitForJob retries three failed polls in a row, then throws on the fourth", async () => {
  const outage = () => json({ detail: "Bad gateway" }, 502);
  const recovers = scripted([outage(), outage(), Promise.reject(new TypeError("Failed to fetch")), json(job("succeeded"))]);
  const clock = fakeClock();
  const done = await waitForJob(recovers.fetchPath, "/jobs/j1", { ...clock, initialDelayMs: 100 });
  assert.equal(done.status, "succeeded");
  assert.deepEqual(clock.slept, [100, 200, 400]);

  const down = scripted([outage(), outage(), outage(), json({ detail: "Job not found." }, 404)]);
  await assert.rejects(waitForJob(down.fetchPath, "/jobs/j1", fakeClock()), /HTTP 404/);
  assert.equal(down.calls.length, 4);
});

test("a successful poll resets the failure count", async () => {
  const bad = () => json({}, 503);
  const { fetchPath } = scripted([bad(), bad(), bad(), json(job("running")), bad(), bad(), bad(), json(job("succeeded"))]);
  assert.equal((await waitForJob(fetchPath, "/jobs/j1", fakeClock())).status, "succeeded");
});

test("settleJob passes an inline response through untouched", async () => {
  const inline = json({ message: "Ingestion successful" });
  let queued = false;
  const out = await settleJob(async () => assert.fail("must not poll"), inline, () => { queued = true; });
  assert.equal(out, inline);
  assert.equal(queued, false);
});

test("settleJob turns a succeeded 202 into the 200 body the inline route returns", async () => {
  const { fetchPath, calls } = scripted([json(job("running")), json(job("succeeded", { result: { message: "XLSX ingestion successful", readiness: "READY" } }))]);
  let queued = false;
  const out = await settleJob(fetchPath, json({ job_id: "j1", status: "queued", status_url: "/jobs/j1" }, 202), () => { queued = true; }, fakeClock());
  assert.equal(queued, true);
  assert.equal(out.status, 200);
  assert.deepEqual(await out.json(), { message: "XLSX ingestion successful", readiness: "READY" });
  assert.deepEqual(calls, ["/jobs/j1", "/jobs/j1"]);
});

test("settleJob turns a failed 202 into the inline error status and detail", async () => {
  const detail = { message: "Engagement is locked", readiness: "READY" };
  const { fetchPath } = scripted([json(job("failed", { error: { status_code: 409, detail } }))]);
  const out = await settleJob(fetchPath, json({ job_id: "j1", status: "queued", status_url: "/jobs/j1" }, 202), undefined, fakeClock());
  assert.equal(out.ok, false);
  assert.equal(out.status, 409);
  assert.deepEqual(await out.json(), { detail });
});
