// Pure view-model helpers for the Workpapers page. No React / browser imports so node --test can load this file.
import type { Workpaper } from "../../types";

// Verbatim from backend/app/audit/workpapers.py WORKPAPER_STATES.
export const WORKPAPER_FLOW = ["draft", "prepared", "manager_review", "partner_review", "approved", "issued", "locked"] as const;

// Verbatim from backend/app/audit/workpapers.py WORKPAPER_TRANSITIONS (forward step listed first).
export const WORKPAPER_TRANSITIONS: Readonly<Record<string, readonly string[]>> = {
  draft: ["prepared"],
  prepared: ["manager_review", "draft"],
  manager_review: ["partner_review", "draft"],
  partner_review: ["approved", "draft"],
  approved: ["issued", "locked", "draft"],
  issued: ["locked"],
  locked: [],
};

// The backend's only backward edge; the UI takes it with a review note.
export const WORKPAPER_RETURN_STATE = "draft";

// Verbatim from backend/app/audit/workpapers.py WORKPAPER_TRANSITION_ROLES (roles allowed to move a workpaper INTO the state).
export const WORKPAPER_TRANSITION_ROLES: Readonly<Record<string, readonly string[]>> = {
  prepared: ["admin", "partner", "manager", "preparer"],
  manager_review: ["admin", "partner", "manager"],
  partner_review: ["admin", "partner", "manager"],
  approved: ["admin", "partner"],
  issued: ["admin", "partner"],
  locked: ["admin", "partner"],
  draft: ["admin", "partner", "manager"],
};

// Object.hasOwn: a status like "constructor" must not reach Object.prototype.
export const nextWorkpaperStates = (status: string): string[] => (Object.hasOwn(WORKPAPER_TRANSITIONS, status) ? [...WORKPAPER_TRANSITIONS[status]] : []);

/** Whether this role may move a workpaper into `target` (the backend also enforces SA 220 on the preparer). */
export const canMoveWorkpaperTo = (target: string, role: string | null): boolean =>
  role !== null && Object.hasOwn(WORKPAPER_TRANSITION_ROLES, target) && WORKPAPER_TRANSITION_ROLES[target].includes(role);

// Verbatim from backend/app/audit/workpapers.py WORKPAPER_REGISTRY (key, title).
export const WORKPAPER_TYPES: ReadonlyArray<{ key: string; title: string }> = [
  { key: "engagement_planning", title: "Engagement planning" },
  { key: "risk_assessment", title: "Risk assessment" },
  { key: "materiality_assessment", title: "Materiality assessment" },
  { key: "sampling_plan", title: "Sampling plan" },
  { key: "schedule_iii_balance_sheet", title: "Schedule III balance sheet" },
  { key: "schedule_iii_profit_loss", title: "Schedule III profit and loss" },
  { key: "financial_statements_notes", title: "Notes to the financial statements" },
  { key: "lead_schedule", title: "Lead schedule" },
  { key: "account_rollforward", title: "Account roll-forward" },
  { key: "prior_period_comparison", title: "Prior-period comparison" },
  { key: "monthly_trends", title: "Monthly trends" },
  { key: "quarterly_trends", title: "Quarterly trends" },
  { key: "receivables_ageing", title: "Receivables ageing" },
  { key: "payables_ageing", title: "Payables ageing" },
  { key: "fixed_assets", title: "Fixed assets" },
  { key: "bank_reconciliation", title: "Bank reconciliation" },
  { key: "related_party", title: "Related-party schedule" },
  { key: "loans_advances", title: "Loans and advances" },
  { key: "contingent_liabilities", title: "Contingent liabilities" },
  { key: "findings_summary", title: "Findings summary" },
  { key: "exception_register", title: "Exception register" },
  { key: "journal_entry_testing", title: "Journal-entry testing" },
  { key: "gst_2b_purchases", title: "GST 2B purchases reconciliation" },
  { key: "gstr1_sales", title: "GSTR-1 sales reconciliation" },
  { key: "gstr3b_books", title: "GSTR-3B books reconciliation" },
  { key: "tds_26as", title: "TDS 26AS reconciliation" },
  { key: "tds_deductor_deductee", title: "TDS deductor-deductee reconciliation" },
  { key: "tds_clause34", title: "TDS reconciliation and Clause 34" },
  { key: "ais_reconciliation", title: "AIS reconciliation" },
  { key: "pf_reconciliation", title: "PF reconciliation" },
  { key: "pt_reconciliation", title: "PT reconciliation" },
  { key: "esi_reconciliation", title: "ESI reconciliation" },
  { key: "evidence_index", title: "Evidence index" },
  { key: "audit_trail", title: "Audit trail" },
  { key: "workpaper_summary", title: "Workpaper summary" },
];

