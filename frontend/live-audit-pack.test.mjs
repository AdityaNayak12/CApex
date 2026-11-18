import assert from "node:assert/strict";
import test from "node:test";
import { OPINIONS, isValidUdin, exportFilename, latestPack, opinionPayload, packActions, packState, packStats, readinessRows, sectionRows } from "./src/lib/live/audit-pack.ts";

const pack = (extra = {}) => ({
  id: 9, version: 2, status: "draft", completeness_status: "incomplete", missing_inputs: [], blocking_reasons: [], unresolved_items: [], evidence_index: [],
  source_dataset_fingerprint: null, sections: {}, manifest_sha256: "0".repeat(64), opinion_type: null, opinion_metadata: {}, ...extra,
});

test("latestPack picks highest version", () => {
  assert.equal(latestPack([]), null);
  assert.equal(latestPack([pack({ id: 1, version: 1 }), pack({ id: 2, version: 3 }), pack({ id: 3, version: 2 })]).id, 2);
});

test("packState", () => {
  assert.equal(packState(null), "assembling");
  assert.equal(packState(pack()), "blocked");
  assert.equal(packState(pack({ completeness_status: "complete" })), "ready");
  assert.equal(packState(pack({ status: "approved" })), "approved");
  assert.equal(packState(pack({ status: "issued" })), "issued");
  assert.equal(packState(pack({ status: "locked" })), "locked");
});

test("readinessRows groups backend reasons and links to workspaces", () => {
  const rows = readinessRows(pack({
    blocking_reasons: ["engagement_not_approved", "missing_input:workpapers", "missing_input:evidence_index", "unresolved_finding:3", "unresolved_finding:4", "blocking_review_point:1",
      "reconciliation_not_approved:2", "workpaper_not_final:7", "opinion_not_authored", "weird_reason:1"],
  }));
  const byKey = Object.fromEntries(rows.map((r) => [r.key, r]));
  assert.equal(byKey.unresolved_finding.n, 2);
  assert.equal(byKey.unresolved_finding.to, "/app/findings");
  assert.equal(byKey.blocking_review_point.to, "/app/review");
  assert.equal(byKey.reconciliation_not_approved.to, "/app/reconciliations");
  assert.equal(byKey.workpaper_not_final.to, "/app/workpapers");
  assert.equal(byKey.engagement_not_approved.to, "/app/review");
  assert.equal(byKey["missing_input:evidence_index"].to, "/app/evidence");
  assert.equal(byKey.opinion_not_authored.to, null);
  assert.equal(byKey.weird_reason.label, "weird reason");
  assert.ok(rows.every((r) => r.n > 0));
  assert.deepEqual(readinessRows(pack()), []);
});

test("packStats uses only real fields", () => {
  const s = packStats(pack({ blocking_reasons: ["a", "b"], unresolved_items: [{}], evidence_index: [{}, {}, {}], source_dataset_fingerprint: "abcdef1234567890abcd" }));
  assert.deepEqual(s, { blocking: 2, unresolved: 1, evidence: 3, dataset: "abcdef12…abcd" });
  assert.equal(packStats(null).dataset, "—");
});

test("sectionRows counts items", () => {
  const rows = sectionRows({ findings: [1, 2], workpapers: [], signoff: { a: 1 }, udin: {} });
  assert.deepEqual(rows, [
    { key: "findings", label: "findings", count: 2 },
    { key: "workpapers", label: "workpapers", count: 0 },
    { key: "signoff", label: "signoff", count: 1 },
    { key: "udin", label: "udin", count: 0 },
  ]);
});

test("packActions: partner and admin take the final steps, other roles do not", () => {
  const draftComplete = pack({ completeness_status: "complete" });
  assert.deepEqual(packActions(draftComplete, "partner"), { build: true, saveOpinion: true, approve: true, issue: false, lock: false });
  assert.deepEqual(packActions(pack(), "partner"), { build: true, saveOpinion: true, approve: false, issue: false, lock: false });
  assert.deepEqual(packActions(pack({ status: "approved" }), "partner"), { build: true, saveOpinion: false, approve: false, issue: true, lock: false });
  assert.deepEqual(packActions(pack({ status: "issued" }), "partner"), { build: true, saveOpinion: false, approve: false, issue: false, lock: true });
  assert.deepEqual(packActions(draftComplete, "admin"), packActions(draftComplete, "partner"));
  assert.deepEqual(packActions(pack({ status: "approved" }), "admin"), packActions(pack({ status: "approved" }), "partner"));
  assert.deepEqual(packActions(draftComplete, "manager"), { build: true, saveOpinion: false, approve: false, issue: false, lock: false });
  assert.deepEqual(packActions(draftComplete, "client"), { build: false, saveOpinion: false, approve: false, issue: false, lock: false });
  assert.deepEqual(packActions(null, "manager"), { build: true, saveOpinion: false, approve: false, issue: false, lock: false });
});

test("opinion is explicit: no default, payload carries the partner note", () => {
  assert.deepEqual(OPINIONS, ["Unmodified", "Qualified", "Adverse", "Disclaimer"]);
  assert.equal(opinionPayload(null, "x"), null);
  assert.deepEqual(opinionPayload("Qualified", "  note  "), { opinion_type: "Qualified", metadata: { partner_note: "note" }, udin: {} });
  assert.deepEqual(opinionPayload("Qualified", "  "), { opinion_type: "Qualified", metadata: {}, udin: {} });
});

test("exportFilename prefers Content-Disposition", () => {
  assert.equal(exportFilename('attachment; filename="pack-9.pdf"', 9, "pdf"), "pack-9.pdf");
  assert.equal(exportFilename("attachment; filename=pack-9.zip", 9, "zip"), "pack-9.zip");
  assert.equal(exportFilename("attachment; filename*=UTF-8''pack%209.xlsx", 9, "xlsx"), "pack 9.xlsx");
  assert.equal(exportFilename(null, 9, "xlsx"), "audit-pack-9.xlsx");
  assert.equal(exportFilename("attachment", 9, "pdf"), "audit-pack-9.pdf");
  assert.equal(exportFilename('attachment; filename="../etc/x.pdf"', 9, "pdf"), "x.pdf");
});

test("manifestSummary exposes real fields only", async () => {
  const { manifestSummary } = await import("./src/lib/live/audit-pack.ts");
  const m = manifestSummary({ ...pack({ sections: { findings: [1] }, evidence_index: [{}], opinion_type: "Qualified" }), partner_approved_at: null, issued_at: null, locked_at: null });
  assert.equal(m.pack_id, 9);
  assert.equal(m.opinion_type, "Qualified");
  assert.deepEqual(m.sections, [{ section: "findings", items: 1 }]);
  assert.equal(m.evidence_items, 1);
  assert.ok(!JSON.stringify(m).match(/storage|path/i));
});

test("udin is validated with the backend regex and sent as {udin}", () => {
  assert.equal(isValidUdin("12345678ABCDEFGHI"), false);
  assert.equal(isValidUdin("24123456ABCDEFGH12"), true);
  assert.equal(isValidUdin(" 24123456abcdefgh12 "), true);
  assert.equal(isValidUdin("short"), false);
  assert.equal(isValidUdin(""), false);
  assert.deepEqual(opinionPayload("Adverse", "", " 24123456abcdefgh12 "), { opinion_type: "Adverse", metadata: {}, udin: { udin: "24123456ABCDEFGH12" } });
});
