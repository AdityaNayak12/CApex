// Pure helpers behind the Planning page. No React / browser imports so node --test can load this file.
import { inr } from "../format.ts";

export const stateLabel = (status: string) => status.replaceAll("_", " ");

export function transitionLabel(target: string): string {
  if (target === "under_review") return "Submit for review";
  if (target === "draft") return "Return to draft";
  return `Mark ${stateLabel(target)}`;
}

// Returning planning to draft is a rejection and must carry a note.
export function transitionNoteError(target: string, note: string): string | null {
  if (target === "draft" && !note.trim()) return "A rejection note is required before returning planning to draft.";
  return null;
}

// ---- checklist ----
export const initialChecklist = { item_key: "", title: "", notes: "" };

export function buildChecklistPayload(form: typeof initialChecklist) {
  if (!form.item_key.trim() || !form.title.trim()) return null;
  return { item_key: form.item_key.trim(), title: form.title.trim(), is_complete: false, notes: form.notes.trim() || undefined };
}

export function upsertChecklist<T extends { item_key: string }>(items: readonly T[], saved: T): T[] {
  return [...items.filter((item) => item.item_key !== saved.item_key), saved];
}

export function replaceById<T extends { id: number }>(items: readonly T[], saved: T): T[] {
  return items.map((entry) => (entry.id === saved.id ? saved : entry));
}

export function checklistProgress(items: ReadonlyArray<{ is_complete: boolean }>) {
  const total = items.length;
  const done = items.filter((i) => i.is_complete).length;
  return { done, total, pct: total === 0 ? 0 : Math.round((done / total) * 100) };
}

// ---- risks ----
export const initialRisk = { risk_area: "", risk_rating: "", response: "", rationale: "" };

export function buildRiskPayload(form: typeof initialRisk) {
  if (!form.risk_area.trim()) return null;
  return {
    risk_area: form.risk_area.trim(),
    risk_rating: form.risk_rating || undefined,
    response: form.response.trim() || undefined,
    rationale: form.rationale.trim() || undefined,
  };
}

// Reference risk bars are 0-100; a rating maps onto that scale.
export function riskBarValue(rating: string | null | undefined): number {
  switch ((rating ?? "").toLowerCase()) {
    case "high":
      return 80;
    case "medium":
      return 55;
    case "low":
      return 30;
    default:
      return 0;
  }
}

// ---- materiality ----
export const initialMateriality = { benchmark: "profit_before_tax", benchmark_value: "", percentage: "5", performance_percentage: "75", trivial_error_percentage: "5" };

export function formStateFromMateriality(
  current: typeof initialMateriality,
  saved: { benchmark: string; benchmark_value: string | null; percentage: string | null; performance_percentage: string | null; trivial_error_percentage: string | null } | null,
): typeof initialMateriality {
  if (!saved) return current;
  return {
    benchmark: saved.benchmark || current.benchmark,
    benchmark_value: saved.benchmark_value || current.benchmark_value,
    percentage: saved.percentage || current.percentage,
    performance_percentage: saved.performance_percentage || current.performance_percentage,
    trivial_error_percentage: saved.trivial_error_percentage || current.trivial_error_percentage,
  };
}

export function buildMaterialityPayload(form: typeof initialMateriality) {
  return {
    benchmark: form.benchmark,
    benchmark_value: form.benchmark_value ? form.benchmark_value : undefined,
    percentage: form.percentage ? form.percentage : undefined,
    performance_percentage: form.performance_percentage ? form.performance_percentage : undefined,
    trivial_error_percentage: form.trivial_error_percentage ? form.trivial_error_percentage : undefined,
  };
}

export function materialityAmount(value: string | null | undefined): string {
  if (value === null || value === undefined || value === "") return "—";
  const n = Number(value);
  return Number.isFinite(n) ? inr(n) : "—";
}

// ---- sampling ----
export const initialSampling = { population_name: "", population_size: "", method: "random", confidence_level: "95", tolerable_error: "5", expected_error: "0" };

export function formStateFromSampling(
  current: typeof initialSampling,
  saved: { population_name: string; population_size: number; method: string; confidence_level: string; tolerable_error: string; expected_error: string } | null,
): typeof initialSampling {
  if (!saved) return current;
  return {
    population_name: saved.population_name || current.population_name,
    population_size: String(saved.population_size || ""),
    method: saved.method || current.method,
    confidence_level: saved.confidence_level || current.confidence_level,
    tolerable_error: saved.tolerable_error || current.tolerable_error,
    expected_error: saved.expected_error || current.expected_error,
  };
}