export const DEFAULT_WORKPAPER_TYPE = "schedule_iii_balance_sheet";

/** One row of GET /engagements/{id}/workpaper-readiness. */
export interface WorkpaperReadiness {
  workpaper_type: string;
  title: string;
  status: "ready" | "missing_inputs";
  missing_inputs: string[];
  /** False when no import in the product can supply the data this type needs. */
  obtainable: boolean;
}

export type TypeAvailability = "ready" | "needs_data" | "no_source";

/** An unknown row (readiness not loaded or failed) never blocks generation: the server still decides. */
export function availability(row: WorkpaperReadiness | undefined): TypeAvailability {
  if (!row || row.status === "ready") return "ready";
  return row.obtainable ? "needs_data" : "no_source";
}

export const readinessByType = (rows: ReadonlyArray<WorkpaperReadiness>): Map<string, WorkpaperReadiness> => new Map(rows.map((r) => [r.workpaper_type, r]));

/** First type that can be generated now, in registry order; the old default while readiness is unknown. */
export function defaultGenerateType(rows: ReadonlyArray<WorkpaperReadiness>): string {
  if (rows.length === 0) return DEFAULT_WORKPAPER_TYPE;
  return rows.find((r) => r.status === "ready")?.workpaper_type ?? WORKPAPER_TYPES[0].key;
}

/** What to do about one missing source named by the backend (e.g. "planning.risks"). */
export function missingInputHint(source: string): string {
  if (source.startsWith("planning.risks")) return "Add risks on the Planning page.";
  if (source.startsWith("planning.materiality")) return "Record materiality on the Planning page.";
  if (source.startsWith("planning.sampling")) return "Record a sampling plan on the Planning page.";
  if (source === "analytics.fixed_assets") return "Fill the PPE movement disclosure in Financial statements.";
  if (source === "analytics.related_party") return "Fill the related party disclosure in Financial statements.";
  if (source === "analytics.contingent_liabilities") return "Fill the contingent liabilities disclosure in Financial statements, or mark it not applicable.";
  if (source === "analytics.loans_advances") return "Import Tally books with ledgers under Loans & Advances (Asset).";
  if (source === "analytics.bank_reconciliation") return "Run a bank reconciliation on the Reconciliations page.";
  if (source.startsWith("analytics.")) return "Import a ledger and baseline for this period first.";
  if (source.startsWith("financial_statements")) return "Release a financial statement draft with notes.";
  if (source === "findings") return "Run scrutiny for this period.";
  if (source === "journal_entries") return "Import a ledger with journal entries.";
  if (source.startsWith("reconciliations.")) return "Run the matching reconciliation.";
  if (source.startsWith("tds.")) return "Run a TDS reconciliation.";
  if (source === "evidence") return "Upload evidence to the evidence room.";
  if (source === "audit_activity") return "Record some activity on this engagement first.";
  if (source === "workpapers") return "Create at least one workpaper first.";
  return `Needs ${source}.`;
}

/** Distinct hints for a list of missing sources, in order. */
export const missingInputHints = (sources: ReadonlyArray<string>): string[] => [...new Set(sources.map(missingInputHint))];

export type WorkpaperFilter = "all" | "draft" | "review";

export interface WorkpaperRow {
  id: number;
  ref: string;
  title: string;
  type: string;
  category: string;
  version: number;
  status: string;
  /** The API returns user ids only (no names), so no owner is ever shown. */
  owner: null;
}

export const workpaperRef = (id: number) => `WP-${String(id).padStart(2, "0")}`;

export function workpaperTypeLabel(key: string): string {
  return WORKPAPER_TYPES.find((t) => t.key === key)?.title ?? key.replace(/_/g, " ");
}

export function workpaperRow(w: Workpaper): WorkpaperRow {
  return { id: w.id, ref: workpaperRef(w.id), title: w.name, type: w.workpaper_type, category: workpaperTypeLabel(w.workpaper_type), version: w.version, status: w.status, owner: null };
}

