// Pure helpers behind the Analytics page. No React / browser imports so node --test can load this file.
import type { AnalyticsReport, AnalyticsRow } from "../../types.ts";
import { ratioText } from "./financials.ts";
import type { FsRatio } from "./financials.ts";

type Obj = Record<string, unknown>;

export function num(value: unknown): number | null {
  if (value === null || value === undefined || value === "") return null;
  const n = Number(value);
  return Number.isFinite(n) ? n : null;
}

const asRows = (value: unknown): Obj[] => (Array.isArray(value) ? (value as Obj[]) : []);
const asObj = (value: unknown): Obj => (value && typeof value === "object" && !Array.isArray(value) ? (value as Obj) : {});

export function deltaPct(cy: number, py: number | null): number | null {
  if (py === null || py === 0) return null;
  return ((cy - py) / Math.abs(py)) * 100;
}

export interface ScheduleRow {
  head: string;
  cy: number;
  py: number | null;
  accounts: number;
}

function priorClosingByAccount(report: AnalyticsReport): Map<string, number> {
  const map = new Map<string, number>();
  const comparison = asObj(report.prior_period_comparison);
  if (comparison.status !== "ready") return map;
  for (const row of asRows(comparison.rows)) {
    const closing = num(row.prior_closing);
    if (closing !== null && row.account_id !== undefined) map.set(String(row.account_id), closing);
  }
  return map;
}

function sumOrNull(values: ReadonlyArray<number | null>): number | null {
  let total = 0;
  for (const v of values) {
    if (v === null) return null;
    total += v;
  }
  return total;
}

// Lead schedule balances are debit-positive: assets carry positive closings, equity and
// liabilities negative ones. The split is by sign of the closing balance.
export function scheduleIII(report: AnalyticsReport) {
  const prior = priorClosingByAccount(report);
  const rows = (report.balance_sheet ?? []).map((row) => {
    const closing = num(row.closing_balance) ?? 0;
    const ids = Array.isArray(row.account_ids) ? (row.account_ids as unknown[]) : [];
    const priors = ids.length ? ids.map((id) => (prior.has(String(id)) ? prior.get(String(id))! : null)) : [null];
    return { head: String(row.line_item || "Unmapped"), closing, priorClosing: sumOrNull(priors), accounts: ids.length };
  });
  const toRow = (r: (typeof rows)[number], flip: boolean): ScheduleRow => ({
    head: r.head,
    cy: flip ? -r.closing : r.closing,
    py: r.priorClosing === null ? null : flip ? -r.priorClosing : r.priorClosing,
    accounts: r.accounts,
  });
  const assets = rows.filter((r) => r.closing >= 0).map((r) => toRow(r, false));
  const liabilities = rows.filter((r) => r.closing < 0).map((r) => toRow(r, true));
  return {
    assets,
    liabilities,
    totalAssets: assets.reduce((a, r) => a + r.cy, 0),
    totalAssetsPy: sumOrNull(assets.map((r) => r.py)),
    totalLiabilities: liabilities.reduce((a, r) => a + r.cy, 0),
    totalLiabilitiesPy: sumOrNull(liabilities.map((r) => r.py)),
  };
}

export interface LeadRow {
  head: string;
  opening: number | null;
  movement: number | null;
  closing: number;
}

export function profitLossRows(report: AnalyticsReport): LeadRow[] {
  return (report.profit_and_loss ?? []).map((row) => ({
    head: String(row.line_item || "Unmapped"),
    opening: num(row.opening_balance),
    movement: num(row.period_movement),
    closing: num(row.closing_balance) ?? 0,
  }));
}

export interface RollforwardRow {
  id: string;
  code: string;
  name: string;
  lineItem: string | null;
  opening: number | null;
  movement: number | null;
  closing: number | null;
  state: string;
}

export function rollforwardRows(report: AnalyticsReport): RollforwardRow[] {
  return (report.rollforward ?? []).map((row, index) => ({
    id: `${String(row.account_id ?? index)}-${index}`,
    code: String(row.account_code ?? row.account_id ?? ""),
    name: String(row.account_name ?? row.account_id ?? "Account"),
    lineItem: row.line_item ? String(row.line_item) : null,
    opening: num(row.opening_balance),
    movement: num(row.period_movement),
    closing: num(row.closing_balance),
    state: String(row.mapping_review_state ?? "unmapped"),
  }));
}

export function mappingExceptionRows(report: AnalyticsReport): Array<{ accountId: number | null; name: string }> {
  const names = new Map<string, string>();
  for (const row of report.rollforward ?? []) {
    if (row.account_id !== undefined && row.account_name) names.set(String(row.account_id), String(row.account_name));
  }
  return (report.mapping_exceptions ?? []).map((row: AnalyticsRow) => {
    const raw = row.account_id ?? row.ledger_account_id;
    const accountId = num(raw);
    return { accountId, name: String(row.account_name || (raw !== undefined ? names.get(String(raw)) : undefined) || raw || "Unmapped account") };
  });
}

export interface AgeingView {
  ready: boolean;
  missing: string[];
  total: number;
  buckets: Array<{ bucket: string; amount: number; count: number }>;
  over180: number | null;
  parties: Array<{ name: string; amount: number; days: number }>;
}

