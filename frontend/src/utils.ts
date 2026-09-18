const RULE_LABELS: Record<string, string> = {
  normal_balance_check: "Abnormal balance",
  opening_balance_continuity: "Opening balance continuity",
  trial_balance_balances: "Trial balance integrity",
  negative_cash_balance: "Negative cash",
  suspense_account_nonzero: "Unresolved suspense balance",
  manufacturing_low_inventory_movement: "Low inventory movement",
  manufacturing_gross_margin_shift: "Gross-margin movement",
};

export const BASE_URL = (import.meta.env.VITE_API_BASE_URL || "http://localhost:8000").replace(/\/$/, "");

export const ruleLabel = (ruleName: string) => RULE_LABELS[ruleName] || ruleName.replaceAll("_", " ");

export const responseError = async (response: Response, fallback: string) => {
  const body = await response.json().catch(() => null);
  const detail = body?.detail;
  if (detail && typeof detail === "object") {
    const parts = [
      detail.message,
      detail.failed_batch_status && `Batch: ${detail.failed_batch_status}`,
      detail.readiness && `Readiness: ${detail.readiness}`,
      detail.baseline_requirement?.reason,
    ];
    if (Array.isArray(detail.gaps) && detail.gaps.length) {
      parts.push(`Coverage gaps: ${detail.gaps.map((gap: { start?: string; end?: string }) => `${gap.start || "?"}–${gap.end || "?"}`).join(", ")}`);
    }
    if (Array.isArray(detail.errors) && detail.errors.length) parts.push(`Validation errors: ${detail.errors.slice(0, 2).join("; ")}`);
    if (Array.isArray(detail.source_batch_ids) && detail.source_batch_ids.length) {
      parts.push(`Source batches: ${detail.source_batch_ids.join(", ")}`);
    }
    if (detail.dataset_fingerprint) parts.push(`Dataset fingerprint: ${detail.dataset_fingerprint}`);
    return new Error(parts.filter(Boolean).join(" ") || `${fallback} (HTTP ${response.status})`);
  }
  return new Error(typeof detail === "string" ? detail : `${fallback} (HTTP ${response.status})`);
};

export const requestErrorMessage = (error: unknown) => {
  if (error instanceof TypeError && error.message === "Failed to fetch") {
    return `Cannot reach the CAPEX API at ${BASE_URL}. Verify that the backend is running and allows this browser origin.`;
  }
  return error instanceof Error ? error.message : "Unexpected request failure";
};

export const formatPeriodLabel = (p: { period_start: string; period_end: string }) => {
  if (!p.period_start.endsWith("-04-01") || !p.period_end.endsWith("-03-31")) {
    return `${p.period_start} to ${p.period_end}`;
  }
  const startYear = p.period_start.split("-")[0];
  const endYear = p.period_end.split("-")[0];
  const startYrNum = parseInt(startYear);
  const endYrNum = parseInt(endYear);
  if (!isNaN(startYrNum) && !isNaN(endYrNum)) {
    return `FY ${startYear}-${String(endYrNum).substring(2)}`;
  }
  return `${p.period_start} to ${p.period_end}`;
};

export const formatSeverity = (severity: string) => (severity?.toLowerCase() === "error" ? "CRITICAL" : severity?.toUpperCase() || "");
