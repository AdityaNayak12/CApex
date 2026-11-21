import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { notificationRoute, timeAgo, unreadBadge } from "./src/lib/live/notifications.ts";

test("notificationRoute sends each kind of activity to the page that shows it", () => {
  assert.equal(notificationRoute("evidence.request_created"), "/app/evidence");
  assert.equal(notificationRoute("review_point.status_changed"), "/app/review");
  assert.equal(notificationRoute("audit_pack.issued"), "/app/audit-pack");
  assert.equal(notificationRoute("workpaper.review_note_added"), "/app/workpapers");
  assert.equal(notificationRoute("reconciliation.status_changed"), "/app/reconciliations");
  assert.equal(notificationRoute("engagement.planning_under_review"), "/app/planning");
  assert.equal(notificationRoute("something.else"), "/app");
});

test("timeAgo reads the API's zone-less timestamps as UTC", () => {
  const now = Date.parse("2026-11-21T12:00:00Z");
  assert.equal(timeAgo("2026-11-21T11:59:40", now), "just now");
  assert.equal(timeAgo("2026-11-21T11:30:00", now), "30 min ago");
  assert.equal(timeAgo("2026-11-21T09:00:00+00:00", now), "3 h ago");
  assert.equal(timeAgo("2026-11-19T12:00:00Z", now), "2 d ago");
});

test("unreadBadge hides at zero and caps at 9+", () => {
  assert.equal(unreadBadge(0), null);
  assert.equal(unreadBadge(3), "3");
  assert.equal(unreadBadge(14), "9+");
});

test("the shell renders the real bell, not a static dot", () => {
  const shell = readFileSync(new URL("./src/components/shell.tsx", import.meta.url), "utf8");
  assert.match(shell, /<NotificationBell \/>/);
  assert.doesNotMatch(shell, /absolute right-1\.5 top-1\.5 size-1\.5 rounded-full bg-critical/);
});
