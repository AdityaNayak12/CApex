// Pure helpers behind Scrutiny / Findings / Finding detail. No React / browser imports so node --test can load this file.

// Copied verbatim from backend/app/audit/findings.py.
export const FINDING_STATES = ["open", "assigned", "investigating", "client_query", "resolved", "accepted_risk", "false_positive"] as const;
export type FindingState = (typeof FINDING_STATES)[number];

export const LEGACY_FINDING_STATES: Record<string, FindingState> = { PENDING: "open", REVIEWED: "investigating", CLEARED: "resolved" };

export const FINDING_TRANSITIONS: Record<FindingState, ReadonlySet<FindingState>> = {
  open: new Set<FindingState>(["open", "assigned", "investigating", "client_query", "false_positive"]),
  assigned: new Set<FindingState>(["assigned", "open", "investigating", "client_query"]),
  investigating: new Set<FindingState>(["investigating", "open", "client_query", "resolved", "accepted_risk", "false_positive"]),
  client_query: new Set<FindingState>(["client_query", "open", "investigating", "resolved", "false_positive"]),
  resolved: new Set<FindingState>(["resolved", "open", "investigating"]),
  accepted_risk: new Set<FindingState>(["accepted_risk", "open", "investigating"]),
  false_positive: new Set<FindingState>(["false_positive", "open", "investigating"]),
};

// Where a row came from decides which endpoint may update it.
export type FindingSource = "finding" | "exception";

// Legacy entity exception PATCH accepts only these values (backend/app/routers/scrutiny.py).
const LEGACY_API_STATUS: Record<string, string> = { open: "PENDING", investigating: "REVIEWED", resolved: "CLEARED" };

const TARGET_ORDER: FindingState[] = ["assigned", "investigating", "client_query", "resolved", "accepted_risk", "false_positive", "open"];

export interface Transition {
  to: string;
  label: string;
  apiStatus: string;
}

function transitionLabel(from: string, to: string): string {
  switch (to) {
    case "assigned":
      return "Assign";
    case "investigating":
      if (from === "client_query") return "Back to investigating";
      if (from === "resolved" || from === "accepted_risk" || from === "false_positive") return "Reopen as investigating";
      return "Start investigating";
    case "client_query":
      return "Raise client query";
    case "resolved":
      return "Mark resolved";
    case "accepted_risk":
      return "Accept risk";
    case "false_positive":
      return "False positive";
    default:
      return from === "resolved" || from === "accepted_risk" || from === "false_positive" ? "Reopen" : "Back to open";
  }
}

const LEGACY_LABEL: Record<string, string> = { open: "Set pending", investigating: "Mark reviewed", resolved: "Clear exception" };

export function allowedTransitions(current: string, source: FindingSource): Transition[] {
  if (source === "exception") {
    return (["open", "investigating", "resolved"] as const)
      .filter((to) => to !== current)
      .map((to) => ({ to, label: LEGACY_LABEL[to], apiStatus: LEGACY_API_STATUS[to] }));
  }
  const allowed = FINDING_TRANSITIONS[current as FindingState];
  if (!allowed) return [];
  return TARGET_ORDER.filter((to) => to !== current && allowed.has(to)).map((to) => ({ to, label: transitionLabel(current, to), apiStatus: to }));
}

export type SeverityLabel = "Critical" | "High" | "Medium" | "Low";
export type PackName = "Core" | "Compliance" | "Manufacturing" | "Forensic";

export interface Labels {
  ruleLabel: (rule: string) => string;
  formatSeverity: (severity: string) => string;
}

export interface FindingLike {
  id: number;
  entity_id?: number;
  rule_name: string;
  rule_id?: string;
  severity: string;
  message: string;
  status: string;
  auditor_notes: string | null;
  created_at: string;
  explanation?: string | null;
  suggested_action?: string | null;
  documents_requested?: string[];
  evidence_request?: { id: number; status: string; title: string } | null;
  fingerprint?: string | null;
  assignee_id?: number | null;
  journal_refs?: unknown[];
  journal_ref_count?: number;
  evidence_refs?: unknown[];
  ledger_account_name?: string | null;
  professional_reference?: string | null;
}

