// Pure helpers for the Controls page. No React / browser imports so node --test can load this file.
import type { ControlQuestionnaire, ControlTestResult, DeficiencyStatus, PlanningRole } from "../../types";
import { canWriteAudit } from "../../permissions.ts";

// Verbatim from backend/app/audit/controls.py CONTROL_TEST_RESULTS / CONTROL_DEFICIENCY_STATUSES.
export const CONTROL_TEST_RESULTS: readonly ControlTestResult[] = ["not_started", "passed", "failed", "inconclusive"];
export const DEFICIENCY_STATUSES: readonly DeficiencyStatus[] = ["open", "remediated", "accepted", "closed"];
// Severity is free text server-side; high and critical also raise a blocking review point.
export const DEFICIENCY_SEVERITIES = ["low", "moderate", "high", "critical"] as const;

export interface ControlInput {
  code: string;
  title: string;
  description?: string;
  risk?: string;
  assertion?: string;
  frequency?: string;
}

export interface ControlTestInput {
  procedure: string;
  result: ControlTestResult;
  sample_size?: number;
  notes?: string;
}

export interface DeficiencyInput {
  title: string;
  severity: string;
  description?: string;
  remediation_plan?: string;
  due_date?: string;
}

const optional = (key: string, value: string) => (value.trim() ? { [key]: value.trim() } : {});

export function buildControlPayload(form: { code: string; title: string; description: string; risk: string; assertion: string; frequency: string }): ControlInput | null {
  const code = form.code.trim();
  const title = form.title.trim();
  if (!code || !title) return null;
  return { code, title, ...optional("description", form.description), ...optional("risk", form.risk), ...optional("assertion", form.assertion), ...optional("frequency", form.frequency) };
}

export function buildControlTestPayload(form: { procedure: string; result: ControlTestResult; sampleSize: string; notes: string }): ControlTestInput | null {
  const procedure = form.procedure.trim();
  const size = form.sampleSize.trim();
  if (!procedure || !CONTROL_TEST_RESULTS.includes(form.result)) return null;
  if (size && !/^\d+$/.test(size)) return null;
  return { procedure, result: form.result, ...(size ? { sample_size: Number(size) } : {}), ...optional("notes", form.notes) };
}

export function buildDeficiencyPayload(form: { title: string; severity: string; description: string; remediationPlan: string; dueDate: string }): DeficiencyInput | null {
  const title = form.title.trim();
  const due = form.dueDate.trim();
  if (!title || !form.severity.trim()) return null;
  if (due && !/^\d{4}-\d{2}-\d{2}$/.test(due)) return null;
  return { title, severity: form.severity.trim(), ...optional("description", form.description), ...optional("remediation_plan", form.remediationPlan), ...(due ? { due_date: due } : {}) };
}

/** Statuses a deficiency can be moved to. The backend has no transition graph: any operational role may set any other status. */
export function deficiencyActionsFor(status: DeficiencyStatus, role: PlanningRole | null): DeficiencyStatus[] {
  return canWriteAudit(role) ? DEFICIENCY_STATUSES.filter((s) => s !== status) : [];
}

export function controlCounts(questionnaires: ReadonlyArray<ControlQuestionnaire>) {
  const controls = questionnaires.flatMap((q) => q.controls);
  const deficiencies = controls.flatMap((c) => c.deficiencies);
  return {
    controls: controls.length,
    tested: controls.filter((c) => c.tests.length > 0).length,
    deficient: controls.filter((c) => c.status === "deficient").length,
    openDeficiencies: deficiencies.filter((d) => d.status === "open").length,
  };
}
