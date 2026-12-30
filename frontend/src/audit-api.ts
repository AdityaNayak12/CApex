import type { TrialBalanceMapping, TrialBalancePreview } from "./lib/live/trial-balance";
import type {
  TallySync,
  BankLedger,
  AccountDetails,
  AuditTask,
  AccountMapping,
  AnalyticsReport,
  EvidenceFile,
  EvidenceComment,
  EvidenceFolder,
  EvidenceLink,
  EvidenceRequest,
  EvidenceRequestInput,
  EvidenceRoom,
  EvidenceTargetType,
  Exception,
  Finding,
  FindingsSummary,
  Engagement,
  Entity,
  EngagementCreateInput,
  EngagementMember,
  EngagementPerson,
  EngagementUpdateInput,
  MaterialityAssessment,
  PlanningChecklistItem,
  PlanningResponse,
  PlanningRole,
  PlanningStatus,
  RiskAssessment,
  SamplingPlan,
  Reconciliation,
  ReconciliationException,
  ReconciliationKind,
  ReconciliationStatus,
  EngagementActivity,
  Workpaper,
  WorkpaperEvidenceLink,
  WorkpaperFindingLink,
  WorkpaperGenerationResult,
  AuditPack,
  ReviewPoint,
  Control,
  ControlDeficiency,
  ControlQuestionnaire,
  ControlTest,
  ConnectorToken,
  ConnectorTokenCreated,
  TeamInvite,
  TeamUser,
  IssuedLink,
} from "./types";
import type { ControlInput, ControlTestInput, DeficiencyInput } from "./lib/live/controls";
import { formatErrorDetail } from "./lib/error-detail.ts";
import type { ReviewPointInput } from "./lib/live/review";
import type { WorkpaperReadiness } from "./lib/live/workpapers";
import type { PreviewSheet } from "./lib/preview";
import { followJob, settleJob } from "./lib/live/jobs.ts";
import type { AisException, AisExceptionState, AisMappings, AisPartyLinks, AisRun, AisSource } from "./lib/live/ais";
import type { TdsChallanSource, TdsClause34, TdsException, TdsExceptionState, TdsLedger, TdsRulePack, TdsRun, TdsSourceFile } from "./lib/live/tds";
import type { PayrollException, PayrollExceptionState, PayrollLedger, PayrollRulePack, PayrollRun, PayrollScheme, PayrollSource, PayrollTaxSchedule } from "./lib/live/payroll";
import type { FsAdjustment, FsAdjustmentKind, FsAdjustmentLine, FsApprovalMeeting, FsDisclosure, FsDraft, FsDraftComparison, FsFormatPack, FsMappingRow, FsPayload, FsReclassOverride, FsStatements } from "./lib/live/financials";
import type { AppNotification } from "./lib/live/notifications";
import type { SearchResult } from "./lib/live/search";

export type AuthFetch = (url: string, options?: RequestInit) => Promise<Response>;

const RECONCILIATION_KINDS: readonly ReconciliationKind[] = [
  "gst_2b_purchases", "gstr1_sales", "gstr3b_books", "tds_26as",
  "tds_deductor_deductee", "pf", "pt", "esi", "bank",
];

export const isReconciliationKind = (value: string): value is ReconciliationKind =>
  RECONCILIATION_KINDS.includes(value as ReconciliationKind);

const PLANNING_TRANSITIONS: Record<PlanningStatus, PlanningStatus[]> = {
  draft: ["prepared"],
  prepared: ["under_review"],
  under_review: ["approved", "draft"],
  approved: ["locked"],
  locked: [],
};

const TRANSITION_ROLES: Record<PlanningStatus, PlanningRole[]> = {
  prepared: ["admin", "partner", "manager", "preparer"],
  under_review: ["admin", "partner", "manager", "preparer"],
  approved: ["admin", "partner"],
  draft: ["admin", "partner", "manager"],
  locked: ["admin", "partner"],
};

export function nextPlanningActions(status: string, role: string): PlanningStatus[] {
  const transitions = PLANNING_TRANSITIONS[status as PlanningStatus] || [];
  return transitions.filter((target) => TRANSITION_ROLES[target].includes(role as PlanningRole));
}

export const isLatestPlanningRequest = (requestId: number, currentRequestId: number) => requestId === currentRequestId;

export function engagementUpdatePayload(form: { name: string; period_start: string; period_end: string }): EngagementUpdateInput {
  return {
    name: form.name.trim(),
    period_start: form.period_start || null,
    period_end: form.period_end || null,
  };
}

export const planningActionPath = (target: PlanningStatus) => ({
  prepared: "prepare",
  under_review: "submit",
  approved: "approve",
  draft: "reject",
  locked: "lock",
}[target]);

const EVIDENCE_REQUEST_ACTIONS: Record<string, string[]> = {
  requested: ["uploaded", "not_applicable"],
  not_applicable: ["requested"],
  uploaded: ["under_review", "rejected"],
  under_review: ["accepted", "rejected"],
  rejected: ["resubmitted"],
  resubmitted: ["under_review"],
  accepted: [],
};

export const nextEvidenceRequestActions = (status: string) => EVIDENCE_REQUEST_ACTIONS[status] || [];

export function canStartEvidenceReview(request: EvidenceRequest, file: EvidenceFile | undefined): boolean {
  const latest = file?.versions.at(-1);
  if (!latest || request.evidence_file_id !== file?.id) return false;
  if (request.status === "uploaded") return true;
  return request.status === "resubmitted"
    && request.rejected_version_id !== null
    && latest.id !== request.rejected_version_id
    && latest.version_number > (file.versions.find((version) => version.id === request.rejected_version_id)?.version_number ?? 0);
}

const endpoint = (baseUrl: string, path: string) => `${baseUrl.replace(/\/$/, "")}${path}`;

async function failure(response: Response): Promise<Error> {
  const body = await response.json().catch(() => null) as { detail?: unknown } | null;
  // Validation errors arrive as a list and ingestion failures as an object; both used to collapse to "Request failed".
  return new Error(formatErrorDetail(body?.detail, "Request failed", response.status));
}

async function requestJson<T>(authFetch: AuthFetch, url: string, options?: RequestInit): Promise<T> {
  const response = await authFetch(url, options);
  if (response.ok) return response.json() as Promise<T>;
  throw await failure(response);
}

/** A capped list: the rows sent plus the server's full match count (X-Total-Count). */
export type Paged<T> = { rows: T[]; total: number };

async function requestPage<T>(authFetch: AuthFetch, url: string): Promise<Paged<T>> {
  const response = await authFetch(url);
  if (!response.ok) throw await failure(response);
  const rows = (await response.json()) as T[];
  const total = Number(response.headers.get("X-Total-Count"));
  return { rows, total: Number.isFinite(total) && total >= rows.length ? total : rows.length };
}

const json = (body: unknown): RequestInit => ({
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});

export function listEntities(baseUrl: string, authFetch: AuthFetch) {
  return requestJson<Entity[]>(authFetch, endpoint(baseUrl, "/entities"));
}

export function parseGstin(baseUrl: string, authFetch: AuthFetch, gstin: string) {
  return requestJson<{ gstin: string; state_code: string; state: string; pan_holder: string; constitution_hint: string | null }>(authFetch, endpoint(baseUrl, "/gstin/parse"), json({ gstin }));
}

export function listSectors(baseUrl: string, authFetch: AuthFetch) {
  return requestJson<{ id: string; label: string }[]>(authFetch, endpoint(baseUrl, "/sectors"));
}

export function createEntity(
  baseUrl: string,
  authFetch: AuthFetch,
  payload: { name: string; materiality_threshold: number; gstin?: string; sector?: string; rule_pack?: string; parent_entity_id?: number; tan?: string },
) {
  return requestJson<Entity>(authFetch, endpoint(baseUrl, "/entities"), json(payload));
}

// Only the fields sent change; null clears gstin, sector, rule_pack or constitution (never materiality).
export function updateEntity(
  baseUrl: string,
  authFetch: AuthFetch,
  entityId: number,
  payload: { name?: string; materiality_threshold?: number; pan?: string | null; gstin?: string | null; sector?: string | null; rule_pack?: string | null; constitution?: string | null; parent_entity_id?: number | null; tan?: string | null; contact_name?: string | null; contact_email?: string | null; contact_phone?: string | null },
) {
  return requestJson<Entity>(authFetch, endpoint(baseUrl, `/entities/${entityId}`), { ...json(payload), method: "PATCH" });
}

