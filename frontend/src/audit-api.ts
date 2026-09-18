import type {
  AuditTask,
  EvidenceFile,
  EvidenceFolder,
  EvidenceLink,
  EvidenceRequest,
  EvidenceRoom,
  Engagement,
  EngagementCreateInput,
  EngagementMember,
  EngagementUpdateInput,
  MaterialityAssessment,
  PlanningChecklistItem,
  PlanningResponse,
  PlanningRole,
  PlanningStatus,
  RiskAssessment,
  SamplingPlan,
} from "./types";

export type AuthFetch = (url: string, options?: RequestInit) => Promise<Response>;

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
  requested: ["uploaded"],
  uploaded: ["under_review", "rejected"],
  under_review: ["accepted", "rejected"],
  rejected: ["resubmitted"],
  resubmitted: ["under_review"],
  accepted: [],
};

export const nextEvidenceRequestActions = (status: string) => EVIDENCE_REQUEST_ACTIONS[status] || [];

const endpoint = (baseUrl: string, path: string) => `${baseUrl.replace(/\/$/, "")}${path}`;

async function requestJson<T>(authFetch: AuthFetch, url: string, options?: RequestInit): Promise<T> {
  const response = await authFetch(url, options);
  if (response.ok) return response.json() as Promise<T>;
  const body = await response.json().catch(() => null) as { detail?: unknown } | null;
  const detail = body?.detail;
  const message = typeof detail === "string" ? detail : `Request failed (HTTP ${response.status})`;
  throw new Error(message);
}

const json = (body: unknown): RequestInit => ({
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});

export function listEngagements(baseUrl: string, authFetch: AuthFetch) {
  return requestJson<Engagement[]>(authFetch, endpoint(baseUrl, "/engagements"));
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

export function saveMateriality(baseUrl: string, authFetch: AuthFetch, engagementId: number, payload: Record<string, unknown>) {
  return requestJson<MaterialityAssessment>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/planning/materiality`), json(payload));
}

export function saveSampling(baseUrl: string, authFetch: AuthFetch, engagementId: number, payload: Record<string, unknown>) {
  return requestJson<SamplingPlan>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/planning/sampling`), json(payload));
}

export function createTask(baseUrl: string, authFetch: AuthFetch, engagementId: number, payload: Record<string, unknown>) {
  return requestJson<AuditTask>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/planning/tasks`), json(payload));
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

export function createEvidenceRequest(baseUrl: string, authFetch: AuthFetch, engagementId: number, payload: Record<string, unknown>) {
  return requestJson<EvidenceRequest>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/evidence/requests`), json(payload));
}

export function uploadEvidence(baseUrl: string, authFetch: AuthFetch, engagementId: number, file: File, folderId?: number | null) {
  const form = new FormData();
  form.append("file", file);
  if (folderId !== undefined && folderId !== null) form.append("folder_id", String(folderId));
  return requestJson<EvidenceFile>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/evidence/files`), { method: "POST", body: form });
}

export function uploadEvidenceRequest(baseUrl: string, authFetch: AuthFetch, engagementId: number, requestId: number, file: File) {
  const form = new FormData();
  form.append("file", file);
  return requestJson<EvidenceFile>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/evidence/requests/${requestId}/upload`), { method: "POST", body: form });
}

export function transitionEvidenceRequest(baseUrl: string, authFetch: AuthFetch, engagementId: number, requestId: number, status: string, note?: string) {
  return requestJson<EvidenceRequest>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/evidence/requests/${requestId}/transition`), json({ status, note }));
}

export function linkEvidence(baseUrl: string, authFetch: AuthFetch, engagementId: number, fileId: number, payload: { target_type: string; target_id: number }) {
  return requestJson<EvidenceLink>(authFetch, endpoint(baseUrl, `/engagements/${engagementId}/evidence/files/${fileId}/links`), json(payload));
}

export type { AuditTask, Engagement, EngagementMember, PlanningResponse, PlanningStatus };
