import { formatErrorDetail } from "./lib/error-detail";

const RULE_LABELS: Record<string, string> = {
  normal_balance_check: "Abnormal balance",
  normal_side_unknown: "Normal side not known",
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
  return new Error(formatErrorDetail(body?.detail, fallback, response.status));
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
