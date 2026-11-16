import assert from "node:assert/strict";
import test from "node:test";
import { REVIEW_POINT_ROLES, REVIEW_POINT_TRANSITIONS, reviewActionsFor, reviewPointRow, reviewStats, needsResolution, reviewSourceLink, reviewRef } from "./src/lib/live/review.ts";

const rp = (id, status, extra = {}) => ({
  id, engagement_id: 1, source_type: "manual", source_id: null, title: `Point ${id}`, description: null, priority: "normal", blocking: false,
  status, assigned_to_user_id: null, created_by_user_id: 2, resolution: null, resolved_by_user_id: null, resolved_at: null, reviewer_user_id: null,
  reviewer_decision: null, reviewed_at: null, created_at: "2026-09-27T10:00:00", updated_at: "2026-09-27T10:00:00", ...extra,
});

test("tables are verbatim from backend controls.py", () => {
  assert.deepEqual(REVIEW_POINT_TRANSITIONS.open, ["in_progress", "resolved", "waived"]);
  assert.deepEqual(REVIEW_POINT_TRANSITIONS.in_progress, ["open", "resolved", "waived"]);
  assert.deepEqual(REVIEW_POINT_TRANSITIONS.resolved, []);
  assert.deepEqual(REVIEW_POINT_ROLES.waived, ["admin", "partner"]);
  assert.deepEqual(REVIEW_POINT_ROLES.open, ["admin", "partner", "manager"]);
});

test("reviewActionsFor filters by state and role", () => {
  assert.deepEqual(reviewActionsFor("open", "partner"), ["in_progress", "resolved", "waived"]);
  assert.deepEqual(reviewActionsFor("open", "preparer"), ["in_progress", "resolved"]);
  assert.deepEqual(reviewActionsFor("in_progress", "manager"), ["open", "resolved"]);
  assert.deepEqual(reviewActionsFor("in_progress", "preparer"), ["resolved"]);
  assert.deepEqual(reviewActionsFor("resolved", "partner"), []);
  assert.deepEqual(reviewActionsFor("open", "client"), []);
  assert.deepEqual(reviewActionsFor("open", null), []);
});

test("needsResolution only for resolved or waived", () => {
  assert.equal(needsResolution("resolved"), true);
  assert.equal(needsResolution("waived"), true);
  assert.equal(needsResolution("in_progress"), false);
});

test("reviewPointRow", () => {
  const row = reviewPointRow(rp(14, "open", { description: "Clear it", blocking: true, source_type: "workpaper", source_id: 5 }));
  assert.equal(row.ref, "RP-14");
  assert.equal(reviewRef(3), "RP-03");
  assert.equal(row.title, "Point 14");
  assert.equal(row.text, "Point 14 — Clear it");
  assert.equal(row.on, "workpaper #5");
  assert.equal(row.link, "/app/workpapers");
  assert.equal(row.at, "27 Sep 2026");
  assert.equal(row.blocking, true);
  assert.equal(reviewPointRow(rp(1, "open")).on, "manual");
  assert.equal(reviewPointRow(rp(1, "open")).text, "Point 1");
});

test("reviewSourceLink", () => {
  assert.equal(reviewSourceLink("workpaper", 5), "/app/workpapers");
  assert.equal(reviewSourceLink("finding", 5), "/app/findings/5");
  assert.equal(reviewSourceLink("manual", null), null);
  assert.equal(reviewSourceLink("control", 1), null);
});

test("reviewStats", () => {
  const s = reviewStats([rp(1, "open", { blocking: true }), rp(2, "in_progress"), rp(3, "resolved"), rp(4, "waived", { blocking: true })]);
  assert.deepEqual(s, { open: 2, blockingOpen: 1, closed: 2, total: 4 });
});

test("buildReviewPointPayload builds manual and linked review points", async () => {
  const { buildReviewPointPayload } = await import("./src/lib/live/review.ts");
  const form = { title: " Check cut-off ", description: " ", priority: "high", blocking: true, sourceType: "", sourceId: "" };
  assert.deepEqual(buildReviewPointPayload(form), { title: "Check cut-off", priority: "high", blocking: true, source_type: "manual" });
  assert.deepEqual(buildReviewPointPayload({ ...form, description: "See WP", sourceType: "workpaper", sourceId: "12" }), { title: "Check cut-off", description: "See WP", priority: "high", blocking: true, source_type: "workpaper", source_id: 12 });
  assert.equal(buildReviewPointPayload({ ...form, title: "" }), null);
  assert.equal(buildReviewPointPayload({ ...form, sourceType: "finding", sourceId: "" }), null);
  assert.equal(buildReviewPointPayload({ ...form, sourceType: "", sourceId: "4" }), null);
  assert.equal(buildReviewPointPayload({ ...form, sourceType: "finding", sourceId: "0" }), null);
  assert.equal(buildReviewPointPayload({ ...form, sourceType: "invoice", sourceId: "4" }), null);
});
