import assert from "node:assert/strict";
import test from "node:test";
import {
  buildImportRows,
  formatImportedAt,
  defaultPeriodRange,
  datasetPillState,
  formatCoverage,
  ingestionMatchesPeriod,
  isValidPeriodRange,
  monthCoverage,
  parseStoredPeriodId,
  periodKey,
  readinessChecksFor,
  summarizeChecks,
  resolveActivePeriodId,
  sortPeriodsRecent,
  sourceFamily,
  summarizeIngestion,
  supersededBatchIds,
} from "./src/lib/live/dataset.ts";

const fy25 = { period_start: "2024-04-01", period_end: "2025-03-31", source: "tally_xml" };
const fy26 = { period_start: "2025-04-01", period_end: "2026-03-31", source: "xlsx_gl" };

test("periodKey is stable and unique per range", () => {
  assert.equal(periodKey(fy25), periodKey({ ...fy25 }));
  assert.notEqual(periodKey(fy25), periodKey(fy26));
  assert.notEqual(periodKey(fy26), periodKey({ ...fy26, period_end: "2026-06-30" }));
  assert.ok(Number.isSafeInteger(periodKey(fy26)));
});

test("sortPeriodsRecent orders by period_end descending without mutating", () => {
  const input = [fy25, fy26];
  assert.deepEqual(sortPeriodsRecent(input), [fy26, fy25]);
  assert.deepEqual(input, [fy25, fy26]);
});

test("parseStoredPeriodId accepts positive integers only", () => {
  assert.equal(parseStoredPeriodId("42"), 42);
  assert.equal(parseStoredPeriodId(null), null);
  assert.equal(parseStoredPeriodId("x"), null);
  assert.equal(parseStoredPeriodId("0"), null);
});

test("resolveActivePeriodId keeps valid stored id, else most recent", () => {
  assert.equal(resolveActivePeriodId([fy25, fy26], periodKey(fy25)), periodKey(fy25));
  assert.equal(resolveActivePeriodId([fy25, fy26], 999), periodKey(fy26));
  assert.equal(resolveActivePeriodId([fy25, fy26], null), periodKey(fy26));
  assert.equal(resolveActivePeriodId([], 5), null);
});

test("formatCoverage renders the reference style range", () => {
  assert.equal(formatCoverage("2025-04-01", "2026-03-31"), "01 Apr 2025 → 31 Mar 2026");
  assert.equal(formatCoverage("bad", "2026-03-31"), "bad → 31 Mar 2026");
});

test("sourceFamily maps backend period sources", () => {
  assert.equal(sourceFamily("tally_xml"), "TALLY");
  assert.equal(sourceFamily("tally_http"), "TALLY");
  assert.equal(sourceFamily("xlsx_gl"), "GL_XLSX");
  assert.equal(sourceFamily("xlsx_baseline"), "BASELINE");
  assert.equal(sourceFamily(undefined), "—");
  assert.equal(sourceFamily("zoho"), "ZOHO");
});

test("ingestionMatchesPeriod compares report coverage when present", () => {
  const ing = { validation_report: { coverage_start: "2025-04-01", coverage_end: "2026-03-31" } };
  assert.equal(ingestionMatchesPeriod(ing, fy26), true);
  assert.equal(ingestionMatchesPeriod(ing, fy25), false);
  assert.equal(ingestionMatchesPeriod({}, fy25), true);
  assert.equal(ingestionMatchesPeriod(null, fy25), false);
});

test("datasetPillState: no period is not_started", () => {
  assert.equal(datasetPillState(null, null), "not_started");
  assert.equal(datasetPillState(null, { readiness: "READY" }), "not_started");
});

test("datasetPillState: period without ingestion is not_started, never READY", () => {
  assert.equal(datasetPillState(fy26, null), "not_started");
});

test("datasetPillState follows ingestion readiness and warnings", () => {
  assert.equal(datasetPillState(fy26, { readiness: "READY" }), "READY");
  assert.equal(datasetPillState(fy26, { readiness: "READY", warnings: ["w"] }), "READY_WITH_WARNINGS");
  assert.equal(datasetPillState(fy26, { readiness: "READY_WITH_WARNINGS" }), "READY_WITH_WARNINGS");
  assert.equal(datasetPillState(fy26, { readiness: "PARTIAL" }), "PARTIAL");
  assert.equal(datasetPillState(fy26, { readiness: "INVALID" }), "INVALID");
  assert.equal(datasetPillState(fy26, { readiness: "WHATEVER" }), "not_started");
});

