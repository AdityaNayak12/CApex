import { useCallback, useEffect, useState } from "react";
import { importReconciliation, isReconciliationKind, listReconciliations, type AuthFetch } from "../audit-api";
import type { PlanningRole, Reconciliation, ReconciliationKind } from "../types";
import { canWriteAudit } from "../permissions";
import { requestErrorMessage } from "../utils";

interface ReconciliationWorkspaceProps {
  baseUrl: string;
  authFetch: AuthFetch;
  engagementId: number | null;
  role: PlanningRole | null;
}

const kinds: Array<{ value: ReconciliationKind; label: string }> = [
  { value: "gst_2b_purchases", label: "GST 2B ↔ purchases" },
  { value: "gstr1_sales", label: "GSTR-1 ↔ sales" },
  { value: "gstr3b_books", label: "GSTR-3B ↔ books" },
  { value: "tds_26as", label: "TDS 26AS ↔ books" },
  { value: "tds_deductor_deductee", label: "TDS deductor ↔ deductee" },
  { value: "pf", label: "PF payroll ↔ challan" },
  { value: "pt", label: "PT payroll ↔ challan" },
  { value: "esi", label: "ESI payroll ↔ challan" },
];

const labelFor = (kind: string) => kinds.find((item) => item.value === kind)?.label || kind;

const newIdempotencyKey = () => typeof crypto !== "undefined" && typeof crypto.randomUUID === "function" ? crypto.randomUUID() : `${Date.now()}-${Math.random()}`;

