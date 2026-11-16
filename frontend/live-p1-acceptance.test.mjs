// Acceptance tests for the P1 spec items H2 (rule_pack in setup), H3 (Controls page helpers, review payload),
// H5 (clients never request /entities), H10 (job polling). Written from the criteria, not the implementation.
import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import test from "node:test";
import { CONTROL_TEST_RESULTS, DEFICIENCY_STATUSES, buildControlPayload, buildControlTestPayload, buildDeficiencyPayload, controlCounts, deficiencyActionsFor } from "./src/lib/live/controls.ts";
import { buildReviewPointPayload } from "./src/lib/live/review.ts";
import { canLoadEntities } from "./src/lib/live/session.ts";
import { buildEntityPayload, RULE_PACKS, rulePackError } from "./src/lib/live/setup.ts";
import { settleJob, waitForJob } from "./src/lib/live/jobs.ts";

const read = (relative) => readFileSync(new URL(relative, import.meta.url), "utf8");
const json = (body, status = 200) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
const job = (status, extra = {}) => ({ job_id: "j1", status, result: null, error: null, ...extra });

// --- H2: setup sends rule_pack; the options mirror the backend packs ---

test("RULE_PACKS mirror the backend pack files: same ids, same sector restriction", () => {
  const dir = new URL("../backend/app/rules/packs/", import.meta.url);
  const packs = Object.fromEntries(
    readdirSync(dir).filter((f) => f.endsWith(".json")).map((f) => {
      const data = JSON.parse(readFileSync(new URL(f, dir), "utf8"));
      return [data.pack, data];
    }),
  );
  assert.ok(Object.keys(packs).length >= 3, "backend packs were not found");
  assert.deepEqual(RULE_PACKS.map((p) => p.id).filter(Boolean).sort(), Object.keys(packs).sort());
  for (const option of RULE_PACKS.filter((p) => p.id)) {
    assert.deepEqual([...(option.sectors ?? [])], packs[option.id].sectors ?? [], option.id);
  }
});

test("rulePackError: sector-neutral packs fit any sector, manufacturing needs manufacturing", () => {
  assert.equal(rulePackError("forensic_v1", "Manufacturing"), null);
  assert.equal(rulePackError("compliance_v1", ""), null);
  assert.equal(rulePackError("manufacturing_v1", "  Manufacturing  "), null);
  assert.match(rulePackError("manufacturing_v1", "Trading"), /manufacturing/);
  assert.equal(rulePackError("", ""), null);
  assert.equal(rulePackError("nope_v9", "manufacturing"), "Unknown rule pack.");
});

test("buildEntityPayload sends rule_pack only when one is chosen, and refuses an invalid pair", () => {
  const base = { name: "Acme", materiality: "100", gstin: "", sector: " Manufacturing " };
  assert.deepEqual(buildEntityPayload({ ...base, rulePack: "manufacturing_v1" }), { name: "Acme", materiality_threshold: 100, sector: "manufacturing", rule_pack: "manufacturing_v1" });
  assert.equal("rule_pack" in buildEntityPayload({ ...base, rulePack: "" }), false);
  assert.equal("rule_pack" in buildEntityPayload({ name: "Acme", materiality: "100", gstin: "", sector: "" }), false, "callers that omit rulePack send nothing");
  assert.equal(buildEntityPayload({ ...base, sector: "trading", rulePack: "manufacturing_v1" }), null);
  assert.equal(buildEntityPayload({ ...base, sector: "", rulePack: "manufacturing_v1" }), null);
  assert.equal(buildEntityPayload({ ...base, rulePack: "bogus" }), null);
});

// --- H3: Controls page helpers ---

test("control vocabularies equal the backend constants", () => {
  const source = read("../backend/app/audit/controls.py");
  const tuple = (name) => {
    const match = new RegExp(`${name}\\s*=\\s*\\(([^)]*)\\)`).exec(source);
    assert.ok(match, `${name} not found in backend`);
    return [...match[1].matchAll(/"([^"]+)"/g)].map((m) => m[1]);
  };
  assert.deepEqual([...CONTROL_TEST_RESULTS], tuple("CONTROL_TEST_RESULTS"));
  assert.deepEqual([...DEFICIENCY_STATUSES], tuple("CONTROL_DEFICIENCY_STATUSES"));
});

