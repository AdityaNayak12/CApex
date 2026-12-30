// Types and pure helpers for the draft financial statements page (backend: app/routers/financials.py).

export type FsLineItem = { code: string; label: string; section: string; statement: "balance_sheet" | "profit_loss"; side: "debit" | "credit" };

export type FsFormatPack = { pack: string; version: string; title: string; sha256: string; signed_off: boolean; constitutions: string[]; rounding_units: string[]; line_items: FsLineItem[] };

export const CONSTITUTION_LABELS: Record<string, string> = {
  company: "Company",
  partnership: "Partnership firm",
  proprietorship: "Proprietorship",
  llp: "LLP",
  trust: "Trust",
  aop: "AOP / BOI",
};

// The format pack an entity's constitution uses; null while unset or unsupported (LLP).
export function packForConstitution(packs: FsFormatPack[], constitution: string | null | undefined): FsFormatPack | null {
  return constitution ? packs.find((p) => p.constitutions.includes(constitution)) ?? null : null;
}

export type FsSuggestionSource = "carry_forward" | "keyword" | "reserved_group" | "model" | "model_unsure" | "none";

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

export type FsLedgerAmount = { key: string; name: string; amount: string; prior: string | null; split?: "in" | "out"; sub_head?: string };

export type FsSubHead = { code: string; label: string; itemise: boolean; amount: string; prior: string | null };

export type FsLine = { code: string; label: string; current: string; prior: string | null; ledgers: FsLedgerAmount[]; sub_heads?: FsSubHead[] };

export type FsNode = { code: string; label: string; lines: FsLine[]; groups: Array<{ code: string; label: string; lines: FsLine[]; current: string; prior: string | null }>; current: string; prior: string | null };

export type FsCheck = { code: string; label: string; status: "pass" | "fail" | "not_applicable"; detail: Record<string, unknown> | null };

export type FsProfit = { total_income: string; total_expenses: string; profit_before_exceptional_and_tax: string; profit_for_the_year: string };

export type FsFieldType = "text" | "longtext" | "money" | "number" | "percent" | "date" | "bool" | "enum" | "ledger" | "table";

export type FsField = { name: string; label: string; type: FsFieldType; required?: boolean; options?: string[]; columns?: FsField[] };

export type FsDisclosureStatus = "missing" | "draft" | "confirmed" | "not_applicable";

export type FsPayload = Record<string, unknown>;

export type FsDisclosure = {
  code: string;
  title: string;
  fields: FsField[];
  status: FsDisclosureStatus;
  source: "saved" | "carried_forward" | "pack_default" | "none";
  payload: FsPayload | null;
  reason: string | null;
  confirmed_at?: string | null;
};

export type FsNote = {
  code: string;
  number: number;
  title: string;
  form: string | null;
  form_status: FsDisclosureStatus | null;
  not_applicable_reason: string | null;
  lines: FsLine[];
  total: string;
  prior_total: string | null;
  inputs: FsPayload | null;
  ledger_balances: Record<string, string>;
  split: { tag: string; in_label: string; out_label: string; in_total: string; out_total: string; in_prior: string | null; out_prior: string | null } | null;
  extra_forms: string[];
  ageing: FsAgeing | null;
  ratios: FsRatio[] | null;
  allocation: Array<{ name: string; share_percent: string; capital: string; current: string; profit_share: string; closing: string }> | null;
  tie: { name: string; value: string; face: string; difference: string; status: "pass" | "fail" } | null;
  movement?: Array<{ label: string; opening: string; profit: string; other: string; closing: string }> | null;
};

export type FsAgeing = {
  kind: "receivables" | "payables";
  as_of: string;
  buckets: string[];
  rows: Array<{ category: string; amounts: string[]; total: string }>;
  credit_balances: string;
  total: string;
  unaged: Array<{ name: string; amount: string }>;
  brought_forward_note: string | null;
};

export type FsRatio = { code: string; label: string; unit: "times" | "percent"; current: string | null; prior: string | null; change_percent: string | null; needs_reason: boolean; reason: string | null; note: string | null; prior_note: string | null };

// "4.00" times or "10.00%"; a missing value says why in plain words.
export function ratioText(value: string | null, unit: FsRatio["unit"], note: string | null): string {
  if (value !== null) return `${Number(value).toFixed(2)}${unit === "percent" ? "%" : ""}`;
  return note?.startsWith("needs ") ? "Input needed" : "n/a";
}

export type FsReclass = { rule: string; label: string; key: string; name: string; from: string; to: string; amount: string; switched_off?: boolean; reason?: string; error?: string };

export type FsReclassOverride = { id: number; rule: string; ledger_account_id: number; reason: string };

