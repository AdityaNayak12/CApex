import assert from "node:assert/strict";
import test from "node:test";
import {
  assigneeOptions,
  buildEvidenceRows,
  evidenceStats,
  fileTypeLabel,
  filterEvidenceRows,
  findingLinkIds,
  formatBytes,
  linkedLabel,
  shortHash,
  uploaderLabel,
} from "./src/lib/live/evidence.ts";

const version = (id, fileId, n, extra = {}) => ({
  id,
  evidence_file_id: fileId,
  version_number: n,
  content_sha256: "a".repeat(60) + String(1000 + id),
  original_filename: "bank.pdf",
  media_type: "application/pdf",
  byte_size: 2048,
  uploader_id: 7,
  created_at: "2026-03-04T10:00:00Z",
  download_url: "/x",
  ...extra,
});
const file = (id, versions, extra = {}) => ({
  id,
  engagement_id: 1,
  folder_id: null,
  name: `file-${id}.pdf`,
  description: null,
  tags: [],
  created_by_user_id: 7,
  created_at: "2026-03-04T10:00:00Z",
  download_url: null,
  versions,
  ...extra,
});
const request = (id, status, extra = {}) => ({
  id,
  engagement_id: 1,
  folder_id: null,
  evidence_file_id: null,
  rejected_version_id: null,
  title: `Req ${id}`,
  description: null,
  status,
  requested_by_user_id: 1,
  assigned_to_user_id: null,
  due_date: null,
  rejection_note: null,
  created_at: "2026-03-01T00:00:00Z",
  updated_at: "2026-03-01T00:00:00Z",
  ...extra,
});
const room = {
  folders: [],
  files: [file(5, [version(50, 5, 1), version(51, 5, 2)]), file(6, [version(60, 6, 1)], { folder_id: 3 })],
  requests: [request(1, "requested"), request(2, "uploaded", { evidence_file_id: 5 })],
  comments: [],
  links: [
    { id: 1, evidence_file_id: 5, target_type: "exception", target_id: 42, created_by_user_id: 1, created_at: "" },
    { id: 2, evidence_file_id: 5, target_type: "audit_task", target_id: 9, created_by_user_id: 1, created_at: "" },
    { id: 3, evidence_file_id: 5, target_type: "exception", target_id: 42, created_by_user_id: 1, created_at: "" },
  ],
};