export function listEngagements(baseUrl: string, authFetch: AuthFetch) {
  return requestJson<Engagement[]>(authFetch, endpoint(baseUrl, "/engagements"));
}

export interface FindingsQuery {
  status?: string;
  severityBucket?: string;
  pack?: string;
  q?: string;
  sort?: "id" | "severity";
  limit?: number;
  offset?: number;
  /** On a group engagement, only this branch's findings. */
  branchEntityId?: number;
}

export function listFindings(baseUrl: string, authFetch: AuthFetch, engagementId: number, query: FindingsQuery = {}) {
  const params = new URLSearchParams();
  if (query.status) params.set("status", query.status);
  if (query.severityBucket) params.set("severity_bucket", query.severityBucket);
  if (query.pack) params.set("pack", query.pack);
  if (query.q) params.set("q", query.q);
  if (query.sort) params.set("sort", query.sort);
  if (query.limit !== undefined) params.set("limit", String(query.limit));
  if (query.offset) params.set("offset", String(query.offset));
  if (query.branchEntityId !== undefined) params.set("branch_entity_id", String(query.branchEntityId));
  const qs = params.toString();
  return requestPage<Finding>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/findings${qs ? `?${qs}` : ""}`));
}

export function getFinding(baseUrl: string, authFetch: AuthFetch, engagementId: number, findingId: number) {
  return requestJson<Finding>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/findings/${findingId}`));
}

export function getFindingsSummary(baseUrl: string, authFetch: AuthFetch, engagementId: number, branchEntityId?: number) {
  const qs = branchEntityId === undefined ? "" : `?branch_entity_id=${branchEntityId}`;
  return requestJson<FindingsSummary>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/findings/summary${qs}`));
}

export function getAnalytics(baseUrl: string, authFetch: AuthFetch, engagementId: number, signal?: AbortSignal) {
  return requestJson<AnalyticsReport>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/analytics`), { signal });
}

export function listReconciliations(baseUrl: string, authFetch: AuthFetch, engagementId: number, includeDiscarded = false) {
  return requestJson<Reconciliation[]>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/reconciliations${includeDiscarded ? "?include_discarded=true" : ""}`));
}

export function listWorkpapers(baseUrl: string, authFetch: AuthFetch, engagementId: number) {
  return requestJson<Workpaper[]>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/workpapers`));
}

export function getWorkpaperReadiness(baseUrl: string, authFetch: AuthFetch, engagementId: number) {
  return requestJson<WorkpaperReadiness[]>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/workpaper-readiness`));
}

export function listReviewPoints(baseUrl: string, authFetch: AuthFetch, engagementId: number) {
  return requestJson<ReviewPoint[]>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/review-queue`));
}

export function transitionReviewPoint(baseUrl: string, authFetch: AuthFetch, engagementId: number, reviewPointId: number, status: string, resolution?: string) {
  return requestJson<ReviewPoint>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/review-queue/${reviewPointId}`), {
    ...json({ status, resolution }),
    method: "PATCH",
  });
}

export function createReviewPoint(baseUrl: string, authFetch: AuthFetch, engagementId: number, payload: ReviewPointInput) {
  return requestJson<ReviewPoint>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/review-queue`), json(payload));
}

export function listControls(baseUrl: string, authFetch: AuthFetch, engagementId: number) {
  return requestJson<ControlQuestionnaire[]>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/controls`));
}

export function createQuestionnaire(baseUrl: string, authFetch: AuthFetch, engagementId: number, title: string) {
  return requestJson<ControlQuestionnaire>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/controls/questionnaires`), json({ title }));
}

export function createControl(baseUrl: string, authFetch: AuthFetch, engagementId: number, questionnaireId: number, payload: ControlInput) {
  return requestJson<Control>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/controls/questionnaires/${questionnaireId}/controls`), json(payload));
}

export function createControlTest(baseUrl: string, authFetch: AuthFetch, engagementId: number, controlId: number, payload: ControlTestInput) {
  return requestJson<ControlTest>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/controls/${controlId}/tests`), json(payload));
}

export function createDeficiency(baseUrl: string, authFetch: AuthFetch, engagementId: number, controlId: number, payload: DeficiencyInput) {
  return requestJson<ControlDeficiency>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/controls/${controlId}/deficiencies`), json(payload));
}

export function updateDeficiency(baseUrl: string, authFetch: AuthFetch, engagementId: number, deficiencyId: number, payload: { status?: string; remediation_plan?: string; due_date?: string }) {
  return requestJson<ControlDeficiency>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/controls/deficiencies/${deficiencyId}`), { ...json(payload), method: "PATCH" });
}

export function approveEngagement(baseUrl: string, authFetch: AuthFetch, engagementId: number) {
  return requestJson<Pick<Engagement, "id" | "status" | "approved_by_user_id">>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/approve`), json({}));
}

export function lockEngagement(baseUrl: string, authFetch: AuthFetch, engagementId: number) {
  return requestJson<Pick<Engagement, "id" | "status" | "locked_by_user_id">>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/lock`), json({}));
}

export function createWorkpaper(baseUrl: string, authFetch: AuthFetch, engagementId: number, payload: { workpaper_type: string; name?: string }) {
  return requestJson<Workpaper | WorkpaperGenerationResult>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/workpapers`), json(payload));
}

export function updateWorkpaper(baseUrl: string, authFetch: AuthFetch, engagementId: number, workpaperId: number, payload: { status?: string; name?: string; commentary?: string }) {
  return requestJson<Workpaper>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/workpapers/${workpaperId}`), { ...json(payload), method: "PATCH" });
}

export function addWorkpaperEvidenceLink(baseUrl: string, authFetch: AuthFetch, engagementId: number, workpaperId: number, evidenceFileId: number, versionId?: number) {
  return requestJson<WorkpaperEvidenceLink>(
    authFetch,
    endpoint(baseUrl, `/engagements/${engagementId}/workpapers/${workpaperId}/evidence-links`),
    json({ evidence_file_id: evidenceFileId, version_id: versionId ?? null }),
  );
}

export function addWorkpaperFindingLink(baseUrl: string, authFetch: AuthFetch, engagementId: number, workpaperId: number, exceptionId: number, versionId?: number) {
  return requestJson<WorkpaperFindingLink>(
    authFetch,
    endpoint(baseUrl, `/engagements/${engagementId}/workpapers/${workpaperId}/finding-links`),
    json({ exception_id: exceptionId, version_id: versionId ?? null }),
  );
}

export function addWorkpaperReviewNote(baseUrl: string, authFetch: AuthFetch, engagementId: number, workpaperId: number, body: string, versionId?: number) {
  return requestJson<{ id: number; workpaper_id: number; version_id: number | null; author_user_id: number; body: string; created_at: string }>(
    authFetch,
    endpoint(baseUrl, `/engagements/${engagementId}/workpapers/${workpaperId}/review-notes`),
    json({ body, version_id: versionId ?? null }),
  );
}

export type WorkpaperExportKind = "pdf" | "xlsx" | "zip";

export async function exportWorkpaper(baseUrl: string, authFetch: AuthFetch, engagementId: number, workpaperId: number, kind: WorkpaperExportKind): Promise<Blob> {
  const response = await authFetch(endpoint(baseUrl, `/engagements/${engagementId}/workpapers/${workpaperId}/export/${kind}`));
  if (!response.ok) throw await failure(response);
  return response.blob();
}

export async function previewWorkpaperSheets(baseUrl: string, authFetch: AuthFetch, engagementId: number, workpaperId: number): Promise<PreviewSheet[]> {
  const body = await requestJson<{ sheets: PreviewSheet[] }>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/workpapers/${workpaperId}/preview/sheets`));
  return body.sheets;
}

export function listNotifications(baseUrl: string, authFetch: AuthFetch) {
  return requestJson<{ unread: number; items: AppNotification[] }>(authFetch, endpoint(baseUrl, "/notifications"));
}

export function markNotificationsRead(baseUrl: string, authFetch: AuthFetch) {
  return requestJson<{ unread: number }>(authFetch, endpoint(baseUrl, "/notifications/read"), json({}));
}

export function searchEngagement(baseUrl: string, authFetch: AuthFetch, engagementId: number, query: string) {
  return requestJson<{ results: SearchResult[] }>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/search?q=${encodeURIComponent(query)}`));
}

