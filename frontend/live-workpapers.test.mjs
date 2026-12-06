import assert from "node:assert/strict";
import test from "node:test";
import {
  WORKPAPER_FLOW,
  WORKPAPER_RETURN_STATE,
  WORKPAPER_TRANSITIONS,
  WORKPAPER_TRANSITION_ROLES,
  WORKPAPER_TYPES,
  canMoveWorkpaperTo,
  coveredTypes,
  evidenceLinkLabel,
  findingLinkLabel,
  filterWorkpapers,
  nextWorkpaperStates,
  unlinkedOptions,
  linkedFileId,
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
  assert.equal(WORKPAPER_TYPES.length, 35);
  assert.deepEqual(WORKPAPER_TYPES.map((t) => t.key), [
    "engagement_planning", "risk_assessment", "materiality_assessment", "sampling_plan", "schedule_iii_balance_sheet", "schedule_iii_profit_loss",
    "financial_statements_notes", "lead_schedule", "account_rollforward", "prior_period_comparison", "monthly_trends", "quarterly_trends", "receivables_ageing", "payables_ageing",
    "fixed_assets", "bank_reconciliation", "related_party", "loans_advances", "contingent_liabilities", "findings_summary", "exception_register",
    "journal_entry_testing", "gst_2b_purchases", "gstr1_sales", "gstr3b_books", "tds_26as", "tds_deductor_deductee", "tds_clause34", "ais_reconciliation", "pf_reconciliation",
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

test("transitions mirror the backend and next states come from them", () => {
  assert.deepEqual(WORKPAPER_TRANSITIONS, {
    draft: ["prepared"],
    prepared: ["manager_review", "draft"],
    manager_review: ["partner_review", "draft"],
    partner_review: ["approved", "draft"],
    approved: ["issued", "locked", "draft"],
    issued: ["locked"],
    locked: [],
  });
  assert.deepEqual(Object.keys(WORKPAPER_TRANSITIONS), WORKPAPER_FLOW);
  assert.deepEqual(nextWorkpaperStates("draft"), ["prepared"]);
  assert.deepEqual(nextWorkpaperStates("partner_review"), ["approved", "draft"]);
  assert.deepEqual(nextWorkpaperStates("locked"), []);
  assert.deepEqual(nextWorkpaperStates("unknown"), []);
  assert.equal(WORKPAPER_RETURN_STATE, "draft");
  for (const status of ["prepared", "manager_review", "partner_review", "approved"]) assert.ok(nextWorkpaperStates(status).includes(WORKPAPER_RETURN_STATE));
  const next = nextWorkpaperStates("approved");
  next.push("bogus");
  assert.deepEqual(nextWorkpaperStates("approved"), ["issued", "locked", "draft"]);
});

test("role gating mirrors the backend transition roles", () => {
  assert.deepEqual(WORKPAPER_TRANSITION_ROLES, {
    prepared: ["admin", "partner", "manager", "preparer"],
    manager_review: ["admin", "partner", "manager"],
    partner_review: ["admin", "partner", "manager"],
    approved: ["admin", "partner"],
    issued: ["admin", "partner"],
    locked: ["admin", "partner"],
    draft: ["admin", "partner", "manager"],
  });
  const allowed = (status, role) => nextWorkpaperStates(status).filter((t) => canMoveWorkpaperTo(t, role));
  assert.deepEqual(allowed("draft", "preparer"), ["prepared"]);
  assert.deepEqual(allowed("prepared", "preparer"), []); // cannot submit to review or return to draft
  assert.deepEqual(allowed("prepared", "manager"), ["manager_review", "draft"]);
  assert.deepEqual(allowed("partner_review", "manager"), ["draft"]);
  assert.deepEqual(allowed("partner_review", "partner"), ["approved", "draft"]);
  assert.deepEqual(allowed("approved", "admin"), ["issued", "locked", "draft"]);
  assert.deepEqual(allowed("approved", "client"), []);
  assert.equal(canMoveWorkpaperTo("prepared", null), false);
  assert.equal(canMoveWorkpaperTo("constructor", "admin"), false);
  assert.deepEqual(nextWorkpaperStates("constructor"), []);
  assert.deepEqual(nextWorkpaperStates("__proto__"), []);
});

test("link labels name the evidence file or finding, falling back to the id", () => {
  const files = [{ id: 1, name: "bank-confirmation.pdf", versions: [{ id: 11, version_number: 2 }] }];
  assert.equal(evidenceLinkLabel({ evidence_file_id: 1, evidence_version_id: null }, files), "bank-confirmation.pdf");
  assert.equal(evidenceLinkLabel({ evidence_file_id: null, evidence_version_id: 11 }, files), "bank-confirmation.pdf (v2)");
  assert.equal(evidenceLinkLabel({ evidence_file_id: 9, evidence_version_id: null }, files), "Evidence #9");
  const findings = [{ id: 4, rule_name: "debtor_credit_balance", message: "Debtor has a credit balance" }];
  assert.equal(findingLinkLabel(4, findings), "debtor_credit_balance: Debtor has a credit balance");
  assert.equal(findingLinkLabel(5, findings), "Finding #5");
});

test("pickers offer only what is not yet linked to the current version", () => {
  const files = [{ id: 1 }, { id: 2 }, { id: 3 }];
  const links = [{ version_id: 7, evidence_file_id: 1 }, { version_id: 6, evidence_file_id: 2 }];
  assert.deepEqual(unlinkedOptions(files, links, 7, (l) => l.evidence_file_id).map((f) => f.id), [2, 3]);

  // A version-only link still takes its file out of the picker.
  const versioned = [{ id: 1, versions: [{ id: 10 }] }, { id: 2, versions: [{ id: 20 }, { id: 21 }] }];
  const versionLinks = [{ version_id: 7, evidence_file_id: null, evidence_version_id: 21 }];
  assert.equal(linkedFileId(versionLinks[0], versioned), 2);
  assert.deepEqual(unlinkedOptions(versioned, versionLinks, 7, (l) => linkedFileId(l, versioned)).map((f) => f.id), [1]);
});
