import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { FormEvent } from "react";
import { Link } from "wouter";
import { Shell } from "../components/shell";
import { useSession } from "../components/session";
import { useToast } from "../components/toast";
import { Avatar, Card, Chip, Empty, PageHeader, Pill, Progress, Stat, Td, Th } from "../components/ui/bits";
import { entity } from "../lib/mock";
import { addMember, createTask, getPlanning, isLatestPlanningRequest, nextPlanningActions, saveChecklist, saveMateriality, saveRisk, saveSampling, transitionPlanning, updateTask } from "../audit-api";
import { canWriteAudit } from "../permissions";
import {
  buildChecklistPayload,
  buildMaterialityPayload,
  buildRiskPayload,
  buildSamplingPayload,
  buildTaskPayload,
  checklistProgress,
  formStateFromMateriality,
  formStateFromSampling,
  initialChecklist,
  initialMateriality,
  initialRisk,
  initialSampling,
  initialTask,
  materialityAmount,
  memberLabel,
  memberPillState,
  replaceById,
  riskBarValue,
  stateLabel,
  transitionLabel,
  transitionNoteError,
  upsertChecklist,
} from "../lib/live/planning";
import { engagementCode } from "../lib/live/session";
import { BASE_URL, requestErrorMessage } from "../utils";
import { cn } from "@/lib/utils";
import type { AuditTask, PlanningChecklistItem, PlanningResponse, PlanningRole } from "../types";
import { ArrowRight, CalendarDays, Check } from "lucide-react";

const milestones = [
  { m: "Engagement acceptance & independence", d: "05 Sep 2026", s: "done" },
  { m: "Planning memo & materiality (WP A-1..A-3)", d: "14 Sep 2026", s: "done" },
  { m: "Data import & readiness", d: "24 Sep 2026", s: "done" },
  { m: "Scrutiny, findings, evidence", d: "05 Oct 2026", s: "current" },
  { m: "Analytics, recons, workpapers", d: "12 Oct 2026", s: "todo" },
  { m: "Partner review & pack", d: "20 Oct 2026", s: "todo" },
];

const inputCls = "mt-1 w-full rounded-md border bg-background px-3 py-2 text-sm outline-none focus:ring-2 focus:ring-teal/50";
const primaryBtn = "flex items-center justify-center gap-1.5 rounded-md bg-teal px-3 py-2 text-sm font-semibold text-ink-900 hover:bg-teal/90 disabled:cursor-not-allowed disabled:opacity-50";
const ghostBtn = "flex items-center justify-center gap-1.5 rounded-md border px-3 py-2 text-sm hover:bg-elevated disabled:cursor-not-allowed disabled:opacity-50";
const benchmarkLabels: Record<string, string> = { profit_before_tax: "profit before tax", revenue: "revenue", assets: "total assets" };
const roleOptions: PlanningRole[] = ["admin", "partner", "manager", "preparer", "client"];