export function listAuditPacks(baseUrl: string, authFetch: AuthFetch, engagementId: number) {
  return requestJson<AuditPack[]>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/audit-packs`));
}

export function buildAuditPack(baseUrl: string, authFetch: AuthFetch, engagementId: number) {
  return requestJson<AuditPack>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/audit-packs`), json({}));
}

export function setAuditPackOpinion(baseUrl: string, authFetch: AuthFetch, engagementId: number, packId: number, payload: { opinion_type: string; metadata?: Record<string, unknown>; sa_700?: Record<string, unknown>; sa_705?: Record<string, unknown>; sa_706?: Record<string, unknown>; udin?: Record<string, unknown> }) {
  return requestJson<AuditPack>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/audit-packs/${packId}/opinion`), { ...json(payload), method: "PATCH" });
}

export function approveAuditPack(baseUrl: string, authFetch: AuthFetch, engagementId: number, packId: number) {
  return requestJson<AuditPack>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/audit-packs/${packId}/approve`), json({}));
}

export function issueAuditPack(baseUrl: string, authFetch: AuthFetch, engagementId: number, packId: number) {
  return requestJson<AuditPack>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/audit-packs/${packId}/issue`), json({}));
}

export function lockAuditPack(baseUrl: string, authFetch: AuthFetch, engagementId: number, packId: number) {
  return requestJson<AuditPack>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/audit-packs/${packId}/lock`), json({}));
}

export type AuditPackExportKind = "pdf" | "xlsx" | "zip";

export async function exportAuditPackFile(baseUrl: string, authFetch: AuthFetch, engagementId: number, packId: number, kind: AuditPackExportKind): Promise<{ blob: Blob; contentDisposition: string | null }> {
  const response = await authFetch(endpoint(baseUrl, `/engagements/${engagementId}/audit-packs/${packId}/export/${kind}`));
  if (!response.ok) {
    throw await failure(response);
  }
  return { blob: await response.blob(), contentDisposition: response.headers.get("Content-Disposition") };
}

export async function exportAuditPack(baseUrl: string, authFetch: AuthFetch, engagementId: number, packId: number, kind: AuditPackExportKind): Promise<Blob> {
  return (await exportAuditPackFile(baseUrl, authFetch, engagementId, packId, kind)).blob;
}

export function createReconciliation(baseUrl: string, authFetch: AuthFetch, engagementId: number, payload: { kind: ReconciliationKind; source_rows: Array<Record<string, unknown>>; book_rows: Array<Record<string, unknown>>; idempotency_key?: string }) {
  return requestJson<Reconciliation>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/reconciliations`), json(payload));
}

export function importReconciliation(baseUrl: string, authFetch: AuthFetch, engagementId: number, kind: ReconciliationKind, sourceFiles: File[], bookFiles: File[] = [], idempotencyKey?: string, bookLedgerId?: number | null, tolerance?: { amount: string }, booksFromTally = false) {
  const form = new FormData();
  form.append("kind", kind);
  // Several statutory files (e.g. one GSTR-2B per month) make one reconciliation.
  if (sourceFiles.length === 1) form.append("file", sourceFiles[0]);
  else for (const file of sourceFiles) form.append("files", file);
  if (kind === "bank") {
    form.append("adapter", "bank_statement");
    if (bookLedgerId != null) form.append("book_ledger_id", String(bookLedgerId));
  }
  if (tolerance) form.append("amount_tolerance", tolerance.amount);
  // Several books files (e.g. a purchase register per quarter) make one books side.
  for (const file of bookFiles) form.append("book_file", file);
  if (!bookFiles.length && booksFromTally) form.append("books_from_tally", "true");
  if (idempotencyKey?.trim()) form.append("idempotency_key", idempotencyKey.trim());
  return requestJson<Reconciliation>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/reconciliations/import`), { method: "POST", body: form });
}

export async function exportReconciliation(baseUrl: string, authFetch: AuthFetch, engagementId: number, reconciliationId: number): Promise<Blob> {
  const response = await authFetch(endpoint(baseUrl, `/engagements/${engagementId}/reconciliations/${reconciliationId}/export`));
  if (!response.ok) throw new Error(`Export failed (HTTP ${response.status})`);
  return response.blob();
}

export function listBankLedgers(baseUrl: string, authFetch: AuthFetch, engagementId: number) {
  return requestJson<BankLedger[]>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/reconciliations/bank-ledgers`));
}

export function addReconciliationBooks(baseUrl: string, authFetch: AuthFetch, engagementId: number, reconciliationId: number, bookFiles: File[]) {
  const form = new FormData();
  for (const file of bookFiles) form.append("book_file", file);
  return requestJson<Reconciliation>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/reconciliations/${reconciliationId}/books`), { method: "POST", body: form });
}

export function discardReconciliation(baseUrl: string, authFetch: AuthFetch, engagementId: number, reconciliationId: number, reason: string) {
  return requestJson<Reconciliation>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/reconciliations/${reconciliationId}/discard`), json({ reason }));
}

export function transitionReconciliation(baseUrl: string, authFetch: AuthFetch, engagementId: number, reconciliationId: number, status: ReconciliationStatus, note?: string) {
  return requestJson<Reconciliation>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/reconciliations/${reconciliationId}`), {
    ...json({ status, note }),
    method: "PATCH",
  });
}

export function getReconciliation(baseUrl: string, authFetch: AuthFetch, engagementId: number, reconciliationId: number) {
  return requestJson<Reconciliation>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/reconciliations/${reconciliationId}`));
}

export function runReconciliation(baseUrl: string, authFetch: AuthFetch, engagementId: number, reconciliationId: number) {
  return requestJson<Reconciliation>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/reconciliations/${reconciliationId}/run`), { method: "POST" });
}

export function updateReconciliationException(baseUrl: string, authFetch: AuthFetch, engagementId: number, reconciliationId: number, exceptionId: number, payload: { status?: "open" | "reviewed" | "resolved" | "accepted"; resolution?: string | null; explanation?: string | null }) {
  return requestJson<ReconciliationException>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/reconciliations/${reconciliationId}/exceptions/${exceptionId}`), {
    ...json(payload),
    method: "PATCH",
  });
}

export function listTdsRulePacks(baseUrl: string, authFetch: AuthFetch) {
  return requestJson<TdsRulePack[]>(authFetch, endpoint(baseUrl, "/tds/rule-packs"));
}

export function listTdsLedgers(baseUrl: string, authFetch: AuthFetch, engagementId: number) {
  return requestJson<TdsLedger[]>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/tds/ledgers`));
}

export function setTdsNatureMapping(baseUrl: string, authFetch: AuthFetch, engagementId: number, payload: { ledger_account_id: number; nature_code: string | null; rationale: string }) {
  return requestJson<{ ledger_account_id: number; nature_code: string | null }>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/tds/nature-mappings`), { ...json(payload), method: "PUT" });
}

export function listTdsChallans(baseUrl: string, authFetch: AuthFetch, engagementId: number) {
  return requestJson<TdsChallanSource[]>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/tds/challans`));
}

export type ClientTbLine = { ledger_account_id: number | null; name: string; row_number: number | null; client_closing: number | null; books_closing: number | null; difference: number; status: "agrees" | "differs" | "missing_in_client_tb" | "missing_in_books" | "not_in_books" };
export type ClientTbComparison = { filename: string; lines: ClientTbLine[]; counts: Partial<Record<ClientTbLine["status"], number>>; finding_count: number };

// Agrees the client's closing trial balance to the books; each difference is raised as a finding.
export function compareClientTrialBalance(baseUrl: string, authFetch: AuthFetch, engagementId: number, file: File) {
  const form = new FormData();
  form.append("file", file);
  return requestJson<ClientTbComparison>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/analytics/client-trial-balance`), { method: "POST", body: form });
}

export function uploadTdsChallans(baseUrl: string, authFetch: AuthFetch, engagementId: number, files: File[]) {
  const form = new FormData();
  for (const file of files) form.append("files", file);
  return requestJson<TdsChallanSource[]>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/tds/challans`), { method: "POST", body: form });
}

export async function deleteTdsSource(baseUrl: string, authFetch: AuthFetch, engagementId: number, sourceId: number) {
  const response = await authFetch(endpoint(baseUrl, `/engagements/${engagementId}/tds/sources/${sourceId}`), { method: "DELETE" });
  if (!response.ok) throw new Error(`Remove failed (HTTP ${response.status})`);
}

