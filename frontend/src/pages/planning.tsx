import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { FormEvent, ReactNode } from "react";
import { Link } from "wouter";
import { Shell } from "../components/shell";
import { LoadingScreen } from "../components/LoadingScreen";
import { useSession } from "../components/session";
import { useToast } from "../components/toast";
import { Card, Empty, PageHeader, Pill } from "../components/ui/bits";
import { addMember, getPlanning, isLatestPlanningRequest, nextPlanningActions, saveChecklist, saveMateriality, saveRisk, saveSampling, transitionPlanning, updateTask } from "../audit-api";
import { canWriteAudit } from "../permissions";
import {
  buildMaterialityPayload,
  buildRiskPayload,
  buildSamplingPayload,
  checklistProgress,
  formStateFromMateriality,
  formStateFromSampling,
  initialMateriality,
  initialRisk,
  initialSampling,
  materialityAmount,
  memberPillState,
  personName,
  ratingLabel,
  replaceById,
  scrutinyMateriality,
  stateLabel,
  transitionLabel,
  transitionNoteError,
} from "../lib/live/planning";
import { engagementCode } from "../lib/live/session";
import { PlanningHistory } from "../components/PlanningHistory";
import { BASE_URL, requestErrorMessage } from "../utils";
import { cn } from "@/lib/utils";
import { plural } from "../lib/files";
import type { AuditTask, PlanningChecklistItem, PlanningResponse, PlanningRole } from "../types";
import { ArrowRight } from "lucide-react";

const inputCls = "mt-1 w-full rounded-md border bg-background px-3 py-2 text-sm outline-none focus:ring-2 focus:ring-teal/50";
const primaryBtn = "flex items-center justify-center gap-1.5 rounded-md bg-teal px-3 py-2 text-sm font-semibold text-ink-900 hover:bg-teal/90 disabled:cursor-not-allowed disabled:opacity-50";
const ghostBtn = "flex items-center justify-center gap-1.5 rounded-md border px-3 py-2 text-sm hover:bg-elevated disabled:cursor-not-allowed disabled:opacity-50";
const benchmarkLabels: Record<string, string> = { profit_before_tax: "profit before tax", revenue: "revenue", assets: "total assets" };
const percent = (value: string | null) => (value === null ? "—" : `${Number(value)}%`); // the API pads to four decimals
const roleOptions: PlanningRole[] = ["admin", "partner", "manager", "preparer", "client"];

function Field({ label, className, children }: { label: string; className?: string; children: ReactNode }) {
  return (
    <label className={cn("block", className)}>
      <span className="caps">{label}</span>
      {children}
    </label>
  );
}

function Section({ title, summary, children }: { title: string; summary: string; children: ReactNode }) {
  return (
    <details className="border-b last:border-0">
      <summary className="cursor-pointer px-4 py-3 text-[13px] font-semibold">
        {title}
        <span className="ml-2 font-normal text-muted-foreground">{summary}</span>
      </summary>
      <div className="px-4 pb-4 pt-1">{children}</div>
    </details>
  );
}