export default function PlanningPage() {
  const { authFetch, user, activeEngagement, loading: sessionLoading, refresh } = useSession();
  const { toast } = useToast();
  const engagementId = activeEngagement?.id ?? null;
  const role = (user?.role ?? null) as PlanningRole | null;
  const canWrite = canWriteAudit(role);

  const [planning, setPlanning] = useState<PlanningResponse | null>(null);
  const [loadedEngagementId, setLoadedEngagementId] = useState<number | null>(null);
  const [isLoading, setIsLoading] = useState(false);
  const [saving, setSaving] = useState<string | null>(null);
  const [rejectionNote, setRejectionNote] = useState("");
  const [checklist, setChecklist] = useState(initialChecklist);
  const [risk, setRisk] = useState(initialRisk);
  const [materiality, setMateriality] = useState(initialMateriality);
  const [sampling, setSampling] = useState(initialSampling);
  const [task, setTask] = useState(initialTask);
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
      setMateriality((current) => formStateFromMateriality(current, data.materiality));
      setSampling((current) => formStateFromSampling(current, data.sampling));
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

  const submitChecklist = async (event: FormEvent) => {
    event.preventDefault();
    const payload = buildChecklistPayload(checklist);
    if (engagementId === null || !payload) return;
    const requestId = requestSequence.current;
    await write("checklist", async () => {
      const saved = await saveChecklist(BASE_URL, authFetch, engagementId, payload);
      if (!fresh(requestId)) return;
      setPlanning((current) => (current ? { ...current, checklist: upsertChecklist(current.checklist, saved) } : current));
      setChecklist(initialChecklist);
    });
  };

  const toggleChecklist = async (item: PlanningChecklistItem) => {
    if (engagementId === null || loadedEngagementId !== engagementId) return;
    const requestId = requestSequence.current;
    await write(`checklist-${item.id}`, async () => {
      const saved = await saveChecklist(BASE_URL, authFetch, engagementId, { item_key: item.item_key, title: item.title, is_complete: !item.is_complete, notes: item.notes || undefined });
      if (!fresh(requestId)) return;
      setPlanning((current) => (current ? { ...current, checklist: replaceById(current.checklist, saved) } : current));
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
    });
  };

  const submitTask = async (event: FormEvent) => {
    event.preventDefault();
    const payload = buildTaskPayload(task);
    if (engagementId === null || !payload) return;
    const requestId = requestSequence.current;
    await write("task", async () => {
      const saved = await createTask(BASE_URL, authFetch, engagementId, payload);
      if (!fresh(requestId)) return;
      setPlanning((current) => (current ? { ...current, tasks: [...current.tasks, saved] } : current));
      setTask(initialTask);
    });
  };

  const submitMember = async (event: FormEvent) => {
    event.preventDefault();
    if (engagementId === null || !member.user_id) return;
    const requestId = requestSequence.current;
    await write("member", async () => {
      await addMember(BASE_URL, authFetch, engagementId, { user_id: Number(member.user_id), role: member.role });
      if (!fresh(requestId)) return;
      setMember({ user_id: "", role: "preparer" });
      await loadPlanning();
    });
  };

  const changeTaskStatus = async (item: AuditTask, status: string) => {
    if (engagementId === null || loadedEngagementId !== engagementId) return;
    const requestId = requestSequence.current;
    await write(`task-${item.id}`, async () => {
      const saved = await updateTask(BASE_URL, authFetch, engagementId, item.id, { status });
      if (!fresh(requestId)) return;
      setPlanning((current) => (current ? { ...current, tasks: replaceById(current.tasks, saved) } : current));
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

  return (
    <Shell>
      <PageHeader
        eyebrow={engagementCode(activeEngagement.id)}
        title="Engagement planning"
        desc="Scope, team, materiality and rule-pack selection. These parameters drive scrutiny thresholds and are recorded in the pack manifest."
        actions={
          <Link to="/app/import" className="flex items-center gap-1.5 rounded-md bg-teal px-3 py-2 text-sm font-semibold text-ink-900 hover:bg-teal/90">
            Go to import <ArrowRight className="size-4" />
          </Link>
        }
      />
      <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-4">
        <Stat label="Overall materiality" value={materialityAmount(mat?.overall_materiality)} sub={mat ? `${mat.percentage ?? "—"}% of ${benchmarkLabels[mat.benchmark] ?? stateLabel(mat.benchmark)} benchmark` : "Not set"} />
        <Stat label="Performance materiality" value={materialityAmount(mat?.performance_materiality)} sub={mat ? `${mat.performance_percentage ?? "—"}% of overall` : "Not set"} />
        <Stat label="Clearly trivial" value={materialityAmount(mat?.trivial_error)} sub={mat ? `${mat.trivial_error_percentage ?? "—"}% of overall` : "Not set"} />
        <Stat label="Progress" value={`${progress.pct}%`} tone="teal" sub={`${progress.done} of ${progress.total} checklist items`} />
      </div>
      <div className="mt-4 grid gap-4 xl:grid-cols-3">
        <div className="space-y-4">
        <Card title="Timeline" pad={false}>
          <ul>
            {milestones.map((x) => (
              <li key={x.m} className="flex items-center gap-3 border-b px-4 py-3 text-[13px] last:border-0">
                <span className={x.s === "done" ? "flex size-5 items-center justify-center rounded-full bg-success/20 text-success" : x.s === "current" ? "size-5 rounded-full border-2 border-teal" : "size-5 rounded-full border border-dashed"}>{x.s === "done" && <Check className="size-3" />}</span>
                <span className="flex-1">{x.m}</span>
                <span className="mono flex items-center gap-1 text-[11px] text-muted-foreground">
                  <CalendarDays className="size-3" /> {x.d}
                </span>
              </li>
            ))}
          </ul>
        </Card>
        <Card title="Checklist" action={<span className="text-[12px] text-muted-foreground">{progress.done}/{progress.total} complete</span>}>
          <fieldset disabled={!canWrite} className="contents">
            {planning.checklist.length === 0 ? (
              <Empty text="No checklist items yet." />
            ) : (
              <ul className="space-y-2">
                {planning.checklist.map((item) => (
                  <li key={item.id}>
                    <label className="flex items-start gap-2 rounded-md border p-2 text-[13px]">
                      <input type="checkbox" checked={item.is_complete} onChange={() => void toggleChecklist(item)} disabled={busy || !canWrite} className="mt-1 size-4 accent-teal" />
                      <span className={cn("flex-1", item.is_complete && "line-through opacity-60")}>
                        {item.title}
                        <span className="mono mt-0.5 block text-[11px] text-muted-foreground">{item.item_key}</span>
                      </span>
                    </label>
                  </li>
                ))}
              </ul>
            )}
            <form onSubmit={submitChecklist} className="mt-4 grid gap-3 border-t pt-4 sm:grid-cols-2">
              <div>
                <label className="caps">Item key</label>
                <input required value={checklist.item_key} onChange={(e) => setChecklist((c) => ({ ...c, item_key: e.target.value }))} placeholder="engagement_letter" className={cn(inputCls, "mono")} />
              </div>
              <div>
                <label className="caps">Title</label>
                <input required value={checklist.title} onChange={(e) => setChecklist((c) => ({ ...c, title: e.target.value }))} className={inputCls} />
              </div>
              <div className="sm:col-span-2">
                <label className="caps">Notes</label>
                <textarea rows={2} value={checklist.notes} onChange={(e) => setChecklist((c) => ({ ...c, notes: e.target.value }))} className={inputCls} />
              </div>
              <button type="submit" disabled={busy || !canWrite} className={cn(ghostBtn, "sm:col-span-2")}>
                {saving === "checklist" ? "Saving…" : "Add checklist item"}
              </button>
            </form>
          </fieldset>
        </Card>
        </div>
        <Card title="Team & roles" pad={false}>
          {planning.members.length === 0 ? (
            <div className="p-4">
              <Empty text="No team members assigned yet." />
            </div>
          ) : (
            <ul>
              {planning.members.map((m) => (
                <li key={m.id} className="flex items-center gap-3 border-b px-4 py-3 text-[13px] last:border-0">
                  <Avatar initials={`#${m.user_id}`} size={7} />
                  <div className="flex-1">
                    <div className="font-medium">User #{m.user_id}</div>
                    <div className="text-[12px] text-muted-foreground">{m.member_role ?? "Engagement member"}</div>
                  </div>
                  <Pill state={memberPillState(m.role)}>{m.role}</Pill>
                </li>
              ))}
            </ul>
          )}
          <fieldset disabled={!canWrite} className="contents">
            <form onSubmit={submitMember} className="grid gap-3 border-t p-4 sm:grid-cols-2">
              <div>
                <label className="caps">User ID</label>
                <input required type="number" min="1" value={member.user_id} onChange={(e) => setMember((m) => ({ ...m, user_id: e.target.value }))} className={inputCls} />
              </div>
              <div>
                <label className="caps">Engagement role</label>
                <select value={member.role} onChange={(e) => setMember((m) => ({ ...m, role: e.target.value as PlanningRole }))} className={inputCls}>
                  {roleOptions.map((r) => (
                    <option key={r} value={r} className="capitalize">
                      {r.charAt(0).toUpperCase() + r.slice(1)}
                    </option>
                  ))}
                </select>
              </div>
              <button type="submit" disabled={busy || !canWrite} className={cn(ghostBtn, "sm:col-span-2")}>
                {saving === "member" ? "Adding…" : "Add team member"}
              </button>
            </form>
          </fieldset>
        </Card>
        <div className="space-y-4">
          <Card title="Sign-off" action={<Pill state={planning.status}>{stateLabel(planning.status)}</Pill>}>
            <div className="flex flex-wrap items-end gap-2" aria-label="Planning actions">
              {actionTargets.map((target) => (
                <button key={target} type="button" onClick={() => void runAction(target)} disabled={busy || (target === "draft" && !rejectionNote.trim())} className={target === "draft" ? ghostBtn : primaryBtn}>
                  {saving === `action-${target}` ? "Saving…" : transitionLabel(target)}
                </button>
              ))}
            </div>
            {actionTargets.includes("draft") && (
              <div className="mt-3">
                <label className="caps">Rejection note (required)</label>
                <input value={rejectionNote} onChange={(e) => setRejectionNote(e.target.value)} className={inputCls} />
              </div>
            )}
            {actionTargets.length === 0 && <p className="text-[12px] text-muted-foreground">{role ? "No actions are available for your role in this state." : "Your role is unavailable; planning actions are disabled."}</p>}
          </Card>
          <Card title="Rule packs in scope">
            <div className="flex flex-wrap gap-1.5">
              {entity.rulePacks.map((p) => (
                <Chip key={p} className="border-teal/40 text-teal">
                  {p}
                </Chip>
              ))}
            </div>
            <p className="mt-3 text-[12px] text-muted-foreground">Manufacturing pack enabled based on sector. Forensic pack always on for private limited companies above ₹50 Cr turnover per firm policy.</p>
          </Card>
          <Card title="Risk areas">
            {planning.risks.length === 0 ? (
              <Empty text="No risks assessed yet." />
            ) : (
              planning.risks.map((r) => (
                <div key={r.id} className="mb-2">
                  <div className="flex justify-between text-[12px]">
                    <span>{r.risk_area}</span>
                    <span className="mono text-muted-foreground">{r.risk_rating || "Unrated"}</span>
                  </div>
                  <Progress value={riskBarValue(r.risk_rating)} tone={riskBarValue(r.risk_rating) >= 70 ? "high" : "teal"} className="mt-1" />
                  {r.response && <p className="mt-1 text-[12px] text-muted-foreground">{r.response}</p>}
                </div>
              ))
            )}
            <fieldset disabled={!canWrite} className="contents">
              <form onSubmit={submitRisk} className="mt-4 grid gap-3 border-t pt-4">
                <div>
                  <label className="caps">Risk area</label>
                  <input required value={risk.risk_area} onChange={(e) => setRisk((r) => ({ ...r, risk_area: e.target.value }))} className={inputCls} />
                </div>
                <div>
                  <label className="caps">Rating</label>
                  <select value={risk.risk_rating} onChange={(e) => setRisk((r) => ({ ...r, risk_rating: e.target.value }))} className={inputCls}>
                    <option value="">Select rating</option>
                    <option value="low">Low</option>
                    <option value="medium">Medium</option>
                    <option value="high">High</option>
                  </select>
                </div>
                <div>
                  <label className="caps">Response</label>
                  <textarea rows={2} value={risk.response} onChange={(e) => setRisk((r) => ({ ...r, response: e.target.value }))} className={inputCls} />
                </div>
                <div>
                  <label className="caps">Rationale</label>
                  <textarea rows={2} value={risk.rationale} onChange={(e) => setRisk((r) => ({ ...r, rationale: e.target.value }))} className={inputCls} />
                </div>
                <button type="submit" disabled={busy || !canWrite} className={ghostBtn}>
                  {saving === "risk" ? "Saving…" : "Add risk"}
                </button>
              </form>
            </fieldset>
          </Card>
        </div>
      </div>

      <div className="mt-4 grid gap-4 xl:grid-cols-2">
        <Card title="Materiality">
          <fieldset disabled={!canWrite} className="contents">
            <form onSubmit={submitMateriality} className="grid gap-3 sm:grid-cols-2">
              <div className="sm:col-span-2">
                <label className="caps">Benchmark</label>
                <select value={materiality.benchmark} onChange={(e) => setMateriality((m) => ({ ...m, benchmark: e.target.value }))} className={inputCls}>
                  <option value="profit_before_tax">Profit before tax</option>
                  <option value="revenue">Revenue</option>
                  <option value="assets">Total assets</option>
                </select>
              </div>
              <div>
                <label className="caps">Benchmark value</label>
                <input type="number" min="0" step="0.01" value={materiality.benchmark_value} onChange={(e) => setMateriality((m) => ({ ...m, benchmark_value: e.target.value }))} className={cn(inputCls, "mono")} />
              </div>
              <div>
                <label className="caps">Percentage</label>
                <input type="number" min="0" step="0.01" value={materiality.percentage} onChange={(e) => setMateriality((m) => ({ ...m, percentage: e.target.value }))} className={cn(inputCls, "mono")} />
              </div>
              <div>
                <label className="caps">Performance %</label>
                <input type="number" min="0" step="0.01" value={materiality.performance_percentage} onChange={(e) => setMateriality((m) => ({ ...m, performance_percentage: e.target.value }))} className={cn(inputCls, "mono")} />
              </div>
              <div>
                <label className="caps">Trivial error %</label>
                <input type="number" min="0" step="0.01" value={materiality.trivial_error_percentage} onChange={(e) => setMateriality((m) => ({ ...m, trivial_error_percentage: e.target.value }))} className={cn(inputCls, "mono")} />
              </div>
              <button type="submit" disabled={busy || !canWrite} className={cn(primaryBtn, "sm:col-span-2")}>
                {saving === "materiality" ? "Saving…" : "Save materiality"}
              </button>
            </form>
          </fieldset>
        </Card>

        <Card title="Sampling plan">
          <fieldset disabled={!canWrite} className="contents">
            <form onSubmit={submitSampling} className="grid gap-3 sm:grid-cols-2">
              <div className="sm:col-span-2">
                <label className="caps">Population name</label>
                <input required value={sampling.population_name} onChange={(e) => setSampling((s) => ({ ...s, population_name: e.target.value }))} className={inputCls} />
              </div>
              <div>
                <label className="caps">Population size</label>
                <input required type="number" min="0" value={sampling.population_size} onChange={(e) => setSampling((s) => ({ ...s, population_size: e.target.value }))} className={cn(inputCls, "mono")} />
              </div>
              <div>
                <label className="caps">Method</label>
                <select value={sampling.method} onChange={(e) => setSampling((s) => ({ ...s, method: e.target.value }))} className={inputCls}>
                  <option value="random">Random</option>
                  <option value="systematic">Systematic</option>
                  <option value="judgmental">Judgmental</option>
                </select>
              </div>
              <div>
                <label className="caps">Confidence %</label>
                <input type="number" min="0" max="100" step="0.01" value={sampling.confidence_level} onChange={(e) => setSampling((s) => ({ ...s, confidence_level: e.target.value }))} className={cn(inputCls, "mono")} />
              </div>
              <div>
                <label className="caps">Tolerable error %</label>
                <input type="number" min="0" step="0.01" value={sampling.tolerable_error} onChange={(e) => setSampling((s) => ({ ...s, tolerable_error: e.target.value }))} className={cn(inputCls, "mono")} />
              </div>
              <button type="submit" disabled={busy || !canWrite} className={cn(primaryBtn, "sm:col-span-2")}>
                {saving === "sampling" ? "Saving…" : "Save sampling plan"}
              </button>
            </form>
          </fieldset>
          {planning.sampling && (
            <p className="mt-3 text-[13px] text-muted-foreground">
              Calculated sample size: <strong className="mono text-foreground">{planning.sampling.sample_size}</strong> of {planning.sampling.population_size}
            </p>
          )}
        </Card>
      </div>

      <div className="mt-4">
        <Card title="Assigned tasks" action={<span className="text-[12px] text-muted-foreground">{planning.members.length} member{planning.members.length === 1 ? "" : "s"} available for assignment</span>}>
          <fieldset disabled={!canWrite} className="contents">
            <form onSubmit={submitTask} className="grid gap-3 md:grid-cols-2 xl:grid-cols-4">
              <div className="xl:col-span-2">
                <label className="caps">Task title</label>
                <input required value={task.title} onChange={(e) => setTask((t) => ({ ...t, title: e.target.value }))} className={inputCls} />
              </div>
              <div>
                <label className="caps">Priority</label>
                <select value={task.priority} onChange={(e) => setTask((t) => ({ ...t, priority: e.target.value }))} className={inputCls}>
                  <option value="low">Low</option>
                  <option value="normal">Normal</option>
                  <option value="high">High</option>
                </select>
              </div>
              <div>
                <label className="caps">Due date</label>
                <input type="date" value={task.due_date} onChange={(e) => setTask((t) => ({ ...t, due_date: e.target.value }))} className={inputCls} />
              </div>
              <div>
                <label className="caps">Assign to</label>
                <select value={task.assigned_to_user_id} onChange={(e) => setTask((t) => ({ ...t, assigned_to_user_id: e.target.value }))} className={inputCls}>
                  <option value="">Unassigned</option>
                  {planning.members.map((m) => (
                    <option key={m.id} value={m.user_id}>
                      {memberLabel(m)}
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label className="caps">Reviewer</label>
                <select value={task.reviewer_user_id} onChange={(e) => setTask((t) => ({ ...t, reviewer_user_id: e.target.value }))} className={inputCls}>
                  <option value="">No reviewer</option>
                  {planning.members.map((m) => (
                    <option key={m.id} value={m.user_id}>
                      {memberLabel(m)}
                    </option>
                  ))}
                </select>
              </div>
              <div className="md:col-span-2">
                <label className="caps">Description</label>
                <input value={task.description} onChange={(e) => setTask((t) => ({ ...t, description: e.target.value }))} className={inputCls} />
              </div>
              <button type="submit" disabled={busy || !canWrite} className={cn(primaryBtn, "md:col-span-2 xl:col-span-4")}>
                {saving === "task" ? "Creating…" : "Create task"}
              </button>
            </form>
          </fieldset>
          <div className="mt-4 overflow-x-auto">
            {planning.tasks.length === 0 ? (
              <Empty text="No tasks assigned yet." />
            ) : (
              <table className="w-full">
                <caption className="sr-only">Audit tasks</caption>
                <thead>
                  <tr className="border-b">
                    <Th>Task</Th>
                    <Th>Assignment</Th>
                    <Th>Priority</Th>
                    <Th>Status</Th>
                  </tr>
                </thead>
                <tbody>
                  {planning.tasks.map((t) => (
                    <tr key={t.id} className="border-b last:border-0">
                      <Td>
                        <span className="font-medium">{t.title}</span>
                        {t.due_date && <span className="block text-[11px] text-muted-foreground">Due {t.due_date}</span>}
                      </Td>
                      <Td>{t.assigned_to_user_id ? `User #${t.assigned_to_user_id}` : "Unassigned"}</Td>
                      <Td className="capitalize">{t.priority}</Td>
                      <Td>
                        <select value={t.status} onChange={(e) => void changeTaskStatus(t, e.target.value)} disabled={busy || !canWrite} aria-label={`Status for ${t.title}`} className="rounded-md border bg-background px-2 py-1 text-sm disabled:opacity-50">
                          <option value="todo">To do</option>
                          <option value="in_progress">In progress</option>
                          <option value="done">Done</option>
                          <option value="blocked">Blocked</option>
                        </select>
                      </Td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        </Card>
      </div>
    </Shell>
  );
}