export type FsPriorYear = { prior_release_version: number | null; uploaded: { filename: string | null; lines: number; uploaded_at: string | null } | null; source: "prior_release" | "signed_statements" | null };

export function getFsPriorYear(baseUrl: string, authFetch: AuthFetch, engagementId: number) {
  return requestJson<FsPriorYear>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/financials/prior-year`));
}

export async function downloadFsPriorYearTemplate(baseUrl: string, authFetch: AuthFetch, engagementId: number): Promise<Blob> {
  const response = await authFetch(endpoint(baseUrl, `/engagements/${engagementId}/financials/prior-year/template`));
  if (!response.ok) throw new Error(`Download failed (HTTP ${response.status})`);
  return response.blob();
}

export function uploadFsPriorYear(baseUrl: string, authFetch: AuthFetch, engagementId: number, file: File) {
  const form = new FormData();
  form.append("file", file);
  return requestJson<FsPriorYear>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/financials/prior-year`), { method: "POST", body: form });
}

export async function deleteFsPriorYear(baseUrl: string, authFetch: AuthFetch, engagementId: number) {
  const response = await authFetch(endpoint(baseUrl, `/engagements/${engagementId}/financials/prior-year`), { method: "DELETE" });
  if (!response.ok) throw new Error(`Remove failed (HTTP ${response.status})`);
}

export function listTdsFiles(baseUrl: string, authFetch: AuthFetch, engagementId: number, kind: "statements" | "form26as") {
  return requestJson<TdsSourceFile[]>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/tds/${kind}`));
}

export function uploadTdsStatement(baseUrl: string, authFetch: AuthFetch, engagementId: number, file: File, filedOn: string) {
  const form = new FormData();
  form.append("file", file);
  form.append("filed_on", filedOn);
  return requestJson<TdsSourceFile>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/tds/statements`), { method: "POST", body: form });
}

export function uploadTdsForm26as(baseUrl: string, authFetch: AuthFetch, engagementId: number, files: File[], asOf: string, password?: string) {
  const form = new FormData();
  for (const file of files) form.append("files", file);
  form.append("as_of", asOf);
  if (password) form.append("password", password);
  return requestJson<TdsSourceFile[]>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/tds/form26as`), { method: "POST", body: form });
}

export function getTdsClause34(baseUrl: string, authFetch: AuthFetch, engagementId: number, runId: number) {
  return requestJson<TdsClause34>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/tds/runs/${runId}/clause34`));
}

export async function exportTdsClause34(baseUrl: string, authFetch: AuthFetch, engagementId: number, runId: number): Promise<Blob> {
  const response = await authFetch(endpoint(baseUrl, `/engagements/${engagementId}/tds/runs/${runId}/clause34?format=xlsx`));
  if (!response.ok) throw new Error(`Export failed (HTTP ${response.status})`);
  return response.blob();
}

export function listTdsRuns(baseUrl: string, authFetch: AuthFetch, engagementId: number) {
  return requestJson<TdsRun[]>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/tds/runs`));
}

export function getTdsRun(baseUrl: string, authFetch: AuthFetch, engagementId: number, runId: number) {
  return requestJson<TdsRun>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/tds/runs/${runId}`));
}

export function createTdsRun(baseUrl: string, authFetch: AuthFetch, engagementId: number, asOf?: string) {
  return requestJson<TdsRun>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/tds/runs`), json(asOf ? { as_of: asOf } : {}));
}

export function updateTdsException(baseUrl: string, authFetch: AuthFetch, engagementId: number, exceptionId: number, payload: { state: TdsExceptionState; rationale: string }) {
  return requestJson<TdsException>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/tds/exceptions/${exceptionId}`), { ...json(payload), method: "PATCH" });
}

// PF & ESI (backend: app/routers/payroll.py). The payroll register is shared; returns, challans and runs are per scheme.
const payrollUrl = (baseUrl: string, engagementId: number, path: string) => endpoint(baseUrl, `/engagements/${engagementId}/payroll${path}`);

export function listPayrollRulePacks(baseUrl: string, authFetch: AuthFetch) {
  return requestJson<PayrollRulePack[]>(authFetch, endpoint(baseUrl, "/payroll/rule-packs"));
}

export function listPayrollSources(baseUrl: string, authFetch: AuthFetch, engagementId: number, scheme: PayrollScheme) {
  return requestJson<PayrollSource[]>(authFetch, payrollUrl(baseUrl, engagementId, `/${scheme}/sources`));
}

export function uploadPayrollRegister(baseUrl: string, authFetch: AuthFetch, engagementId: number, files: File[]) {
  const form = new FormData();
  for (const file of files) form.append("files", file);
  return requestJson<PayrollSource[]>(authFetch, payrollUrl(baseUrl, engagementId, "/register"), { method: "POST", body: form });
}

export function uploadPayrollReturn(baseUrl: string, authFetch: AuthFetch, engagementId: number, scheme: PayrollScheme, file: File, wageMonth: string) {
  const form = new FormData();
  form.append("file", file);
  if (wageMonth) form.append("wage_month", wageMonth); // a portal PDF names its own month
  return requestJson<PayrollSource[]>(authFetch, payrollUrl(baseUrl, engagementId, `/${scheme}/returns`), { method: "POST", body: form });
}

export function uploadPayrollChallans(baseUrl: string, authFetch: AuthFetch, engagementId: number, scheme: PayrollScheme, files: File[]) {
  const form = new FormData();
  for (const file of files) form.append("files", file);
  return requestJson<PayrollSource[]>(authFetch, payrollUrl(baseUrl, engagementId, `/${scheme}/challans`), { method: "POST", body: form });
}

export async function deletePayrollSource(baseUrl: string, authFetch: AuthFetch, engagementId: number, scheme: PayrollScheme, sourceId: number) {
  const response = await authFetch(payrollUrl(baseUrl, engagementId, `/${scheme}/sources/${sourceId}`), { method: "DELETE" });
  if (!response.ok) throw new Error(`Remove failed (HTTP ${response.status})`);
}

/** The payroll ledgers or, with `search`, the other ledgers whose name contains it. */
export function listPayrollLedgers(baseUrl: string, authFetch: AuthFetch, engagementId: number, search = "") {
  return requestJson<PayrollLedger[]>(authFetch, payrollUrl(baseUrl, engagementId, `/ledgers${search ? `?search=${encodeURIComponent(search)}` : ""}`));
}

export function setPayrollLedgerMapping(baseUrl: string, authFetch: AuthFetch, engagementId: number, payload: { ledger_account_id: number; role: PayrollLedger["role"]; rationale: string }) {
  return requestJson<{ ledger_account_id: number; role: string }>(authFetch, payrollUrl(baseUrl, engagementId, "/ledger-mappings"), { ...json(payload), method: "PUT" });
}

export function listPayrollRuns(baseUrl: string, authFetch: AuthFetch, engagementId: number, scheme: PayrollScheme) {
  return requestJson<PayrollRun[]>(authFetch, payrollUrl(baseUrl, engagementId, `/${scheme}/runs`));
}

export function getPayrollRun(baseUrl: string, authFetch: AuthFetch, engagementId: number, scheme: PayrollScheme, runId: number) {
  return requestJson<PayrollRun>(authFetch, payrollUrl(baseUrl, engagementId, `/${scheme}/runs/${runId}`));
}

export function createPayrollRun(baseUrl: string, authFetch: AuthFetch, engagementId: number, scheme: PayrollScheme) {
  return requestJson<PayrollRun>(authFetch, payrollUrl(baseUrl, engagementId, `/${scheme}/runs`), json({}));
}

export function updatePayrollException(baseUrl: string, authFetch: AuthFetch, engagementId: number, scheme: PayrollScheme, exceptionId: number, payload: { state: PayrollExceptionState; rationale: string }) {
  return requestJson<PayrollException>(authFetch, payrollUrl(baseUrl, engagementId, `/${scheme}/exceptions/${exceptionId}`), { ...json(payload), method: "PATCH" });
}

// 404 until a PF or ESI run exists.
export async function getPayrollTaxSchedule(baseUrl: string, authFetch: AuthFetch, engagementId: number): Promise<PayrollTaxSchedule | null> {
  const response = await authFetch(payrollUrl(baseUrl, engagementId, "/tax-schedule"));
  if (response.status === 404) return null;
  if (!response.ok) throw await failure(response);
  return response.json() as Promise<PayrollTaxSchedule>;
}

