import assert from "node:assert/strict";
import test from "node:test";
import { ACTIVITY_WINDOW_MS, planRenewal, tokenExpiryMs, tokenLifetimeMs, tokenUserId, wasRecentlyActive } from "./src/lib/live/session.ts";

const b64url = (value) => Buffer.from(JSON.stringify(value)).toString("base64url");
const token = (claims) => `${b64url({ alg: "HS256", typ: "JWT" })}.${b64url(claims)}.signature`;
const NOW = 1_800_000_000_000;
const MIN = 60_000;
// A token issued by the server `agoMinutes` before NOW, valid for `lifeMinutes`.
const issued = (agoMinutes, lifeMinutes = 60) => token({ iat: NOW / 1000 - agoMinutes * 60, exp: NOW / 1000 - agoMinutes * 60 + lifeMinutes * 60 });

test("exp and lifetime are read from the claims and nothing else", () => {
  assert.equal(tokenExpiryMs(token({ exp: 1_800_003_600 })), 1_800_003_600_000);
  assert.equal(tokenLifetimeMs(token({ iat: 100, exp: 3700 })), 3_600_000);
  for (const bad of [null, undefined, "", "abc", "a.b.c", "a.%%%.c", token({ exp: "soon" }), token({ nope: 1 })]) {
    assert.equal(tokenExpiryMs(bad), null, String(bad));
  }
  assert.equal(tokenLifetimeMs(token({ exp: 5 })), null);
  assert.equal(tokenLifetimeMs(token({ iat: 9, exp: 5 })), null);
});

test("a token that just arrived is renewed 15 minutes before its own hour is up, whatever the clock says", () => {
  assert.deepEqual(planRenewal(issued(0), NOW, true), { delayMs: 45 * MIN, deadlineMs: NOW + 60 * MIN });
  // The machine clock being an hour fast or slow changes nothing for a fresh token: it only uses exp - iat.
  const skewed = token({ iat: NOW / 1000 + 7200, exp: NOW / 1000 + 7200 + 3600 });
  assert.deepEqual(planRenewal(skewed, NOW, true), { delayMs: 45 * MIN, deadlineMs: NOW + 60 * MIN });
});

test("a token read back on page load is judged against its exp", () => {
  assert.deepEqual(planRenewal(issued(20), NOW, false), { delayMs: 25 * MIN, deadlineMs: NOW + 40 * MIN });
  // Less than the lead time left: renew soon, but never in a tight loop.
  assert.deepEqual(planRenewal(issued(50), NOW, false), { delayMs: 30_000, deadlineMs: NOW + 10 * MIN });
});

test("a stored token that disagrees with the clock is renewed straight away and the server decides", () => {
  const expired = planRenewal(issued(90), NOW, false); // clock says it expired half an hour ago
  const farFuture = planRenewal(issued(-180), NOW, false); // issued "3 hours from now": a fast clock or a wrong one
  for (const plan of [expired, farFuture]) {
    assert.deepEqual(plan, { delayMs: 30_000, deadlineMs: NOW + 60 * MIN });
  }
});

test("a fresh token cut short by the session cap is not renewed: it would gain nothing", () => {
  assert.equal(planRenewal(issued(0, 10), NOW, true), null);
  assert.equal(planRenewal(issued(0, 15), NOW, true), null);
  assert.deepEqual(planRenewal(issued(0, 16), NOW, true), { delayMs: MIN, deadlineMs: NOW + 16 * MIN });
});

test("unreadable tokens are never scheduled", () => {
  for (const bad of [null, "garbage", token({ exp: 1_800_003_600 })]) {
    assert.equal(planRenewal(bad, NOW, true), null);
    assert.equal(planRenewal(bad, NOW, false), null);
  }
});

test("only a recently used tab keeps its session alive", () => {
  assert.equal(ACTIVITY_WINDOW_MS, 45 * MIN);
  assert.equal(wasRecentlyActive(NOW - MIN, NOW), true);
  assert.equal(wasRecentlyActive(NOW - ACTIVITY_WINDOW_MS, NOW), true);
  assert.equal(wasRecentlyActive(NOW - ACTIVITY_WINDOW_MS - 1, NOW), false);
});

test("tokenUserId tells accounts apart and is null for anything unreadable", () => {
  assert.equal(tokenUserId(token({ user_id: 7, exp: 1 })), 7);
  assert.notEqual(tokenUserId(token({ user_id: 7 })), tokenUserId(token({ user_id: 8 })));
  for (const bad of [null, undefined, "", "garbage", token({ user_id: "7" }), token({ exp: 1 })]) {
    assert.equal(tokenUserId(bad), null, String(bad));
  }
});

test("a tab nobody has touched is not 'recently active', so it cannot renew its token", () => {
  // The provider starts its activity clock at 0 (no activity yet), not at page load.
  assert.equal(wasRecentlyActive(0, NOW), false);
  assert.equal(wasRecentlyActive(NOW, NOW), true);
});
