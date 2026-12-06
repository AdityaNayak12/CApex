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

export const METHOD_LABEL: Record<string, string> = { pan: "PAN on ledger", gstin: "PAN in ledger GSTIN", manual: "Confirmed link", name: "Name match (review)" };
