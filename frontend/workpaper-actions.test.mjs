import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import { addWorkpaperReviewNote, exportWorkpaper, updateWorkpaper } from "./src/audit-api.ts";

const BASE = "https://api.example/";

const jsonResponse = (body, status = 200) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

// Records every call; `respond` builds a fresh Response per call.
function recorder(respond) {
  const calls = [];
  const authFetch = async (url, options) => {
    calls.push({ url, options });
    return respond();
  };
  return { authFetch, calls };
}

test("updateWorkpaper sends a PATCH with the JSON status and returns the updated workpaper", async () => {
  const updated = { id: 9, status: "prepared", version: 1 };
  const { authFetch, calls } = recorder(() => jsonResponse(updated));

  const result = await updateWorkpaper(BASE, authFetch, 5, 9, { status: "prepared" });

  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, "https://api.example/engagements/5/workpapers/9");
  assert.equal(calls[0].options.method, "PATCH");
  assert.equal(calls[0].options.headers["Content-Type"], "application/json");
  assert.deepEqual(JSON.parse(calls[0].options.body), { status: "prepared" });
  assert.deepEqual(result, updated);
});

test("updateWorkpaper surfaces the server's transition refusal", async () => {
  const { authFetch } = recorder(() => jsonResponse({ detail: "Invalid workpaper transition: draft -> approved" }, 409));
  await assert.rejects(() => updateWorkpaper(BASE, authFetch, 5, 9, { status: "approved" }), /Invalid workpaper transition: draft -> approved/);
});

test("updateWorkpaper reports a generic message when the error body is not JSON", async () => {
  const { authFetch } = recorder(() => new Response("<html>bad gateway</html>", { status: 502 }));
  await assert.rejects(() => updateWorkpaper(BASE, authFetch, 5, 9, { status: "prepared" }), /Request failed\. Something went wrong on our side/);
});

test("addWorkpaperReviewNote posts the body and sends a null version when none is given", async () => {
  const note = { id: 3, workpaper_id: 9, version_id: null, author_user_id: 1, body: "Tie the balance", created_at: "2026-11-16T00:00:00Z" };
  const { authFetch, calls } = recorder(() => jsonResponse(note, 201));

  const result = await addWorkpaperReviewNote(BASE, authFetch, 5, 9, "Tie the balance");

  assert.equal(calls[0].url, "https://api.example/engagements/5/workpapers/9/review-notes");
  assert.equal(calls[0].options.method, "POST");
  assert.deepEqual(JSON.parse(calls[0].options.body), { body: "Tie the balance", version_id: null });
  assert.deepEqual(result, note);
});

test("addWorkpaperReviewNote pins the note to the version it was given", async () => {
  const { authFetch, calls } = recorder(() => jsonResponse({ id: 4 }, 201));
  await addWorkpaperReviewNote(BASE, authFetch, 5, 9, "Check the sign", 7);
  assert.deepEqual(JSON.parse(calls[0].options.body), { body: "Check the sign", version_id: 7 });
});

test("addWorkpaperReviewNote surfaces the server detail on refusal", async () => {
  const { authFetch } = recorder(() => jsonResponse({ detail: "Insufficient role for workpaper transition" }, 403));
  await assert.rejects(() => addWorkpaperReviewNote(BASE, authFetch, 5, 9, "note"), /Insufficient role/);
});

for (const kind of ["pdf", "xlsx", "zip"]) {
  test(`exportWorkpaper fetches the ${kind} export and returns the bytes as a blob`, async () => {
    const { authFetch, calls } = recorder(() => new Response(new Blob([`${kind}-bytes`]), { status: 200 }));

    const blob = await exportWorkpaper(BASE, authFetch, 5, 9, kind);

    assert.equal(calls[0].url, `https://api.example/engagements/5/workpapers/9/export/${kind}`);
    assert.equal(calls[0].options, undefined);
    assert.ok(blob instanceof Blob);
    assert.equal(await blob.text(), `${kind}-bytes`);
  });
}

test("exportWorkpaper surfaces the server detail on failure", async () => {
  const { authFetch } = recorder(() => jsonResponse({ detail: "Workpaper not found" }, 404));
  await assert.rejects(() => exportWorkpaper(BASE, authFetch, 5, 9, "zip"), /Workpaper not found/);
});

test("the workpapers page wires next-state buttons, the return flow and the three exports", () => {
  const source = readFileSync(new URL("./src/pages/workpapers.tsx", import.meta.url), "utf8");
  // Next-state buttons come from the shared helper and are disabled for read-only roles.
  assert.match(source, /nextWorkpaperStates\(sel\.status\)/);
  assert.match(source, /disabled=\{!canWrite \|\| busy\}/);
  assert.match(source, /canWrite = canWriteAudit|const canWrite\b/);
  // Return-with-review-note: the note is required and goes to the draft state.
  assert.match(source, /addWorkpaperReviewNote\(/);
  assert.match(source, /WORKPAPER_RETURN_STATE/);
  assert.match(source, /disabled=\{busy \|\| !note\.trim\(\)\}/);
  // Export buttons cover all three kinds.
  assert.match(source, /\["pdf", "xlsx", "zip"\] as const/);
  assert.match(source, /exportWorkpaper\(/);
  // The old placeholder PDF button that was disabled with "Not available from API" is gone.
  assert.doesNotMatch(source, /<Download className="size-3\.5" \/> PDF\s*<\/button>/);
});
