// Types and pure helpers for the TDS reconciliation page (backend: app/routers/tds.py).

export type TdsRulePack = {
  pack: string;
  version: string;
  law: string;
  effective_from: string;
  effective_to: string;
  approved_by: string | null;
  signed_off: boolean;
  sha256: string;
  natures: Record<string, { section: string }>;
};

export type TdsLedger = {
  ledger_account_id: number;
  name: string;
  group_name: string | null;
  role: "party" | "expense" | "tds_duty";
  pan: string | null;
  pan_missing: boolean;
  deductee_type: string | null;
  tally_nature_of_payment: string | null;
  nature_code: string | null;
  section: string | null;
  mapping_source: "user" | "tally" | null;
  mapping_rationale: string | null;
};

export type TdsChallanSource = {
  id: number;
  original_filename: string;
  content_sha256: string;
  row_count: number;
  rows: Array<{ cin: string; deposit_date: string; section_code: string; tax_amount: string }>;
  meta?: Record<string, unknown>;
  created_at: string;
};

// Statement (26Q) and 26AS uploads share the source shape; meta carries quarter/filed_on or as_of.
export type TdsSourceFile = {
  id: number;
  kind: "statement" | "form26as";
  original_filename: string;
  content_sha256: string;
  row_count: number;
  meta: { quarter?: string; tan?: string; filed_on?: string; due_date?: string; as_of?: string };
  created_at: string;
};

export type TdsGate = { key: string; label: string; passed: boolean; status: "passed" | "waived" | "failed"; detail: string };

export type TdsClause34 = {
  clause_34a: Array<{ tan: string | null; section: string; nature: string } & Record<`col_${4 | 5 | 6 | 7 | 8 | 9 | 10}`, string>>;
  clause_34b: Array<{ tan: string | null; form: string; quarter: string; due_date: string; filed_on: string | null; all_transactions_reported: boolean; missing_details: string[] }>;
  clause_34c: Array<{ tan: string | null; interest_payable_201_1a: string; interest_paid: string; date_of_payment: string | null }>;
  clause_21b: Array<{ party: string | null; section: string | null; reason: string; base_amount: string; disallowance: string }>;
  notes: string[];
};

export type TdsExceptionState = "open" | "reviewed" | "resolved" | "accepted";

export type TdsException = {
  id: number;
  code: string;
  owner: string;
  party: string | null;
  nature_code: string | null;
  section: string | null;
  period: string | null;
  amount: string;
  base_amount: string;
  interest: string;
  explanation: string;
  lineage: { journal_line_ids: number[]; challan_cins: string[] };
  state: TdsExceptionState;
  rationale: string | null;
};

export type TdsLiability = {
  party: string;
  nature_code: string;
  section: string;
  rate: string;
  rate_basis: string;
  booked_amount: string;
  liable_amount: string;
  tds_required: string;
  tds_deducted: string;
};

export type TdsRun = {
  id: number;
  pack: { id: string; version: string; sha256: string; signed_off: boolean };
  config: { as_of: string };
  input_fingerprint: string;
  result_fingerprint: string;
  summary: {
    liable_amount: string;
    tds_required: string;
    tds_deducted: string;
    challan_total: string;
    deposit_match_rate: number | null;
    exception_counts: Record<string, number>;
    interest_total: string;
    receivable?: { books: string; form26as: string | null; not_final?: string; as_of: string | null } | null;
    year_end_payable?: { from: string; to: string; ledgers: string[]; payable: string | null; challans: string | null; difference: string | null; missing_balance: string[] } | null;
  };
  gates?: TdsGate[];
  reconciled?: boolean;
  created_at: string;
  liabilities?: TdsLiability[];
  exceptions?: TdsException[];
};

export const TDS_CODE_LABELS: Record<string, string> = {
  NOT_DEDUCTED: "Not deducted",
  SHORT_DEDUCTION: "Short deduction",
  EXCESS_DEDUCTION: "Excess deduction",
  LATE_DEDUCTION: "Late deduction",
  NOT_DEPOSITED: "Not deposited",
  LATE_DEPOSIT: "Late deposit",
  UNCONSUMED_CHALLAN: "Unconsumed challan",
  PAYABLE_MISMATCH: "TDS Payable ≠ April challans",
  PAN_INOPERATIVE: "No / inoperative PAN",
  ROUNDING: "Rounding",
  NEEDS_REVIEW: "Needs review",
  NOT_REPORTED: "Not reported in 26Q",
  PAN_MISMATCH: "PAN mismatch",
  SECTION_MISMATCH: "Section mismatch",
  QUARTER_ERROR: "Wrong quarter",
  LATE_FILING: "Late filing (234E)",
  CREDIT_NOT_IN_26AS: "Credit missing in 26AS",
  CREDIT_NOT_IN_BOOKS: "Credit not in books",
  TIMING: "Timing (26AS not updated)",
};

export const tdsCodeLabel = (code: string) => TDS_CODE_LABELS[code] ?? code;

// Form 26AS findings (TDS others deducted from this entity); every other code is the 26Q / deductor side.
export const FORM26AS_CODES: ReadonlySet<string> = new Set(["CREDIT_NOT_IN_26AS", "CREDIT_NOT_IN_BOOKS", "TIMING"]);
// Deposit findings: deducted TDS matched against uploaded challans.
export const CHALLAN_CODES: ReadonlySet<string> = new Set(["NOT_DEPOSITED", "LATE_DEPOSIT", "UNCONSUMED_CHALLAN", "PAYABLE_MISMATCH"]);
export type TdsView = "26q" | "challans" | "26as";
export const tdsView = (code: string): TdsView => (FORM26AS_CODES.has(code) ? "26as" : CHALLAN_CODES.has(code) ? "challans" : "26q");

// Money arrives as decimal strings so it never passes through float on the server.
export const money = (value: string | null | undefined) => Number(value ?? 0);

export function exceptionTotals(exceptions: TdsException[]) {
  const open = exceptions.filter((e) => e.state === "open");
  return {
    open: open.length,
    openAmount: open.reduce((sum, e) => sum + money(e.amount), 0),
    interest: exceptions.reduce((sum, e) => sum + money(e.interest), 0),
  };
}

export function ledgerGaps(ledgers: TdsLedger[]) {
  return {
    partiesWithoutPan: ledgers.filter((l) => l.role === "party" && l.pan_missing).length,
    unmappedExpenses: ledgers.filter((l) => l.role === "expense" && !l.nature_code && l.mapping_source !== "user").length,
  };
}

export const matchRateLabel = (rate: number | null) => (rate === null ? "—" : `${(rate * 100).toFixed(1)}%`);

// Pill states: pass / warn / fail already carry success / high / critical tones.
export const gatePill = (status: TdsGate["status"]) => ({ passed: "pass", waived: "warn", failed: "fail" })[status];
