import assert from "node:assert/strict";
import test from "node:test";
import { downloadEvidence, exportAuditPackFile, listWorkpapers } from "./src/audit-api.ts";

// Any exported audit-api call goes through the shared failure() path.
const reply = (status, body) => async () => new Response(body === undefined ? "not json" : JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
const message = async (status, body) => {
  try {
    await listWorkpapers("http://api.test", reply(status, body), 1);
  } catch (error) {
    return error.message;
  }
  throw new Error("expected the request to fail");
};

test("a string detail is shown as is", async () => {
  assert.equal(await message(409, { detail: "locked engagement cannot be modified" }), "locked engagement cannot be modified");
});

test("FastAPI validation errors show their messages instead of a bare status", async () => {
  const detail = [{ loc: ["body", "name"], msg: "Field required", type: "missing" }, { loc: ["body", "materiality"], msg: "Input should be a valid number", type: "x" }];
  assert.equal(await message(422, { detail }), "Field required; Input should be a valid number");
});

test("object details show their message and the useful parts", async () => {
  const detail = { message: "Dataset is not ready for scrutiny.", readiness: "PARTIAL", baseline_requirement: { reason: "Upload an opening baseline." } };
  assert.equal(await message(409, { detail }), "Dataset is not ready for scrutiny. Data status: partial. Upload an opening baseline.");
});

test("an unreadable or empty body falls back to the status", async () => {
  assert.equal(await message(500, undefined), "Request failed. Something went wrong on our side; please try again shortly.");
  assert.equal(await message(502, {}), "Request failed. Something went wrong on our side; please try again shortly.");
  assert.equal(await message(422, { detail: [] }), "Request failed. Please check the details and try again.");
});

test("download and export helpers use the same error formatting", async () => {
  const detail = { message: "Audit pack is incomplete.", readiness: "PARTIAL" };
  await assert.rejects(exportAuditPackFile("http://api.test", reply(409, { detail }), 1, 2, "pdf"), /Audit pack is incomplete\. Data status: partial/);
  await assert.rejects(downloadEvidence("http://api.test", reply(422, { detail: [{ msg: "Field required" }] }), 1, 2), /Field required/);
});
