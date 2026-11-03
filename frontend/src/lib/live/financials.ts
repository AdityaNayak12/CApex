// Types and pure helpers for the draft financial statements page (backend: app/routers/financials.py).

export type FsLineItem = { code: string; label: string; section: string; statement: "balance_sheet" | "profit_loss"; side: "debit" | "credit" };

export type FsFormatPack = { pack: string; version: string; title: string; sha256: string; signed_off: boolean; line_items: FsLineItem[] };

export type FsSuggestionSource = "carry_forward" | "keyword" | "reserved_group" | "none";

export type FsMappingRow = {
  ledger_account_id: number;
  name: string;
  group_name: string | null;
  closing_balance: string;
  line_code: string | null;
  review_state: string;
  reason: string | null;
  suggested_code: string | null;
  suggestion_source: FsSuggestionSource;
  new_this_year: boolean;
  changed_from_prior: boolean;
};

export type FsAdjustmentKind = "proposed" | "agreed" | "reclassification" | "passed";

export type FsAdjustmentLine = { ledger_account_id: number | null; line_code: string | null; debit: string; credit: string };

export type FsAdjustment = { id: number; kind: FsAdjustmentKind; narration: string; lines: FsAdjustmentLine[]; finding_id: number | null; approved_by_user_id: number | null; created_at: string | null };

export type FsLine = { code: string; label: string; current: string; prior: string | null; ledgers: Array<{ key: string; name: string; amount: string }> };

export type FsNode = { code: string; label: string; lines: FsLine[]; groups: Array<{ code: string; label: string; lines: FsLine[]; current: string; prior: string | null }>; current: string; prior: string | null };

export type FsCheck = { code: string; label: string; status: "pass" | "fail" | "not_applicable"; detail: Record<string, unknown> | null };

export type FsProfit = { total_income: string; total_expenses: string; profit_before_exceptional_and_tax: string; profit_for_the_year: string };

export type FsStatements = {
  pack: { pack: string; version: string; sha256: string; title: string };
  balance_sheet: FsNode[];
  profit_and_loss: FsNode[];
  profit: FsProfit;
  prior_profit: FsProfit | null;
  reclassifications: Array<{ rule: string; label: string; name: string; from: string; to: string; amount: string }>;
  unmapped: Array<{ ledger_account_id: number; name: string; closing: string }>;
  checks: FsCheck[];
  ready: boolean;
  input_fingerprint: string;
  result_fingerprint: string;
};

export type FsDraft = { id: number; version: number; pack: string; input_fingerprint: string; result_fingerprint: string; released_by_user_id: number | null; created_at: string | null };

export const SOURCE_LABELS: Record<FsSuggestionSource, string> = {
  carry_forward: "Last year",
  reserved_group: "Tally group",
  keyword: "Ledger name",
  none: "No match",
};

export const KIND_LABELS: Record<FsAdjustmentKind, string> = {
  proposed: "Proposed",
  agreed: "Agreed",
  reclassification: "Reclassification",
  passed: "Passed (unadjusted)",
};

// Ledgers still needing a decision, and how many the bulk accept would clear.
export function mappingCounts(rows: Pick<FsMappingRow, "line_code" | "suggested_code" | "suggestion_source">[]) {
  const open = rows.filter((r) => !r.line_code);
  return {
    unmapped: open.length,
    bulkReady: open.filter((r) => r.suggested_code && (r.suggestion_source === "carry_forward" || r.suggestion_source === "reserved_group")).length,
    rowByRow: open.filter((r) => r.suggestion_source === "keyword" || r.suggestion_source === "none").length,
  };
}

export type FsRow = { kind: "section" | "group" | "line" | "total"; code: string; label: string; current: number | null; prior: number | null };

const num = (value: string | null | undefined) => (value === null || value === undefined ? null : Number(value));

// Flatten the statement tree into the rows a Schedule III face shows, in order.
export function statementRows(tree: FsNode[]): FsRow[] {
  const rows: FsRow[] = [];
  for (const node of tree) {
    if (node.lines.length === 0 && node.groups.length === 0) continue;
    rows.push({ kind: "section", code: node.code, label: node.label, current: null, prior: null });
    for (const line of node.lines) rows.push({ kind: "line", code: line.code, label: line.label, current: num(line.current), prior: num(line.prior) });
    for (const group of node.groups) {
      rows.push({ kind: "group", code: group.code, label: group.label, current: null, prior: null });
      for (const line of group.lines) rows.push({ kind: "line", code: line.code, label: line.label, current: num(line.current), prior: num(line.prior) });
    }
    rows.push({ kind: "total", code: node.code, label: `Total ${node.label.toLowerCase()}`, current: num(node.current), prior: num(node.prior) });
  }
  return rows;
}

// Turn a debit/credit entry form into API lines, dropping blank rows.
export function adjustmentLines(rows: Array<{ target: string; debit: string; credit: string }>): FsAdjustmentLine[] {
  return rows
    .filter((r) => r.target && (Number(r.debit) > 0 || Number(r.credit) > 0))
    .map((r) => ({
      ledger_account_id: r.target.startsWith("ledger:") ? Number(r.target.slice(7)) : null,
      line_code: r.target.startsWith("code:") ? r.target.slice(5) : null,
      debit: r.debit || "0",
      credit: r.credit || "0",
    }));
}
