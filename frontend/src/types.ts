export interface Entity {
  id: number;
  name: string;
  financial_year_start: string;
  financial_year_end: string;
  materiality_threshold: number;
  gstin?: string | null;
  sector?: string | null;
  rule_pack?: string | null;
  has_uploaded: boolean;
  scrutinized: boolean;
}

export interface Exception {
  id: number;
  rule_name: string;
  severity: string;
  message: string;
  ledger_account_name: string | null;
  status: "PENDING" | "REVIEWED" | "CLEARED" | "FLAGGED_FOR_FOLLOWUP" | string;
  auditor_notes: string | null;
  created_at: string;
}

export interface IngestionResult {
  status?: string;
  readiness?: string;
  validation_report?: Record<string, unknown>;
  baseline_coverage?: { present?: boolean; complete?: boolean; reason?: string; account_count?: number };
  gaps?: Array<{ start?: string; end?: string }>;
  warnings?: unknown[];
  errors?: unknown[];
  dataset_fingerprint?: string;
  active_batch_ids?: number[];
  source_batch_ids?: number[];
  source_lineage?: { source_family?: string; selected_batch_ids?: number[] };
}

export interface AuthUser {
  email: string;
  organization_name: string;
}

export interface Period {
  period_start: string;
  period_end: string;
  source?: string;
}

export type UploadSource = "tally_xml" | "xlsx" | null;

export interface NewEntityForm {
  name: string;
  materiality_threshold: string;
  gstin: string;
  sector: string;
  rule_pack: string;
}

export interface PeriodDates {
  start: string;
  end: string;
}