export async function exportPayrollTaxSchedule(baseUrl: string, authFetch: AuthFetch, engagementId: number): Promise<Blob> {
  const response = await authFetch(payrollUrl(baseUrl, engagementId, "/tax-schedule?format=xlsx"));
  if (!response.ok) throw new Error(`Export failed (HTTP ${response.status})`);
  return response.blob();
}

export function listAccountMappings(baseUrl: string, authFetch: AuthFetch, engagementId: number, signal?: AbortSignal) {
  return requestJson<AccountMapping[]>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/analytics/mappings`), { signal });
}

export type AccountMappingInput = {
  ledger_account_id: number;
  statement_section?: "balance_sheet" | "profit_loss" | null;
  schedule?: string;
  line_item?: string | null;
  review_state?: string;
  mapping_source?: string | null;
  confidence?: number | null;
  reviewer_notes?: string | null;
  source_reference?: Record<string, unknown>;
};

export function createAccountMapping(baseUrl: string, authFetch: AuthFetch, engagementId: number, payload: AccountMappingInput) {
  return requestJson<AccountMapping>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/analytics/mappings`), json(payload));
}

export function updateAccountMapping(baseUrl: string, authFetch: AuthFetch, engagementId: number, mappingId: number, payload: Partial<Omit<AccountMappingInput, "ledger_account_id">>) {
  return requestJson<AccountMapping>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/analytics/mappings/${mappingId}`), {
    ...json(payload),
    method: "PATCH",
  });
}

export function updateFinding(baseUrl: string, authFetch: AuthFetch, engagementId: number, findingId: number, payload: { status: string; auditor_notes?: string | null; assignee_id?: number | null }) {
  return requestJson<Finding>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/findings/${findingId}`), {
    ...json(payload),
    method: "PATCH",
  });
}

// Returns the raw Response so callers can surface structured readiness errors via responseError.
export async function runScrutiny(baseUrl: string, authFetch: AuthFetch, entityId: number, periodStart: string, periodEnd: string, engagementId?: number, onQueued?: () => void): Promise<Response> {
  const params = new URLSearchParams({ period_start: periodStart, period_end: periodEnd });
  if (engagementId !== undefined) params.set("engagement_id", String(engagementId));
  const response = await authFetch(endpoint(baseUrl, `/entities/${entityId}/scrutiny-run?${params.toString()}`), { method: "POST" });
  return settleJob((path) => authFetch(endpoint(baseUrl, path)), response, onQueued);
}

export function listExceptions(baseUrl: string, authFetch: AuthFetch, entityId: number, periodStart?: string, periodEnd?: string) {
  const params = new URLSearchParams();
  if (periodStart && periodEnd) {
    params.set("period_start", periodStart);
    params.set("period_end", periodEnd);
  }
  const query = params.toString();
  return requestPage<Exception>(authFetch, endpoint(baseUrl, `/entities/${entityId}/exceptions${query ? `?${query}` : ""}`));
}

// Legacy entity-scoped review PATCH; the backend only accepts PENDING / REVIEWED / CLEARED here.
export function updateException(baseUrl: string, authFetch: AuthFetch, entityId: number, exceptionId: number, payload: { status: string; auditor_notes?: string | null }) {
  return requestJson<Exception>(authFetch, endpoint(baseUrl, `/entities/${entityId}/exceptions/${exceptionId}`), {
    ...json(payload),
    method: "PATCH",
  });
}

export function createEngagement(baseUrl: string, authFetch: AuthFetch, payload: EngagementCreateInput) {
  return requestJson<Engagement>(authFetch, endpoint(baseUrl, "/engagements"), json(payload));
}

export function updateEngagement(baseUrl: string, authFetch: AuthFetch, engagementId: number, payload: EngagementUpdateInput) {
  return requestJson<Engagement>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}`), {
    ...json(payload),
    method: "PATCH",
  });
}

export function addMember(baseUrl: string, authFetch: AuthFetch, engagementId: number, payload: { user_id: number; role: PlanningRole }) {
  return requestJson<EngagementMember>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/planning/members`), json(payload));
}

export function getPlanning(baseUrl: string, authFetch: AuthFetch, engagementId: number) {
  return requestJson<PlanningResponse>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/planning`));
}

export function getPlanningHistory(baseUrl: string, authFetch: AuthFetch, engagementId: number) {
  return requestJson<EngagementActivity[]>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/planning/history`));
}

export function transitionPlanning(baseUrl: string, authFetch: AuthFetch, engagementId: number, target: PlanningStatus, note?: string) {
  const path = planningActionPath(target);
  return requestJson<Engagement>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/planning/${path}`), json(note ? { note } : {}));
}

export function saveChecklist(baseUrl: string, authFetch: AuthFetch, engagementId: number, payload: { item_key: string; title: string; is_complete: boolean; notes?: string }) {
  return requestJson<PlanningChecklistItem>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/planning/checklist`), json(payload));
}

export function saveRisk(baseUrl: string, authFetch: AuthFetch, engagementId: number, payload: Record<string, unknown>) {
  return requestJson<RiskAssessment>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/planning/risks`), json(payload));
}

export function getMateriality(baseUrl: string, authFetch: AuthFetch, engagementId: number) {
  return requestJson<MaterialityAssessment | null>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/planning/materiality`));
}

export function saveMateriality(baseUrl: string, authFetch: AuthFetch, engagementId: number, payload: Record<string, unknown>) {
  return requestJson<MaterialityAssessment>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/planning/materiality`), json(payload));
}

export function saveSampling(baseUrl: string, authFetch: AuthFetch, engagementId: number, payload: Record<string, unknown>) {
  return requestJson<SamplingPlan>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/planning/sampling`), json(payload));
}

export function updateTask(baseUrl: string, authFetch: AuthFetch, engagementId: number, taskId: number, payload: Record<string, unknown>) {
  return requestJson<AuditTask>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/planning/tasks/${taskId}`), {
    ...json(payload),
    method: "PATCH",
  });
}

export function getEvidence(baseUrl: string, authFetch: AuthFetch, engagementId: number) {
  return requestJson<EvidenceRoom>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/evidence`));
}

export function createEvidenceFolder(baseUrl: string, authFetch: AuthFetch, engagementId: number, payload: { name: string; parent_id?: number | null }) {
  return requestJson<EvidenceFolder>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/evidence/folders`), json(payload));
}

export async function deleteEvidenceFolder(baseUrl: string, authFetch: AuthFetch, engagementId: number, folderId: number): Promise<void> {
  const response = await authFetch(endpoint(baseUrl, `/engagements/${engagementId}/evidence/folders/${folderId}`), { method: "DELETE" });
  if (response.ok) return;
  throw await failure(response);
}

export async function removeEvidenceRequestFile(baseUrl: string, authFetch: AuthFetch, engagementId: number, requestId: number): Promise<void> {
  const response = await authFetch(endpoint(baseUrl, `/engagements/${engagementId}/evidence/requests/${requestId}/file`), { method: "DELETE" });
  if (response.ok) return;
  throw await failure(response);
}

export async function deleteEvidenceRequest(baseUrl: string, authFetch: AuthFetch, engagementId: number, requestId: number): Promise<void> {
  const response = await authFetch(endpoint(baseUrl, `/engagements/${engagementId}/evidence/requests/${requestId}`), { method: "DELETE" });
  if (response.ok) return;
  throw await failure(response);
}

export function createEvidenceRequest(baseUrl: string, authFetch: AuthFetch, engagementId: number, payload: EvidenceRequestInput) {
  return requestJson<EvidenceRequest>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/evidence/requests`), json(payload));
}

export function updateEvidenceRequest(baseUrl: string, authFetch: AuthFetch, engagementId: number, requestId: number, payload: Partial<EvidenceRequestInput>) {
  return requestJson<EvidenceRequest>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/evidence/requests/${requestId}`), {
    ...json(payload),
    method: "PATCH",
  });
}

export function uploadEvidence(baseUrl: string, authFetch: AuthFetch, engagementId: number, file: File, folderId?: number | null, tags?: string, description?: string) {
  const form = new FormData();
  form.append("file", file);
  if (folderId !== undefined && folderId !== null) form.append("folder_id", String(folderId));
  if (tags?.trim()) form.append("tags", tags.trim());
  if (description?.trim()) form.append("description", description.trim());
  return requestJson<EvidenceFile>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/evidence/files`), { method: "POST", body: form });
}

