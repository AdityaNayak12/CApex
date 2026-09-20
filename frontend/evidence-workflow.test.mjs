import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

import { canStartEvidenceReview, downloadEvidence, nextEvidenceRequestActions } from "./src/audit-api.ts";

test("evidence requests expose the supported review path", () => {
  assert.deepEqual(nextEvidenceRequestActions("requested"), ["uploaded"]);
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
  const source = readFileSync(new URL("./src/components/EvidenceWorkspace.tsx", import.meta.url), "utf8");
  assert.match(source, /downloadEvidence/);
  assert.doesNotMatch(source, /<a[^>]+href=\{`\$\{baseUrl\}\$\{file\.download_url\}/);
});
