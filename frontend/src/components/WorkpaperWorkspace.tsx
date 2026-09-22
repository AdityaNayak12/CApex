import { useCallback, useEffect, useState } from "react";
import { createWorkpaper, listWorkpapers, type AuthFetch } from "../audit-api";
import type { PlanningRole, Workpaper } from "../types";
import { canWriteAudit } from "../permissions";
import { requestErrorMessage } from "../utils";

interface WorkpaperWorkspaceProps {
  baseUrl: string;
  authFetch: AuthFetch;
  engagementId: number | null;
  role: PlanningRole | null;
}

const DEFAULT_TYPE = "schedule_iii_balance_sheet";

export default function WorkpaperWorkspace({ baseUrl, authFetch, engagementId, role }: WorkpaperWorkspaceProps) {
  const [rows, setRows] = useState<Workpaper[]>([]);
  const [type, setType] = useState(DEFAULT_TYPE);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [missingInputs, setMissingInputs] = useState<string[]>([]);
  const canWrite = canWriteAudit(role);

  const load = useCallback(async () => {
    if (engagementId === null) { setRows([]); return; }
    setLoading(true); setError(null);
    try { setRows(await listWorkpapers(baseUrl, authFetch, engagementId)); setMissingInputs([]); }
    catch (err: unknown) { setError(requestErrorMessage(err)); }
    finally { setLoading(false); }
  }, [authFetch, baseUrl, engagementId]);

  useEffect(() => { void load(); }, [load]);

  if (engagementId === null) return <section aria-labelledby="workpapers-empty-title" className="rounded-lg border border-dashed border-slate-700 p-8 text-sm text-slate-400"><h2 id="workpapers-empty-title" className="m-0 text-lg font-bold text-slate-200">Select an engagement</h2><p className="mt-2 mb-0">Workpapers are available after choosing an engagement.</p></section>;
  if (loading) return <div role="status" className="rounded-lg border border-slate-700 bg-slate-900/50 p-8 text-sm text-slate-400">Loading workpapers…</div>;

  const create = async () => {
    if (!canWrite) return;
    setSaving(true); setError(null);
    try {
      const result = await createWorkpaper(baseUrl, authFetch, engagementId, { workpaper_type: type });
      if ("missing_inputs" in result && result.status === "missing_inputs") {
        setMissingInputs(result.missing_inputs);
      } else if ("id" in result) {
        setMissingInputs([]);
        setRows((current) => [...current, result]);
      }
    }
    catch (err: unknown) { setError(requestErrorMessage(err)); }
    finally { setSaving(false); }
  };

  return <section aria-labelledby="workpapers-title" className="flex flex-col gap-4">
    <div className="flex flex-wrap items-start justify-between gap-3"><div><p className="m-0 text-xs font-bold uppercase tracking-widest text-indigo-300">Phase 6 workpapers</p><h2 id="workpapers-title" className="mt-1 text-2xl font-bold text-slate-100">Source-backed workpaper workspace</h2><p className="mt-1 text-sm text-slate-400">Generate only when the selected engagement has the required source data.</p></div>
      {canWrite ? <div className="flex items-end gap-2"><label className="flex flex-col gap-1 text-xs font-bold text-slate-400">Type<input aria-label="Workpaper type" value={type} onChange={(event) => setType(event.target.value)} className="min-h-10 rounded-md border border-slate-700 bg-slate-950 px-2 text-sm text-slate-100" /></label><button type="button" onClick={() => void create()} disabled={saving || !type.trim()} className="min-h-10 rounded-md bg-indigo-600 px-3 text-sm font-bold text-white hover:bg-indigo-500 disabled:opacity-60">{saving ? "Generating…" : "Generate"}</button></div> : <span className="text-sm text-slate-400">Read-only for this role</span>}
    </div>
    {error && <div role="alert" className="rounded-md border border-rose-800 bg-rose-950/40 p-3 text-sm text-rose-200">{error}<button type="button" className="ml-3 underline" onClick={() => void load()}>Retry</button></div>}
    {missingInputs.length > 0 && <div role="status" className="rounded-md border border-amber-800 bg-amber-950/40 p-3 text-sm text-amber-200"><p className="m-0 font-bold">Missing source inputs</p><ul className="mt-2 mb-0 list-disc pl-5">{missingInputs.map((input) => <li key={input}>{input}</li>)}</ul></div>}
    {rows.length === 0 ? <div className="rounded-lg border border-dashed border-slate-700 p-8 text-sm text-slate-500">No workpapers are available yet. Missing source inputs remain visible after generation.</div> : <div className="overflow-x-auto rounded-lg border border-slate-700"><table className="w-full min-w-[38rem] text-left text-sm"><thead className="bg-slate-900 text-xs uppercase tracking-wide text-slate-500"><tr><th className="px-3 py-2">Name</th><th className="px-3 py-2">Type</th><th className="px-3 py-2">Status</th><th className="px-3 py-2">Version</th></tr></thead><tbody>{rows.map((row) => <tr key={row.id} className="border-t border-slate-800"><td className="px-3 py-3 text-slate-200">{row.name}</td><td className="px-3 py-3 text-slate-400">{row.workpaper_type}</td><td className="px-3 py-3 text-slate-300">{row.status}</td><td className="px-3 py-3 text-slate-300">{row.version}</td></tr>)}</tbody></table></div>}
  </section>;
}