export default function PlanningPage() {
  const { authFetch, user, activeEntity, activeEngagement, loading: sessionLoading, refresh } = useSession();
  const { toast } = useToast();
  const engagementId = activeEngagement?.id ?? null;
  const role = (user?.role ?? null) as PlanningRole | null;
  const canWrite = canWriteAudit(role);

  const [planning, setPlanning] = useState<PlanningResponse | null>(null);
  const [loadedEngagementId, setLoadedEngagementId] = useState<number | null>(null);
  const [isLoading, setIsLoading] = useState(false);
  const [saving, setSaving] = useState<string | null>(null);
  const [rejectionNote, setRejectionNote] = useState("");
  const [risk, setRisk] = useState(initialRisk);
  const [materiality, setMateriality] = useState(initialMateriality);
  const [editingMateriality, setEditingMateriality] = useState(false);
  const [sampling, setSampling] = useState(initialSampling);
  const [member, setMember] = useState({ user_id: "", role: "preparer" as PlanningRole });
  const requestSequence = useRef(0);

  const loadPlanning = useCallback(async () => {
    const requestId = ++requestSequence.current;
    setPlanning(null);
    setLoadedEngagementId(null);
    setSaving(null);
    if (engagementId === null) {
      setIsLoading(false);
      return;
    }
    setIsLoading(true);
    try {
      const data = await getPlanning(BASE_URL, authFetch, engagementId);
      if (!isLatestPlanningRequest(requestId, requestSequence.current)) return;
      setPlanning(data);
      setLoadedEngagementId(engagementId);
      setMateriality(formStateFromMateriality(initialMateriality, data.materiality));
      setEditingMateriality(false);
      setSampling(formStateFromSampling(initialSampling, data.sampling));
    } catch (err: unknown) {
      if (isLatestPlanningRequest(requestId, requestSequence.current)) toast("Could not load planning", requestErrorMessage(err), "info");
    } finally {
      if (isLatestPlanningRequest(requestId, requestSequence.current)) setIsLoading(false);
    }
  }, [authFetch, engagementId, toast]);

  useEffect(() => {
    void loadPlanning();
  }, [loadPlanning]);

  const actionTargets = useMemo(() => (planning && role ? nextPlanningActions(planning.status, role) : []), [planning, role]);

  // Shared write wrapper: stale-response guard, saving flag and error toast, as the old PlanningWorkspace did per handler.
  const write = async (key: string, run: () => Promise<void>) => {
    const requestId = requestSequence.current;
    setSaving(key);
    try {
      await run();
    } catch (err: unknown) {
      if (isLatestPlanningRequest(requestId, requestSequence.current)) toast("Planning update failed", requestErrorMessage(err), "info");
    } finally {
      if (isLatestPlanningRequest(requestId, requestSequence.current)) setSaving(null);
    }
  };
  const fresh = (requestId: number) => isLatestPlanningRequest(requestId, requestSequence.current);

  const runAction = async (target: Parameters<typeof transitionPlanning>[3]) => {
    if (!planning || loadedEngagementId !== engagementId || engagementId === null) return;
    const noteError = transitionNoteError(target, rejectionNote);
    if (noteError) {
      toast("Rejection note required", noteError, "info");
      return;
    }
    const requestId = requestSequence.current;
    await write(`action-${target}`, async () => {
      await transitionPlanning(BASE_URL, authFetch, engagementId, target, rejectionNote.trim() || undefined);
      if (!fresh(requestId)) return;
      setRejectionNote("");
      toast("Planning updated", transitionLabel(target));
      await Promise.all([loadPlanning(), refresh()]);
    });
  };

  const toggleChecklist = async (item: PlanningChecklistItem) => {
    if (engagementId === null || loadedEngagementId !== engagementId) return;
    const requestId = requestSequence.current;
    await write(`checklist-${item.id}`, async () => {
      const saved = await saveChecklist(BASE_URL, authFetch, engagementId, { item_key: item.item_key, title: item.title, is_complete: !item.is_complete, notes: item.notes || undefined });
      if (!fresh(requestId)) return;
      setPlanning((current) => (current ? { ...current, checklist: replaceById(current.checklist, saved) } : current));
      toast(saved.is_complete ? "Checklist item completed" : "Checklist item reopened");
    });
  };

  const submitRisk = async (event: FormEvent) => {
    event.preventDefault();
    const payload = buildRiskPayload(risk);
    if (engagementId === null || !payload) return;
    const requestId = requestSequence.current;
    await write("risk", async () => {
      const saved = await saveRisk(BASE_URL, authFetch, engagementId, payload);
      if (!fresh(requestId)) return;
      setPlanning((current) => (current ? { ...current, risks: [...current.risks, saved] } : current));
      setRisk(initialRisk);
      toast("Risk added");
    });
  };

  const submitMateriality = async (event: FormEvent) => {
    event.preventDefault();
    if (engagementId === null) return;
    const requestId = requestSequence.current;
    await write("materiality", async () => {
      const saved = await saveMateriality(BASE_URL, authFetch, engagementId, buildMaterialityPayload(materiality));
      if (!fresh(requestId)) return;
      setPlanning((current) => (current ? { ...current, materiality: saved } : current));
      setEditingMateriality(false);
      toast("Materiality saved");
    });
  };

  const submitSampling = async (event: FormEvent) => {
    event.preventDefault();
    const payload = buildSamplingPayload(sampling);
    if (engagementId === null || !payload) return;
    const requestId = requestSequence.current;
    await write("sampling", async () => {
      const saved = await saveSampling(BASE_URL, authFetch, engagementId, payload);
      if (!fresh(requestId)) return;
      setPlanning((current) => (current ? { ...current, sampling: saved } : current));
      toast("Sampling plan saved");
    });
  };

  const submitMember = async (event: FormEvent) => {
    event.preventDefault();
    if (engagementId === null || !member.user_id) return;
    const requestId = requestSequence.current;
    await write("member", async () => {
      const saved = await addMember(BASE_URL, authFetch, engagementId, { user_id: Number(member.user_id), role: member.role });
      if (!fresh(requestId)) return;
      setPlanning((current) => (current ? { ...current, members: [...current.members.filter((m) => m.id !== saved.id), saved] } : current));
      setMember({ user_id: "", role: "preparer" });
      toast("Team member added");
    });
  };

  const changeTaskStatus = async (item: AuditTask, status: string) => {
    if (engagementId === null || loadedEngagementId !== engagementId) return;
    const requestId = requestSequence.current;
    await write(`task-${item.id}`, async () => {
      const saved = await updateTask(BASE_URL, authFetch, engagementId, item.id, { status });
      if (!fresh(requestId)) return;
      setPlanning((current) => (current ? { ...current, tasks: replaceById(current.tasks, saved) } : current));
      toast("Task status updated");
    });
  };

  const busy = saving !== null;
  const hasCurrentPlanning = Boolean(planning && loadedEngagementId === engagementId);

  if (!activeEngagement) {
    return (
      <Shell>
        <PageHeader eyebrow="Planning" title="Engagement planning" />
        {sessionLoading ? <div className="text-sm text-muted-foreground">Loading engagement…</div> : <Empty text="No engagement yet. Create one in Setup to plan it." />}
        <Link to="/setup" className="mt-3 inline-block text-[12px] text-teal hover:underline">
          Go to setup →
        </Link>
      </Shell>
    );
  }

  if (!planning || !hasCurrentPlanning) {
    return (
      <Shell>
        <PageHeader eyebrow={engagementCode(activeEngagement.id)} title="Engagement planning" />
        {isLoading ? <div className="text-sm text-muted-foreground">Loading planning workspace…</div> : <Empty text="Planning could not be loaded." />}
      </Shell>
    );
  }

  const mat = planning.materiality;
  const progress = checklistProgress(planning.checklist);
  const pack = activeEngagement.rule_pack_snapshot;
  const toggleMaterialityForm = () => {
    setMateriality(formStateFromMateriality(initialMateriality, mat)); // drop unsaved edits
    setEditingMateriality((open) => !open);
  };
  const threshold = scrutinyMateriality(mat, activeEntity?.materiality_threshold);

  return (
    <Shell>
      <LoadingScreen title={saving !== null ? "Working…" : null} />
      <PageHeader
        eyebrow={engagementCode(activeEngagement.id)}
        title="Engagement planning"
        desc={`Set materiality, then send the plan for sign-off. Scrutiny runs with the ${pack ? `${pack.name} (${pack.version_tags.join(" + ")})` : "Core rules"} rule pack.`}
        actions={
          <Link to="/app/import" className={ghostBtn}>
            Go to import <ArrowRight className="size-4" />
          </Link>
        }
      />
      <div className="grid gap-4 @5xl:grid-cols-3">
        <Card
          title="Materiality"
          className="@5xl:col-span-2"
          action={
            mat?.overall_materiality && canWrite ? (
              <button type="button" onClick={toggleMaterialityForm} aria-expanded={editingMateriality} className="text-[12px] text-teal hover:underline">
                {editingMateriality ? "Cancel" : "Change"}
              </button>
            ) : undefined
          }
        >
          {mat && (
            <dl className="grid gap-4 @sm:grid-cols-3">
              {[
                ["Overall", mat.overall_materiality, `${percent(mat.percentage)} of ${benchmarkLabels[mat.benchmark] ?? stateLabel(mat.benchmark)}`],
                ["Performance", mat.performance_materiality, `${percent(mat.performance_percentage)} of overall`],
                ["Clearly trivial", mat.trivial_error, `${percent(mat.trivial_error_percentage)} of overall`],
              ].map(([label, amount, basis]) => (
                <div key={label}>
                  <dt className="caps">{label}</dt>
                  <dd className="mono mt-1 text-xl font-semibold">{materialityAmount(amount)}</dd>
                  <dd className="text-[12px] text-muted-foreground">{basis}</dd>
                </div>
              ))}
            </dl>
          )}
          {(!mat?.overall_materiality || editingMateriality) && (
            <fieldset disabled={!canWrite} className="contents">
              <form onSubmit={submitMateriality} className={cn("grid gap-3 @sm:grid-cols-2 @3xl:grid-cols-3", mat && "mt-4 border-t pt-4")}>
                <Field label="Benchmark">
                  <select value={materiality.benchmark} onChange={(e) => setMateriality((m) => ({ ...m, benchmark: e.target.value }))} className={inputCls}>
                    <option value="profit_before_tax">Profit before tax</option>
                    <option value="revenue">Revenue</option>
                    <option value="assets">Total assets</option>
                  </select>
                </Field>
                <Field label="Benchmark value">
                  <input type="number" min="0" step="0.01" value={materiality.benchmark_value} onChange={(e) => setMateriality((m) => ({ ...m, benchmark_value: e.target.value }))} className={cn(inputCls, "mono")} />
                </Field>
                <Field label="Overall % of benchmark">
                  <input type="number" min="0" step="0.01" value={materiality.percentage} onChange={(e) => setMateriality((m) => ({ ...m, percentage: e.target.value }))} className={cn(inputCls, "mono")} />
                </Field>
                <Field label="Performance % of overall">
                  <input type="number" min="0" step="0.01" value={materiality.performance_percentage} onChange={(e) => setMateriality((m) => ({ ...m, performance_percentage: e.target.value }))} className={cn(inputCls, "mono")} />
                </Field>
                <Field label="Clearly trivial % of overall">
                  <input type="number" min="0" step="0.01" value={materiality.trivial_error_percentage} onChange={(e) => setMateriality((m) => ({ ...m, trivial_error_percentage: e.target.value }))} className={cn(inputCls, "mono")} />
                </Field>
                <button type="submit" disabled={busy || !canWrite} className={cn(primaryBtn, "self-end")}>
                  {saving === "materiality" ? "Saving…" : "Save materiality"}
                </button>
              </form>
            </fieldset>
          )}
          {threshold && <p className="mt-4 text-[12px] text-muted-foreground">Scrutiny uses: {threshold}</p>}
        </Card>

        <Card title="Sign-off" action={<Pill state={planning.status}>{stateLabel(planning.status)}</Pill>}>
          <div className="flex flex-wrap items-end gap-2" aria-label="Planning actions">
            {actionTargets.map((target) => (
              <button key={target} type="button" onClick={() => void runAction(target)} disabled={busy || (target === "draft" && !rejectionNote.trim())} className={target === "draft" ? ghostBtn : primaryBtn}>
                {saving === `action-${target}` ? "Saving…" : transitionLabel(target)}
              </button>
            ))}
          </div>
          {actionTargets.includes("draft") && (
            <Field label="Rejection note (required)" className="mt-3">
              <input value={rejectionNote} onChange={(e) => setRejectionNote(e.target.value)} className={inputCls} />
            </Field>
          )}
          {actionTargets.length === 0 && <p className="text-[12px] text-muted-foreground">{role ? "No actions are available for your role in this state." : "Your role is unavailable; planning actions are disabled."}</p>}
        </Card>
      </div>

      <Card pad={false} className="mt-4">
        <Section title="Risk areas" summary={planning.risks.length ? `${planning.risks.length} added` : "None yet. Fills the Risk assessment workpaper."}>
          {planning.risks.length > 0 && (
            <ul className="mb-4 space-y-2 text-[13px]">
              {planning.risks.map((r) => (
                <li key={r.id}>
                  <div className="flex items-center justify-between gap-3">
                    <span className="font-medium">{r.risk_area}</span>
                    <Pill state={ratingLabel(r.risk_rating)} />
                  </div>
                  {r.response && <p className="text-[12px] text-muted-foreground">{r.response}</p>}
                </li>
              ))}
            </ul>
          )}
          <fieldset disabled={!canWrite} className="contents">
            <form onSubmit={submitRisk} className="grid gap-3 @sm:grid-cols-2">
              <Field label="Risk area">
                <input required value={risk.risk_area} onChange={(e) => setRisk((r) => ({ ...r, risk_area: e.target.value }))} className={inputCls} />
              </Field>
              <Field label="Rating">
                <select value={risk.risk_rating} onChange={(e) => setRisk((r) => ({ ...r, risk_rating: e.target.value }))} className={inputCls}>
                  <option value="">Select rating</option>
                  <option value="low">Low</option>
                  <option value="medium">Medium</option>
                  <option value="high">High</option>
                </select>
              </Field>
              <Field label="Response">
                <textarea rows={2} value={risk.response} onChange={(e) => setRisk((r) => ({ ...r, response: e.target.value }))} className={inputCls} />
              </Field>
              <Field label="Rationale">
                <textarea rows={2} value={risk.rationale} onChange={(e) => setRisk((r) => ({ ...r, rationale: e.target.value }))} className={inputCls} />
              </Field>
              <button type="submit" disabled={busy || !canWrite} className={cn(ghostBtn, "justify-self-start")}>
                {saving === "risk" ? "Saving…" : "Add risk"}
              </button>
            </form>
          </fieldset>
        </Section>

        <Section title="Sampling plan" summary={planning.sampling ? `Test ${planning.sampling.sample_size} of ${planning.sampling.population_size} in ${planning.sampling.population_name}` : "None yet. Fills the Sampling plan workpaper."}>
          <fieldset disabled={!canWrite} className="contents">
            <form onSubmit={submitSampling} className="grid gap-3 @sm:grid-cols-2 @3xl:grid-cols-3">
              <Field label="Population name">
                <input required value={sampling.population_name} onChange={(e) => setSampling((s) => ({ ...s, population_name: e.target.value }))} className={inputCls} />
              </Field>
              <Field label="Population size">
                <input required type="number" min="0" value={sampling.population_size} onChange={(e) => setSampling((s) => ({ ...s, population_size: e.target.value }))} className={cn(inputCls, "mono")} />
              </Field>
              <Field label="Method">
                <select value={sampling.method} onChange={(e) => setSampling((s) => ({ ...s, method: e.target.value }))} className={inputCls}>
                  <option value="random">Random</option>
                  <option value="systematic">Systematic</option>
                </select>
              </Field>
              <Field label="Confidence %">
                <input type="number" min="0" max="100" step="0.01" value={sampling.confidence_level} onChange={(e) => setSampling((s) => ({ ...s, confidence_level: e.target.value }))} className={cn(inputCls, "mono")} />
              </Field>
              <Field label="Tolerable error %">
                <input type="number" min="0" step="0.01" value={sampling.tolerable_error} onChange={(e) => setSampling((s) => ({ ...s, tolerable_error: e.target.value }))} className={cn(inputCls, "mono")} />
              </Field>
              <button type="submit" disabled={busy || !canWrite} className={cn(ghostBtn, "self-end")}>
                {saving === "sampling" ? "Saving…" : "Save sampling plan"}
              </button>
            </form>
          </fieldset>
        </Section>

        <Section title="Team and client access" summary={`${plural(planning.members.length, "member")}. A client login sees this engagement only when added here.`}>
          {planning.members.length > 0 && (
            <ul className="mb-4 space-y-2 text-[13px]">
              {planning.members.map((m) => (
                <li key={m.id} className="flex items-center justify-between gap-3">
                  <span>
                    <span className="font-medium">{personName(planning.people, m.user_id)}</span>
                    <span className="block text-[11px] text-muted-foreground">{planning.people.find((p) => p.id === m.user_id)?.email}</span>
                  </span>
                  <Pill state={memberPillState(m.role)}>{m.role}</Pill>
                </li>
              ))}
            </ul>
          )}
          <fieldset disabled={!canWrite} className="contents">
            <form onSubmit={submitMember} className="grid gap-3 @sm:grid-cols-3">
              <Field label="Person">
                <select
                  required
                  value={member.user_id}
                  onChange={(e) => {
                    const picked = planning.people.find((p) => String(p.id) === e.target.value);
                    setMember({ user_id: e.target.value, role: picked?.role ?? "preparer" });
                  }}
                  className={inputCls}
                >
                  <option value="">Select a person</option>
                  {planning.people
                    .filter((p) => p.is_active)
                    .map((p) => (
                      <option key={p.id} value={p.id}>
                        {personName(planning.people, p.id)} ({p.email})
                      </option>
                    ))}
                </select>
              </Field>
              <Field label="Engagement role">
                <select value={member.role} onChange={(e) => setMember((m) => ({ ...m, role: e.target.value as PlanningRole }))} className={inputCls}>
                  {roleOptions.map((r) => (
                    <option key={r} value={r}>
                      {r.charAt(0).toUpperCase() + r.slice(1)}
                    </option>
                  ))}
                </select>
              </Field>
              <button type="submit" disabled={busy || !canWrite} className={cn(ghostBtn, "self-end")}>
                {saving === "member" ? "Adding…" : "Add team member"}
              </button>
            </form>
          </fieldset>
        </Section>

        {/* Checklist and tasks can no longer be added, as nothing else used them; ones already recorded stay reachable. */}
        {planning.checklist.length > 0 && (
          <Section title="Checklist" summary={`${progress.done} of ${progress.total} complete`}>
            <ul className="space-y-2">
              {planning.checklist.map((item) => (
                <li key={item.id}>
                  <label className="flex items-start gap-2 text-[13px]">
                    <input type="checkbox" checked={item.is_complete} onChange={() => void toggleChecklist(item)} disabled={busy || !canWrite} className="mt-0.5 size-4 accent-teal" />
                    <span className={cn(item.is_complete && "line-through opacity-60")}>{item.title}</span>
                  </label>
                </li>
              ))}
            </ul>
          </Section>
        )}
        {planning.tasks.length > 0 && (
          <Section title="Tasks" summary={`${planning.tasks.filter((t) => t.status === "done").length} of ${planning.tasks.length} done`}>
            <ul className="space-y-2 text-[13px]">
              {planning.tasks.map((t) => (
                <li key={t.id} className="flex items-center justify-between gap-3">
                  <span>
                    <span className="font-medium">{t.title}</span>
                    <span className="block text-[11px] text-muted-foreground">
                      {[t.assigned_to_user_id ? personName(planning.people, t.assigned_to_user_id) : "Unassigned", `${t.priority} priority`, t.due_date && `due ${t.due_date}`].filter(Boolean).join(" · ")}
                    </span>
                  </span>
                  <select value={t.status} onChange={(e) => void changeTaskStatus(t, e.target.value)} disabled={busy || !canWrite} aria-label={`Status for ${t.title}`} className="rounded-md border bg-background px-2 py-1 text-sm disabled:opacity-50">
                    <option value="todo">To do</option>
                    <option value="in_progress">In progress</option>
                    <option value="done">Done</option>
                    <option value="blocked">Blocked</option>
                  </select>
                </li>
              ))}
            </ul>
          </Section>
        )}

        <Section title="History" summary="Planning changes, newest first">
          {engagementId !== null && <PlanningHistory authFetch={authFetch} engagementId={engagementId} people={planning.people} version={planning} />}
        </Section>
      </Card>
    </Shell>
  );
}
