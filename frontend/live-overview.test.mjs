import assert from "node:assert/strict";
import test from "node:test";
import {
  displayCount,
  engagementProgress,
  isOpenFinding,
  overviewDescription,
  settledValue,
  severityLabel,
  summarizeAuditPacks,
  summarizeEvidence,
  summarizeFindings,
  summarizeReconciliations,
  summarizeWorkpapers,
} from "./src/lib/live/overview.ts";

test("severityLabel maps backend severities onto CAPEX labels", () => {
  assert.equal(severityLabel("error"), "Critical");
  assert.equal(severityLabel("CRITICAL"), "Critical");
  assert.equal(severityLabel("warning"), "High");
  assert.equal(severityLabel("info"), "Low");
  assert.equal(severityLabel(""), "Low");
});

test("isOpenFinding excludes closed statuses", () => {
  for (const s of ["resolved", "accepted_risk", "false_positive", "CLEARED"]) assert.equal(isOpenFinding(s), false);
  for (const s of ["open", "PENDING", "assigned", "investigating", "client_query"]) assert.equal(isOpenFinding(s), true);
});

test("summarizeFindings counts open and critical-open", () => {
  const rows = [
    { id: 1, severity: "error", status: "open" },
    { id: 2, severity: "warning", status: "resolved" },
    { id: 3, severity: "critical", status: "resolved" },
    { id: 4, severity: "warning", status: "assigned" },
  ];
  const s = summarizeFindings(rows);
  assert.equal(s.total, 4);
  assert.deepEqual(s.open.map((f) => f.id), [1, 4]);
  assert.equal(s.critical, 1);
});

test("summarizeEvidence counts requests not yet accepted and those awaiting client", () => {
  const s = summarizeEvidence({ requests: [{ status: "requested" }, { status: "accepted" }, { status: "uploaded" }, { status: "requested" }] });
  assert.deepEqual(s, { pending: 3, awaitingClient: 2, total: 4 });
});

test("summarizeReconciliations counts exceptions", () => {
  assert.deepEqual(summarizeReconciliations([{ status: "exceptions" }, { status: "approved" }]), { withExceptions: 1, total: 2 });
});

test("summarizeWorkpapers counts approved/issued/locked", () => {
  assert.deepEqual(summarizeWorkpapers([{ status: "approved" }, { status: "draft" }, { status: "locked" }, { status: "issued" }]), { approved: 3, total: 4 });
});

test("settledValue returns null for rejected results; displayCount shows a dash", () => {
  assert.equal(settledValue({ status: "fulfilled", value: 5 }), 5);
  assert.equal(settledValue({ status: "rejected", reason: new Error("x") }), null);
  assert.equal(displayCount(7), "7");
  assert.equal(displayCount(0), "0");
  assert.equal(displayCount(null), "—");
});

test("overviewDescription joins the available parts", () => {
  assert.equal(
    overviewDescription({ sector: "Manufacturing", periodStart: "2025-04-01", periodEnd: "2026-03-31", materiality: 1250000 }),
    "Manufacturing · FY 2025-26 · Materiality ₹12,50,000",
  );
  assert.equal(overviewDescription({ sector: null, periodStart: null, periodEnd: null, materiality: null }), "");
});

import { summarizeReviewPoints } from "./src/lib/live/overview.ts";

test("summarizeReviewPoints keeps open and in-progress points as real rows", () => {
  const rp = (id, status, title) => ({ id, engagement_id: 1, source_type: "finding", source_id: 9, title, description: null, priority: "high", blocking: true, status, created_at: "2025-06-01T10:00:00Z", resolution: null });
  const out = summarizeReviewPoints([rp(1, "open", "A"), rp(2, "resolved", "B"), rp(3, "in_progress", "C"), rp(4, "waived", "D")]);
  assert.equal(out.total, 2);
  assert.deepEqual(out.rows.map((r) => r.ref), ["RP-01", "RP-03"]);
  assert.equal(out.rows[0].text, "A");
});

test("engagementProgress counts finished stages and names what is left", () => {
  const all = { planningStatus: "approved", evidence: { pending: 0, total: 3 }, reconciliations: [{ status: "approved" }, { status: "reviewed" }], workpapers: { approved: 2, total: 2 }, auditPack: { signedOff: true } };
  assert.deepEqual(engagementProgress(all), { done: 5, total: 5, pct: 100, left: [] });
  assert.deepEqual(engagementProgress({ ...all, planningStatus: "draft", workpapers: { approved: 1, total: 2 } }), { done: 3, total: 5, pct: 60, left: ["Planning", "Workpapers"] });
});

test("engagementProgress treats a stage with no items as unfinished and an unloaded one as unknown", () => {
  const empty = engagementProgress({ planningStatus: "locked", evidence: { pending: 0, total: 0 }, reconciliations: [], workpapers: { approved: 0, total: 0 }, auditPack: { signedOff: false } });
  assert.equal(empty.done, 1);
  assert.equal(empty.pct, 20);
  const unknown = engagementProgress({ planningStatus: "locked", evidence: null, reconciliations: [], workpapers: { approved: 0, total: 0 }, auditPack: { signedOff: false } });
  assert.equal(unknown.pct, null);
  assert.equal(unknown.done, 1);
});

test("summarizeAuditPacks goes by the newest version and counts approved, issued and locked as signed off", () => {
  assert.deepEqual(summarizeAuditPacks([]), { status: "none", version: null, signedOff: false });
  assert.deepEqual(summarizeAuditPacks([{ version: 1, status: "issued" }, { version: 2, status: "draft" }]), { status: "draft", version: 2, signedOff: false });
  assert.equal(summarizeAuditPacks([{ version: 1, status: "draft" }, { version: 3, status: "locked" }]).signedOff, true);
});

test("engagementProgress is unknown while the audit pack list is unavailable", () => {
  const p = engagementProgress({ planningStatus: "approved", evidence: { pending: 0, total: 1 }, reconciliations: [{ status: "approved" }], workpapers: { approved: 1, total: 1 }, auditPack: null });
  assert.equal(p.pct, null);
  assert.equal(p.done, 4);
});