test("buildControlPayload leaves out blank optional fields rather than sending empty strings", () => {
  const blanks = { code: " C-1 ", title: "Title", description: "   ", risk: "", assertion: "  ", frequency: "" };
  assert.deepEqual(Object.keys(buildControlPayload(blanks)).sort(), ["code", "title"]);
  assert.equal(buildControlPayload({ ...blanks, code: "   " }), null);
  assert.equal(buildControlPayload({ ...blanks, title: "   " }), null);
});

test("buildControlTestPayload accepts digits only and needs a procedure and a known result", () => {
  const form = { procedure: "Inspect", result: "passed", sampleSize: " 12 ", notes: "" };
  assert.equal(buildControlTestPayload(form).sample_size, 12);
  assert.equal(buildControlTestPayload({ ...form, sampleSize: "1.5" }), null);
  assert.equal(buildControlTestPayload({ ...form, sampleSize: "+5" }), null);
  assert.equal(buildControlTestPayload({ ...form, sampleSize: "12a" }), null);
  assert.equal(buildControlTestPayload({ ...form, procedure: "   " }), null);
  assert.equal(buildControlTestPayload({ ...form, result: "" }), null);
  assert.equal("sample_size" in buildControlTestPayload({ ...form, sampleSize: "" }), false);
});

test("buildDeficiencyPayload needs a title and a severity; blank optionals are omitted", () => {
  const form = { title: "Gap", severity: "high", description: " ", remediationPlan: "", dueDate: "" };
  assert.deepEqual(buildDeficiencyPayload(form), { title: "Gap", severity: "high" });
  assert.equal(buildDeficiencyPayload({ ...form, severity: "   " }), null);
  assert.equal(buildDeficiencyPayload({ ...form, title: "" }), null);
  assert.equal(buildDeficiencyPayload({ ...form, dueDate: "2026-6-30" }), null);
});

test("deficiencyActionsFor offers every other status to operational roles and nothing to the rest", () => {
  for (const role of ["admin", "partner", "manager", "preparer"]) {
    for (const status of DEFICIENCY_STATUSES) {
      assert.deepEqual(deficiencyActionsFor(status, role), DEFICIENCY_STATUSES.filter((s) => s !== status), `${role} ${status}`);
    }
  }
  assert.deepEqual(deficiencyActionsFor("open", "client"), []);
  assert.deepEqual(deficiencyActionsFor("open", null), []);
});

test("controlCounts is all zeros for no questionnaires", () => {
  assert.deepEqual(controlCounts([]), { controls: 0, tested: 0, deficient: 0, openDeficiencies: 0 });
});

test("the Controls page is routed and listed in the navigation", () => {
  assert.match(read("./src/App.tsx"), /path="\/app\/controls" component=\{ControlsPage\}/);
  assert.match(read("./src/components/shell.tsx"), /to: "\/app\/controls"/);
  assert.match(read("./src/pages/controls.tsx"), /from "\.\.\/lib\/live\/controls"/);
});

// --- H3: review point payload ---

const reviewForm = { title: "Check cut-off", description: "", priority: "high", blocking: true, sourceType: "", sourceId: "" };

test("buildReviewPointPayload accepts every linkable source type with a positive whole id", () => {
  for (const sourceType of ["finding", "workpaper", "control", "control_test", "control_deficiency"]) {
    assert.deepEqual(buildReviewPointPayload({ ...reviewForm, sourceType, sourceId: " 7 " }), { title: "Check cut-off", priority: "high", blocking: true, source_type: sourceType, source_id: 7 }, sourceType);
  }
});

test("buildReviewPointPayload refuses a half link, a bad id, or an unknown type", () => {
  for (const sourceId of ["0", "-3", "1.5", "7a", "1e3"]) {
    assert.equal(buildReviewPointPayload({ ...reviewForm, sourceType: "finding", sourceId }), null, `id ${sourceId}`);
  }
  assert.equal(buildReviewPointPayload({ ...reviewForm, sourceType: "Finding", sourceId: "4" }), null, "case is exact");
  assert.equal(buildReviewPointPayload({ ...reviewForm, sourceType: "journal_line", sourceId: "4" }), null);
});

test("buildReviewPointPayload needs a non-blank title and defaults an empty priority to normal", () => {
  assert.equal(buildReviewPointPayload({ ...reviewForm, title: "   " }), null);
  const payload = buildReviewPointPayload({ ...reviewForm, priority: "", blocking: false, description: "  " });
  assert.deepEqual(payload, { title: "Check cut-off", priority: "normal", blocking: false, source_type: "manual" });
});

