import { useCallback, useEffect, useState } from "react";
import type { FormEvent } from "react";
import {
  createEngagement,
  engagementUpdatePayload,
  listEngagements,
  updateEngagement,
  type AuthFetch,
} from "../audit-api";
import type { Engagement, EngagementCreateInput, Entity, PlanningRole } from "../types";
import { canWriteAudit } from "../permissions";
import { requestErrorMessage } from "../utils";

interface EngagementDashboardProps {
  baseUrl: string;
  authFetch: AuthFetch;
  entities: Entity[];
  selectedEngagementId: number | null;
  onSelectEngagement: (engagementId: number) => void;
  role: PlanningRole | null;
}

interface EngagementForm {
  entity_id: string;
  name: string;
  period_start: string;
  period_end: string;
}

const blankForm: EngagementForm = {
  entity_id: "",
  name: "Audit engagement",
  period_start: "",
  period_end: "",
};

const toForm = (engagement: Engagement): EngagementForm => ({
  entity_id: String(engagement.entity_id),
  name: engagement.name,
  period_start: engagement.period_start || "",
  period_end: engagement.period_end || "",
});

export default function EngagementDashboard({
  baseUrl,
  authFetch,
  entities,
  selectedEngagementId,
  onSelectEngagement,
  role,
}: EngagementDashboardProps) {
  const [engagements, setEngagements] = useState<Engagement[]>([]);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [isFormOpen, setIsFormOpen] = useState(false);
  const [editingId, setEditingId] = useState<number | null>(null);
  const [form, setForm] = useState<EngagementForm>(blankForm);
  const [isSaving, setIsSaving] = useState(false);
  const canWrite = canWriteAudit(role);

  const loadEngagements = useCallback(async () => {
    setIsLoading(true);
    setError(null);
    try {
      const data = await listEngagements(baseUrl, authFetch);
      setEngagements(data);
      if (selectedEngagementId === null && data[0]) onSelectEngagement(data[0].id);
    } catch (err: unknown) {
      setError(requestErrorMessage(err));
      setEngagements([]);
    } finally {
      setIsLoading(false);
    }
  }, [authFetch, baseUrl, onSelectEngagement, selectedEngagementId]);

  useEffect(() => {
    void loadEngagements();
  }, [loadEngagements]);

  const openCreate = () => {
    setEditingId(null);
    setForm({ ...blankForm, entity_id: entities[0] ? String(entities[0].id) : "" });
    setIsFormOpen(true);
    setError(null);
  };

  const openEdit = (engagement: Engagement) => {
    setEditingId(engagement.id);
    setForm(toForm(engagement));
    setIsFormOpen(true);
    setError(null);
  };

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const entityId = Number(form.entity_id);
    if (!form.name.trim() || !entityId) {
      setError("Choose an entity and enter an engagement name.");
      return;
    }
    setIsSaving(true);
    setError(null);
    try {
      const payload: EngagementCreateInput = {
        entity_id: entityId,
        name: form.name.trim(),
        ...(form.period_start ? { period_start: form.period_start } : {}),
        ...(form.period_end ? { period_end: form.period_end } : {}),
      };
      const saved = editingId === null
        ? await createEngagement(baseUrl, authFetch, payload)
        : await updateEngagement(baseUrl, authFetch, editingId, engagementUpdatePayload(form));
      await loadEngagements();
      onSelectEngagement(saved.id);
      setIsFormOpen(false);
      setEditingId(null);
    } catch (err: unknown) {
      setError(requestErrorMessage(err));
    } finally {
      setIsSaving(false);
    }
  };

  return (
    <section aria-labelledby="engagement-dashboard-title" className="planning-dashboard flex flex-col gap-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <p className="m-0 text-xs font-bold uppercase tracking-widest text-indigo-300">Phase 1 planning</p>
          <h2 id="engagement-dashboard-title" className="mt-1 text-2xl font-bold text-slate-100">Engagements</h2>
          <p className="mt-1 max-w-2xl text-sm text-slate-400">Select an engagement to prepare its audit plan, ownership, risks, and review path.</p>
        </div>
        {canWrite && <button
          type="button"
          onClick={openCreate}
          disabled={entities.length === 0}
          className="min-h-11 rounded-lg bg-indigo-600 px-4 py-2 text-sm font-bold text-white transition-colors hover:bg-indigo-500 disabled:cursor-not-allowed disabled:opacity-50"
        >
          New engagement
        </button>}
      </div>

      {error && <div role="alert" className="rounded-lg border border-rose-800 bg-rose-950/50 p-3 text-sm text-rose-200">{error}</div>}

      {isFormOpen && (
        <form onSubmit={submit} className="rounded-lg border border-slate-700 bg-slate-900/80 p-4" aria-labelledby="engagement-form-title">
          <div className="mb-4 flex items-center justify-between gap-3">
            <h3 id="engagement-form-title" className="m-0 text-base font-bold text-slate-100">{editingId === null ? "Create engagement" : "Edit engagement"}</h3>
            <button type="button" onClick={() => setIsFormOpen(false)} className="min-h-11 rounded-md px-3 text-sm text-slate-300 hover:bg-slate-800">Cancel</button>
          </div>
          <div className="grid gap-3 md:grid-cols-2">
            <label className="flex flex-col gap-1 text-sm text-slate-300 md:col-span-2">
              Entity
              <select
                required
                value={form.entity_id}
                disabled={editingId !== null}
                onChange={(event) => setForm((current) => ({ ...current, entity_id: event.target.value }))}
                className="min-h-11 rounded-md border border-slate-700 bg-slate-950 px-3 text-slate-100 disabled:opacity-60"
              >
                <option value="">Choose an entity</option>
                {entities.map((entity) => <option key={entity.id} value={entity.id}>{entity.name}</option>)}
              </select>
            </label>
            <label className="flex flex-col gap-1 text-sm text-slate-300 md:col-span-2">
              Engagement name
              <input required value={form.name} onChange={(event) => setForm((current) => ({ ...current, name: event.target.value }))} className="min-h-11 rounded-md border border-slate-700 bg-slate-950 px-3 text-slate-100" />
            </label>
            <label className="flex flex-col gap-1 text-sm text-slate-300">
              Period start
              <input type="date" value={form.period_start} onChange={(event) => setForm((current) => ({ ...current, period_start: event.target.value }))} className="min-h-11 rounded-md border border-slate-700 bg-slate-950 px-3 text-slate-100" />
            </label>
            <label className="flex flex-col gap-1 text-sm text-slate-300">
              Period end
              <input type="date" value={form.period_end} onChange={(event) => setForm((current) => ({ ...current, period_end: event.target.value }))} className="min-h-11 rounded-md border border-slate-700 bg-slate-950 px-3 text-slate-100" />
            </label>
          </div>
          <button type="submit" disabled={isSaving} className="mt-4 min-h-11 rounded-md bg-indigo-600 px-4 py-2 text-sm font-bold text-white hover:bg-indigo-500 disabled:cursor-wait disabled:opacity-60">
            {isSaving ? "Saving…" : editingId === null ? "Create engagement" : "Save changes"}
          </button>
        </form>
      )}

      {isLoading ? (
        <div role="status" aria-live="polite" className="rounded-lg border border-slate-700 bg-slate-900/50 p-6 text-sm text-slate-400">Loading engagements…</div>
      ) : engagements.length === 0 ? (
        <div className="rounded-lg border border-dashed border-slate-700 bg-slate-900/40 p-6 text-sm text-slate-400">
          <p className="m-0 font-semibold text-slate-200">No engagements yet.</p>
          <p className="mt-1 mb-0">Create an engagement after adding a client entity to begin planning.</p>
        </div>
      ) : (
        <ul className="m-0 grid list-none gap-2 p-0 md:grid-cols-2 xl:grid-cols-3" aria-label="Engagement list">
          {engagements.map((engagement) => {
            const selected = engagement.id === selectedEngagementId;
            const entity = entities.find((item) => item.id === engagement.entity_id);
            return (
              <li key={engagement.id} className={`rounded-lg border p-3 ${selected ? "border-indigo-400 bg-indigo-950/30" : "border-slate-700 bg-slate-900/60"}`}>
                <div className="flex items-start justify-between gap-2">
                  <button type="button" onClick={() => onSelectEngagement(engagement.id)} aria-pressed={selected} className="min-h-11 min-w-0 flex-1 text-left">
                    <span className="block truncate text-sm font-bold text-slate-100">{engagement.name}</span>
                    <span className="mt-1 block text-xs text-slate-400">{entity?.name || `Entity #${engagement.entity_id}`}</span>
                  </button>
                  {canWrite && <button type="button" onClick={() => openEdit(engagement)} className="min-h-11 rounded-md px-2 text-xs font-bold text-indigo-300 hover:bg-slate-800 hover:text-indigo-200">Edit</button>}
                </div>
                <div className="mt-3 flex items-center justify-between gap-2 text-xs text-slate-400">
                  <span>{engagement.period_start || "No start"} → {engagement.period_end || "No end"}</span>
                  <span className="rounded-full border border-slate-600 px-2 py-1 font-bold uppercase tracking-wide text-slate-300">{engagement.status.replace("_", " ")}</span>
                </div>
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}