export interface FindingView {
  id: string;
  code: string;
  rule: string;
  ruleCode: string;
  pack: PackName;
  title: string;
  severity: SeverityLabel;
  amount: number | null;
  account: string;
  voucher: string;
  date: string;
  status: string;
  assignee?: string;
  assigneeId: number | null;
  explanation: string;
  action: string;
  documents: string[];
  evidenceRequest: { id: number; status: string; title: string } | null;
  fingerprint: string;
  notes: string | null;
  evidenceCount: number;
  evidenceFileIds: number[];
  /** The entity the finding was raised on: tells branches apart in a group's queue. */
  entityId: number | null;
  source: FindingSource;
}

export const findingCode = (id: number) => `F-${String(id).padStart(4, "0")}`;

// formatSeverity output (CRITICAL / WARNING / INFO / …) -> the four CAPEX severity labels.
export function severityBucket(formatted: string): SeverityLabel {
  switch (formatted.toUpperCase()) {
    case "CRITICAL":
      return "Critical";
    case "WARNING":
      return "High";
    case "INFO":
      return "Medium";
    default:
      return "Low";
  }
}

export function packFor(ruleCode: string): PackName {
  if (ruleCode.startsWith("FOR-")) return "Forensic";
  if (ruleCode.startsWith("manufacturing_")) return "Manufacturing";
  if (ruleCode.startsWith("SA-") || ruleCode === "tds_liability_check") return "Compliance";
  return "Core";
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

export function formatDay(iso: string | null | undefined): string {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso ?? "");
  if (!m) return "—";
  return `${m[3]} ${MONTHS[Number(m[2]) - 1] ?? m[2]} ${m[1]}`;
}

export function shortFingerprint(fp: string | null | undefined): string {
  if (!fp) return "—";
  return fp.length > 12 ? `fp:${fp.slice(0, 4)}…${fp.slice(-4)}` : `fp:${fp}`;
}

// The list sends only the first few refs plus the total, so say how many are not shown.
export function voucherLabel(refs: unknown[] | undefined, total?: number): string {
  if (!refs || refs.length === 0) return "—";
  const label = refs.map((r) => (typeof r === "number" || typeof r === "string" ? `JE #${r}` : "—")).join(", ");
  return total !== undefined && total > refs.length ? `${label} +${total - refs.length} more` : label;
}

function evidenceFileIds(refs: unknown[] | undefined): number[] {
  return (refs ?? []).flatMap((r) => {
    const id = (r as { evidence_file_id?: unknown } | null)?.evidence_file_id;
    return typeof id === "number" ? [id] : [];
  });
}

export function toFindingView(f: FindingLike, source: FindingSource, labels: Labels): FindingView {
  const ruleCode = f.rule_id || f.rule_name;
  const status = LEGACY_FINDING_STATES[f.status] ?? f.status;
  return {
    id: String(f.id),
    code: findingCode(f.id),
    rule: labels.ruleLabel(ruleCode),
    ruleCode,
    pack: packFor(ruleCode),
    title: f.message,
    severity: severityBucket(labels.formatSeverity(f.severity)),
    amount: null,
    account: f.ledger_account_name || "Entity-wide",
    voucher: voucherLabel(f.journal_refs, f.journal_ref_count),
    date: formatDay(f.created_at),
    status,
    assignee: f.assignee_id ? `User #${f.assignee_id}` : undefined,
    assigneeId: f.assignee_id ?? null,
    explanation: f.explanation || f.message,
    action: f.suggested_action || "No suggested action recorded.",
    documents: f.documents_requested ?? [],
    evidenceRequest: f.evidence_request ?? null,
    fingerprint: shortFingerprint(f.fingerprint),
    notes: f.auditor_notes,
    evidenceCount: f.evidence_refs?.length ?? 0,
    evidenceFileIds: evidenceFileIds(f.evidence_refs),
    entityId: f.entity_id ?? null,
    source,
  };
}

