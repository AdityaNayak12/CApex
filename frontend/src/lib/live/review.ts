// Pure view-model helpers for the Review page. No React / browser imports so node --test can load this file.
import type { PlanningRole, ReviewPoint, ReviewPointStatus } from "../../types";

// Verbatim from backend/app/audit/controls.py REVIEW_POINT_TRANSITIONS / REVIEW_POINT_ROLES.
export const REVIEW_POINT_TRANSITIONS: Record<ReviewPointStatus, ReviewPointStatus[]> = {
  open: ["in_progress", "resolved", "waived"],
  in_progress: ["open", "resolved", "waived"],
  resolved: [],
  waived: [],
};

export const REVIEW_POINT_ROLES: Record<ReviewPointStatus, PlanningRole[]> = {
  open: ["admin", "partner", "manager"],
  in_progress: ["admin", "partner", "manager", "preparer"],
  resolved: ["admin", "partner", "manager", "preparer"],
  waived: ["admin", "partner"],
};

/** Transitions the backend would accept for this state and role. */
export function reviewActionsFor(status: ReviewPointStatus, role: PlanningRole | null): ReviewPointStatus[] {
  if (role === null) return [];
  return REVIEW_POINT_TRANSITIONS[status].filter((target) => REVIEW_POINT_ROLES[target].includes(role));
}

export const needsResolution = (target: ReviewPointStatus) => target === "resolved" || target === "waived";

export const reviewRef = (id: number) => `RP-${String(id).padStart(2, "0")}`;

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
function shortDate(iso: string): string {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso ?? "");
  if (!m) return "—";
  return `${Number(m[3])} ${MONTHS[Number(m[2]) - 1] ?? "—"} ${m[1]}`;
}

export function reviewSourceLink(sourceType: string, sourceId: number | null): string | null {
  if (sourceType === "workpaper") return "/app/workpapers";
  if (sourceType === "finding" && sourceId !== null) return `/app/findings/${sourceId}`;
  return null;
}

export interface ReviewRow {
  id: number;
  ref: string;
  title: string;
  text: string;
  on: string;
  link: string | null;
  status: ReviewPointStatus;
  blocking: boolean;
  priority: string;
  resolution: string | null;
  at: string;
}

export function reviewPointRow(rp: ReviewPoint): ReviewRow {
  return {
    id: rp.id,
    ref: reviewRef(rp.id),
    title: rp.title,
    text: rp.description?.trim() ? `${rp.title} — ${rp.description.trim()}` : rp.title,
    on: rp.source_id !== null ? `${rp.source_type.replace(/_/g, " ")} #${rp.source_id}` : rp.source_type.replace(/_/g, " "),
    link: reviewSourceLink(rp.source_type, rp.source_id),
    status: rp.status,
    blocking: rp.blocking,
    priority: rp.priority,
    resolution: rp.resolution,
    at: shortDate(rp.created_at),
  };
}

export function reviewStats(rows: ReadonlyArray<Pick<ReviewPoint, "status" | "blocking">>) {
  const isOpen = (r: { status: ReviewPointStatus }) => r.status === "open" || r.status === "in_progress";
  return {
    open: rows.filter(isOpen).length,
    blockingOpen: rows.filter((r) => isOpen(r) && r.blocking).length,
    closed: rows.filter((r) => !isOpen(r)).length,
    total: rows.length,
  };
}
