// Pure helpers behind Import / Dataset and the shell dataset pill. No React / browser imports so node --test can load this file.

export interface PeriodLike {
  period_start: string;
  period_end: string;
  source?: string | null;
  original_filename?: string | null;
  tally_company?: string | null;
  imported_at?: string | null;
}

// Server timestamps are naive UTC; shown in the browser's zone, e.g. "14 Dec 2026, 3:05 pm".
export function formatImportedAt(value: string | null | undefined, timeZone?: string): string {
  if (!value) return "—";
  const d = new Date(/(Z|[+-]\d{2}:?\d{2})$/i.test(value) ? value : `${value}Z`);
  return Number.isNaN(d.getTime()) ? value : d.toLocaleString("en-IN", { dateStyle: "medium", timeStyle: "short", timeZone });
}

// Connector syncs name the Tally company they came from; file uploads name the file.
export function importedFileLabel(p: PeriodLike): string {
  if (p.tally_company) return `Tally company: ${p.tally_company}`;
  return p.original_filename || "—";
}

export interface IngestionLike {
  import_batch_id?: number | null;
  status?: string | null;
  readiness?: string | null;
  source_family?: string | null;
  validation_report?: Record<string, unknown> | null;
  baseline_coverage?: { present?: boolean; complete?: boolean; reason?: string; account_count?: number } | null;
  gaps?: Array<{ start?: string; end?: string }> | null;
  warnings?: unknown[] | null;
  errors?: unknown[] | null;
  dataset_fingerprint?: string | null;
  active_batch_ids?: number[] | null;
  source_batch_ids?: number[] | null;
  source_lineage?: { source_family?: string; selected_batch_ids?: number[] } | null;
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const ISO = /^(\d{4})-(\d{2})-(\d{2})$/;

function dayNumber(iso: string): number | null {
  const m = ISO.exec(iso);
  if (!m) return null;
  const t = Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
  return Number.isNaN(t) ? null : Math.floor(t / 86400000);
}

// Periods carry no backend id, so the active period is addressed by a stable numeric key derived from its range.
export function periodKey(p: PeriodLike): number {
  const start = dayNumber(p.period_start) ?? 0;
  const end = dayNumber(p.period_end) ?? 0;
  return start * 100000 + Math.max(0, Math.min(99999, end - start));
}

export function parseStoredPeriodId(raw: string | null | undefined): number | null {
  if (!raw || !/^\d+$/.test(raw)) return null;
  const id = Number(raw);
  return id > 0 ? id : null;
}

export function sortPeriodsRecent<T extends PeriodLike>(periods: ReadonlyArray<T>): T[] {
  return [...periods].sort((a, b) => b.period_end.localeCompare(a.period_end) || b.period_start.localeCompare(a.period_start));
}

export function resolveActivePeriodId(periods: ReadonlyArray<PeriodLike>, storedId: number | null): number | null {
  if (periods.length === 0) return null;
  if (storedId !== null && periods.some((p) => periodKey(p) === storedId)) return storedId;
  return periodKey(sortPeriodsRecent(periods)[0]);
}

export function formatCoverage(start: string, end: string): string {
  const fmt = (iso: string) => {
    const m = ISO.exec(iso);
    return m ? `${m[3]} ${MONTHS[Number(m[2]) - 1]} ${m[1]}` : iso;
  };
  return `${fmt(start)} → ${fmt(end)}`;
}

export function sourceFamily(source: string | null | undefined): string {
  if (!source) return "—";
  const s = source.toLowerCase();
  if (s.startsWith("tally")) return "TALLY";
  if (s.includes("baseline")) return "BASELINE";
  if (s.startsWith("xlsx")) return "GL_XLSX";
  return s.toUpperCase();
}

function sourceLabel(source: string | null | undefined): string {
  if (!source) return "—";
  const s = source.toLowerCase();
  if (s === "tally_connector") return "Tally Connector";
  if (s === "tally_http") return "Tally HTTP connector";
  if (s.startsWith("tally")) return "Tally XML";
  if (s.includes("baseline")) return "Opening balance baseline";
  if (s.startsWith("xlsx")) return "Fixed-format GL XLSX";
  if (s === "zoho") return "Zoho export";
  if (s === "sap") return "SAP export";
  return source;
}

function report(ing: IngestionLike | null | undefined): Record<string, unknown> {
  return (ing?.validation_report ?? {}) as Record<string, unknown>;
}

export function ingestionMatchesPeriod(ing: IngestionLike | null | undefined, period: PeriodLike): boolean {
  if (!ing) return false;
  const r = report(ing);
  const start = typeof r.coverage_start === "string" ? r.coverage_start : null;
  const end = typeof r.coverage_end === "string" ? r.coverage_end : null;
  if (!start || !end) return true;
  return start === period.period_start && end === period.period_end;
}

const READINESS_STATES = ["READY", "READY_WITH_WARNINGS", "PARTIAL", "INVALID"];

// State handed to <Pill> in the shell and on the dataset page.
export function datasetPillState(period: PeriodLike | null, ing: IngestionLike | null | undefined, status?: { loading?: boolean; error?: string | null }): string {
  if (!period) {
    if (status?.loading) return "loading";
    if (status?.error) return "unavailable";
    return "not_started";
  }
  // Never claim READY without backend evidence.
  if (!ingestionMatchesPeriod(ing, period)) return "not_started";
  const readiness = ing?.readiness ?? "";
  if (!READINESS_STATES.includes(readiness)) return "not_started";
  if (readiness === "READY" && (ing?.warnings?.length ?? 0) > 0) return "READY_WITH_WARNINGS";
  return readiness;
}

export function summarizeIngestion(ing: IngestionLike): { documents: number | null; lines: number | null; warnings: number; errors: number } {
  const r = report(ing);
  const num = (v: unknown) => (typeof v === "number" && Number.isFinite(v) ? v : null);
  return {
    documents: num(r.document_count),
    lines: num(r.accepted_rows),
    warnings: Array.isArray(ing.warnings) ? ing.warnings.length : 0,
    errors: Array.isArray(ing.errors) ? ing.errors.length : 0,
  };
}

export interface ImportMessage {
  tone: "ok" | "warn" | "err";
  text: string;
}

export interface ImportRow {
  key: number;
  id: string;
  source: string;
  family: string;
  file: string;
  coverage: string;
  entries: number | null;
  lines: number | null;
  hash: string;
  fullHash: string;
  parser: string;
  status: string;
  uploadedBy: string;
  at: string;
  warnings: number;
  errors: number;
  messages: ImportMessage[];
}

const asText = (v: unknown) => (typeof v === "string" ? v : JSON.stringify(v));
const gapText = (g: { start?: string; end?: string }) => `${g.start || "?"}–${g.end || "?"}`;

function ingestionMessages(ing: IngestionLike): ImportMessage[] {
  const out: ImportMessage[] = [];
  for (const e of ing.errors ?? []) out.push({ tone: "err", text: asText(e) });
  for (const w of ing.warnings ?? []) out.push({ tone: "warn", text: asText(w) });
  if (ing.gaps && ing.gaps.length > 0) out.push({ tone: "warn", text: `Coverage gaps: ${ing.gaps.map(gapText).join(", ")}` });
  if (ing.baseline_coverage && ing.baseline_coverage.complete === false) {
    out.push({ tone: "warn", text: ing.baseline_coverage.present ? "Opening baseline present but incomplete." : "Opening baseline required and not present." });
  }
  if (out.length === 0) out.push({ tone: "ok", text: "No warnings. Batch fully validated." });
  return out;
}

export function buildImportRows(periods: ReadonlyArray<PeriodLike>, ing: IngestionLike | null | undefined): ImportRow[] {
  return sortPeriodsRecent(periods).map((p) => {
    const base: ImportRow = {
      key: periodKey(p),
      id: "—",
      source: sourceLabel(p.source),
      family: sourceFamily(p.source),
      file: importedFileLabel(p),
      coverage: formatCoverage(p.period_start, p.period_end),
      entries: null,
      lines: null,
      hash: "—",
      fullHash: "—",
      parser: "—",
      status: "VALIDATED",
      uploadedBy: "—",
      at: formatImportedAt(p.imported_at),
      warnings: 0,
      errors: 0,
      messages: [{ tone: "ok", text: "Active dataset for this period. The full validation report is shown for the latest upload in this session." }],
    };
    if (!ingestionMatchesPeriod(ing, p) || !ing) return base;
    const s = summarizeIngestion(ing);
    const r = report(ing);
    const fingerprint = ing.dataset_fingerprint ?? "";
    return {
      ...base,
      id: typeof ing.import_batch_id === "number" ? `IB-${String(ing.import_batch_id).padStart(4, "0")}` : "—",
      family: ing.source_family ? ing.source_family : base.family,
      entries: s.documents,
      lines: s.lines,
      hash: fingerprint ? `${fingerprint.slice(0, 4)}…${fingerprint.slice(-4)}` : "—",
      fullHash: fingerprint || "—",
      parser: typeof r.parser === "string" ? r.parser : "—",
      status: ing.readiness === "INVALID" ? "INVALID" : "VALIDATED",
      warnings: s.warnings,
      errors: s.errors,
      messages: ingestionMessages(ing),
    };
  });
}

export interface ReadinessCheck {
  id: string;
  label: string;
  detail: string;
  state: string;
}

// Only checks the backend reports (gaps, baseline) are listed; nothing is shown for an unknown state.
export function readinessChecksFor(ing: IngestionLike | null | undefined): ReadinessCheck[] {
  const out: ReadinessCheck[] = [];
  if (ing && Array.isArray(ing.gaps)) {
    out.push(
      ing.gaps.length === 0
        ? { id: "GAPS", label: "Missing periods or gaps", state: "pass", detail: "No coverage gaps reported for this dataset" }
        : { id: "GAPS", label: "Missing periods or gaps", state: "warn", detail: `Coverage gaps: ${ing.gaps.map(gapText).join(", ")}` },
    );
  }
  if (ing && ing.baseline_coverage) {
    const b = ing.baseline_coverage;
    const label = "Account-level opening baseline";
    out.push(
      b.complete
        ? { id: "OB_BASELINE", label, state: "pass", detail: `${b.account_count ?? 0} ledger accounts have opening checkpoints` }
        : { id: "OB_BASELINE", label, state: "warn", detail: b.reason || (b.present ? "Opening baseline present but incomplete" : "Opening baseline required and not present") },
    );
  }
  return out;
}

// Counts over derived checks only; a failure is derived from an INVALID ingestion readiness.
export function summarizeChecks(checks: ReadonlyArray<{ state: string }>, ing: IngestionLike | null | undefined) {
  return {
    pass: checks.filter((c) => c.state === "pass").length,
    warn: checks.filter((c) => c.state === "warn").length,
    fail: ing?.readiness === "INVALID" ? 1 : 0,
  };
}

export type MonthCell = "covered" | "gap";

// Apr..Mar cells of the fiscal year containing the period start.
export function monthCoverage(period: PeriodLike, gaps: ReadonlyArray<{ start?: string; end?: string }> | null | undefined): MonthCell[] {
  const m = ISO.exec(period.period_start);
  const pStart = dayNumber(period.period_start);
  const pEnd = dayNumber(period.period_end);
  if (!m || pStart === null || pEnd === null) return Array(12).fill("gap");
  const fyYear = Number(m[2]) >= 4 ? Number(m[1]) : Number(m[1]) - 1;
  const gapRanges = (gaps ?? []).flatMap((g) => {
    const s = g.start ? dayNumber(g.start) : null;
    const e = g.end ? dayNumber(g.end) : null;
    return s !== null && e !== null ? [[s, e] as const] : [];
  });
  return Array.from({ length: 12 }, (_, i) => {
    const month = (3 + i) % 12;
    const year = fyYear + (3 + i >= 12 ? 1 : 0);
    const first = Math.floor(Date.UTC(year, month, 1) / 86400000);
    const last = Math.floor(Date.UTC(year, month + 1, 0) / 86400000);
    if (last < pStart || first > pEnd) return "gap";
    if (gapRanges.some(([s, e]) => s <= first && e >= last)) return "gap";
    return "covered";
  });
}

export function isValidPeriodRange(start: string, end: string): boolean {
  const s = dayNumber(start);
  const e = dayNumber(end);
  return s !== null && e !== null && s <= e;
}

// Indian fiscal year (Apr-Mar) containing the given date, as ISO strings.
export function defaultPeriodRange(today: Date): { start: string; end: string } {
  const y = today.getUTCMonth() >= 3 ? today.getUTCFullYear() : today.getUTCFullYear() - 1;
  return { start: `${y}-04-01`, end: `${y + 1}-03-31` };
}

// Batches the backend replaced or excluded when resolving the active dataset.
export function supersededBatchIds(ing: (IngestionLike & { source_lineage?: Record<string, unknown> | null }) | null | undefined): number[] {
  const lineage = (ing?.source_lineage ?? {}) as Record<string, unknown>;
  const ids = new Set<number>();
  for (const key of ["replaced_batch_ids", "excluded_batch_ids"]) {
    const v = lineage[key];
    if (Array.isArray(v)) for (const n of v) if (typeof n === "number") ids.add(n);
  }
  return [...ids].sort((a, b) => a - b);
}