export function uploadEvidenceRequest(baseUrl: string, authFetch: AuthFetch, engagementId: number, requestId: number, file: File, tags?: string, description?: string) {
  const form = new FormData();
  form.append("file", file);
  if (tags?.trim()) form.append("tags", tags.trim());
  if (description?.trim()) form.append("description", description.trim());
  return requestJson<EvidenceFile>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/evidence/requests/${requestId}/upload`), { method: "POST", body: form });
}

export function transitionEvidenceRequest(baseUrl: string, authFetch: AuthFetch, engagementId: number, requestId: number, status: string, note?: string) {
  return requestJson<EvidenceRequest>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/evidence/requests/${requestId}/transition`), json({ status, note }));
}

// Send drafts to the client; no ids sends every draft still to be received.
export function sendEvidenceRequests(baseUrl: string, authFetch: AuthFetch, engagementId: number, requestIds?: number[], channel?: "email" | "whatsapp") {
  return requestJson<EvidenceRequest[]>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/evidence/requests/send`), json({ request_ids: requestIds ?? null, channel: channel ?? null }));
}

export interface DocumentPoolItem {
  code: string;
  title: string;
  description: string;
  on_list: boolean;
}

export function getDocumentPool(baseUrl: string, authFetch: AuthFetch, engagementId: number) {
  return requestJson<DocumentPoolItem[]>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/evidence/pool`));
}

export interface FirmSettings {
  name: string;
  email: string | null;
}

export function getFirmSettings(baseUrl: string, authFetch: AuthFetch) {
  return requestJson<FirmSettings>(authFetch, endpoint(baseUrl, "/org/settings"));
}

export function updateFirmSettings(baseUrl: string, authFetch: AuthFetch, payload: { email: string | null }) {
  return requestJson<FirmSettings>(authFetch, endpoint(baseUrl, "/org/settings"), { ...json(payload), method: "PATCH" });
}

export async function downloadEvidenceChecklist(baseUrl: string, authFetch: AuthFetch, engagementId: number): Promise<Blob> {
  const response = await authFetch(endpoint(baseUrl, `/engagements/${engagementId}/evidence/checklist.xlsx`));
  if (!response.ok) throw await failure(response);
  return response.blob();
}

export function linkEvidence(baseUrl: string, authFetch: AuthFetch, engagementId: number, fileId: number, payload: { target_type: EvidenceTargetType; target_id: number }) {
  return requestJson<EvidenceLink>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/evidence/files/${fileId}/links`), json(payload));
}

export function commentOnEvidenceFile(baseUrl: string, authFetch: AuthFetch, engagementId: number, fileId: number, body: string, requestId?: number | null) {
  return requestJson<EvidenceComment>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/evidence/files/${fileId}/comments`), json({ body, evidence_request_id: requestId ?? null }));
}