export type FsComparativeDifference = { code: string; label: string; released: string; shown: string; difference: string; mark: { kind: string; reason: string } | null };

export type FsCashFlowSection = { code: "operating" | "investing" | "financing"; label: string; rows: Array<{ label: string; amount: string }>; total: string };

export type FsCashFlow = {
  basis: "prior_year" | "opening_balances";
  required: boolean;
  sections: FsCashFlowSection[];
  net_change: string;
  opening_cash: string;
  closing_cash: string;
  difference: string;
  prior: { sections: FsCashFlowSection[]; net_change: string; opening_cash: string; closing_cash: string } | null;
};

// Last year's amount for a cash flow row, matched by section and label.
export function priorCashFlowAmount(flow: FsCashFlow, section: string, label: string): string | null {
  return flow.prior?.sections.find((s) => s.code === section)?.rows.find((r) => r.label === label)?.amount ?? null;
}

export type FsRounding = {
  unit: string;
  divisor: string;
  balance_sheet: FsNode[];
  profit_and_loss: FsNode[];
  profit: FsProfit;
  prior_profit: FsProfit | null;
  plug: { line: string; current: string; prior: string | null };
};

export type FsChecklistItem = { form: string; title: string; status: "filled" | "not_applicable" | "draft" | "missing"; reason: string | null };

export type FsStatements = {
  pack: { pack: string; version: string; sha256: string; title: string };
  balance_sheet: FsNode[];
  profit_and_loss: FsNode[];
  profit: FsProfit;
  prior_profit: FsProfit | null;
  eps?: { basic: string | null; diluted: string | null; basic_prior: string | null; diluted_prior: string | null } | null;
  reclassifications: FsReclass[];
  unmapped: Array<{ ledger_account_id: number; name: string; closing: string }>;
  checks: FsCheck[];
  notes: FsNote[];
  note_refs: Record<string, number>;
  checklist: FsChecklistItem[];
  cash_flow: FsCashFlow | null;
  rounding: FsRounding | null;
  ready: boolean;
  input_fingerprint: string;
  result_fingerprint: string;
};

export type FsApprovalMeeting = "board_meeting" | "partners_meeting" | "proprietor";

export type FsApproval = { meeting: FsApprovalMeeting; approved_on: string; approvers: string[]; note: string | null; recorded_by_user_id: number | null; recorded_at: string | null };

export type FsDraft = { id: number; version: number; pack: string; input_fingerprint: string; result_fingerprint: string; released_by_user_id: number | null; created_at: string | null; approval?: FsApproval | null };

export const MEETING_LABELS: Record<FsApprovalMeeting, string> = {
  board_meeting: "Board meeting",
  partners_meeting: "Partners' meeting",
  proprietor: "Proprietor",
};

// Names typed one per line or comma-separated; blanks dropped.
export function parseApprovers(text: string): string[] {
  return text.split(/[,\n]/).map((name) => name.trim()).filter(Boolean);
}

export type FsDraftComparison = {
  from: FsDraft;
  to: FsDraft;
  lines: Array<{ code: string; statement: string; label: string; before: string; after: string; difference: string }>;
  notes: Array<{ code: string; title: string; changes: Array<"added" | "removed" | "total" | "inputs">; before: string | null; after: string | null }>;
  checks: Array<{ code: string; label: string; before: string | null; after: string }>;
  profit: { before: string; after: string };
  same_figures: boolean;
};

// Compare the previous release with the latest by default; null until there are two.
export function defaultComparison(drafts: Pick<FsDraft, "id" | "version">[]): { from: number; to: number } | null {
  if (drafts.length < 2) return null;
  const sorted = [...drafts].sort((a, b) => a.version - b.version);
  return { from: sorted[sorted.length - 2].id, to: sorted[sorted.length - 1].id };
}

export const SOURCE_LABELS: Record<FsSuggestionSource, string> = {
  carry_forward: "Last year",
  reserved_group: "Group",
  keyword: "Ledger name",
  model: "Model, check it",
  model_unsure: "Model not sure",
  none: "No match",
};

export const KIND_LABELS: Record<FsAdjustmentKind, string> = {
  proposed: "Proposed",
  agreed: "Agreed",
  reclassification: "Reclassification",
  passed: "Passed (unadjusted)",
};