export function workpaperCounts(rows: ReadonlyArray<Pick<WorkpaperRow, "status">>) {
  const n = (states: string[]) => rows.filter((r) => states.includes(r.status)).length;
  return {
    total: rows.length,
    draftPrepared: n(["draft", "prepared"]),
    inReview: n(["manager_review", "partner_review"]),
    approvedIssued: n(["approved", "issued"]),
    locked: n(["locked"]),
  };
}

export function filterWorkpapers<T extends Pick<WorkpaperRow, "status">>(rows: ReadonlyArray<T>, filter: WorkpaperFilter): T[] {
  if (filter === "draft") return rows.filter((r) => r.status === "draft" || r.status === "prepared");
  if (filter === "review") return rows.filter((r) => r.status === "manager_review" || r.status === "partner_review");
  return [...rows];
}

export function coveredTypes(rows: ReadonlyArray<Pick<WorkpaperRow, "type">>): Set<string> {
  return new Set(rows.map((r) => r.type));
}

type WorkpaperDetail = Workpaper & { review_notes?: unknown[] };

// Real fields only; counts appear when the API supplied the list.
export function workpaperContents(w: WorkpaperDetail): string[] {
  const lines = [`Type: ${workpaperTypeLabel(w.workpaper_type)}`];
  const refs = Object.keys(w.source_references ?? {});
  lines.push(refs.length ? `Source references: ${refs.join(", ")}` : "Source references: none recorded");
  const prof = w.professional_references ?? [];
  if (prof.length) lines.push(`Professional references: ${prof.join(", ")}`);
  if (w.versions) lines.push(`Versions: ${w.versions.length}`);
  if (w.evidence_links) lines.push(`Evidence links: ${w.evidence_links.length}`);
  if (w.finding_links) lines.push(`Finding links: ${w.finding_links.length}`);
  if (w.review_notes) lines.push(`Review notes: ${w.review_notes.length}`);
  return lines;
}

// ---- evidence and finding links ----
type EvidenceFileOption = { id: number; name: string; versions?: ReadonlyArray<{ id: number; version_number: number }> };
type FindingOption = { id: number; rule_name: string; message: string };

/** The file name a link points at; a version-only link names its file and version. */
export function evidenceLinkLabel(link: { evidence_file_id: number | null; evidence_version_id: number | null }, files: ReadonlyArray<EvidenceFileOption>): string {
  const byFile = files.find((f) => f.id === link.evidence_file_id);
  if (byFile) return byFile.name;
  for (const file of files) {
    const version = file.versions?.find((v) => v.id === link.evidence_version_id);
    if (version) return `${file.name} (v${version.version_number})`;
  }
  return `Evidence #${link.evidence_file_id ?? link.evidence_version_id}`;
}

export function findingOptionLabel(finding: FindingOption): string {
  const text = `${finding.rule_name}: ${finding.message}`;
  return text.length > 90 ? `${text.slice(0, 89)}…` : text;
}

export function findingLinkLabel(exceptionId: number, findings: ReadonlyArray<FindingOption>): string {
  const finding = findings.find((f) => f.id === exceptionId);
  return finding ? findingOptionLabel(finding) : `Finding #${exceptionId}`;
}

/** Options not yet linked to this workpaper version, so the picker never offers a duplicate the server refuses. */
/** The evidence file a link points at; a version-only link names the file through that version. */
export function linkedFileId(
  link: { evidence_file_id: number | null; evidence_version_id: number | null },
  files: ReadonlyArray<{ id: number; versions?: ReadonlyArray<{ id: number }> }>,
): number | null {
  if (link.evidence_file_id !== null) return link.evidence_file_id;
  return files.find((f) => f.versions?.some((v) => v.id === link.evidence_version_id))?.id ?? null;
}

export function unlinkedOptions<T extends { id: number }, L extends { version_id: number | null }>(
  options: ReadonlyArray<T>,
  links: ReadonlyArray<L>,
  versionId: number | null,
  linkedId: (link: L) => number | null,
): T[] {
  const taken = new Set(links.filter((l) => l.version_id === versionId).map(linkedId));
  return options.filter((o) => !taken.has(o.id));
}