export function commentOnEvidenceRequest(baseUrl: string, authFetch: AuthFetch, engagementId: number, requestId: number, body: string) {
  return requestJson<EvidenceComment>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/evidence/requests/${requestId}/comments`), json({ body }));
}

export async function downloadTallyConnector(baseUrl: string, authFetch: AuthFetch): Promise<Blob> {
  const response = await authFetch(endpoint(baseUrl, "/connector/download"));
  if (!response.ok) throw await failure(response);
  return response.blob();
}

export async function downloadEvidence(baseUrl: string, authFetch: AuthFetch, engagementId: number, fileId: number): Promise<Blob> {
  const response = await authFetch(endpoint(baseUrl, `/engagements/${engagementId}/evidence/files/${fileId}/download`));
  if (!response.ok) {
    throw await failure(response);
  }
  return response.blob();
}

export async function downloadEvidenceVersion(baseUrl: string, authFetch: AuthFetch, engagementId: number, versionId: number): Promise<Blob> {
  const response = await authFetch(endpoint(baseUrl, `/engagements/${engagementId}/evidence/versions/${versionId}/download`));
  if (!response.ok) {
    throw await failure(response);
  }
  return response.blob();
}

export type { AuditTask, Engagement, EngagementMember, PlanningResponse, PlanningStatus };

/** The firm's people, to name user ids with. Auditors only: a client login gets a 403. */
export function listPeople(baseUrl: string, authFetch: AuthFetch) {
  return requestJson<EngagementPerson[]>(authFetch, endpoint(baseUrl, "/org/people"));
}

export function listTeamUsers(baseUrl: string, authFetch: AuthFetch) {
  return requestJson<TeamUser[]>(authFetch, endpoint(baseUrl, "/org/users"));
}

export function updateTeamUser(baseUrl: string, authFetch: AuthFetch, userId: number, patch: { role?: PlanningRole; is_active?: boolean }) {
  return requestJson<TeamUser>(authFetch, endpoint(baseUrl, `/org/users/${userId}`), { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify(patch) });
}

export function issuePasswordReset(baseUrl: string, authFetch: AuthFetch, userId: number) {
  return requestJson<IssuedLink>(authFetch, endpoint(baseUrl, `/org/users/${userId}/password-reset`), { method: "POST" });
}

export function listTeamInvites(baseUrl: string, authFetch: AuthFetch) {
  return requestJson<TeamInvite[]>(authFetch, endpoint(baseUrl, "/org/invites"));
}

export function createTeamInvite(baseUrl: string, authFetch: AuthFetch, email: string, role: PlanningRole) {
  return requestJson<IssuedLink>(authFetch, endpoint(baseUrl, "/org/invites"), json({ email: email.trim(), role }));
}

export async function revokeTeamInvite(baseUrl: string, authFetch: AuthFetch, inviteId: number): Promise<void> {
  const response = await authFetch(endpoint(baseUrl, `/org/invites/${inviteId}`), { method: "DELETE" });
  if (response.ok) return;
  throw await failure(response);
}

/** Revokes every token this user holds, the caller's included. */
export async function logoutEverywhere(baseUrl: string, authFetch: AuthFetch): Promise<void> {
  const response = await authFetch(endpoint(baseUrl, "/auth/logout-all"), { method: "POST" });
  if (!response.ok) throw new Error(`Request failed (HTTP ${response.status})`);
}

/** The signed-in user's own account details. */
export async function getMyAccount(baseUrl: string, authFetch: AuthFetch): Promise<AccountDetails> {
  const response = await authFetch(endpoint(baseUrl, "/account"));
  if (!response.ok) throw await failure(response);
  return response.json();
}

/** The signed-in user's own personal data, as a JSON file. */
export async function exportMyData(baseUrl: string, authFetch: AuthFetch): Promise<Blob> {
  const response = await authFetch(endpoint(baseUrl, "/account/export"));
  if (!response.ok) throw await failure(response);
  return response.blob();
}

/** Closes the signed-in user's account; the server signs them out everywhere. */
export async function closeMyAccount(baseUrl: string, authFetch: AuthFetch, confirmEmail: string): Promise<void> {
  const response = await authFetch(endpoint(baseUrl, "/account/close"), json({ confirm_email: confirmEmail }));
  if (!response.ok) throw await failure(response);
}

// Public: the invitee has no session yet. Callers surface errors with utils.responseError.
export function inspectInvite(baseUrl: string, token: string) {
  return fetch(endpoint(baseUrl, "/auth/invite/inspect"), json({ token }));
}

export function acceptInvite(baseUrl: string, token: string, password: string) {
  return fetch(endpoint(baseUrl, "/auth/invite/accept"), json({ token, password }));
}

// Public. Answers 202 whether or not the address has an account; 503 when the server has no email set up.
export function requestPasswordReset(baseUrl: string, email: string) {
  return fetch(endpoint(baseUrl, "/auth/forgot-password"), json({ email: email.trim() }));
}

export function resendVerification(baseUrl: string, email: string) {
  return fetch(endpoint(baseUrl, "/auth/resend-verification"), json({ email: email.trim() }));
}

export function verifyEmail(baseUrl: string, token: string) {
  return fetch(endpoint(baseUrl, "/auth/verify-email"), json({ token }));
}

export function listConnectorTokens(baseUrl: string, authFetch: AuthFetch) {
  return requestJson<ConnectorToken[]>(authFetch, endpoint(baseUrl, "/connector/tokens"));
}

export function createConnectorToken(baseUrl: string, authFetch: AuthFetch, name: string) {
  return requestJson<ConnectorTokenCreated>(authFetch, endpoint(baseUrl, "/connector/tokens"), json({ name: name.trim() }));
}

export async function revokeConnectorToken(baseUrl: string, authFetch: AuthFetch, tokenId: number): Promise<void> {
  const response = await authFetch(endpoint(baseUrl, `/connector/tokens/${tokenId}`), { method: "DELETE" });
  if (response.ok) return;
  throw await failure(response);
}

export function tallyBindingLabel(entity: { tally_company_guid?: string | null; tally_company_name?: string | null }): string {
  if (!entity.tally_company_guid && !entity.tally_company_name) return "Not linked to Tally";
  return entity.tally_company_name ? `Tally: ${entity.tally_company_name}` : "Tally: linked";
}

/** The API sends naive UTC timestamps (no Z). Treat an ISO string without a zone designator as UTC. */
export function parseServerTimestamp(value: string): Date {
  const match = /^(\d{4}-\d{2}-\d{2})[T ](.+)$/.exec(value.trim());
  if (match && !/(Z|[+-]\d{2}(:?\d{2})?)$/i.test(match[2])) return new Date(`${match[1]}T${match[2]}Z`);
  return new Date(value);
}

export function formatServerTimestamp(value: string | null, locale?: string, timeZone?: string): string {
  if (!value) return "Never";
  const date = parseServerTimestamp(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString(locale, timeZone ? { timeZone } : undefined);
}

// ---- Dataset import (periods, Tally XML, XLSX GL / baseline, ERP exports, Tally HTTP connector) ----
// These return the raw Response so the caller can surface backend error details with utils.responseError.

export function listPeriods(baseUrl: string, authFetch: AuthFetch, entityId: number): Promise<Response> {
  return authFetch(endpoint(baseUrl, `/entities/${entityId}/periods`));
}

export function getDatasetReadiness(baseUrl: string, authFetch: AuthFetch, entityId: number, periodStart: string, periodEnd: string): Promise<Response> {
  return authFetch(endpoint(baseUrl, `/entities/${entityId}/dataset-readiness?period_start=${periodStart}&period_end=${periodEnd}`));
}

export async function uploadTallyXml(baseUrl: string, authFetch: AuthFetch, entityId: number, file: File, periodStart: string, periodEnd: string, onQueued?: () => void) {
  const form = new FormData();
  form.append("file", file);
  const query = `clear_only_period=true&target_period_start=${periodStart}&target_period_end=${periodEnd}`;
  const response = await authFetch(endpoint(baseUrl, `/entities/${entityId}/upload?${query}`), { method: "POST", body: form });
  return settleJob((path) => authFetch(endpoint(baseUrl, path)), response, onQueued);
}

export async function uploadXlsxGl(baseUrl: string, authFetch: AuthFetch, entityId: number, file: File, periodStart: string, periodEnd: string, onQueued?: () => void) {
  const form = new FormData();
  form.append("file", file);
  form.append("column_mapping", "{}");
  form.append("sign_convention", "negative_is_credit");
  form.append("target_period_start", periodStart);
  form.append("target_period_end", periodEnd);
  form.append("clear_only_period", "true");
  const response = await authFetch(endpoint(baseUrl, `/entities/${entityId}/upload-xlsx/confirm`), { method: "POST", body: form });
  return settleJob((path) => authFetch(endpoint(baseUrl, path)), response, onQueued);
}

// A trial balance export works too; balanceColumn picks its closing (last year's TB) or opening (this year's TB) figures.
export function uploadXlsxBaseline(baseUrl: string, authFetch: AuthFetch, entityId: number, file: File, periodStart: string, periodEnd: string, signedPdf?: File | null, balanceColumn: "closing" | "opening" = "closing") {
  const form = new FormData();
  form.append("file", file);
  form.append("target_period_start", periodStart);
  form.append("target_period_end", periodEnd);
  form.append("balance_column", balanceColumn);
  if (signedPdf) form.append("signed_pdf", signedPdf);
  return authFetch(endpoint(baseUrl, `/entities/${entityId}/upload-xlsx/baseline`), { method: "POST", body: form });
}

// The client's trial balance becomes the period's books when there are no vouchers (Busy, Marg, QuickBooks, hand-made).
/** Reads the file without importing it. No mapping: the backend offers the client's saved columns or its own guess. No sheet: a workbook with several returns only their names. */
export function previewTrialBalance(baseUrl: string, authFetch: AuthFetch, entityId: number, file: File, mapping: TrialBalanceMapping | null, sheet: string | null): Promise<TrialBalancePreview> {
  const form = new FormData();
  if (sheet !== null) form.append("sheet", sheet);
  if (mapping) form.append("mapping", JSON.stringify(mapping));
  form.append("file", file);
  return requestJson(authFetch, endpoint(baseUrl, `/entities/${entityId}/upload-trial-balance/preview`), { method: "POST", body: form });
}

export function uploadTrialBalance(baseUrl: string, authFetch: AuthFetch, entityId: number, file: File, periodStart: string, periodEnd: string, mapping: TrialBalanceMapping, sheet: string | null) {
  const form = new FormData();
  if (sheet !== null) form.append("sheet", sheet);
  form.append("target_period_start", periodStart);
  form.append("target_period_end", periodEnd);
  form.append("mapping", JSON.stringify(mapping));
  form.append("file", file);
  return authFetch(endpoint(baseUrl, `/entities/${entityId}/upload-trial-balance`), { method: "POST", body: form });
}

export function uploadErpExport(baseUrl: string, authFetch: AuthFetch, entityId: number, adapter: "zoho" | "sap", file: File, periodStart: string, periodEnd: string) {
  const form = new FormData();
  form.append("adapter", adapter);
  form.append("target_period_start", periodStart);
  form.append("target_period_end", periodEnd);
  form.append("file", file);
  return authFetch(endpoint(baseUrl, `/entities/${entityId}/upload-source`), { method: "POST", body: form });
}

export function listFsFormatPacks(baseUrl: string, authFetch: AuthFetch) {
  return requestJson<FsFormatPack[]>(authFetch, endpoint(baseUrl, "/financials/format-packs"));
}

export function getFsMapping(baseUrl: string, authFetch: AuthFetch, engagementId: number, signal?: AbortSignal) {
  return requestJson<{ financial_year: number; pack: string; rows: FsMappingRow[] }>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/financials/mapping`), { signal });
}

export function setFsMapping(baseUrl: string, authFetch: AuthFetch, engagementId: number, payload: { ledger_account_id: number; line_code: string; reason?: string }) {
  return requestJson<{ ledger_account_id: number; line_code: string }>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/financials/mapping`), { ...json(payload), method: "PUT" });
}

export function setFsMappings(baseUrl: string, authFetch: AuthFetch, engagementId: number, mappings: Array<{ ledger_account_id: number; line_code: string; reason?: string }>) {
  return requestJson<{ saved: number }>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/financials/mapping/bulk`), { ...json({ mappings }), method: "PUT" });
}

/** Maps every ledger that has a suggested head and none saved, so nobody confirms them one by one. */
export function acceptFsSuggestions(baseUrl: string, authFetch: AuthFetch, engagementId: number) {
  return requestJson<{ accepted: Array<{ ledger_account_id: number; line_code: string }> }>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/financials/mapping/accept`), json({}));
}

export type FsSuggester = { available: boolean; status_url: string | null };

/** Whether the server has the suggestion model, and the run to follow if one is going. */
export function getFsSuggester(baseUrl: string, authFetch: AuthFetch, engagementId: number) {
  return requestJson<FsSuggester>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/financials/mapping/suggest`));
}

export function startFsSuggestions(baseUrl: string, authFetch: AuthFetch, engagementId: number) {
  return requestJson<{ status_url: string }>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/financials/mapping/suggest`), { method: "POST" });
}

/** Resolves when the run ends; aborting the signal stops the polling, not the run. */
export async function followFsSuggestions(baseUrl: string, authFetch: AuthFetch, statusUrl: string, signal: AbortSignal) {
  const response = await followJob((path) => authFetch(endpoint(baseUrl, path), { signal }), statusUrl);
  if (!response.ok) throw await failure(response);
  return response.json() as Promise<{ mapped: number; unsure: number; left: number }>;
}

export function listFsAdjustments(baseUrl: string, authFetch: AuthFetch, engagementId: number) {
  return requestJson<FsAdjustment[]>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/financials/adjustments`));
}

