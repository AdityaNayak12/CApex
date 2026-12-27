export interface Entity {
  id: number;
  name: string;
  financial_year_start: string;
  financial_year_end: string;
  materiality_threshold: number;
  gstin?: string | null;
  pan?: string | null;
  sector?: string | null;
  rule_pack?: string | null;
  constitution?: string | null;
  tally_company_guid?: string | null;
  tally_company_name?: string | null;
  // Set on a branch (head office included): its group entity.
  parent_entity_id?: number | null;
  tan?: string | null;
  // Who document requests go to, by email or WhatsApp.
  contact_name?: string | null;
  contact_email?: string | null;
  contact_phone?: string | null;
  // The last connector sync refused because ledgers did not roll forward, and an approver's leave to import the next.
  tally_rollforward_rejection?: TallyRollforwardRejection | null;
  tally_rollforward_override?: { by_user_id: number; by: string; at: string } | null;
}

export interface TallyRollforwardRejection {
  at: string;
  period_start: string;
  period_end: string;
  ledger_count: number;
  ledgers: { ledger: string; opening: string; vouchers: string; closing: string; difference: string }[];
  /** Ledger names used on vouchers that no ledger has; absent on refusals saved before this was recorded. */
  unmatched_names?: string[];
}

/** The latest Tally Connector sync of a client, as the connector and then the import job report it. */
export interface TallySync {
  id: string;
  status: "running" | "succeeded" | "failed";
  percent: number;
  message: string;
  period_start: string;
  period_end: string;
  started_at: string;
  updated_at: string;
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
  documents_requested?: string[];
  evidence_request?: { id: number; status: string; title: string } | null;
  professional_reference?: string | null;
  entity_id?: number;
  ledger_account_id?: number | null;
  journal_entry_id?: number | null;
  account_refs?: unknown[];
  journal_refs?: unknown[];
  journal_ref_count?: number;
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

// Counts over every finding in scope; the list itself is capped.
export interface FindingsSummary {
  total: number;
  unmapped_ledgers: number;
  by_status: Record<string, number>;
  by_severity: Record<string, number>;
  unassigned: number;
}

export interface ScrutinyRunSummary {
  status: string;
  exceptions_count: number;
  scrutiny_run_id?: number | null;
}

export interface IngestionResult {
  message?: string;
  import_batch_id?: number | null;
  source_family?: string | null;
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

export interface AccountDetails {
  email: string;
  role: PlanningRole;
  organization_name: string;
  sign_in_methods: string[];
  created_at: string | null;
}

export interface Period {
  period_start: string;
  period_end: string;
  source?: string;
  original_filename?: string | null;
  tally_company?: string | null;
  imported_at?: string | null;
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
  // Rule pack resolved when the engagement was created; null for core rules only or engagements created before pinning.
  rule_pack_snapshot?: { name: string; version_tags: string[]; sectors: string[]; kinds: string[] } | null;
  created_at: string;
  updated_at: string;
}

export type ReviewPointStatus = "open" | "in_progress" | "resolved" | "waived";

export interface ReviewPoint {
  id: number;
  engagement_id: number;
  source_type: string;
  source_id: number | null;
  title: string;
  description: string | null;
  priority: string;
  blocking: boolean;
  status: ReviewPointStatus;
  assigned_to_user_id: number | null;
  created_by_user_id: number | null;
  resolution: string | null;
  resolved_by_user_id: number | null;
  resolved_at: string | null;
  reviewer_user_id: number | null;
  reviewer_decision: string | null;
  reviewed_at: string | null;
  created_at: string;
  updated_at: string;
}

export type ControlTestResult = "not_started" | "passed" | "failed" | "inconclusive";
export type DeficiencyStatus = "open" | "remediated" | "accepted" | "closed";

export interface ControlTest {
  id: number;
  control_id: number;
  engagement_id: number;
  procedure: string;
  result: ControlTestResult;
  sample_size: number | null;
  evidence_reference: Record<string, unknown>;
  notes: string | null;
  tested_by_user_id: number | null;
  tested_at: string | null;
}

export interface ControlDeficiency {
  id: number;
  control_id: number;
  engagement_id: number;
  title: string;
  description: string | null;
  severity: string;
  status: DeficiencyStatus;
  remediation_plan: string | null;
  owner_user_id: number | null;
  due_date: string | null;
  resolved_by_user_id: number | null;
  resolved_at: string | null;
}

export interface Control {
  id: number;
  questionnaire_id: number;
  engagement_id: number;
  code: string;
  title: string;
  description: string | null;
  risk: string | null;
  assertion: string | null;
  frequency: string | null;
  owner_user_id: number | null;
  status: "not_tested" | "effective" | "deficient" | "not_applicable";
  tests: ControlTest[];
  deficiencies: ControlDeficiency[];
}

export interface ControlQuestionnaire {
  id: number;
  organization_id: number;
  engagement_id: number;
  title: string;
  status: string;
  owner_user_id: number | null;
  controls: Control[];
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

export interface EngagementPerson {
  id: number;
  email: string;
  role: PlanningRole;
  is_active: boolean;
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
  people: EngagementPerson[];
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

export type EvidenceRequestStatus = "requested" | "uploaded" | "under_review" | "accepted" | "rejected" | "resubmitted" | "not_applicable";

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
  finding_fingerprint?: string | null;
  checklist_key?: string | null;
  na_reason?: string | null;
  published_at?: string | null;
  source?: "Standard" | "Ledger" | "Finding" | "Other";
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
  // Waits on the documents required list until requested; otherwise the client sees it at once.
  draft?: boolean;
  // A standard item from the shared pool (its code), so a later scrutiny run never asks twice.
  pool_code?: string;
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
  people: EngagementPerson[]; // for a client login, only the client logins on this engagement
}

export interface AnalyticsRow {
  [key: string]: unknown;
  account_id?: number | string;
  account_name?: string;
  line_item?: string;
  opening_balance?: string | number;
  period_movement?: string | number;
  closing_balance?: string | number;
}

export interface AccountMapping {
  id: number;
  entity_id: number;
  ledger_account_id: number;
  engagement_id: number | null;
  financial_year: number | null;
  statement_section: "balance_sheet" | "profit_loss" | null;
  schedule: string;
  line_item: string | null;
  review_state: string;
  mapping_source: string | null;
  confidence: number | null;
  reviewer_notes: string | null;
  reviewed_by_user_id: number | null;
  source_reference: Record<string, unknown>;
}

export interface AnalyticsReport {
  status: "ready" | "partial" | string;
  entity_id: number | null;
  financial_year: number | null;
  dataset_fingerprint: string | null;
  source_batch_ids?: number[];
  missing_inputs: string[];
  unsupported: unknown[];
  mapping_exceptions: AnalyticsRow[];
  variance_findings: AnalyticsRow[];
  variance_commentary?: string[];
  rollforward: AnalyticsRow[];
  balance_sheet: AnalyticsRow[];
  profit_and_loss: AnalyticsRow[];
  lead_schedules: Record<string, AnalyticsRow[]>;
  prior_period_comparison: Record<string, unknown>;
  monthly_trends: Record<string, unknown>;
  quarterly_trends: Record<string, unknown>;
  receivables_ageing: Record<string, unknown>;
  payables_ageing: Record<string, unknown>;
  fixed_assets: Record<string, unknown>;
  bank_reconciliation: Record<string, unknown>;
  related_party: Record<string, unknown>;
  loans_advances: Record<string, unknown>;
  contingent_liabilities: Record<string, unknown>;
}

export type ReconciliationKind = "gst_2b_purchases" | "gstr1_sales" | "gstr3b_books" | "tds_26as" | "tds_deductor_deductee" | "pf" | "pt" | "esi" | "bank";

// Bank reconciliation statement; amounts are decimal strings, null when the input that gives them is missing.
export interface BankSummary {
  ledger_account_id: number | null;
  ledger_name: string | null;
  book_closing_balance: string | null;
  cheques_not_presented: string | null;
  deposits_not_credited: string | null;
  bank_credits_not_in_books: string | null;
  bank_debits_not_in_books: string | null;
  expected_bank_balance: string | null;
  statement_closing_balance: string | null;
  difference: string | null;
}

export interface BankLedger {
  id: number;
  name: string;
  group_name: string | null;
}
export type ReconciliationStatus = "not_started" | "imported" | "matched" | "exceptions" | "reviewed" | "approved" | "discarded";

export interface Workpaper {
  id: number;
  organization_id: number;
  engagement_id: number;
  entity_id: number;
  workpaper_type: string;
  name: string;
  commentary: string | null;
  status: string;
  version: number;
  prepared_by_user_id: number | null;
  reviewed_by_user_id: number | null;
  locked_at: string | null;
  payload: Record<string, unknown>;
  source_references: Record<string, unknown>;
  professional_references: string[];
  versions?: Array<{ id: number; version_number: number; status: string; created_at: string }>;
  evidence_links?: WorkpaperEvidenceLink[];
  finding_links?: WorkpaperFindingLink[];
}

export interface EngagementActivity {
  id: number;
  actor_id: number | null;
  action: string;
  object_type: string;
  object_id: number;
  metadata_json: Record<string, unknown>;
  created_at: string;
}

export interface WorkpaperEvidenceLink {
  id: number;
  version_id: number | null;
  evidence_file_id: number | null;
  evidence_version_id: number | null;
  link_role: string;
}

export interface WorkpaperFindingLink {
  id: number;
  version_id: number | null;
  exception_id: number;
  link_role: string;
}

export interface WorkpaperGenerationResult {
  workpaper_type: string;
  name?: string;
  status: "missing_inputs";
  payload: Record<string, unknown>;
  source_references: Record<string, unknown>;
  missing_inputs: string[];
  professional_references: string[];
}

export interface AuditPack {
  id: number;
  organization_id: number;
  engagement_id: number;
  entity_id: number;
  version: number;
  status: "draft" | "approved" | "issued" | "locked" | string;
  completeness_status: "complete" | "incomplete" | string;
  missing_inputs: string[];
  blocking_reasons: string[];
  unresolved_items: Array<Record<string, unknown>>;
  evidence_index: Array<Record<string, unknown>>;
  source_dataset_fingerprint: string | null;
  source_references: Record<string, unknown>;
  professional_references: string[];
  audit_trail: Array<Record<string, unknown>>;
  review_status: Record<string, unknown>;
  signoff: Record<string, unknown>;
  sections: Record<string, unknown>;
  manifest: Record<string, unknown>;
  manifest_sha256: string;
  opinion_type: string | null;
  opinion_metadata: Record<string, unknown>;
  sa_700: Record<string, unknown>;
  sa_705: Record<string, unknown>;
  sa_706: Record<string, unknown>;
  udin: Record<string, unknown>;
  partner_approved_by_user_id: number | null;
  partner_approved_at: string | null;
  issued_by_user_id: number | null;
  issued_at: string | null;
  locked_by_user_id: number | null;
  locked_at: string | null;
  created_by_user_id: number | null;
  created_at: string;
  updated_at: string;
}

export interface ReconciliationSource {
  id: number;
  reconciliation_id: number;
  source_role: string;
  original_filename: string;
  media_type: string;
  content_sha256: string;
  validation_status: string;
  row_count: number;
  rows: Array<Record<string, unknown>>;
  evidence_reference: Record<string, unknown>;
  imported_by_user_id: number | null;
  created_at: string;
}

export interface ReconciliationMatch {
  id: number;
  reconciliation_id: number;
  source_row_ids: string[];
  book_row_ids: string[];
  journal_line_id: number | null;
  source_amount: string;
  book_amount: string;
  amount_difference: string;
  comparison: Record<string, unknown>;
}

export interface ReconciliationException {
  id: number;
  reconciliation_id: number;
  code: string;
  severity: string;
  source_row_ids: string[];
  book_row_ids: string[];
  journal_line_id: number | null;
  evidence_reference: Record<string, unknown>;
  source_amount: string;
  rule_explanation: string;
  explanation: string | null;
  resolution: string | null;
  reviewer_user_id: number | null;
  reviewed_at: string | null;
  status: string;
  created_at: string;
}

export interface Reconciliation {
  id: number;
  organization_id: number;
  engagement_id: number;
  entity_id: number;
  kind: ReconciliationKind;
  status: ReconciliationStatus;
  amount_basis: string;
  source_total: string;
  matched_total: string;
  exception_total: string;
  conservation_ok: boolean;
  tolerance_config: Record<string, unknown>;
  input_fingerprint: string | null;
  idempotency_key: string | null;
  reviewed_by_user_id: number | null;
  reviewed_at: string | null;
  approved_by_user_id: number | null;
  approved_at: string | null;
  discarded_by_user_id?: number | null;
  discarded_at?: string | null;
  discard_reason?: string | null;
  created_by_user_id: number | null;
  created_at: string;
  updated_at: string;
  sources: ReconciliationSource[];
  matches: ReconciliationMatch[];
  exceptions: ReconciliationException[];
  bank_summary?: BankSummary | null;
}

export interface ConnectorToken {
  id: number;
  name: string;
  token_prefix: string;
  created_at: string;
  last_used_at: string | null;
  revoked_at: string | null;
  created_by_email: string | null;
}

/** Returned once at mint time; `token` is the only copy of the plaintext. */
export interface ConnectorTokenCreated {
  id: number;
  name: string;
  token: string;
  token_prefix: string;
  created_at: string;
}

export interface TeamUser {
  id: number;
  email: string;
  role: PlanningRole;
  is_active: boolean;
  has_password: boolean;
  created_at: string;
}

export interface TeamInvite {
  id: number;
  email: string;
  role: PlanningRole | null;
  created_at: string;
  expires_at: string;
}

/** An invite or password-reset link; `token` is the only copy of the plaintext. */
export interface IssuedLink {
  id: number;
  email: string;
  role: PlanningRole | null;
  token: string;
  expires_at: string;
}

export interface InviteInfo {
  kind: "invite" | "password_reset" | "email_verification";
  email: string;
  role: PlanningRole | null;
  organization_name: string;
}