export function ageingView(block: unknown): AgeingView {
  const b = asObj(block);
  const missing = Array.isArray(b.missing_inputs) ? (b.missing_inputs as unknown[]).map(String) : [];
  if (b.status !== "ready") return { ready: false, missing, total: 0, buckets: [], over180: null, parties: [] };
  const rows = asRows(b.rows);
  const buckets = Object.entries(asObj(b.buckets)).map(([bucket, amount]) => ({
    bucket: bucket.replace("-", "–"),
    amount: num(amount) ?? 0,
    count: rows.filter((r) => r.bucket === bucket).length,
  }));
  const total = num(b.total) ?? buckets.reduce((a, x) => a + x.amount, 0);
  const over180 = rows.reduce((a, r) => ((num(r.age_days) ?? 0) > 180 ? a + (num(r.amount) ?? 0) : a), 0);
  const byParty = new Map<string, { name: string; amount: number; days: number }>();
  for (const r of rows) {
    const days = num(r.age_days) ?? 0;
    if (days <= 0) continue;
    const name = String(r.account || "Unnamed party");
    const hit = byParty.get(name) ?? { name, amount: 0, days: 0 };
    hit.amount += num(r.amount) ?? 0;
    hit.days = Math.max(hit.days, days);
    byParty.set(name, hit);
  }
  const parties = [...byParty.values()].sort((x, y) => y.amount - x.amount).slice(0, 4);
  return { ready: true, missing, total, buckets, over180, parties };
}

export function analyticsStats(report: AnalyticsReport) {
  const bs = report.balance_sheet ?? [];
  const assets = bs.map((r) => num(r.closing_balance) ?? 0).filter((v) => v >= 0);
  const revenueRows = (report.profit_and_loss ?? []).filter((r) => /revenue|sales/i.test(String(r.line_item ?? "")));
  const rollforward = report.rollforward ?? [];
  const ageing = ageingView(report.receivables_ageing);
  return {
    totalAssets: bs.length ? assets.reduce((a, v) => a + v, 0) : null,
    revenue: revenueRows.length ? -revenueRows.reduce((a, r) => a + (num(r.closing_balance) ?? 0), 0) : null,
    revenueLines: revenueRows.length,
    receivablesOver180: ageing.ready && ageing.over180 !== null ? { amount: ageing.over180, pct: ageing.total ? Math.round((ageing.over180 / ageing.total) * 1000) / 10 : 0 } : null,
    mappedPct: rollforward.length ? Math.round((rollforward.filter((r) => r.line_item).length / rollforward.length) * 100) : null,
    unmapped: (report.mapping_exceptions ?? []).length,
  };
}

export function movementVsPriorYear(report: AnalyticsReport, limit = 6): Array<{ name: string; pct: number }> {
  const comparison = asObj(report.prior_period_comparison);
  if (comparison.status !== "ready") return [];
  return asRows(comparison.rows)
    .map((r) => ({ name: String(r.account_name ?? r.account_id ?? "Account"), pct: num(r.variance_percentage) }))
    .filter((r): r is { name: string; pct: number } => r.pct !== null)
    .sort((a, b) => Math.abs(b.pct) - Math.abs(a.pct))
    .slice(0, limit);
}

export function monthlyTrendRows(report: AnalyticsReport): Array<{ period: string; net: number }> {
  const block = asObj(report.monthly_trends);
  if (block.status !== "ready") return [];
  return asRows(block.rows).map((r) => ({ period: String(r.period ?? ""), net: num(r.net_movement) ?? 0 }));
}

export function varianceItems(report: AnalyticsReport): Array<{ message: string; explanation: string; severity: string }> {
  return asRows(report.variance_findings).map((f) => ({
    message: String(f.message ?? ""),
    explanation: String(f.explanation ?? ""),
    severity: String(f.severity ?? "warning"),
  }));
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

// "2026-03-31" -> "31 Mar 2026"; yearsBack shifts the year for the prior-year column.
export function asAtLabel(iso: string | null | undefined, yearsBack = 0): string | null {
  const m = iso ? /^(\d{4})-(\d{2})-(\d{2})/.exec(iso) : null;
  if (!m) return null;
  const month = MONTHS[Number(m[2]) - 1];
  return month ? `${Number(m[3])} ${month} ${Number(m[1]) - yearsBack}` : null;
}

export interface RatioCard {
  key: string;
  label: string;
  current: string;
  prior: string;
  change: string | null;
  tone: "ok" | "monitor" | "attention";
  needsReason: boolean;
  detail: string | null;
}

// Days = 365 / turnover; null when the turnover is missing or zero.
const days = (turnover: string | null): string | null => {
  const t = num(turnover);
  return t === null || t === 0 ? null : (365 / t).toFixed(1);
};

const DAY_CARDS = [
  ["INVENTORY_TURNOVER", "Inventory days"],
  ["RECEIVABLES_TURNOVER", "Debtor days"],
  ["PAYABLES_TURNOVER", "Creditor days"],
] as const;

export function ratioCards(rows: FsRatio[]): RatioCard[] {
  const cards: RatioCard[] = rows.map((r) => ({
    key: r.code,
    label: r.label,
    current: ratioText(r.current, r.unit, r.note),
    prior: ratioText(r.prior, r.unit, r.prior_note),
    change: r.change_percent === null ? null : `${Number(r.change_percent).toFixed(2)}%`,
    tone: r.needs_reason ? "attention" : r.note ? "monitor" : "ok",
    needsReason: r.needs_reason,
    detail: r.reason ?? r.note,
  }));
  for (const [code, label] of DAY_CARDS) {
    const row = rows.find((r) => r.code === code);
    if (!row) continue;
    const cur = days(row.current);
    const pri = days(row.prior);
    cards.push({ key: `${code}_DAYS`, label, current: cur ?? "n/a", prior: pri ?? "n/a", change: null, tone: "ok", needsReason: false, detail: null });
  }
  return cards;
}