export function createFsAdjustment(baseUrl: string, authFetch: AuthFetch, engagementId: number, payload: { kind: FsAdjustmentKind; narration: string; lines: FsAdjustmentLine[] }) {
  return requestJson<FsAdjustment>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/financials/adjustments`), json(payload));
}

export function updateFsAdjustment(baseUrl: string, authFetch: AuthFetch, engagementId: number, adjustmentId: number, payload: { kind?: FsAdjustmentKind; narration?: string }) {
  return requestJson<FsAdjustment>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/financials/adjustments/${adjustmentId}`), { ...json(payload), method: "PATCH" });
}

export async function deleteFsAdjustment(baseUrl: string, authFetch: AuthFetch, engagementId: number, adjustmentId: number) {
  const response = await authFetch(endpoint(baseUrl, `/engagements/${engagementId}/financials/adjustments/${adjustmentId}`), { method: "DELETE" });
  if (!response.ok) throw new Error(`Delete failed (HTTP ${response.status})`);
}

export function getFsStatements(baseUrl: string, authFetch: AuthFetch, engagementId: number, includeProposed = false, signal?: AbortSignal) {
  return requestJson<FsStatements>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/financials/statements?include_proposed=${includeProposed}`), { signal });
}

export async function exportFsStatements(baseUrl: string, authFetch: AuthFetch, engagementId: number, draftId?: number, format: "xlsx" | "pdf" = "xlsx"): Promise<Blob> {
  const path = draftId ? `/engagements/${engagementId}/financials/drafts/${draftId}?format=${format}` : `/engagements/${engagementId}/financials/statements?format=${format}`;
  const response = await authFetch(endpoint(baseUrl, path));
  if (!response.ok) throw new Error(`Export failed (HTTP ${response.status})`);
  return response.blob();
}

export async function exportCorrectionRequest(baseUrl: string, authFetch: AuthFetch, engagementId: number, ids: number[] = []): Promise<Blob> {
  const qs = ids.map((id) => `ids=${id}`).join("&");
  const response = await authFetch(endpoint(baseUrl, `/engagements/${engagementId}/findings/correction-request${qs ? `?${qs}` : ""}`));
  if (!response.ok) throw new Error(`Export failed (HTTP ${response.status})`);
  return response.blob();
}

/** Let the next connector sync import although its ledgers do not roll forward (allow), or take that back. */
export function setTallyRollforwardOverride(baseUrl: string, authFetch: AuthFetch, entityId: number, allow: boolean) {
  return requestJson<Entity>(authFetch, endpoint(baseUrl, `/entities/${entityId}/tally-rollforward-override`), { method: allow ? "POST" : "DELETE" });
}

/** The client's latest connector sync, or null when none has reported. */
export function getTallySync(baseUrl: string, authFetch: AuthFetch, entityId: number) {
  return requestJson<TallySync | null>(authFetch, endpoint(baseUrl, `/connector/entities/${entityId}/sync`));
}

export function updateEntityConstitution(baseUrl: string, authFetch: AuthFetch, entityId: number, constitution: string) {
  return requestJson<{ id: number; constitution: string }>(authFetch, endpoint(baseUrl, `/entities/${entityId}`), { ...json({ constitution }), method: "PATCH" });
}

export function getConstitutionSuggestion(baseUrl: string, authFetch: AuthFetch, entityId: number) {
  return requestJson<{ constitution: string; reason: string } | null>(authFetch, endpoint(baseUrl, `/entities/${entityId}/constitution-suggestion`));
}

export function listFsDisclosures(baseUrl: string, authFetch: AuthFetch, engagementId: number) {
  return requestJson<FsDisclosure[]>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/financials/disclosures`));
}

export function saveFsDisclosure(baseUrl: string, authFetch: AuthFetch, engagementId: number, formCode: string, payload: FsPayload) {
  return requestJson<FsDisclosure>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/financials/disclosures/${formCode}`), { ...json({ payload }), method: "PUT" });
}

export function confirmFsDisclosure(baseUrl: string, authFetch: AuthFetch, engagementId: number, formCode: string, body: { status: "confirmed" | "not_applicable"; reason?: string; payload?: FsPayload }) {
  return requestJson<FsDisclosure>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/financials/disclosures/${formCode}/confirm`), json(body));
}

export function listFsReclassOverrides(baseUrl: string, authFetch: AuthFetch, engagementId: number) {
  return requestJson<FsReclassOverride[]>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/financials/reclass-overrides`));
}

export function createFsReclassOverride(baseUrl: string, authFetch: AuthFetch, engagementId: number, body: { rule: string; ledger_account_id: number; reason: string }) {
  return requestJson<FsReclassOverride>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/financials/reclass-overrides`), json(body));
}

export async function deleteFsReclassOverride(baseUrl: string, authFetch: AuthFetch, engagementId: number, overrideId: number) {
  const response = await authFetch(endpoint(baseUrl, `/engagements/${engagementId}/financials/reclass-overrides/${overrideId}`), { method: "DELETE" });
  if (!response.ok) throw new Error(`Delete failed (HTTP ${response.status})`);
}

export function listFsDrafts(baseUrl: string, authFetch: AuthFetch, engagementId: number) {
  return requestJson<FsDraft[]>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/financials/drafts`));
}

export function compareFsDrafts(baseUrl: string, authFetch: AuthFetch, engagementId: number, fromId: number, toId: number) {
  return requestJson<FsDraftComparison>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/financials/drafts/compare?from=${fromId}&to=${toId}`));
}

export function recordFsDraftApproval(baseUrl: string, authFetch: AuthFetch, engagementId: number, draftId: number, body: { meeting: FsApprovalMeeting; approved_on: string; approvers: string[]; note?: string }) {
  return requestJson<FsDraft>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/financials/drafts/${draftId}/approval`), json(body));
}

export async function withdrawFsDraftApproval(baseUrl: string, authFetch: AuthFetch, engagementId: number, draftId: number) {
  const response = await authFetch(endpoint(baseUrl, `/engagements/${engagementId}/financials/drafts/${draftId}/approval`), { method: "DELETE" });
  if (!response.ok) throw new Error(`Withdraw failed (HTTP ${response.status})`);
}

export function releaseFsDraft(baseUrl: string, authFetch: AuthFetch, engagementId: number) {
  return requestJson<FsDraft>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/financials/drafts`), { method: "POST" });
}

// AIS reconciliation. The PDF password is sent once with the upload and never stored.
export function listAisSources(baseUrl: string, authFetch: AuthFetch, engagementId: number) {
  return requestJson<AisSource[]>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/ais/sources`));
}

export function uploadAisSource(baseUrl: string, authFetch: AuthFetch, engagementId: number, file: File, password: string) {
  const form = new FormData();
  form.append("file", file);
  form.append("password", password);
  return requestJson<AisSource>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/ais/sources`), { method: "POST", body: form });
}

export function getAisMappings(baseUrl: string, authFetch: AuthFetch, engagementId: number) {
  return requestJson<AisMappings>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/ais/mappings`));
}

export function setAisMappings(baseUrl: string, authFetch: AuthFetch, engagementId: number, payload: { mappings: Array<{ category: string; ledger_account_ids: number[] }>; rationale: string }) {
  return requestJson<AisMappings>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/ais/mappings`), { ...json(payload), method: "PUT" });
}

export function getAisPartyLinks(baseUrl: string, authFetch: AuthFetch, engagementId: number) {
  return requestJson<AisPartyLinks>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/ais/party-links`));
}

export function setAisPartyLinks(baseUrl: string, authFetch: AuthFetch, engagementId: number, payload: { links: Array<{ counterparty_id: string; ledger_account_id: number | null }>; rationale: string }) {
  return requestJson<AisPartyLinks>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/ais/party-links`), { ...json(payload), method: "PUT" });
}

export function listAisRuns(baseUrl: string, authFetch: AuthFetch, engagementId: number) {
  return requestJson<AisRun[]>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/ais/runs`));
}

export function getAisRun(baseUrl: string, authFetch: AuthFetch, engagementId: number, runId: number) {
  return requestJson<AisRun>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/ais/runs/${runId}`));
}

export function createAisRun(baseUrl: string, authFetch: AuthFetch, engagementId: number) {
  return requestJson<AisRun>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/ais/runs`), { method: "POST" });
}

export function updateAisException(baseUrl: string, authFetch: AuthFetch, engagementId: number, exceptionId: number, payload: { state: AisExceptionState; rationale: string }) {
  return requestJson<AisException>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/ais/exceptions/${exceptionId}`), { ...json(payload), method: "PATCH" });
}