// --- H5: clients do not request /entities ---

test("canLoadEntities is false for client and true for every other role, including when the role is unknown", () => {
  assert.equal(canLoadEntities("client"), false);
  for (const role of ["admin", "partner", "manager", "preparer", undefined, null]) {
    assert.equal(canLoadEntities(role), true, String(role));
  }
});

test("SessionProvider gates the /entities request on canLoadEntities", () => {
  const source = read("./src/components/SessionProvider.tsx");
  assert.match(source, /const loadEntities = canLoadEntities\(user\?\.role\);/);
  assert.match(source, /loadEntities \? listEntities\(BASE_URL, authFetch\) : Promise\.resolve\(\[\]\)/);
  assert.equal([...source.matchAll(/listEntities\(/g)].length, 1, "listEntities must only be called behind the gate");
});

// --- H10: job polling and the 202 hand-off ---

test("waitForJob returns a finished job on the first poll without sleeping", async () => {
  const slept = [];
  const done = await waitForJob(async () => json(job("succeeded", { result: { ok: true } })), "/jobs/j1", { sleep: async (ms) => slept.push(ms) });
  assert.equal(done.status, "succeeded");
  assert.deepEqual(slept, []);
});

test("waitForJob gives up at the deadline even when every poll says queued", async () => {
  let t = 0;
  const polls = [];
  const fetchPath = async () => {
    polls.push(t);
    return json(job("queued"));
  };
  await assert.rejects(
    waitForJob(fetchPath, "/jobs/j1", { now: () => t, sleep: async (ms) => { t += ms; }, initialDelayMs: 1000, maxDelayMs: 5000, timeoutMs: 2500 }),
    /still processing/,
  );
  assert.deepEqual(polls, [0, 1000, 3000], "polls stop once the deadline has passed");
});

test("waitForJob backs off 500, 1000, 2000, 4000 and then holds at 5000 ms by default", async () => {
  const slept = [];
  const bodies = [...Array(6).fill(job("running")), job("succeeded")];
  const fetchPath = async () => json(bodies.shift());
  await waitForJob(fetchPath, "/jobs/j1", { sleep: async (ms) => slept.push(ms), now: () => 0 });
  assert.deepEqual(slept, [500, 1000, 2000, 4000, 5000, 5000]);
});

test("settleJob passes a 400 or 413 through untouched and never polls", async () => {
  for (const status of [400, 413, 503]) {
    const response = json({ detail: "nope" }, status);
    const out = await settleJob(async () => assert.fail("must not poll"), response);
    assert.equal(out, response);
  }
});

test("settleJob calls onQueued before the first poll", async () => {
  const events = [];
  const fetchPath = async (path) => {
    events.push(`poll ${path}`);
    return json(job("succeeded", { result: {} }));
  };
  await settleJob(fetchPath, json({ job_id: "j1", status: "queued", status_url: "/jobs/j1" }, 202), () => events.push("queued"), { sleep: async () => {} });
  assert.deepEqual(events, ["queued", "poll /jobs/j1"]);
});

test("settleJob turns a failed job without an error object into a 500 error", async () => {
  const out = await settleJob(async () => json(job("failed")), json({ job_id: "j1", status: "queued", status_url: "/jobs/j1" }, 202), undefined, { sleep: async () => {} });
  assert.equal(out.status, 500);
  assert.equal(out.ok, false);
});

test("settleJob keeps the inline status for a failed job's error", async () => {
  const detail = "The background job failed.";
  const out = await settleJob(async () => json(job("failed", { error: { status_code: 500, detail } })), json({ job_id: "j1", status: "queued", status_url: "/jobs/j1" }, 202), undefined, { sleep: async () => {} });
  assert.equal(out.status, 500);
  assert.deepEqual(await out.json(), { detail });
});

test("the upload and scrutiny helpers send their 202 responses through settleJob", () => {
  const source = read("./src/audit-api.ts");
  for (const name of ["runScrutiny", "uploadTallyXml", "uploadXlsxGl"]) {
    const start = source.indexOf(`export async function ${name}(`);
    assert.ok(start >= 0, name);
    const body = source.slice(start, source.indexOf("\n}\n", start));
    assert.match(body, /return settleJob\(/, name);
  }
});
