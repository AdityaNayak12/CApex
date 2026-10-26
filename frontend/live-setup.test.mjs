import assert from "node:assert/strict";
import test from "node:test";
import { buildEngagementPayload, buildEntityPayload, parseDisplayDate, parseMateriality } from "./src/lib/live/setup.ts";

test("parseMateriality reads rupee-formatted and plain numbers", () => {
  assert.equal(parseMateriality("₹12,50,000"), 1250000);
  assert.equal(parseMateriality("15000"), 15000);
  assert.equal(parseMateriality("1,250.50"), 1250.5);
  assert.equal(parseMateriality(""), null);
  assert.equal(parseMateriality("abc"), null);
  assert.equal(parseMateriality("-5"), null);
});

test("parseDisplayDate accepts CAPEX display dates and ISO dates", () => {
  assert.equal(parseDisplayDate("01 Apr 2025"), "2025-04-01");
  assert.equal(parseDisplayDate("31 Mar 2026"), "2026-03-31");
  assert.equal(parseDisplayDate("2025-04-01"), "2025-04-01");
  assert.equal(parseDisplayDate("31 Feb 2026"), null);
  assert.equal(parseDisplayDate("garbage"), null);
  assert.equal(parseDisplayDate(""), null);
});

test("buildEntityPayload sends only fields the backend has", () => {
  const payload = buildEntityPayload({ name: "  Acme Pvt Ltd ", materiality: "₹12,50,000", gstin: "27aafca4821k1zp", sector: "Manufacturing" });
  assert.deepEqual(payload, { name: "Acme Pvt Ltd", materiality_threshold: 1250000, gstin: "27AAFCA4821K1ZP", sector: "manufacturing" });
});

test("buildEntityPayload omits blank gstin and rejects missing name or materiality", () => {
  assert.deepEqual(buildEntityPayload({ name: "A", materiality: "100", gstin: " ", sector: "" }), { name: "A", materiality_threshold: 100 });
  assert.equal(buildEntityPayload({ name: " ", materiality: "100", gstin: "", sector: "" }), null);
  assert.equal(buildEntityPayload({ name: "A", materiality: "x", gstin: "", sector: "" }), null);
});

test("buildEngagementPayload maps dates to ISO and skips invalid ones", () => {
  assert.deepEqual(buildEngagementPayload(7, { name: "FY 2025-26", periodStart: "01 Apr 2025", periodEnd: "31 Mar 2026" }), {
    entity_id: 7,
    name: "FY 2025-26",
    period_start: "2025-04-01",
    period_end: "2026-03-31",
  });
  assert.deepEqual(buildEngagementPayload(7, { name: "X", periodStart: "", periodEnd: "" }), { entity_id: 7, name: "X" });
});

test("buildEngagementPayload returns null when a non-blank date cannot be parsed", () => {
  assert.equal(buildEngagementPayload(7, { name: "X", periodStart: "nope", periodEnd: "31 Mar 2026" }), null);
  assert.equal(buildEngagementPayload(7, { name: "X", periodStart: "01 Apr 2025", periodEnd: "31 Feb 2026" }), null);
});
