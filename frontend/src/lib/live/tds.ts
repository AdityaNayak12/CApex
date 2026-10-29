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
  created_at: string;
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
  };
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
  PAN_INOPERATIVE: "No / inoperative PAN",
  ROUNDING: "Rounding",
  NEEDS_REVIEW: "Needs review",
};

export const tdsCodeLabel = (code: string) => TDS_CODE_LABELS[code] ?? code;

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
