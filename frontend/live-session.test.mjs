import assert from "node:assert/strict";
import test from "node:test";
import {
  initialsFromUser,
  displayNameFromEmail,
  engagementCode,
  fiscalYearLabel,
  parseStoredEngagementId,
  resolveLandingRoute,
  resolveActiveEngagementId,
} from "./src/lib/live/session.ts";

test("parseStoredEngagementId accepts positive integers only", () => {
  assert.equal(parseStoredEngagementId("12"), 12);
  assert.equal(parseStoredEngagementId(null), null);
  assert.equal(parseStoredEngagementId(""), null);
  assert.equal(parseStoredEngagementId("abc"), null);
  assert.equal(parseStoredEngagementId("-3"), null);
  assert.equal(parseStoredEngagementId("1.5"), null);
});

test("resolveActiveEngagementId keeps a valid stored id", () => {
  const list = [{ id: 4 }, { id: 9 }];
  assert.equal(resolveActiveEngagementId(list, 9), 9);
});

test("resolveActiveEngagementId defaults to the first engagement when id is missing or invalid", () => {
  const list = [{ id: 4 }, { id: 9 }];
  assert.equal(resolveActiveEngagementId(list, null), 4);
  assert.equal(resolveActiveEngagementId(list, 77), 4);
});

test("resolveActiveEngagementId returns null with no engagements", () => {
  assert.equal(resolveActiveEngagementId([], 3), null);
  assert.equal(resolveActiveEngagementId([], null), null);
});

test("display helpers derive name and initials from the user email", () => {
  assert.equal(displayNameFromEmail("priya.nair@mk.in"), "Priya Nair");
  assert.equal(displayNameFromEmail("auditor@cafirm.com"), "Auditor");
  assert.equal(initialsFromUser("priya.nair@mk.in"), "PN");
  assert.equal(initialsFromUser("auditor@cafirm.com"), "AU");
  assert.equal(initialsFromUser(""), "?");
});

test("fiscalYearLabel renders Indian FY for April-March periods", () => {
  assert.equal(fiscalYearLabel("2025-04-01", "2026-03-31"), "FY 2025-26");
  assert.equal(fiscalYearLabel("2024-04-01", "2025-03-31"), "FY 2024-25");
});

test("fiscalYearLabel falls back to the raw range for non-FY periods and null for missing dates", () => {
  assert.equal(fiscalYearLabel("2025-01-01", "2025-06-30"), "2025-01-01 → 2025-06-30");
  assert.equal(fiscalYearLabel(null, "2026-03-31"), null);
  assert.equal(fiscalYearLabel(undefined, undefined), null);
});

test("engagementCode is a stable display id", () => {
  assert.equal(engagementCode(14), "ENG-0014");
  assert.equal(engagementCode(12345), "ENG-12345");
});

test("resolveLandingRoute waits while loading, surfaces errors, and only picks /setup after a successful empty load", () => {
  assert.equal(resolveLandingRoute({ loading: true, error: null, engagements: [] }), "loading");
  assert.equal(resolveLandingRoute({ loading: false, error: "boom", engagements: [] }), "error");
  assert.equal(resolveLandingRoute({ loading: false, error: "boom", engagements: [{ id: 1 }] }), "error");
  assert.equal(resolveLandingRoute({ loading: false, error: null, engagements: [] }), "/setup");
  assert.equal(resolveLandingRoute({ loading: false, error: null, engagements: [{ id: 1 }] }), "/app");
});

test("resolveLandingRoute sends a client to the evidence room, with or without an engagement", () => {
  assert.equal(resolveLandingRoute({ loading: false, error: null, engagements: [], role: "client" }), "/app/evidence");
  assert.equal(resolveLandingRoute({ loading: false, error: null, engagements: [{ id: 1 }], role: "client" }), "/app/evidence");
  assert.equal(resolveLandingRoute({ loading: false, error: null, engagements: [], role: "preparer" }), "/setup");
});

test("canLoadEntities skips /entities only for client-role users", async () => {
  const { canLoadEntities } = await import("./src/lib/live/session.ts");
  assert.equal(canLoadEntities("client"), false);
  for (const role of ["admin", "partner", "manager", "preparer"]) assert.equal(canLoadEntities(role), true);
  assert.equal(canLoadEntities(undefined), true);
});