test("datasetPillState ignores ingestion for a different period", () => {
  const ing = { readiness: "INVALID", validation_report: { coverage_start: "2024-04-01", coverage_end: "2025-03-31" } };
  assert.equal(datasetPillState(fy26, ing), "not_started");
});

test("buildImportRows lists periods recent first with em dash fallbacks", () => {
  const rows = buildImportRows([fy25, fy26], null);
  assert.equal(rows.length, 2);
  assert.equal(rows[0].coverage, "01 Apr 2025 → 31 Mar 2026");
  assert.equal(rows[0].family, "GL_XLSX");
  assert.equal(rows[0].entries, null);
  assert.equal(rows[0].hash, "—");
  assert.equal(rows[0].status, "VALIDATED");
  assert.equal(rows[0].messages.length, 1);
});

test("buildImportRows labels connector syncs apart from Tally XML uploads", () => {
  const [row] = buildImportRows([{ ...fy25, source: "tally_connector" }], null);
  assert.equal(row.source, "Tally Connector");
  assert.equal(row.family, "TALLY");
  assert.equal(buildImportRows([fy25], null)[0].source, "Tally XML");
});

test("buildImportRows enriches the matching period from the ingestion result", () => {
  const ing = {
    import_batch_id: 7,
    status: "ACTIVE",
    readiness: "READY_WITH_WARNINGS",
    dataset_fingerprint: "abcdef0123456789abcdef",
    warnings: ["Narration empty"],
    errors: [],
    gaps: [{ start: "2025-06-01", end: "2025-06-30" }],
    validation_report: { coverage_start: "2025-04-01", coverage_end: "2026-03-31", document_count: 12, accepted_rows: 30, parser: "xlsx_gl" },
  };
  const [row] = buildImportRows([fy26], ing);
  assert.equal(row.id, "IB-0007");
  assert.equal(row.entries, 12);
  assert.equal(row.lines, 30);
  assert.equal(row.parser, "xlsx_gl");
  assert.equal(row.fullHash, "abcdef0123456789abcdef");
  assert.equal(row.warnings, 1);
  assert.equal(row.errors, 0);
  assert.ok(row.messages.some((m) => m.tone === "warn" && m.text.includes("Narration empty")));
  assert.ok(row.messages.some((m) => m.tone === "warn" && m.text.includes("2025-06-01")));
});

test("buildImportRows marks an INVALID ingestion", () => {
  const ing = { import_batch_id: 3, readiness: "INVALID", errors: ["bad"], validation_report: { coverage_start: "2025-04-01", coverage_end: "2026-03-31" } };
  const [row] = buildImportRows([fy26], ing);
  assert.equal(row.status, "INVALID");
  assert.ok(row.messages.some((m) => m.tone === "err" && m.text === "bad"));
});

test("summarizeIngestion reads counts defensively", () => {
  assert.deepEqual(summarizeIngestion({ validation_report: { document_count: 5, accepted_rows: 9 }, warnings: [1, 2], errors: [] }), {
    documents: 5,
    lines: 9,
    warnings: 2,
    errors: 0,
  });
  assert.deepEqual(summarizeIngestion({}), { documents: null, lines: null, warnings: 0, errors: 0 });
});

test("readinessChecksFor lists nothing without ingestion", () => {
  assert.deepEqual(readinessChecksFor(null), []);
  assert.deepEqual(readinessChecksFor({}), []);
});

test("readinessChecksFor derives only backed checks", () => {
  const out = readinessChecksFor({ gaps: [{ start: "2025-06-01", end: "2025-06-30" }], baseline_coverage: { present: false, complete: false, reason: "missing" } });
  assert.deepEqual(out.map((c) => c.id), ["GAPS", "OB_BASELINE"]);
  assert.equal(out[0].state, "warn");
  assert.ok(out[0].detail.includes("2025-06-01"));
  assert.equal(out[1].state, "warn");
  const ok = readinessChecksFor({ gaps: [], baseline_coverage: { present: true, complete: true, account_count: 12 } });
  assert.equal(ok[0].state, "pass");
  assert.equal(ok[1].state, "pass");
  assert.ok(ok[1].detail.includes("12"));
});