test("formatBytes and fileTypeLabel", () => {
  assert.equal(formatBytes(2048), "2.0 KB");
  assert.equal(formatBytes(12), "12 B");
  assert.equal(formatBytes(5 * 1024 * 1024), "5.0 MB");
  assert.equal(fileTypeLabel("application/pdf", "a.pdf"), "PDF");
  assert.equal(fileTypeLabel("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "a.xlsx"), "XLSX");
  assert.equal(fileTypeLabel("application/octet-stream", "a.csv"), "CSV");
});

test("shortHash never invents a value", () => {
  assert.equal(shortHash(null), "—");
  assert.match(shortHash("a".repeat(64)), /^aaaaaaaa….{4}$/);
});

const people = [
  { id: 7, email: "asha.rao@firm.com", is_active: true },
  { id: 8, email: "vikram@firm.com", is_active: false },
];

test("staff see names, and an id the firm does not know keeps its number", () => {
  assert.equal(uploaderLabel(null, people, false), "—");
  assert.equal(uploaderLabel(7, people, false), "Asha Rao");
  assert.equal(uploaderLabel(8, people, false), "Vikram");
  assert.equal(uploaderLabel(99, people, false), "User #99");
});

test("a client sees its own people by name and everyone else as the audit team", () => {
  const own = [{ id: 20, email: "meera@client.com", is_active: true }];
  assert.equal(uploaderLabel(20, own, true), "Meera");
  assert.equal(uploaderLabel(7, own, true), "Audit team");
  assert.equal(uploaderLabel(null, own, true), "—");
});

test("a request can go to active people, and keeps the person who already has it", () => {
  assert.deepEqual(assigneeOptions(people), [{ id: 7, label: "Asha Rao (asha.rao@firm.com)" }]);
  assert.deepEqual(assigneeOptions(people, 8).map((o) => o.id), [7, 8]);
  assert.deepEqual(assigneeOptions(people, 99)[0], { id: 99, label: "User #99" });
});

test("rows merge requests with their file and list unrequested files", () => {
  const rows = buildEvidenceRows(room);
  assert.deepEqual(rows.map((r) => r.key), ["request-1", "request-2", "file-6"]);
  const [open, withFile, loose] = rows;
  assert.equal(open.fileId, null);
  assert.equal(open.hash, "—");
  assert.equal(open.version, null);
  assert.equal(withFile.fileId, 5);
  assert.equal(withFile.version, 2);
  assert.equal(withFile.type, "PDF");
  assert.equal(withFile.size, "2.0 KB");
  assert.equal(withFile.status, "uploaded");
  assert.equal(withFile.uploaderId, 7);
  assert.equal(loose.status, "on_file");
  assert.equal(loose.requestId, null);
  assert.equal(loose.folderId, 3);
  assert.equal(loose.code, "EF-0006");
  assert.equal(open.code, "ER-0001");
});

test("finding links are deduplicated exception targets", () => {
  assert.deepEqual(findingLinkIds(room.links, 5), [42]);
  assert.deepEqual(findingLinkIds(room.links, 6), []);
  assert.equal(linkedLabel(room.links[1]), "Task #9");
  assert.equal(linkedLabel(room.links[0]), "Finding #42");
});

test("filters and stats", () => {
  const rows = buildEvidenceRows(room);
  assert.equal(filterEvidenceRows(rows, "all", null).length, 3);
  assert.deepEqual(filterEvidenceRows(rows, "requested", null).map((r) => r.key), ["request-1"]);
  assert.deepEqual(filterEvidenceRows(rows, "review", null).map((r) => r.key), ["request-2"]);
  assert.deepEqual(filterEvidenceRows(rows, "all", 3).map((r) => r.key), ["file-6"]);
  assert.deepEqual(evidenceStats(rows), { requested: 1, drafts: 0, notApplicable: 0, review: 1, accepted: 0, rejected: 0 });
});

test("checklist drafts, not-to-be-received rows and sections filter apart", () => {
  const checklist = {
    ...room,
    requests: [
      request(1, "requested", { source: "Standard", published_at: null }),
      request(2, "requested", { source: "Ledger", published_at: "2026-03-02T00:00:00Z" }),
      request(3, "not_applicable", { source: "Standard", published_at: null, na_reason: "None" }),
      request(4, "rejected", { source: "Finding", published_at: "2026-03-02T00:00:00Z" }),
    ],
  };
  const rows = buildEvidenceRows(checklist);
  const keys = (tab, source = null) => filterEvidenceRows(rows, tab, null, source).map((r) => r.key);
  assert.deepEqual(keys("drafts"), ["request-1"]);
  assert.deepEqual(keys("requested"), ["request-2", "request-4"]); // yet to be received excludes unsent drafts
  assert.deepEqual(keys("not_applicable"), ["request-3"]);
  assert.deepEqual(keys("all", "Standard"), ["request-1", "request-3"]);
  assert.equal(rows.find((r) => r.key === "file-6").source, "File");
  assert.deepEqual(evidenceStats(rows), { requested: 1, drafts: 1, notApplicable: 1, review: 0, accepted: 0, rejected: 1 });
});

import { downloadFilename } from "./src/lib/live/evidence.ts";

test("downloadFilename prefers the latest version's original filename", () => {
  const v = (n, f) => ({ id: n, version_number: n, original_filename: f });
  assert.equal(downloadFilename({ name: "bank", versions: [v(1, "a.pdf"), v(3, "c.pdf"), v(2, "b.pdf")] }), "c.pdf");
  assert.equal(downloadFilename({ name: "bank", versions: [] }), "bank");
  assert.equal(downloadFilename({ name: "bank", versions: [v(1, "")] }), "bank");
});
