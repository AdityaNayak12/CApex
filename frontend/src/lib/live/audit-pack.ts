// Pure view-model helpers for the Audit pack page. No React / browser imports so node --test can load this file.
import type { AuditPack, PlanningRole } from "../../types";
import { canApproveFinalPack, canWriteAudit } from "../../permissions.ts";

export const OPINIONS = ["Unmodified", "Qualified", "Adverse", "Disclaimer"] as const;
export type Opinion = (typeof OPINIONS)[number];

export type PackState = "assembling" | "blocked" | "ready" | "approved" | "issued" | "locked";

export function latestPack<T extends Pick<AuditPack, "version" | "id">>(packs: ReadonlyArray<T>): T | null {
  if (packs.length === 0) return null;
  return packs.reduce((best, p) => (p.version > best.version || (p.version === best.version && p.id > best.id) ? p : best));
}

export function packState(pack: Pick<AuditPack, "status" | "completeness_status"> | null): PackState {
  if (!pack) return "assembling";
  if (pack.status === "approved" || pack.status === "issued" || pack.status === "locked") return pack.status;
  return pack.completeness_status === "complete" ? "ready" : "blocked";
}

const READINESS: Record<string, { label: string; to: string | null }> = {
  engagement_not_approved: { label: "Engagement not approved", to: "/app/review" },
  "missing_input:workpapers": { label: "No workpapers prepared yet", to: "/app/workpapers" },
  "missing_input:evidence_index": { label: "No evidence uploaded yet", to: "/app/evidence" },
  blocking_review_point: { label: "Blocking review points", to: "/app/review" },
  unresolved_finding: { label: "Unresolved findings", to: "/app/findings" },
  reconciliation_not_approved: { label: "Reconciliations not approved", to: "/app/reconciliations" },
  workpaper_not_final: { label: "Workpapers not approved", to: "/app/workpapers" },
  unresolved_material_control_deficiency: { label: "Unresolved material control deficiencies", to: null },
  unresolved_control_deficiency: { label: "Unresolved control deficiencies", to: null },
  control_test_not_complete: { label: "Control tests not complete", to: null },
  opinion_not_authored: { label: "Partner opinion not authored", to: null },
};

export interface ReadinessRow {
  key: string;
  label: string;
  n: number;
  to: string | null;
}

/** Group the backend's blocking_reasons (e.g. "unresolved_finding:3") by reason code. */
export function readinessRows(pack: Pick<AuditPack, "blocking_reasons"> | null): ReadinessRow[] {
  const order: string[] = [];
  const counts = new Map<string, number>();
  for (const reason of pack?.blocking_reasons ?? []) {
    const key = reason.startsWith("missing_input:") ? reason : reason.split(":")[0];
    if (!counts.has(key)) order.push(key);
    counts.set(key, (counts.get(key) ?? 0) + 1);
  }
  return order.map((key) => ({ key, label: READINESS[key]?.label ?? key.replace(/^missing_input:/, "Missing: ").replace(/_/g, " "), n: counts.get(key) ?? 0, to: READINESS[key]?.to ?? null }));
}

export function packStats(pack: Pick<AuditPack, "blocking_reasons" | "unresolved_items" | "evidence_index" | "source_dataset_fingerprint"> | null) {
  const fp = pack?.source_dataset_fingerprint ?? null;
  return {
    blocking: pack?.blocking_reasons.length ?? 0,
    unresolved: pack?.unresolved_items.length ?? 0,
    evidence: pack?.evidence_index.length ?? 0,
    dataset: fp ? (fp.length > 16 ? `${fp.slice(0, 8)}…${fp.slice(-4)}` : fp) : "—",
  };
}

export function sectionRows(sections: Record<string, unknown> | null | undefined) {
  return Object.entries(sections ?? {}).map(([key, value]) => ({
    key,
    label: key.replace(/_/g, " "),
    count: Array.isArray(value) ? value.length : value && typeof value === "object" ? Object.keys(value).length : 0,
  }));
}

/** UI affordances only; the backend stays authoritative (partner or admin for the final steps). */
export function packActions(pack: Pick<AuditPack, "status" | "completeness_status"> | null, role: PlanningRole | null) {
  const writer = canWriteAudit(role);
  const partner = canApproveFinalPack(role);
  return {
    build: writer,
    saveOpinion: partner && pack?.status === "draft",
    approve: partner && pack?.status === "draft" && pack.completeness_status === "complete",
    issue: partner && pack?.status === "approved",
    lock: partner && pack?.status === "issued",
  };
}

// Same pattern as backend/app/audit/packs.py export_audit_pack.
const UDIN_PATTERN = /^[A-Z0-9]{18}$/i;
export const isValidUdin = (value: string) => UDIN_PATTERN.test(value.trim());

/** Opinion is explicit partner input; nothing is selected by default. The backend resets UDIN on every opinion save, so it is always sent. */
export function opinionPayload(opinion: Opinion | null, note: string, udin = ""): { opinion_type: string; metadata: Record<string, unknown>; udin: Record<string, unknown> } | null {
  if (!opinion) return null;
  const trimmed = note.trim();
  const id = udin.trim();
  return { opinion_type: opinion, metadata: trimmed ? { partner_note: trimmed } : {}, udin: id ? { udin: id.toUpperCase() } : {} };
}
export function exportFilename(contentDisposition: string | null | undefined, packId: number, kind: string): string {
  const fallback = `audit-pack-${packId}.${kind}`;
  if (!contentDisposition) return fallback;
  let name: string | null = null;
  const star = /filename\*\s*=\s*(?:[^']*)'[^']*'([^;]+)/i.exec(contentDisposition);
  if (star) {
    try { name = decodeURIComponent(star[1].trim()); } catch { name = null; }
  }
  if (!name) {
    const plain = /filename\s*=\s*(?:"([^"]*)"|([^;]+))/i.exec(contentDisposition);
    name = (plain?.[1] ?? plain?.[2] ?? "").trim() || null;
  }
  if (!name) return fallback;
  const base = name.split(/[\\/]/).pop() ?? "";
  return base.trim() || fallback;
}

/** Compact manifest preview built only from real pack fields (no storage keys or paths). */
export function manifestSummary(pack: AuditPack): Record<string, unknown> {
  return {
    pack_id: pack.id,
    version: pack.version,
    status: pack.status,
    completeness_status: pack.completeness_status,
    manifest_sha256: pack.manifest_sha256,
    source_dataset_fingerprint: pack.source_dataset_fingerprint,
    opinion_type: pack.opinion_type,
    sections: sectionRows(pack.sections).map((s) => ({ section: s.key, items: s.count })),
    evidence_items: pack.evidence_index.length,
    missing_inputs: pack.missing_inputs,
    blocking_reasons: pack.blocking_reasons,
    partner_approved_at: pack.partner_approved_at,
    issued_at: pack.issued_at,
    locked_at: pack.locked_at,
  };
}