test("summarizeChecks counts derived checks and derives fail from INVALID", () => {
  const checks = [
    { id: "GAPS", state: "warn" },
    { id: "OB_BASELINE", state: "pass" },
  ];
  assert.deepEqual(summarizeChecks(checks, { readiness: "READY" }), { pass: 1, warn: 1, fail: 0 });
  assert.deepEqual(summarizeChecks(checks, { readiness: "INVALID" }), { pass: 1, warn: 1, fail: 1 });
  assert.deepEqual(summarizeChecks(checks, null), { pass: 1, warn: 1, fail: 0 });
});

test("monthCoverage marks months inside the period and outside gaps", () => {
  const cov = monthCoverage(fy26, [{ start: "2025-06-01", end: "2025-06-30" }]);
  assert.equal(cov.length, 12);
  assert.equal(cov[0], "covered");
  assert.equal(cov[2], "gap");
  assert.equal(cov[11], "covered");
  const short = monthCoverage({ period_start: "2025-04-01", period_end: "2025-06-30" }, []);
  assert.deepEqual(short.slice(0, 4), ["covered", "covered", "covered", "gap"]);
});

test("isValidPeriodRange needs ordered ISO dates", () => {
  assert.equal(isValidPeriodRange("2025-04-01", "2026-03-31"), true);
  assert.equal(isValidPeriodRange("2026-04-01", "2025-03-31"), false);
  assert.equal(isValidPeriodRange("", "2025-03-31"), false);
});

test("defaultPeriodRange returns the Apr-Mar fiscal year of a date", () => {
  assert.deepEqual(defaultPeriodRange(new Date(Date.UTC(2026, 9, 26))), { start: "2026-04-01", end: "2027-03-31" });
  assert.deepEqual(defaultPeriodRange(new Date(Date.UTC(2026, 1, 3))), { start: "2025-04-01", end: "2026-03-31" });
});

test("supersededBatchIds merges replaced and excluded ids", () => {
  assert.deepEqual(supersededBatchIds({ source_lineage: { replaced_batch_ids: [3, 1], excluded_batch_ids: [3, 8] } }), [1, 3, 8]);
  assert.deepEqual(supersededBatchIds(null), []);
  assert.deepEqual(supersededBatchIds({ source_lineage: {} }), []);
});

test("datasetPillState reports loading / unavailable instead of not_started", () => {
  assert.equal(datasetPillState(null, null, { loading: true }), "loading");
  assert.equal(datasetPillState(null, null, { error: "boom" }), "unavailable");
  assert.equal(datasetPillState(null, null, { loading: false, error: null }), "not_started");
  assert.equal(datasetPillState(fy26, null, { loading: true }), "not_started");
});

test("buildImportRows shows the imported file, Tally company and import time", () => {
  const [xml] = buildImportRows([{ ...fy25, original_filename: "daybook.xml", imported_at: "2026-12-14T09:35:00" }], null);
  assert.equal(xml.file, "daybook.xml");
  assert.equal(xml.at, formatImportedAt("2026-12-14T09:35:00"));
  const [sync] = buildImportRows([{ ...fy25, source: "tally_connector", original_filename: "tally-connector-2025-03-31.xml", tally_company: "Acme Pvt Ltd" }], null);
  assert.equal(sync.file, "Tally company: Acme Pvt Ltd");
  assert.equal(sync.at, "—");
});

test("formatImportedAt reads naive server time as UTC", () => {
  assert.equal(formatImportedAt("2026-12-14T09:35:00", "Asia/Kolkata"), formatImportedAt("2026-12-14T09:35:00Z", "Asia/Kolkata"));
  assert.match(formatImportedAt("2026-12-14T09:35:00", "Asia/Kolkata"), /14 Dec 2026.*3:05/i);
  assert.equal(formatImportedAt(null), "—");
});