export default function ReconciliationWorkspace({ baseUrl, authFetch, engagementId, role }: ReconciliationWorkspaceProps) {
  const [kind, setKind] = useState<ReconciliationKind>("gst_2b_purchases");
  const [sourceFile, setSourceFile] = useState<File | null>(null);
  const [bookFile, setBookFile] = useState<File | null>(null);
  const [rows, setRows] = useState<Reconciliation[]>([]);
  const [loading, setLoading] = useState(false);
  const [importing, setImporting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [idempotencyKey, setIdempotencyKey] = useState(newIdempotencyKey);
  const canWrite = canWriteAudit(role);

  const load = useCallback(async () => {
    if (engagementId === null) {
      setRows([]);
      return;
    }
    setLoading(true);
    setError(null);
    try {
      setRows(await listReconciliations(baseUrl, authFetch, engagementId));
    } catch (err: unknown) {
      setError(requestErrorMessage(err));
      setRows([]);
    } finally {
      setLoading(false);
    }
  }, [authFetch, baseUrl, engagementId]);

  useEffect(() => { void load(); }, [load]);

  if (engagementId === null) {
    return <section aria-labelledby="reconciliation-empty-title" className="rounded-lg border border-dashed border-slate-700 p-8 text-sm text-slate-400"><h2 id="reconciliation-empty-title" className="m-0 text-lg font-bold text-slate-200">Select an engagement</h2><p className="mt-2 mb-0">Statutory reconciliations are scoped to an engagement.</p></section>;
  }

  const submit = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!canWrite) return;
    if (!sourceFile) {
      setError("Choose a CSV, XLSX, or PDF evidence file first.");
      return;
    }
    setImporting(true);
    setError(null);
    try {
      await importReconciliation(baseUrl, authFetch, engagementId, kind, sourceFile, bookFile, idempotencyKey);
      setSourceFile(null);
      setBookFile(null);
      setIdempotencyKey(newIdempotencyKey());
      event.currentTarget.reset();
      await load();
    } catch (err: unknown) {
      setError(requestErrorMessage(err));
    } finally {
      setImporting(false);
    }
  };

  return <section aria-labelledby="reconciliation-title" className="reconciliation-workspace flex flex-col gap-4">
    <div className="flex flex-wrap items-start justify-between gap-3">
      <div><p className="m-0 text-xs font-bold uppercase tracking-widest text-indigo-300">Phase 5 statutory controls</p><h2 id="reconciliation-title" className="mt-1 text-2xl font-bold text-slate-100">Reconciliation workspace</h2><p className="mt-1 max-w-2xl text-sm text-slate-400">Import validated CSV/XLSX rows and retain PDF evidence without extracting or inventing portal data.</p></div>
      <span className="rounded-full border border-indigo-700 px-3 py-1 text-xs font-bold uppercase tracking-wide text-indigo-300">engagement scoped</span>
    </div>
    {canWrite ? <form onSubmit={submit} className="grid gap-3 rounded-lg border border-slate-700 bg-slate-900/60 p-4 md:grid-cols-2">
      <label className="flex flex-col gap-1 text-sm text-slate-300">Reconciliation kind<select value={kind} onChange={(event) => { if (!isReconciliationKind(event.target.value)) { setError("Unsupported reconciliation kind."); return; } setKind(event.target.value); setIdempotencyKey(newIdempotencyKey()); }} className="min-h-11 rounded-md border border-slate-700 bg-slate-950 px-3 text-slate-100">{kinds.map((item) => <option key={item.value} value={item.value}>{item.label}</option>)}</select></label>
      <label className="flex flex-col gap-1 text-sm text-slate-300">Statutory/payroll source<input className="file-picker min-h-11" type="file" accept=".csv,.xlsx,.pdf" onChange={(event) => { setSourceFile(event.target.files?.[0] || null); setIdempotencyKey(newIdempotencyKey()); }} /></label>
      <label className="flex flex-col gap-1 text-sm text-slate-300">Books/challan source (optional for PDF evidence)<input className="file-picker min-h-11" type="file" accept=".csv,.xlsx,.pdf" onChange={(event) => { setBookFile(event.target.files?.[0] || null); setIdempotencyKey(newIdempotencyKey()); }} /></label>
      <div className="flex items-end"><button type="submit" disabled={importing} className="min-h-11 rounded-md bg-indigo-600 px-4 py-2 text-sm font-bold text-white hover:bg-indigo-500 disabled:cursor-wait disabled:opacity-60">{importing ? "Importing…" : "Import and reconcile"}</button></div>
    </form> : <div role="status" className="rounded-lg border border-slate-700 bg-slate-900/60 p-4 text-sm text-slate-400">This role has read-only access to reconciliation results.</div>}
    {error && <div role="alert" className="rounded-lg border border-rose-800 bg-rose-950/50 p-3 text-sm text-rose-200">{error}<button type="button" className="ml-3 underline" onClick={() => void load()}>Retry</button></div>}
    {loading ? <div role="status" className="rounded-lg border border-slate-700 bg-slate-900/50 p-6 text-sm text-slate-400">Loading reconciliations…</div> : rows.length === 0 ? <div className="rounded-lg border border-dashed border-slate-700 p-6 text-sm text-slate-400">No reconciliation imports for this engagement.</div> : <div className="grid gap-3">{rows.map((row) => <article key={row.id} className="rounded-lg border border-slate-700 bg-slate-900/60 p-4"><div className="flex flex-wrap items-center justify-between gap-2"><h3 className="m-0 text-base font-bold text-slate-100">{labelFor(row.kind)}</h3><span className={`rounded-full border px-2 py-1 text-xs font-bold uppercase ${row.status === "exceptions" ? "border-amber-700 text-amber-300" : "border-emerald-700 text-emerald-300"}`}>{row.status}</span></div><div className="mt-3 grid gap-2 text-sm text-slate-300 sm:grid-cols-3"><span>Source <strong className="text-slate-100">{row.source_total}</strong></span><span>Matched <strong className="text-slate-100">{row.matched_total}</strong></span><span>Exceptions <strong className="text-slate-100">{row.exception_total}</strong></span></div>{row.exceptions.length > 0 && <ul className="mt-3 space-y-1 text-sm text-amber-200">{row.exceptions.map((item) => <li key={item.id}>{item.code}: {item.rule_explanation}</li>)}</ul>}</article>)}</div>}
  </section>;
}
