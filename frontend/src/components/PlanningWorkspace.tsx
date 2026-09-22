import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { FormEvent } from "react";
import {
  addMember,
  createTask,
  getPlanning,
  isLatestPlanningRequest,
  nextPlanningActions,
  saveChecklist,
  saveMateriality,
  saveRisk,
  saveSampling,
  transitionPlanning,
  updateTask,
  type AuthFetch,
} from "../audit-api";
import type {
  AuditTask,
  EngagementMember,
  PlanningChecklistItem,
  PlanningResponse,
  PlanningRole,
} from "../types";
import { canWriteAudit } from "../permissions";
import { requestErrorMessage } from "../utils";

interface PlanningWorkspaceProps {
  baseUrl: string;
  authFetch: AuthFetch;
  engagementId: number | null;
  role: PlanningRole | null;
}

const stateLabel = (status: string) => status.replaceAll("_", " ");

const initialChecklist = { item_key: "", title: "", notes: "" };
const initialRisk = { risk_area: "", risk_rating: "", response: "", rationale: "" };
const initialMateriality = { benchmark: "profit_before_tax", benchmark_value: "", percentage: "5", performance_percentage: "75", trivial_error_percentage: "5" };
const initialSampling = { population_name: "", population_size: "", method: "random", confidence_level: "95", tolerable_error: "5", expected_error: "0" };
const initialTask = { title: "", description: "", priority: "normal", assigned_to_user_id: "", reviewer_user_id: "", due_date: "", notes: "" };
const initialMember = { user_id: "", role: "preparer" as PlanningRole };

const memberLabel = (member: EngagementMember) => `User #${member.user_id} (${member.role})`;

