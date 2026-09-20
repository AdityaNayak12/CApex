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
  status: "PENDING" | "REVIEWED" | "CLEARED" | "FLAGGED_FOR_FOLLOWUP" | "open" | "assigned" | "investigating" | "client_query" | "resolved" | "accepted_risk" | "false_positive" | string;
  auditor_notes: string | null;
  created_at: string;
  rule_id?: string;
  explanation?: string | null;
  suggested_action?: string | null;
  professional_reference?: string | null;
  entity_id?: number;
  ledger_account_id?: number | null;
  journal_entry_id?: number | null;
  account_refs?: unknown[];
  journal_refs?: unknown[];
  source_reference?: Record<string, unknown>;
  evidence_reference?: Record<string, unknown>;
  evidence_refs?: Array<Record<string, unknown>>;
  fingerprint?: string | null;
  assignee_id?: number | null;
  materiality_behavior?: Record<string, unknown>;
  resolution_metadata?: Record<string, unknown>;
  period_start?: string;
  period_end?: string;
}

export type Finding = Exception;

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
  role: PlanningRole;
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

export type PlanningStatus = "draft" | "prepared" | "under_review" | "approved" | "locked";
export type PlanningRole = "admin" | "partner" | "manager" | "preparer" | "client";

export interface Engagement {
  id: number;
  organization_id: number;
  entity_id: number;
  financial_period_id: number | null;
  name: string;
  period_start: string | null;
  period_end: string | null;
  scope: Record<string, unknown>;
  letter_metadata: Record<string, unknown>;
  status: PlanningStatus;
  partner_review_state: string;
  rejection_note: string | null;
  created_by_user_id: number | null;
  partner_user_id: number | null;
  prepared_by_user_id: number | null;
  reviewed_by_user_id: number | null;
  approved_by_user_id: number | null;
  locked_by_user_id: number | null;
  created_at: string;
  updated_at: string;
}

export interface EngagementCreateInput {
  entity_id: number;
  financial_period_id?: number;
  name: string;
  period_start?: string;
  period_end?: string;
  scope?: Record<string, unknown>;
  letter_metadata?: Record<string, unknown>;
}

export interface EngagementUpdateInput {
  name?: string;
  period_start?: string | null;
  period_end?: string | null;
  scope?: Record<string, unknown>;
  letter_metadata?: Record<string, unknown>;
  partner_user_id?: number;
}

export interface EngagementMember {
  id: number;
  engagement_id: number;
  user_id: number;
  role: PlanningRole;
  member_role: string | null;
  is_active: boolean;
  added_at: string;
}

export interface PlanningChecklistItem {
  id: number;
  engagement_id: number;
  item_key: string;
  title: string;
  is_complete: boolean;
  notes: string | null;
  completed_by_user_id: number | null;
  completed_at: string | null;
}

export interface RiskAssessment {
  id: number;
  engagement_id: number;
  risk_area: string;
  description: string | null;
  inherent_risk: string | null;
  control_risk: string | null;
  residual_risk: string | null;
  risk_rating: string | null;
  response: string | null;
  rationale: string | null;
  inputs_json: Record<string, unknown>;
  calculation_result: Record<string, unknown>;
  assessed_by_user_id: number | null;
  created_at: string;
}

export interface MaterialityAssessment {
  id: number;
  engagement_id: number;
  benchmark: string;
  benchmark_value: string | null;
  percentage: string | null;
  performance_percentage: string | null;
  trivial_error_percentage: string | null;
  overall_materiality: string | null;
  performance_materiality: string | null;
  trivial_error: string | null;
  inputs_json: Record<string, unknown>;
  calculation_result: Record<string, unknown>;
  calculation_version: string;
  prepared_by_user_id: number | null;
  created_at: string;
}

export interface SamplingPlan {
  id: number;
  engagement_id: number;
  population_name: string;
  population_size: number;
  method: string;
  sampling_method: string | null;
  confidence_level: string;
  tolerable_error: string;
  expected_error: string;
  sample_size: number;
  random_seed: string | null;
  inputs_json: Record<string, unknown>;
  calculation_result: Record<string, unknown>;
  calculation_version: string;
  prepared_by_user_id: number | null;
  created_at: string;
}

export interface AuditTask {
  id: number;
  engagement_id: number;
  title: string;
  description: string | null;
  status: string;
  priority: string;
  assigned_to_user_id: number | null;
  reviewer_user_id: number | null;
  due_date: string | null;
  notes: string | null;
  completed_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface PlanningResponse {
  engagement: Engagement;
  status: PlanningStatus;
  allowed_transitions: PlanningStatus[];
  members: EngagementMember[];
  checklist: PlanningChecklistItem[];
  risks: RiskAssessment[];
  materiality: MaterialityAssessment | null;
  sampling: SamplingPlan | null;
  tasks: AuditTask[];
}

export interface EvidenceFolder {
  id: number;
  engagement_id: number;
  parent_id: number | null;
  name: string;
  created_by_user_id: number | null;
  created_at: string;
}

export interface EvidenceVersion {
  id: number;
  evidence_file_id: number | null;
  version_number: number;
  content_sha256: string;
  original_filename: string;
  media_type: string;
  byte_size: number;
  uploader_id: number | null;
  created_at: string;
  download_url: string;
}

export interface EvidenceFile {
  id: number;
  engagement_id: number;
  folder_id: number | null;
  name: string;
  description: string | null;
  tags: string[];
  created_by_user_id: number | null;
  created_at: string;
  download_url: string | null;
  versions: EvidenceVersion[];
}

export type EvidenceRequestStatus = "requested" | "uploaded" | "under_review" | "accepted" | "rejected" | "resubmitted";

export interface EvidenceRequest {
  id: number;
  engagement_id: number;
  folder_id: number | null;
  evidence_file_id: number | null;
  rejected_version_id: number | null;
  title: string;
  description: string | null;
  status: EvidenceRequestStatus;
  requested_by_user_id: number | null;
  assigned_to_user_id: number | null;
  due_date: string | null;
  rejection_note: string | null;
  created_at: string;
  updated_at: string;
}

export interface EvidenceComment {
  id: number;
  evidence_file_id: number | null;
  evidence_request_id: number | null;
  author_id: number | null;
  body: string;
  created_at: string;
}

export type EvidenceTargetType = "engagement" | "evidence_request" | "audit_task" | "exception" | "journal_entry";

export interface EvidenceRequestInput {
  title: string;
  description?: string | null;
  folder_id?: number | null;
  assigned_to_user_id?: number | null;
  due_date?: string | null;
}

export interface EvidenceLink {
  id: number;
  evidence_file_id: number;
  target_type: string;
  target_id: number;
  created_by_user_id: number | null;
  created_at: string;
}

export interface EvidenceRoom {
  folders: EvidenceFolder[];
  files: EvidenceFile[];
  requests: EvidenceRequest[];
  comments: EvidenceComment[];
  links: EvidenceLink[];
}
