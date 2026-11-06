import assert from "node:assert/strict";
import test from "node:test";
import {
  WORKPAPER_FLOW,
  WORKPAPER_TYPES,
  coveredTypes,
  filterWorkpapers,
  workpaperContents,
  workpaperCounts,
  workpaperRef,
  workpaperRow,
  workpaperTypeLabel,
} from "./src/lib/live/workpapers.ts";

const wp = (id, status, extra = {}) => ({
  id, organization_id: 1, engagement_id: 1, entity_id: 1, workpaper_type: "lead_schedule", name: `WP ${id}`, commentary: null,
  status, version: 1, prepared_by_user_id: 4, reviewed_by_user_id: null, locked_at: null, payload: {}, source_references: {}, professional_references: [], ...extra,
});

test("flow and registry mirror the backend", () => {
  assert.deepEqual(WORKPAPER_FLOW, ["draft", "prepared", "manager_review", "partner_review", "approved", "issued", "locked"]);
  assert.equal(WORKPAPER_TYPES.length, 34);
  assert.deepEqual(WORKPAPER_TYPES.map((t) => t.key), [
    "engagement_planning", "risk_assessment", "materiality_assessment", "sampling_plan", "schedule_iii_balance_sheet", "schedule_iii_profit_loss",
    "financial_statements_notes", "lead_schedule", "account_rollforward", "prior_period_comparison", "monthly_trends", "quarterly_trends", "receivables_ageing", "payables_ageing",
    "fixed_assets", "bank_reconciliation", "related_party", "loans_advances", "contingent_liabilities", "findings_summary", "exception_register",
    "journal_entry_testing", "gst_2b_purchases", "gstr1_sales", "gstr3b_books", "tds_26as", "tds_deductor_deductee", "tds_clause34", "pf_reconciliation",
    "pt_reconciliation", "esi_reconciliation", "evidence_index", "audit_trail", "workpaper_summary",
  ]);
  assert.equal(workpaperTypeLabel("schedule_iii_balance_sheet"), "Schedule III balance sheet");
  assert.equal(workpaperTypeLabel("custom_thing"), "custom thing");
});

test("workpaperRow pads the ref and never invents owner or date", () => {
  const row = workpaperRow(wp(5, "draft", { version: 3 }));
  assert.equal(row.ref, "WP-05");
  assert.equal(workpaperRef(120), "WP-120");
  assert.equal(row.title, "WP 5");
  assert.equal(row.category, "Lead schedule");
  assert.equal(row.version, 3);
  assert.equal(row.status, "draft");
  assert.equal(row.owner, null);
});

test("counts and filters", () => {
  const rows = [wp(1, "draft"), wp(2, "prepared"), wp(3, "manager_review"), wp(4, "partner_review"), wp(5, "approved"), wp(6, "issued"), wp(7, "locked")].map(workpaperRow);
  const c = workpaperCounts(rows);
  assert.deepEqual(c, { total: 7, draftPrepared: 2, inReview: 2, approvedIssued: 2, locked: 1 });
  assert.equal(filterWorkpapers(rows, "all").length, 7);
  assert.equal(filterWorkpapers(rows, "review").length, 2);
  assert.equal(filterWorkpapers(rows, "draft").length, 2);
});

test("coveredTypes returns the registry keys that have a workpaper", () => {
  const set = coveredTypes([workpaperRow(wp(1, "draft")), workpaperRow(wp(2, "draft", { workpaper_type: "audit_trail" }))]);
  assert.deepEqual([...set].sort(), ["audit_trail", "lead_schedule"]);
});

test("workpaperContents lists only real fields", () => {
  const lines = workpaperContents(wp(1, "draft", {
    source_references: { dataset_fingerprint: "x", source_batch_ids: [1] },
    professional_references: ["SA 230"],
    versions: [{ id: 1, version_number: 1, status: "draft", created_at: "" }],
    evidence_links: [{ id: 1 }, { id: 2 }],
    finding_links: [],
    review_notes: [{ id: 1 }],
  }));
  assert.ok(lines.includes("Type: Lead schedule"));
  assert.ok(lines.includes("Source references: dataset_fingerprint, source_batch_ids"));
  assert.ok(lines.includes("Professional references: SA 230"));
  assert.ok(lines.includes("Versions: 1"));
  assert.ok(lines.includes("Evidence links: 2"));
  assert.ok(lines.includes("Finding links: 0"));
  assert.ok(lines.includes("Review notes: 1"));
  assert.ok(!lines.some((l) => /412|F-00|RP-1/.test(l)));
});