export default function PlanningWorkspace({ baseUrl, authFetch, engagementId, role }: PlanningWorkspaceProps) {
  const [planning, setPlanning] = useState<PlanningResponse | null>(null);
  const [loadedEngagementId, setLoadedEngagementId] = useState<number | null>(null);
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState<string | null>(null);
  const [rejectionNote, setRejectionNote] = useState("");
  const [checklist, setChecklist] = useState(initialChecklist);
  const [risk, setRisk] = useState(initialRisk);
  const [materiality, setMateriality] = useState(initialMateriality);
  const [sampling, setSampling] = useState(initialSampling);
  const [task, setTask] = useState(initialTask);
  const [member, setMember] = useState(initialMember);
  const requestSequence = useRef(0);
  const canWrite = canWriteAudit(role);

  const loadPlanning = useCallback(async () => {
    const requestId = ++requestSequence.current;
    setPlanning(null);
    setLoadedEngagementId(null);
    setSaving(null);
    setError(null);
    if (engagementId === null) {
      setIsLoading(false);
      return;
    }
    setIsLoading(true);
    try {
      const data = await getPlanning(baseUrl, authFetch, engagementId);
      if (!isLatestPlanningRequest(requestId, requestSequence.current)) return;
      setPlanning(data);
      setLoadedEngagementId(engagementId);
      if (data.materiality) {
        setMateriality((current) => ({
          ...current,
          benchmark: data.materiality?.benchmark || current.benchmark,
          benchmark_value: data.materiality?.benchmark_value || current.benchmark_value,
          percentage: data.materiality?.percentage || current.percentage,
          performance_percentage: data.materiality?.performance_percentage || current.performance_percentage,
          trivial_error_percentage: data.materiality?.trivial_error_percentage || current.trivial_error_percentage,
        }));
      }
      if (data.sampling) {
        setSampling((current) => ({
          ...current,
          population_name: data.sampling?.population_name || current.population_name,
          population_size: String(data.sampling?.population_size || ""),
          method: data.sampling?.method || current.method,
          confidence_level: data.sampling?.confidence_level || current.confidence_level,
          tolerable_error: data.sampling?.tolerable_error || current.tolerable_error,
          expected_error: data.sampling?.expected_error || current.expected_error,
        }));
      }
    } catch (err: unknown) {
      if (!isLatestPlanningRequest(requestId, requestSequence.current)) return;
      setError(requestErrorMessage(err));
    } finally {
      if (isLatestPlanningRequest(requestId, requestSequence.current)) setIsLoading(false);
    }
  }, [authFetch, baseUrl, engagementId]);

  useEffect(() => {
    void loadPlanning();
  }, [loadPlanning]);

  const actionTargets = useMemo(
    () => planning && role ? nextPlanningActions(planning.status, role) : [],
    [planning, role],
  );

  const runAction = async (target: Parameters<typeof transitionPlanning>[3]) => {
    if (!planning || loadedEngagementId !== engagementId || engagementId === null) return;
    if (target === "draft" && !rejectionNote.trim()) {
      setError("A rejection note is required before returning planning to draft.");
      return;
    }
    setSaving(`action-${target}`);
    setError(null);
    const requestId = requestSequence.current;
    try {
      await transitionPlanning(baseUrl, authFetch, engagementId, target, rejectionNote.trim() || undefined);
      if (!isLatestPlanningRequest(requestId, requestSequence.current)) return;
      setRejectionNote("");
      await loadPlanning();
    } catch (err: unknown) {
      if (isLatestPlanningRequest(requestId, requestSequence.current)) setError(requestErrorMessage(err));
    } finally {
      if (isLatestPlanningRequest(requestId, requestSequence.current)) setSaving(null);
    }
  };

  const submitChecklist = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (engagementId === null || !checklist.item_key.trim() || !checklist.title.trim()) return;
    setSaving("checklist");
    const requestId = requestSequence.current;
    try {
      const saved = await saveChecklist(baseUrl, authFetch, engagementId, {
        item_key: checklist.item_key.trim(),
        title: checklist.title.trim(),
        is_complete: false,
        notes: checklist.notes.trim() || undefined,
      });
      if (!isLatestPlanningRequest(requestId, requestSequence.current)) return;
      setPlanning((current) => current ? { ...current, checklist: [...current.checklist.filter((item) => item.item_key !== saved.item_key), saved] } : current);
      setChecklist(initialChecklist);
    } catch (err: unknown) {
      if (isLatestPlanningRequest(requestId, requestSequence.current)) setError(requestErrorMessage(err));
    } finally {
      if (isLatestPlanningRequest(requestId, requestSequence.current)) setSaving(null);
    }
  };

  const toggleChecklist = async (item: PlanningChecklistItem) => {
    if (engagementId === null || loadedEngagementId !== engagementId) return;
    setSaving(`checklist-${item.id}`);
    const requestId = requestSequence.current;
    try {
      const saved = await saveChecklist(baseUrl, authFetch, engagementId, {
        item_key: item.item_key,
        title: item.title,
        is_complete: !item.is_complete,
        notes: item.notes || undefined,
      });
      if (!isLatestPlanningRequest(requestId, requestSequence.current)) return;
      setPlanning((current) => current ? { ...current, checklist: current.checklist.map((entry) => entry.id === saved.id ? saved : entry) } : current);
    } catch (err: unknown) {
      if (isLatestPlanningRequest(requestId, requestSequence.current)) setError(requestErrorMessage(err));
    } finally {
      if (isLatestPlanningRequest(requestId, requestSequence.current)) setSaving(null);
    }
  };

  const submitRisk = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (engagementId === null || !risk.risk_area.trim()) return;
    setSaving("risk");
    const requestId = requestSequence.current;
    try {
      const saved = await saveRisk(baseUrl, authFetch, engagementId, {
        risk_area: risk.risk_area.trim(),
        risk_rating: risk.risk_rating || undefined,
        response: risk.response.trim() || undefined,
        rationale: risk.rationale.trim() || undefined,
      });
      if (!isLatestPlanningRequest(requestId, requestSequence.current)) return;
      setPlanning((current) => current ? { ...current, risks: [...current.risks, saved] } : current);
      setRisk(initialRisk);
    } catch (err: unknown) {
      if (isLatestPlanningRequest(requestId, requestSequence.current)) setError(requestErrorMessage(err));
    } finally {
      if (isLatestPlanningRequest(requestId, requestSequence.current)) setSaving(null);
    }
  };

  const submitMateriality = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (engagementId === null) return;
    setSaving("materiality");
    const requestId = requestSequence.current;
    try {
      const saved = await saveMateriality(baseUrl, authFetch, engagementId, {
        benchmark: materiality.benchmark,
        benchmark_value: materiality.benchmark_value ? materiality.benchmark_value : undefined,
        percentage: materiality.percentage ? materiality.percentage : undefined,
        performance_percentage: materiality.performance_percentage ? materiality.performance_percentage : undefined,
        trivial_error_percentage: materiality.trivial_error_percentage ? materiality.trivial_error_percentage : undefined,
      });
      if (!isLatestPlanningRequest(requestId, requestSequence.current)) return;
      setPlanning((current) => current ? { ...current, materiality: saved } : current);
    } catch (err: unknown) {
      if (isLatestPlanningRequest(requestId, requestSequence.current)) setError(requestErrorMessage(err));
    } finally {
      if (isLatestPlanningRequest(requestId, requestSequence.current)) setSaving(null);
    }
  };

  const submitSampling = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (engagementId === null || !sampling.population_name.trim() || !sampling.population_size) return;
    setSaving("sampling");
    const requestId = requestSequence.current;
    try {
      const saved = await saveSampling(baseUrl, authFetch, engagementId, {
        population_name: sampling.population_name.trim(),
        population_size: Number(sampling.population_size),
        method: sampling.method,
        confidence_level: sampling.confidence_level,
        tolerable_error: sampling.tolerable_error,
        expected_error: sampling.expected_error,
      });
      if (!isLatestPlanningRequest(requestId, requestSequence.current)) return;
      setPlanning((current) => current ? { ...current, sampling: saved } : current);
    } catch (err: unknown) {
      if (isLatestPlanningRequest(requestId, requestSequence.current)) setError(requestErrorMessage(err));
    } finally {
      if (isLatestPlanningRequest(requestId, requestSequence.current)) setSaving(null);
    }
  };

  const submitTask = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (engagementId === null || !task.title.trim()) return;
    setSaving("task");
    const requestId = requestSequence.current;
    try {
      const saved = await createTask(baseUrl, authFetch, engagementId, {
        title: task.title.trim(),
        description: task.description.trim() || undefined,
        priority: task.priority,
        assigned_to_user_id: task.assigned_to_user_id ? Number(task.assigned_to_user_id) : undefined,
        reviewer_user_id: task.reviewer_user_id ? Number(task.reviewer_user_id) : undefined,
        due_date: task.due_date || undefined,
        notes: task.notes.trim() || undefined,
      });
      if (!isLatestPlanningRequest(requestId, requestSequence.current)) return;
      setPlanning((current) => current ? { ...current, tasks: [...current.tasks, saved] } : current);
      setTask(initialTask);
    } catch (err: unknown) {
      if (isLatestPlanningRequest(requestId, requestSequence.current)) setError(requestErrorMessage(err));
    } finally {
      if (isLatestPlanningRequest(requestId, requestSequence.current)) setSaving(null);
    }
  };

  const submitMember = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (engagementId === null || !member.user_id) return;
    setSaving("member");
    const requestId = requestSequence.current;
    try {
      await addMember(baseUrl, authFetch, engagementId, {
        user_id: Number(member.user_id),
        role: member.role,
      });
      if (!isLatestPlanningRequest(requestId, requestSequence.current)) return;
      setMember(initialMember);
      await loadPlanning();
    } catch (err: unknown) {
      if (isLatestPlanningRequest(requestId, requestSequence.current)) setError(requestErrorMessage(err));
    } finally {
      if (isLatestPlanningRequest(requestId, requestSequence.current)) setSaving(null);
    }
  };

  const changeTaskStatus = async (item: AuditTask, status: string) => {
    if (engagementId === null || loadedEngagementId !== engagementId) return;
    setSaving(`task-${item.id}`);
    const requestId = requestSequence.current;
    try {
      const saved = await updateTask(baseUrl, authFetch, engagementId, item.id, { status });
      if (!isLatestPlanningRequest(requestId, requestSequence.current)) return;
      setPlanning((current) => current ? { ...current, tasks: current.tasks.map((entry) => entry.id === saved.id ? saved : entry) } : current);
    } catch (err: unknown) {
      if (isLatestPlanningRequest(requestId, requestSequence.current)) setError(requestErrorMessage(err));
    } finally {
      if (isLatestPlanningRequest(requestId, requestSequence.current)) setSaving(null);
    }
  };

  if (engagementId === null) {
    return <div className="rounded-lg border border-dashed border-slate-700 p-8 text-sm text-slate-400">Select an engagement to open its planning workspace.</div>;
  }

  const hasCurrentPlanning = Boolean(planning && loadedEngagementId === engagementId);

  if (isLoading && !hasCurrentPlanning) {
    return <div role="status" aria-live="polite" className="rounded-lg border border-slate-700 bg-slate-900/50 p-8 text-sm text-slate-400">Loading planning workspace…</div>;
  }

  if (!planning || !hasCurrentPlanning) {
    return <div role="alert" className="rounded-lg border border-rose-800 bg-rose-950/50 p-4 text-sm text-rose-200">{error || "Planning could not be loaded."}</div>;
  }

  return (
    <section aria-labelledby="planning-workspace-title" className="planning-workspace flex flex-col gap-4">
      <div className="rounded-lg border border-slate-700 bg-slate-900/70 p-4">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <p className="m-0 text-xs font-bold uppercase tracking-widest text-slate-400">Selected engagement</p>
            <h2 id="planning-workspace-title" className="mt-1 text-xl font-bold text-slate-100">{planning.engagement.name}</h2>
            <p className="mt-1 text-sm text-slate-400">{planning.engagement.period_start || "No start"} → {planning.engagement.period_end || "No end"}</p>
          </div>
          <span className="rounded-full border border-indigo-400/60 bg-indigo-950/40 px-3 py-2 text-xs font-bold uppercase tracking-wider text-indigo-200">{stateLabel(planning.status)}</span>
        </div>
        {error && <div role="alert" className="mt-3 rounded-md border border-rose-800 bg-rose-950/50 p-3 text-sm text-rose-200">{error}</div>}
        <div className="mt-4 flex flex-wrap items-end gap-2" aria-label="Planning actions">
          {actionTargets.map((target) => (
            <button key={target} type="button" onClick={() => void runAction(target)} disabled={saving !== null || (target === "draft" && !rejectionNote.trim())} className="min-h-11 rounded-md bg-indigo-600 px-3 py-2 text-sm font-bold capitalize text-white hover:bg-indigo-500 disabled:cursor-not-allowed disabled:opacity-50">
              {saving === `action-${target}` ? "Saving…" : target === "under_review" ? "Submit for review" : target === "draft" ? "Return to draft" : `Mark ${stateLabel(target)}`}
            </button>
          ))}
          {actionTargets.includes("draft") && (
            <label className="flex min-w-64 flex-1 flex-col gap-1 text-xs text-slate-400">
              Rejection note (required)
              <input value={rejectionNote} onChange={(event) => setRejectionNote(event.target.value)} className="min-h-11 rounded-md border border-slate-700 bg-slate-950 px-3 text-sm text-slate-100" />
            </label>
          )}
          {actionTargets.length === 0 && <span className="text-sm text-slate-500">{role ? "No actions are available for your role in this state." : "Your role is unavailable; planning actions are disabled."}</span>}
        </div>
      </div>

      <fieldset disabled={!canWrite} className="contents">
      <div className="grid gap-4 xl:grid-cols-2">
        <article className="rounded-lg border border-slate-700 bg-slate-900/60 p-4">
          <h3 className="m-0 text-base font-bold text-slate-100">Checklist</h3>
          <form onSubmit={submitChecklist} className="mt-3 grid gap-2 sm:grid-cols-2">
            <label className="flex flex-col gap-1 text-xs text-slate-400">Item key<input required value={checklist.item_key} onChange={(event) => setChecklist((current) => ({ ...current, item_key: event.target.value }))} placeholder="engagement_letter" className="min-h-10 rounded-md border border-slate-700 bg-slate-950 px-2 text-sm text-slate-100" /></label>
            <label className="flex flex-col gap-1 text-xs text-slate-400">Title<input required value={checklist.title} onChange={(event) => setChecklist((current) => ({ ...current, title: event.target.value }))} className="min-h-10 rounded-md border border-slate-700 bg-slate-950 px-2 text-sm text-slate-100" /></label>
            <label className="flex flex-col gap-1 text-xs text-slate-400 sm:col-span-2">Notes<textarea value={checklist.notes} onChange={(event) => setChecklist((current) => ({ ...current, notes: event.target.value }))} rows={2} className="rounded-md border border-slate-700 bg-slate-950 px-2 py-2 text-sm text-slate-100" /></label>
            <button type="submit" disabled={saving !== null} className="min-h-10 rounded-md border border-slate-600 px-3 text-sm font-bold text-slate-200 hover:bg-slate-800 disabled:opacity-50 sm:col-span-2">{saving === "checklist" ? "Saving…" : "Add checklist item"}</button>
          </form>
          <div className="mt-3 space-y-2">
            {planning.checklist.length === 0 ? <p className="m-0 text-sm text-slate-500">No checklist items yet.</p> : planning.checklist.map((item) => <label key={item.id} className="flex items-start gap-2 rounded-md border border-slate-800 p-2 text-sm text-slate-300"><input type="checkbox" checked={item.is_complete} onChange={() => void toggleChecklist(item)} disabled={saving !== null} className="mt-1 h-4 w-4" /><span className={item.is_complete ? "line-through opacity-60" : ""}>{item.title}<small className="mt-1 block text-xs text-slate-500">{item.item_key}</small></span></label>)}
          </div>
        </article>

        <article className="rounded-lg border border-slate-700 bg-slate-900/60 p-4">
          <h3 className="m-0 text-base font-bold text-slate-100">Risk assessment</h3>
          <form onSubmit={submitRisk} className="mt-3 grid gap-2 sm:grid-cols-2">
            <label className="flex flex-col gap-1 text-xs text-slate-400">Risk area<input required value={risk.risk_area} onChange={(event) => setRisk((current) => ({ ...current, risk_area: event.target.value }))} className="min-h-10 rounded-md border border-slate-700 bg-slate-950 px-2 text-sm text-slate-100" /></label>
            <label className="flex flex-col gap-1 text-xs text-slate-400">Rating<select value={risk.risk_rating} onChange={(event) => setRisk((current) => ({ ...current, risk_rating: event.target.value }))} className="min-h-10 rounded-md border border-slate-700 bg-slate-950 px-2 text-sm text-slate-100"><option value="">Select rating</option><option value="low">Low</option><option value="medium">Medium</option><option value="high">High</option></select></label>
            <label className="flex flex-col gap-1 text-xs text-slate-400 sm:col-span-2">Response<textarea value={risk.response} onChange={(event) => setRisk((current) => ({ ...current, response: event.target.value }))} rows={2} className="rounded-md border border-slate-700 bg-slate-950 px-2 py-2 text-sm text-slate-100" /></label>
            <label className="flex flex-col gap-1 text-xs text-slate-400 sm:col-span-2">Rationale<textarea value={risk.rationale} onChange={(event) => setRisk((current) => ({ ...current, rationale: event.target.value }))} rows={2} className="rounded-md border border-slate-700 bg-slate-950 px-2 py-2 text-sm text-slate-100" /></label>
            <button type="submit" disabled={saving !== null} className="min-h-10 rounded-md border border-slate-600 px-3 text-sm font-bold text-slate-200 hover:bg-slate-800 disabled:opacity-50 sm:col-span-2">{saving === "risk" ? "Saving…" : "Add risk"}</button>
          </form>
          <div className="mt-3 space-y-2">{planning.risks.length === 0 ? <p className="m-0 text-sm text-slate-500">No risks assessed yet.</p> : planning.risks.map((item) => <div key={item.id} className="rounded-md border border-slate-800 p-2 text-sm"><div className="flex justify-between gap-2 font-bold text-slate-200"><span>{item.risk_area}</span><span className="uppercase text-indigo-300">{item.risk_rating || "Unrated"}</span></div><p className="mb-0 mt-1 text-slate-400">{item.response || "No response recorded."}</p></div>)}</div>
        </article>

        <article className="rounded-lg border border-slate-700 bg-slate-900/60 p-4">
          <h3 className="m-0 text-base font-bold text-slate-100">Materiality</h3>
          <form onSubmit={submitMateriality} className="mt-3 grid gap-2 sm:grid-cols-2">
            <label className="flex flex-col gap-1 text-xs text-slate-400 sm:col-span-2">Benchmark<select value={materiality.benchmark} onChange={(event) => setMateriality((current) => ({ ...current, benchmark: event.target.value }))} className="min-h-10 rounded-md border border-slate-700 bg-slate-950 px-2 text-sm text-slate-100"><option value="profit_before_tax">Profit before tax</option><option value="revenue">Revenue</option><option value="assets">Total assets</option></select></label>
            <label className="flex flex-col gap-1 text-xs text-slate-400">Benchmark value<input type="number" min="0" step="0.01" value={materiality.benchmark_value} onChange={(event) => setMateriality((current) => ({ ...current, benchmark_value: event.target.value }))} className="min-h-10 rounded-md border border-slate-700 bg-slate-950 px-2 text-sm text-slate-100" /></label>
            <label className="flex flex-col gap-1 text-xs text-slate-400">Percentage<input type="number" min="0" step="0.01" value={materiality.percentage} onChange={(event) => setMateriality((current) => ({ ...current, percentage: event.target.value }))} className="min-h-10 rounded-md border border-slate-700 bg-slate-950 px-2 text-sm text-slate-100" /></label>
            <label className="flex flex-col gap-1 text-xs text-slate-400">Performance %<input type="number" min="0" step="0.01" value={materiality.performance_percentage} onChange={(event) => setMateriality((current) => ({ ...current, performance_percentage: event.target.value }))} className="min-h-10 rounded-md border border-slate-700 bg-slate-950 px-2 text-sm text-slate-100" /></label>
            <label className="flex flex-col gap-1 text-xs text-slate-400">Trivial error %<input type="number" min="0" step="0.01" value={materiality.trivial_error_percentage} onChange={(event) => setMateriality((current) => ({ ...current, trivial_error_percentage: event.target.value }))} className="min-h-10 rounded-md border border-slate-700 bg-slate-950 px-2 text-sm text-slate-100" /></label>
            <button type="submit" disabled={saving !== null} className="min-h-10 rounded-md border border-slate-600 px-3 text-sm font-bold text-slate-200 hover:bg-slate-800 disabled:opacity-50 sm:col-span-2">{saving === "materiality" ? "Saving…" : "Save materiality"}</button>
          </form>
          {planning.materiality && <dl className="mt-3 grid grid-cols-3 gap-2 text-xs"><div className="rounded-md bg-slate-950/70 p-2"><dt className="text-slate-500">Overall</dt><dd className="mt-1 font-bold text-slate-200">{planning.materiality.overall_materiality || "—"}</dd></div><div className="rounded-md bg-slate-950/70 p-2"><dt className="text-slate-500">Performance</dt><dd className="mt-1 font-bold text-slate-200">{planning.materiality.performance_materiality || "—"}</dd></div><div className="rounded-md bg-slate-950/70 p-2"><dt className="text-slate-500">Trivial</dt><dd className="mt-1 font-bold text-slate-200">{planning.materiality.trivial_error || "—"}</dd></div></dl>}
        </article>

        <article className="rounded-lg border border-slate-700 bg-slate-900/60 p-4">
          <h3 className="m-0 text-base font-bold text-slate-100">Sampling plan</h3>
          <form onSubmit={submitSampling} className="mt-3 grid gap-2 sm:grid-cols-2">
            <label className="flex flex-col gap-1 text-xs text-slate-400 sm:col-span-2">Population name<input required value={sampling.population_name} onChange={(event) => setSampling((current) => ({ ...current, population_name: event.target.value }))} className="min-h-10 rounded-md border border-slate-700 bg-slate-950 px-2 text-sm text-slate-100" /></label>
            <label className="flex flex-col gap-1 text-xs text-slate-400">Population size<input required type="number" min="0" value={sampling.population_size} onChange={(event) => setSampling((current) => ({ ...current, population_size: event.target.value }))} className="min-h-10 rounded-md border border-slate-700 bg-slate-950 px-2 text-sm text-slate-100" /></label>
            <label className="flex flex-col gap-1 text-xs text-slate-400">Method<select value={sampling.method} onChange={(event) => setSampling((current) => ({ ...current, method: event.target.value }))} className="min-h-10 rounded-md border border-slate-700 bg-slate-950 px-2 text-sm text-slate-100"><option value="random">Random</option><option value="systematic">Systematic</option><option value="judgmental">Judgmental</option></select></label>
            <label className="flex flex-col gap-1 text-xs text-slate-400">Confidence %<input type="number" min="0" max="100" step="0.01" value={sampling.confidence_level} onChange={(event) => setSampling((current) => ({ ...current, confidence_level: event.target.value }))} className="min-h-10 rounded-md border border-slate-700 bg-slate-950 px-2 text-sm text-slate-100" /></label>
            <label className="flex flex-col gap-1 text-xs text-slate-400">Tolerable error %<input type="number" min="0" step="0.01" value={sampling.tolerable_error} onChange={(event) => setSampling((current) => ({ ...current, tolerable_error: event.target.value }))} className="min-h-10 rounded-md border border-slate-700 bg-slate-950 px-2 text-sm text-slate-100" /></label>
            <button type="submit" disabled={saving !== null} className="min-h-10 rounded-md border border-slate-600 px-3 text-sm font-bold text-slate-200 hover:bg-slate-800 disabled:opacity-50 sm:col-span-2">{saving === "sampling" ? "Saving…" : "Save sampling plan"}</button>
          </form>
          {planning.sampling && <p className="mt-3 rounded-md bg-slate-950/70 p-3 text-sm text-slate-300">Calculated sample size: <strong className="text-slate-100">{planning.sampling.sample_size}</strong> of {planning.sampling.population_size}</p>}
        </article>

        <article className="rounded-lg border border-slate-700 bg-slate-900/60 p-4">
          <h3 className="m-0 text-base font-bold text-slate-100">Team members</h3>
          <form onSubmit={submitMember} className="mt-3 grid gap-2 sm:grid-cols-2">
            <label className="flex flex-col gap-1 text-xs text-slate-400">User ID<input required type="number" min="1" value={member.user_id} onChange={(event) => setMember((current) => ({ ...current, user_id: event.target.value }))} className="min-h-10 rounded-md border border-slate-700 bg-slate-950 px-2 text-sm text-slate-100" /></label>
            <label className="flex flex-col gap-1 text-xs text-slate-400">Engagement role<select value={member.role} onChange={(event) => setMember((current) => ({ ...current, role: event.target.value as PlanningRole }))} className="min-h-10 rounded-md border border-slate-700 bg-slate-950 px-2 text-sm text-slate-100"><option value="admin">Admin</option><option value="partner">Partner</option><option value="manager">Manager</option><option value="preparer">Preparer</option><option value="client">Client</option></select></label>
            <button type="submit" disabled={saving !== null} className="min-h-10 rounded-md border border-slate-600 px-3 text-sm font-bold text-slate-200 hover:bg-slate-800 disabled:opacity-50 sm:col-span-2">{saving === "member" ? "Adding…" : "Add team member"}</button>
          </form>
          <ul className="mt-3 space-y-2 p-0" aria-label="Engagement team members">
            {planning.members.length === 0 ? <li className="list-none text-sm text-slate-500">No team members assigned yet.</li> : planning.members.map((item) => <li key={item.id} className="list-none rounded-md border border-slate-800 p-2 text-sm text-slate-300">{memberLabel(item)}</li>)}
          </ul>
        </article>

        <article className="rounded-lg border border-slate-700 bg-slate-900/60 p-4 xl:col-span-2">
          <div className="flex flex-wrap items-baseline justify-between gap-2"><h3 className="m-0 text-base font-bold text-slate-100">Assigned tasks</h3><span className="text-xs text-slate-500">{planning.members.length} member{planning.members.length === 1 ? "" : "s"} available for assignment</span></div>
          <form onSubmit={submitTask} className="mt-3 grid gap-2 md:grid-cols-2 xl:grid-cols-4">
            <label className="flex flex-col gap-1 text-xs text-slate-400 xl:col-span-2">Task title<input required value={task.title} onChange={(event) => setTask((current) => ({ ...current, title: event.target.value }))} className="min-h-10 rounded-md border border-slate-700 bg-slate-950 px-2 text-sm text-slate-100" /></label>
            <label className="flex flex-col gap-1 text-xs text-slate-400">Priority<select value={task.priority} onChange={(event) => setTask((current) => ({ ...current, priority: event.target.value }))} className="min-h-10 rounded-md border border-slate-700 bg-slate-950 px-2 text-sm text-slate-100"><option value="low">Low</option><option value="normal">Normal</option><option value="high">High</option></select></label>
            <label className="flex flex-col gap-1 text-xs text-slate-400">Due date<input type="date" value={task.due_date} onChange={(event) => setTask((current) => ({ ...current, due_date: event.target.value }))} className="min-h-10 rounded-md border border-slate-700 bg-slate-950 px-2 text-sm text-slate-100" /></label>
            <label className="flex flex-col gap-1 text-xs text-slate-400">Assign to<select value={task.assigned_to_user_id} onChange={(event) => setTask((current) => ({ ...current, assigned_to_user_id: event.target.value }))} className="min-h-10 rounded-md border border-slate-700 bg-slate-950 px-2 text-sm text-slate-100"><option value="">Unassigned</option>{planning.members.map((member) => <option key={member.id} value={member.user_id}>{memberLabel(member)}</option>)}</select></label>
            <label className="flex flex-col gap-1 text-xs text-slate-400">Reviewer<select value={task.reviewer_user_id} onChange={(event) => setTask((current) => ({ ...current, reviewer_user_id: event.target.value }))} className="min-h-10 rounded-md border border-slate-700 bg-slate-950 px-2 text-sm text-slate-100"><option value="">No reviewer</option>{planning.members.map((member) => <option key={member.id} value={member.user_id}>{memberLabel(member)}</option>)}</select></label>
            <label className="flex flex-col gap-1 text-xs text-slate-400 md:col-span-2 xl:col-span-2">Description<input value={task.description} onChange={(event) => setTask((current) => ({ ...current, description: event.target.value }))} className="min-h-10 rounded-md border border-slate-700 bg-slate-950 px-2 text-sm text-slate-100" /></label>
            <button type="submit" disabled={saving !== null} className="min-h-10 rounded-md bg-indigo-600 px-3 text-sm font-bold text-white hover:bg-indigo-500 disabled:opacity-50 md:col-span-2 xl:col-span-4">{saving === "task" ? "Creating…" : "Create task"}</button>
          </form>
          <div className="mt-4 overflow-x-auto">
            {planning.tasks.length === 0 ? <p className="m-0 text-sm text-slate-500">No tasks assigned yet.</p> : <table className="w-full min-w-[42rem] text-left text-sm"><caption className="sr-only">Audit tasks</caption><thead><tr className="border-b border-slate-700 text-xs uppercase tracking-wide text-slate-500"><th className="p-2">Task</th><th className="p-2">Assignment</th><th className="p-2">Priority</th><th className="p-2">Status</th></tr></thead><tbody>{planning.tasks.map((item) => <tr key={item.id} className="border-b border-slate-800 text-slate-300"><td className="p-2"><span className="font-semibold text-slate-100">{item.title}</span>{item.due_date && <small className="block text-xs text-slate-500">Due {item.due_date}</small>}</td><td className="p-2 text-xs">{item.assigned_to_user_id ? `User #${item.assigned_to_user_id}` : "Unassigned"}</td><td className="p-2 capitalize">{item.priority}</td><td className="p-2"><select value={item.status} onChange={(event) => void changeTaskStatus(item, event.target.value)} disabled={saving !== null} aria-label={`Status for ${item.title}`} className="min-h-10 rounded-md border border-slate-700 bg-slate-950 px-2 text-sm text-slate-100"><option value="todo">To do</option><option value="in_progress">In progress</option><option value="done">Done</option><option value="blocked">Blocked</option></select></td></tr>)}</tbody></table>}
          </div>
        </article>
      </div>
      </fieldset>
    </section>
  );
}