const SEVERITY_WEIGHT: Record<SeverityLabel, number> = { Critical: 3, High: 2, Medium: 1, Low: 0 };

// Engagement findings are the primary source. Entity exceptions (what the old scrutiny table listed) only
// contribute the ledger account name and any rows outside the engagement's finding scope.
export function mergeFindings(findings: FindingLike[], exceptions: FindingLike[], labels: Labels): FindingView[] {
  const accountById = new Map(exceptions.map((e) => [e.id, e.ledger_account_name ?? null]));
  const known = new Set(findings.map((f) => f.id));
  const primary = findings.map((f) => toFindingView({ ...f, ledger_account_name: f.ledger_account_name ?? accountById.get(f.id) ?? null }, "finding", labels));
  const extra = exceptions.filter((e) => !known.has(e.id)).map((e) => toFindingView(e, "exception", labels));
  return [...primary, ...extra].sort((a, b) => SEVERITY_WEIGHT[b.severity] - SEVERITY_WEIGHT[a.severity]);
}

export interface FindingFilters {
  sev: string;
  st: string;
  pack: string;
  q: string;
}

export function filterFindings(rows: FindingView[], f: FindingFilters): FindingView[] {
  const q = f.q.toLowerCase();
  return rows.filter(
    (r) =>
      (f.sev === "All" || r.severity === f.sev) &&
      (f.st === "All" || r.status === f.st) &&
      (f.pack === "All" || r.pack === f.pack) &&
      (q === "" || `${r.code} ${r.title} ${r.rule} ${r.ruleCode} ${r.account}`.toLowerCase().includes(q)),
  );
}

const OPEN_STATES = ["open", "assigned", "investigating", "client_query"];

export function summarizeFindings(rows: FindingView[]) {
  const open = rows.filter((r) => OPEN_STATES.includes(r.status)).length;
  return {
    open,
    closed: rows.length - open,
    awaitingClient: rows.filter((r) => r.status === "client_query").length,
    unassigned: rows.filter((r) => r.status === "open").length,
  };
}

// Same four counts as summarizeFindings, from the server's totals when the list was capped.
export function summaryFromCounts(byStatus: Record<string, number>) {
  const count = (state: string) => byStatus[state] ?? 0;
  const total = Object.values(byStatus).reduce((n, c) => n + c, 0);
  const open = OPEN_STATES.reduce((n, state) => n + count(state), 0);
  return { open, closed: total - open, awaitingClient: count("client_query"), unassigned: count("open") };
}

// The backend keeps one auditor_notes string per finding; separate notes are blank-line separated entries.
export function parseNotes(text: string | null | undefined): string[] {
  if (!text) return [];
  return text.split(/\n{2,}/).map((n) => n.trim()).filter(Boolean);
}

export function appendNote(existing: string | null | undefined, note: string): string | null {
  const next = note.trim();
  const base = (existing ?? "").trim();
  if (!next) return base || null;
  return base ? `${base}\n\n${next}` : next;
}

// Progress eases toward (but never reaches) 92% while the request is in flight; the page sets 100 on response.
export function nextProgress(pct: number): number {
  return pct + (92 - pct) * 0.06;
}

export function stageFor(pct: number): number {
  return Math.min(3, Math.floor(pct / 25));
}

// The old UI cleared exceptions when the latest ingestion for the period was not usable.
export function scrutinyBlocked(datasetState: string): boolean {
  return datasetState === "PARTIAL" || datasetState === "INVALID";
}

/** Notice for lists the server cut at its page cap, or null when every row loaded. */
export function truncationNotice(lists: ReadonlyArray<{ rows: readonly unknown[]; total: number }>): string | null {
  const shown = lists.reduce((n, l) => n + l.rows.length, 0);
  const total = lists.reduce((n, l) => n + l.total, 0);
  if (total <= shown) return null;
  const fmt = (n: number) => n.toLocaleString("en-IN");
  return `Showing ${fmt(shown)} of ${fmt(total)} findings. Filters and search cover only the rows shown.`;
}
