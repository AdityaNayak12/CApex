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
  debits: number | null;
  credits: number | null;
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
    debits: num(row.total_debits),
    credits: num(row.total_credits),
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
  // Set when ageing is worked out from journal lines rather than read from open balances.
  basisNote: string | null;
  // Balances on the wrong side (credit on debtors, debit on creditors), which are shown here but not aged.
  oppositeSide: number;
  // Aged by ledger, because the books link it to no party: the opening balance of a control account, or entries with no name.
  unidentified: number;
}

export function ageingView(block: unknown): AgeingView {
  const b = asObj(block);
  const missing = Array.isArray(b.missing_inputs) ? (b.missing_inputs as unknown[]).map(String) : [];
  if (b.status !== "ready") return { ready: false, missing, total: 0, buckets: [], over180: null, parties: [], basisNote: null, oppositeSide: 0, unidentified: 0 };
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
  return { ready: true, missing, total, buckets, over180, parties, basisNote: typeof b.basis_note === "string" ? b.basis_note : null, oppositeSide: num(b.opposite_side_balances) ?? 0, unidentified: num(b.unidentified) ?? 0 };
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

// Plain-language names for the input codes the backend reports as missing, so a CA never sees field names.
const INPUT_LABELS: Record<string, string> = {
  account_mappings: "Schedule III mapping for some accounts",
  accumulated_depreciation: "accumulated depreciation",
  active_source_batches: "an imported ledger for this period",
  ageing_rows: "outstanding party balances",
  asset_class: "fixed asset class",
  bank_statement: "bank statement",
  book_balance: "book balance per ledger",
  contingency_register: "contingent liabilities register",
  counterparty: "counterparty on loans and advances",
  due_date: "due dates on invoices or balances",
  gross_cost: "gross cost of fixed assets",
  journal_entries: "journal entries",
  posting_date: "posting dates on entries",
  prior_snapshots: "prior year balances",
  related_party_dimension: "related party tagging",
};

export const inputLabel = (code: string): string => INPUT_LABELS[code] ?? code.replace(/_/g, " ");

const INPUT_HINTS: Record<string, string> = {
  account_mappings: "Map each account to a Schedule III line on the Schedule III tab.",
  accumulated_depreciation: "Import the fixed asset register with accumulated depreciation.",
  active_source_batches: "Import a ledger for this period.",
  ageing_rows: "Import party-wise outstanding balances.",
  asset_class: "Tag each fixed asset with its class.",
  bank_statement: "Import the bank statement for the period.",
  book_balance: "Import the bank ledger balance from your books.",
  contingency_register: "Upload the contingent liabilities register.",
  counterparty: "Add the counterparty name on loans and advances.",
  due_date: "Import invoices or balances with due dates.",
  gross_cost: "Import the fixed asset register with gross cost.",
  journal_entries: "Import a ledger that includes journal entries.",
  posting_date: "Make sure each entry carries a posting date.",
  prior_snapshots: "Import last year's closing balances.",
  related_party_dimension: "Tag related parties in your ledger.",
};

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;
const neededInputs = (missing: ReadonlyArray<string>, mappingExceptions: number) => [...new Set(missing.filter((m) => !(m === "account_mappings" && mappingExceptions > 0)))];

/** Short one-line note for the "review before relying" banner. */
export function reviewInputsText(missing: ReadonlyArray<string>, mappingExceptions: number): string {
  const parts: string[] = [];
  if (mappingExceptions > 0) parts.push(plural(mappingExceptions, "account", "accounts") + " not mapped to Schedule III");
  const n = neededInputs(missing, mappingExceptions).length;
  if (n > 0) parts.push(plural(n, "input", "inputs") + " missing");
  return parts.join(" · ");
}

/** Detail rows for the "Learn more" dialog: what is wrong and what to do about it. */
export function reviewInputsDetails(missing: ReadonlyArray<string>, mappingExceptions: number): Array<{ title: string; hint: string }> {
  const rows: Array<{ title: string; hint: string }> = [];
  if (mappingExceptions > 0) rows.push({ title: `${plural(mappingExceptions, "account", "accounts")} not mapped to Schedule III`, hint: INPUT_HINTS.account_mappings });
  for (const code of neededInputs(missing, mappingExceptions)) rows.push({ title: inputLabel(code), hint: INPUT_HINTS[code] ?? "Import the missing data and refresh." });
  return rows;
}

/** "Needs due dates on invoices or balances and prior year balances" style list. */
export const inputLabels = (codes: ReadonlyArray<string>): string => [...new Set(codes.map(inputLabel))].join(", ");
