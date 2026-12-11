import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

import { canStartEvidenceReview, downloadEvidence, exportAuditPack, nextEvidenceRequestActions } from "./src/audit-api.ts";

test("evidence requests expose the supported review path", () => {
  assert.deepEqual(nextEvidenceRequestActions("requested"), ["uploaded", "not_applicable"]);
  assert.deepEqual(nextEvidenceRequestActions("not_applicable"), ["requested"]);
  assert.deepEqual(nextEvidenceRequestActions("uploaded"), ["under_review", "rejected"]);
  assert.deepEqual(nextEvidenceRequestActions("rejected"), ["resubmitted"]);
  assert.deepEqual(nextEvidenceRequestActions("accepted"), []);
});

test("evidence download uses the authenticated fetch contract", async () => {
  let request;
  const authFetch = async (url, options) => {
    request = { url, options };
    return new Response(new Blob(["evidence"]), { status: 200 });
  };

  const body = await downloadEvidence("https://api.example", authFetch, 11, 22);
  assert.equal(request.url, "https://api.example/engagements/11/evidence/files/22/download");
  assert.equal(request.options, undefined);
  assert.equal(await body.text(), "evidence");
});

test("audit pack exports use the authenticated fetch contract and preserve blobs", async () => {
  let requestedUrl;
  const authFetch = async (url) => {
    requestedUrl = url;
    return new Response(new Blob(["pack"]), { status: 200 });
  };

  const body = await exportAuditPack("https://api.example", authFetch, 11, 22, "pdf");
  assert.equal(requestedUrl, "https://api.example/engagements/11/audit-packs/22/export/pdf");
  assert.equal(await body.text(), "pack");
});

test("audit pack export errors expose the server detail", async () => {
  const authFetch = async () => new Response(JSON.stringify({ detail: "Pack is incomplete" }), { status: 409, headers: { "Content-Type": "application/json" } });
  await assert.rejects(() => exportAuditPack("https://api.example", authFetch, 11, 22, "zip"), /Pack is incomplete/);
});

test("resubmitted evidence cannot start review until a newer version exists", () => {
  const oldFile = {
    id: 4,
    versions: [{ id: 8, version_number: 1 }],
  };
  const request = { status: "resubmitted", evidence_file_id: 4, rejected_version_id: 8 };
  assert.equal(canStartEvidenceReview(request, oldFile), false);
  assert.equal(canStartEvidenceReview(request, {
    ...oldFile,
    versions: [...oldFile.versions, { id: 9, version_number: 2 }],
  }), true);
});

test("evidence workspace does not render an unauthenticated download URL", () => {
  const source = readFileSync(new URL("./src/pages/evidence.tsx", import.meta.url), "utf8");
  assert.match(source, /downloadEvidence/);
  assert.doesNotMatch(source, /<a[^>]+href=\{`\$\{BASE_URL\}\$\{[^}]*download_url/);
});
