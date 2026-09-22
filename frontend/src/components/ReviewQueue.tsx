import { useCallback, useEffect, useState } from "react";
import { listReviewPoints, transitionReviewPoint, type AuthFetch } from "../audit-api";
import type { PlanningRole, ReviewPoint, ReviewPointStatus } from "../types";
import { canReviewControls } from "../permissions";
import { requestErrorMessage } from "../utils";

interface ReviewQueueProps {
  baseUrl: string;
  authFetch: AuthFetch;
  engagementId: number | null;
  role: PlanningRole | null;
}

export default function ReviewQueue({ baseUrl, authFetch, engagementId, role }: ReviewQueueProps) {
  const [rows, setRows] = useState<ReviewPoint[]>([]);
  const [loading, setLoading] = useState(false);
  const [busyId, setBusyId] = useState<number | null>(null);
  const [resolution, setResolution] = useState<Record<number, string>>({});
const [error, setError] = useState<string | null>(null);
const canWrite = canReviewControls(role);

const NEXT_ACTIONS: Record<ReviewPointStatus, ReviewPointStatus[]> = {
  open: ["in_progress", "resolved", "waived"],
  in_progress: ["open", "resolved", "waived"],
  resolved: [],
  waived: [],
};

  const load = useCallback(async () => {
    if (engagementId === null) { setRows([]); return; }
    setLoading(true); setError(null);
    try { setRows(await listReviewPoints(baseUrl, authFetch, engagementId)); }
    catch (err: unknown) { setError(requestErrorMessage(err)); }
    finally { setLoading(false); }
  }, [authFetch, baseUrl, engagementId]);

  useEffect(() => { void load(); }, [load]);

  const move = async (row: ReviewPoint, target: ReviewPointStatus) => {
    if (engagementId === null || !canWrite || (["resolved", "waived"].includes(target) && !resolution[row.id]?.trim())) {
      if (["resolved", "waived"].includes(target)) setError("Add a resolution before closing or waiving a review point.");
      return;
    }
    setBusyId(row.id); setError(null);
    try {
      const updated = await transitionReviewPoint(baseUrl, authFetch, engagementId, row.id, target, resolution[row.id]);
      setRows((current) => current.map((item) => item.id === updated.id ? updated : item));
    } catch (err: unknown) { setError(requestErrorMessage(err)); }
    finally { setBusyId(null); }
  };

  if (engagementId === null) return <section aria-labelledby="review-queue-empty" className="rounded-lg border border-dashed border-slate-700 p-8 text-sm text-slate-400"><h2 id="review-queue-empty" className="m-0 text-lg font-bold text-slate-200">Select an engagement</h2><p className="mt-2 mb-0">Review points are scoped to an engagement.</p></section>;
  if (loading) return <div role="status" className="rounded-lg border border-slate-700 p-8 text-sm text-slate-400">Loading review queue…</div>;

  return <section aria-labelledby="review-queue-title" className="flex flex-col gap-4">
    <div className="flex items-start justify-between gap-3"><div><p className="m-0 text-xs font-bold uppercase tracking-widest text-indigo-300">Phase 7 review queue</p><h2 id="review-queue-title" className="mt-1 text-2xl font-bold text-slate-100">Review points</h2><p className="mt-1 text-sm text-slate-400">Resolve blocking points before partner approval.</p></div><button type="button" onClick={() => void load()} className="min-h-10 rounded-md border border-slate-700 px-3 text-sm font-bold text-slate-300 hover:bg-slate-800">Refresh</button></div>
    {error && <div role="alert" className="rounded-md border border-rose-800 bg-rose-950/40 p-3 text-sm text-rose-200">{error}</div>}
    {rows.length === 0 ? <div className="rounded-lg border border-dashed border-slate-700 p-8 text-sm text-slate-500">No review points.</div> : <div className="flex flex-col gap-3">{rows.map((row) => <article key={row.id} className="rounded-lg border border-slate-700 bg-slate-950/30 p-4"><div className="flex flex-wrap items-start justify-between gap-3"><div><h3 className="m-0 text-base font-bold text-slate-100">{row.title}</h3><p className="mt-1 mb-0 text-sm text-slate-400">{row.description || "No description"}</p></div><div className="flex items-center gap-2 text-xs font-bold uppercase tracking-wide"><span className={row.blocking ? "text-rose-300" : "text-slate-400"}>{row.blocking ? "Blocking" : row.priority}</span><span className="text-slate-300">{row.status.replaceAll("_", " ")}</span></div></div>{canWrite && NEXT_ACTIONS[row.status].length > 0 && <div className="mt-3 flex flex-wrap items-end gap-2"><label className="flex min-w-[14rem] flex-1 flex-col gap-1 text-xs font-bold text-slate-400">Resolution<textarea aria-label={`Resolution for ${row.title}`} value={resolution[row.id] || ""} onChange={(event) => setResolution((current) => ({ ...current, [row.id]: event.target.value }))} rows={2} className="rounded-md border border-slate-700 bg-slate-950 px-2 py-1 text-sm font-normal text-slate-100" /></label>{NEXT_ACTIONS[row.status].map((target) => <button key={target} type="button" disabled={busyId === row.id} onClick={() => void move(row, target)} className={`min-h-10 rounded-md px-3 text-sm font-bold disabled:opacity-60 ${target === "resolved" ? "bg-indigo-600 text-white" : target === "waived" ? "border border-amber-700 text-amber-200" : "border border-slate-700 text-slate-300"}`}>{target.replaceAll("_", " ")}</button>)}</div>}{!canWrite && <p className="mt-3 mb-0 text-xs text-slate-500">Read-only for this role.</p>}</article>)}</div>}
  </section>;
}
