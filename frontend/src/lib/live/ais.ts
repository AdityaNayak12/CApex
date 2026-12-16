// Types for the AIS reconciliation page (backend: app/routers/ais.py). PANs arrive masked.

export type AisAmount = { rows: number; amount: string };

export type AisSource = {
  id: number;
  fy: string;
  as_of: string;
  original_filename: string;
  content_sha256: string;
  parser_version: string;
  row_count: number;
  meta: { pan: string | null; name?: string; download_id?: string; blocks?: number; pages?: number; warnings?: AisWarning[] };
  summary: Record<string, AisAmount & { codes: Record<string, AisAmount> }>;
  created_at: string;
};

// An SFT block whose header shows a processed value that differs from its rows' total.
export type AisWarning = { block: number; code: string; page: number; header_amount: string; rows_total: string };

export type AisLedger = { id: number; name: string; group_name: string | null };

export type AisCategoryMapping = {
  category: string;
  label: string;
  grain: "party" | "category";
  reconcile: boolean;
  ais_rows: number;
  ais_amount: string;
  codes: string[];
  ledger_account_ids: number[];
  status: "confirmed" | "suggested" | "info_only";
  rationale: string | null;
  confirmed_at: string | null;
};

export type AisMappings = { source_id: number; categories_version: string; categories: AisCategoryMapping[]; ledgers: AisLedger[] };

export type AisCounterparty = {
  counterparty_id: string;
  name: string;
  id_type: "PAN" | "TAN";
  id_masked: string;
  categories: string[];
  rows: number;
  amount: string;
  ledger_id: number | null;
  ledger_name: string | null;
  method: "pan" | "gstin" | "name" | "manual" | null;
  confirmed: boolean;
  candidates: Array<{ ledger_id: number; score: number | null; name: string | null }>;
};

export type AisPartyLinks = { source_id: number; counterparties: AisCounterparty[]; ledgers: AisLedger[] };

export type AisExceptionState = "open" | "reviewed" | "resolved" | "accepted";

export type AisException = {
  id: number;
  run_id: number;
  code: string;
  owner: string;
  rule_id: string;
  category: string;
  category_label: string;
  party: string;
  party_account_id: number | null;
  amount: string;
  ais_total: string;
  books_total: string;
  explanation: string;
  lineage: { ais_source_id: number; ais_row_ids: string[]; journal_line_ids: number[] };
  state: AisExceptionState;
  rationale: string | null;
  updated_at: string | null;
};

export type AisCategorySummary = { label: string; groups: number; ais_total: string; books_total: string; matched_ais_value: string; exceptions: number };

export type AisRun = {
  id: number;
  source_id: number;
  rule_version: string;
  config: { version: string; rounding_tolerance?: string; cutoff_days: number };
  config_hash: string;
  input_fingerprint: string;
  result_fingerprint: string;
  summary: Record<string, AisCategorySummary>;
  created_at: string;
  open_exceptions: number;
  exceptions?: AisException[];
};

export const CODE_LABEL: Record<string, string> = {
  NOT_IN_BOOKS: "Not in books",
  NOT_IN_AIS: "Not in AIS",
  AMOUNT_DIFF: "Amount differs",
  TIMING: "Cut-off timing",
  GST_COMPONENT: "GST in AIS amount",
  ROUNDING: "Rounding",
  NEEDS_REVIEW: "Needs mapping",
  WRONG_PAN: "Other taxpayer",
  AIS_DUPLICATE: "Duplicate in AIS",
  AIS_26AS_DIFF: "AIS vs 26AS",
};

export const METHOD_LABEL: Record<string, string> = { pan: "PAN on ledger", gstin: "PAN in ledger GSTIN", manual: "Confirmed link", name: "Name match (review)" };