// Ledgers still needing a decision, how many the bulk accept would clear, how many the model can be asked about, and how
// many have its head but are not mapped yet.
export function mappingCounts(rows: Pick<FsMappingRow, "line_code" | "suggested_code" | "suggestion_source">[]) {
  const open = rows.filter((r) => !r.line_code);
  const bulkReady = open.filter((r) => r.suggested_code && (r.suggestion_source === "carry_forward" || r.suggestion_source === "reserved_group")).length;
  return { unmapped: open.length, bulkReady, rowByRow: open.length - bulkReady, unasked: open.filter((r) => r.suggestion_source === "none").length, modelReady: open.filter((r) => r.suggestion_source === "model").length };
}

// A head other than the suggestion needs a reason, unless the suggestion was only the model's.
export function headNeedsReason(row: Pick<FsMappingRow, "suggested_code" | "suggestion_source">, code: string) {
  return !!code && !!row.suggested_code && row.suggestion_source !== "model" && row.suggested_code !== code;
}

/** Newly read rows while the model works. A mapped row takes only the suggestion, so a head saved meanwhile is not undone. */
export function applySuggestions<R extends Pick<FsMappingRow, "ledger_account_id" | "line_code" | "suggested_code" | "suggestion_source">>(rows: R[], fresh: R[]): R[] {
  const byLedger = new Map(fresh.map((r) => [r.ledger_account_id, r]));
  return rows.map((r) => {
    const f = byLedger.get(r.ledger_account_id);
    if (!f) return r;
    return r.line_code ? { ...r, suggested_code: f.suggested_code, suggestion_source: f.suggestion_source } : f;
  });
}

// The bulk endpoint's cap per request.
export const BULK_MAPPING_LIMIT = 1000;

// Payload for the ticked ledgers: one head for all, or each ledger's own suggestion when head is "".
export function bulkMappings(rows: Pick<FsMappingRow, "ledger_account_id" | "suggested_code">[], head: string, reason: string) {
  return rows.flatMap((r) => {
    const code = head || r.suggested_code;
    return code ? [{ ledger_account_id: r.ledger_account_id, line_code: code, reason: reason.trim() || undefined }] : [];
  });
}

/** The rows after a save, as the server now has them, so one saved head does not re-read every ledger. */
export function applyMappings<R extends Pick<FsMappingRow, "ledger_account_id" | "line_code" | "review_state" | "reason" | "suggested_code" | "suggestion_source" | "changed_from_prior">>(
  rows: R[],
  saved: ReadonlyArray<{ ledger_account_id: number; line_code: string; reason?: string }>,
): R[] {
  const byLedger = new Map(saved.map((s) => [s.ledger_account_id, s]));
  return rows.map((r) => {
    const s = byLedger.get(r.ledger_account_id);
    if (!s) return r;
    // A carry_forward suggestion is last year's head, so any other head is a change from it.
    return { ...r, line_code: s.line_code, review_state: "APPROVED", reason: s.reason ?? r.reason, changed_from_prior: r.suggestion_source === "carry_forward" && s.line_code !== r.suggested_code };
  });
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

export const DISCLOSURE_LABELS: Record<FsDisclosureStatus, string> = {
  missing: "Not filled",
  draft: "Draft, not confirmed",
  confirmed: "Confirmed",
  not_applicable: "Not applicable",
};

// A blank table row: empty text for every column, unticked boxes.
export function blankRow(columns: FsField[]): FsPayload {
  return Object.fromEntries(columns.map((c) => [c.name, c.type === "bool" ? false : ""]));
}

// An editable copy of a form's payload with every field present, so inputs stay controlled.
export function formDraft(fields: FsField[], payload: FsPayload | null): FsPayload {
  return Object.fromEntries(fields.map((f) => {
    const value = payload?.[f.name];
    if (f.type === "table") return [f.name, Array.isArray(value) ? value.map((row) => ({ ...blankRow(f.columns ?? []), ...(row as FsPayload) })) : []];
    if (f.type === "bool") return [f.name, value === true];
    return [f.name, value === null || value === undefined ? "" : value];
  }));
}

// Disclosures still blocking release: missing or saved but not confirmed.
export function openChecklist(items: FsChecklistItem[]): FsChecklistItem[] {
  return items.filter((i) => i.status === "missing" || i.status === "draft");
}

// "ledger:12" -> 12; line-code keys (direct adjustments) have no ledger.
export function ledgerIdFromKey(key: string): number | null {
  return key.startsWith("ledger:") ? Number(key.slice(7)) : null;
}

// The general form's payload with one comparative mark added or replaced, other fields kept.
export function withComparativeMark(payload: FsPayload | null, mark: { line_code: string; kind: string; reason: string }): FsPayload {
  const marks = ((payload?.comparative_marks as Array<{ line_code: string }> | undefined) ?? []).filter((m) => m.line_code !== mark.line_code);
  return { ...(payload ?? {}), comparative_marks: [...marks, mark] };
}