export function buildSamplingPayload(form: typeof initialSampling) {
  if (!form.population_name.trim() || !form.population_size) return null;
  return {
    population_name: form.population_name.trim(),
    population_size: Number(form.population_size),
    method: form.method,
    confidence_level: form.confidence_level,
    tolerable_error: form.tolerable_error,
    expected_error: form.expected_error,
  };
}

// ---- tasks ----
export const initialTask = { title: "", description: "", priority: "normal", assigned_to_user_id: "", reviewer_user_id: "", due_date: "", notes: "" };

export function buildTaskPayload(form: typeof initialTask) {
  if (!form.title.trim()) return null;
  return {
    title: form.title.trim(),
    description: form.description.trim() || undefined,
    priority: form.priority,
    assigned_to_user_id: form.assigned_to_user_id ? Number(form.assigned_to_user_id) : undefined,
    reviewer_user_id: form.reviewer_user_id ? Number(form.reviewer_user_id) : undefined,
    due_date: form.due_date || undefined,
    notes: form.notes.trim() || undefined,
  };
}

// ---- members ----
export const memberLabel = (member: { user_id: number; role: string }) => `User #${member.user_id} (${member.role})`;

export const memberPillState = (role: string) => (role === "partner" ? "ink" : role === "client" ? "low" : "teal");

// ---- materiality applied to findings ----
type PlannedMateriality = { overall_materiality: string | null; performance_materiality: string | null; trivial_error: string | null } | null | undefined;

const money = (value: unknown): number | null => {
  if (value === null || value === undefined || value === "") return null;
  const n = Number(value);
  return Number.isFinite(n) ? n : null;
};

/** The threshold scrutiny applies, as backend/app/routers/scrutiny.py _run_materiality picks it. */
export function scrutinyMateriality(planned: PlannedMateriality, entityThreshold: unknown): string | null {
  const performance = money(planned?.performance_materiality);
  if (performance !== null) return `Performance materiality ${inr(performance)}`;
  const overall = money(planned?.overall_materiality);
  if (overall !== null) return `Overall materiality ${inr(overall)}`;
  const entity = money(entityThreshold);
  return entity === null ? null : `Client materiality ${inr(entity)}`;
}

/** Where an amount sits against the engagement's planned materiality; the client threshold stands in when none is planned. */
export function materialityBand(amount: number, planned: PlannedMateriality, entityThreshold: unknown): string | null {
  const a = Math.abs(amount);
  const overall = money(planned?.overall_materiality);
  const performance = money(planned?.performance_materiality);
  if (overall === null && performance === null) {
    const entity = money(entityThreshold);
    if (entity === null) return null;
    return a >= entity ? "Above materiality" : "Below materiality";
  }
  if (overall !== null && a >= overall) return "Above materiality";
  // Performance-only planning still bands against it, as scrutiny applies it.
  if (a >= (performance ?? overall ?? 0)) return "Above performance materiality";
  if (a >= (money(planned?.trivial_error) ?? 0)) return "Above clearly trivial threshold";
  return "Clearly trivial";
}

// ---- planning history ----
const HISTORY_LABELS: Record<string, string> = {
  "engagement.created": "Engagement created",
  "engagement.updated": "Engagement details changed",
  "engagement.member_added": "Team member added",
  "planning.checklist_updated": "Checklist updated",
  "planning.materiality_saved": "Materiality saved",
  "planning.risk_added": "Risk added",
  "planning.sampling_saved": "Sampling plan saved",
  "planning.task_created": "Task created",
  "planning.task_updated": "Task updated",
};

/** The history endpoint returns all engagement activity; the Planning page shows only its own. */
export const isPlanningActivity = (action: string) => action.startsWith("planning.") || action.startsWith("engagement.");

export function historyLabel(action: string): string {
  if (HISTORY_LABELS[action]) return HISTORY_LABELS[action];
  const status = /^engagement\.planning_(.+)$/.exec(action)?.[1];
  if (status === "draft") return "Planning returned to draft";
  if (status) return `Planning ${stateLabel(status)}`;
  const text = action.replace(/[._]/g, " ");
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/** Activity timestamps are naive UTC; read them as UTC, not local time. */
export const utcDate = (iso: string) => new Date(/(Z|[+-]\d\d:\d\d)$/i.test(iso) ? iso : `${iso}Z`);
