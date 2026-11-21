// Pure helpers behind the Overview page. No React / browser imports so node --test can load this file.
import { fiscalYearLabel } from "./session.ts";
import { inr } from "../format.ts";
import { reviewPointRow } from "./review.ts";
import type { ReviewPoint } from "../../types";

export function settledValue<T>(result: PromiseSettledResult<T>): T | null {
  return result.status === "fulfilled" ? result.value : null;
}

// A failed count shows the reference placeholder instead of failing the page.
export function displayCount(n: number | null): string {
  return n === null ? "—" : String(n);
}

// Backend severities (critical|error|warning|info) -> CAPEX severity labels.
export function severityLabel(severity: string | null | undefined): "Critical" | "High" | "Medium" | "Low" {
  switch ((severity ?? "").toLowerCase()) {
    case "critical":
    case "error":
      return "Critical";
    case "warning":
      return "High";
    case "medium":
      return "Medium";
    default:
      return "Low";
  }
}

const CLOSED_FINDING_STATUSES = new Set(["resolved", "accepted_risk", "false_positive", "cleared"]);

export function isOpenFinding(status: string): boolean {
  return !CLOSED_FINDING_STATUSES.has(status.toLowerCase());
}

export function summarizeFindings<T extends { severity: string; status: string }>(rows: readonly T[]) {
  const open = rows.filter((f) => isOpenFinding(f.status));
  return { total: rows.length, open, critical: open.filter((f) => severityLabel(f.severity) === "Critical").length };
}

export function summarizeEvidence(room: { requests: ReadonlyArray<{ status: string }> }) {
  const pending = room.requests.filter((r) => r.status !== "accepted").length;
  const awaitingClient = room.requests.filter((r) => r.status === "requested").length;
  return { pending, awaitingClient, total: room.requests.length };
}

export function summarizeReconciliations(rows: ReadonlyArray<{ status: string }>) {
  return { withExceptions: rows.filter((r) => r.status === "exceptions").length, total: rows.length };
}

export function summarizeWorkpapers(rows: ReadonlyArray<{ status: string }>) {
  const approved = rows.filter((w) => ["approved", "issued", "locked"].includes(w.status)).length;
  return { approved, total: rows.length };
}

// The newest audit pack version decides: a pack not built yet is "none", an older version is superseded.
export function summarizeAuditPacks(packs: ReadonlyArray<{ version: number; status: string }>) {
  const latest = packs.reduce<{ version: number; status: string } | null>((best, p) => (best === null || p.version > best.version ? p : best), null);
  return { status: latest?.status ?? "none", version: latest?.version ?? null, signedOff: latest !== null && ["approved", "issued", "locked"].includes(latest.status) };
}

// Progress is stages finished, not a weighted score: planning approved, every evidence request accepted,
// every reconciliation reviewed, every workpaper approved, the audit pack signed off. A stage with no items
// is not finished, and one whose figures failed to load makes the whole figure unknown rather than a guess.
export const PROGRESS_STAGES = ["Planning", "Evidence", "Reconciliations", "Workpapers", "Audit pack"] as const;

export function engagementProgress(input: {
  planningStatus: string;
  evidence: { pending: number; total: number } | null;
  reconciliations: ReadonlyArray<{ status: string }> | null;
  workpapers: { approved: number; total: number } | null;
  auditPack: { signedOff: boolean } | null;
}): { done: number; total: number; pct: number | null; left: string[] } {
  const finished: Array<boolean | null> = [
    ["approved", "locked"].includes(input.planningStatus),
    input.evidence ? input.evidence.total > 0 && input.evidence.pending === 0 : null,
    input.reconciliations ? input.reconciliations.length > 0 && input.reconciliations.every((r) => ["reviewed", "approved"].includes(r.status)) : null,
    input.workpapers ? input.workpapers.total > 0 && input.workpapers.approved === input.workpapers.total : null,
    input.auditPack ? input.auditPack.signedOff : null,
  ];
  const done = finished.filter((f) => f === true).length;
  const known = finished.every((f) => f !== null);
  return { done, total: finished.length, pct: known ? Math.round((done / finished.length) * 100) : null, left: PROGRESS_STAGES.filter((_, i) => finished[i] !== true) };
}

export function overviewDescription(input: { sector: string | null | undefined; periodStart: string | null | undefined; periodEnd: string | null | undefined; materiality: number | null | undefined }): string {
  const parts: string[] = [];
  if (input.sector) parts.push(input.sector);
  const fy = fiscalYearLabel(input.periodStart, input.periodEnd);
  if (fy) parts.push(fy);
  if (input.materiality !== null && input.materiality !== undefined) parts.push(`Materiality ${inr(input.materiality)}`);
  return parts.join(" · ");
}

// Open review points (open or in progress) for the Overview card, as real rows.
export function summarizeReviewPoints(rows: readonly ReviewPoint[]) {
  const open = rows.filter((r) => r.status === "open" || r.status === "in_progress").map(reviewPointRow);
  return { total: open.length, rows: open };
}
