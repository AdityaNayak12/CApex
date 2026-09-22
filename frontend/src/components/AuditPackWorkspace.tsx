import { useCallback, useEffect, useState } from "react";
import { approveAuditPack, buildAuditPack, exportAuditPack, issueAuditPack, listAuditPacks, lockAuditPack, setAuditPackOpinion, type AuditPackExportKind, type AuthFetch } from "../audit-api";
import type { AuditPack, PlanningRole } from "../types";
import { canApproveFinalPack, canWriteAudit } from "../permissions";
import { requestErrorMessage } from "../utils";

interface AuditPackWorkspaceProps {
  baseUrl: string;
  authFetch: AuthFetch;
  engagementId: number | null;
  role: PlanningRole | null;
}

export default function AuditPackWorkspace({ baseUrl, authFetch, engagementId, role }: AuditPackWorkspaceProps) {
  const [packs, setPacks] = useState<AuditPack[]>([]);
  const [opinion, setOpinion] = useState("");
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [downloading, setDownloading] = useState<AuditPackExportKind | null>(null);
  const [error, setError] = useState<string | null>(null);
  const canWrite = canWriteAudit(role);
  const canPartner = canApproveFinalPack(role);

  const load = useCallback(async () => {
    if (engagementId === null) { setPacks([]); return; }
    setLoading(true); setError(null);
    try { setPacks(await listAuditPacks(baseUrl, authFetch, engagementId)); }
    catch (err: unknown) { setError(requestErrorMessage(err)); }
    finally { setLoading(false); }
  }, [authFetch, baseUrl, engagementId]);

  useEffect(() => { void load(); }, [load]);

  if (engagementId === null) return <section aria-labelledby="audit-pack-empty-title" className="rounded-lg border border-dashed border-slate-700 p-8 text-sm text-slate-400"><h2 id="audit-pack-empty-title" className="m-0 text-lg font-bold text-slate-200">Select an engagement</h2><p className="mt-2 mb-0">Final audit packs are available after choosing an engagement.</p></section>;
  if (loading) return <div role="status" className="rounded-lg border border-slate-700 bg-slate-900/50 p-8 text-sm text-slate-400">Loading audit packs…</div>;

  const pack = packs[0];
  const write = async (action: () => Promise<AuditPack>) => {
    if (!canWrite && !canPartner) return;
    setBusy(true); setError(null);
    try { const updated = await action(); setPacks((current) => [updated, ...current.filter((item) => item.id !== updated.id)]); }
    catch (err: unknown) { setError(requestErrorMessage(err)); }
    finally { setBusy(false); }
  };
  const build = () => void (canWrite && write(async () => {
    const created = await buildAuditPack(baseUrl, authFetch, engagementId);
    return created;
  }));
  const download = async (kind: AuditPackExportKind) => {
    if (!canWrite || !pack) return;
    setDownloading(kind); setError(null);
    try {
      const blob = await exportAuditPack(baseUrl, authFetch, engagementId, pack.id, kind);
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = `audit-pack-${pack.id}.${kind}`;
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      URL.revokeObjectURL(url);
    } catch (err: unknown) {
      setError(requestErrorMessage(err));
    } finally {
      setDownloading(null);
    }
  };

  return <section aria-labelledby="audit-pack-title" className="flex flex-col gap-4">
    <div className="flex flex-wrap items-start justify-between gap-3"><div><p className="m-0 text-xs font-bold uppercase tracking-widest text-indigo-300">Phase 8 final audit pack</p><h2 id="audit-pack-title" className="mt-1 text-2xl font-bold text-slate-100">Partner-controlled issuance</h2><p className="mt-1 text-sm text-slate-400">The pack reports missing and unresolved inputs; it never infers an audit opinion.</p></div>{canWrite ? <button type="button" onClick={build} disabled={busy} className="min-h-10 rounded-md bg-indigo-600 px-3 text-sm font-bold text-white disabled:opacity-60">{busy ? "Building…" : "Build new version"}</button> : <span className="text-sm text-slate-400">Read-only for this role</span>}</div>
    {error && <div role="alert" className="rounded-md border border-rose-800 bg-rose-950/40 p-3 text-sm text-rose-200">{error}<button type="button" className="ml-3 underline" onClick={() => void load()}>Retry</button></div>}
    {!pack ? <div className="rounded-lg border border-dashed border-slate-700 p-8 text-sm text-slate-500">No audit pack has been built yet.</div> : <article className="rounded-lg border border-slate-700 bg-slate-950/30 p-4">
      <div className="flex flex-wrap items-start justify-between gap-3"><div><h3 className="m-0 text-lg font-bold text-slate-100">Version {pack.version}</h3><p className="mt-1 mb-0 text-sm text-slate-400">Status: {pack.status} · Completeness: {pack.completeness_status}</p></div><span className="font-mono text-xs text-slate-500">{pack.manifest_sha256.slice(0, 16)}…</span></div>
      {pack.missing_inputs.length > 0 && <div className="mt-3 rounded-md border border-amber-800 bg-amber-950/30 p-3 text-sm text-amber-200"><p className="m-0 font-bold">Missing inputs</p><ul className="mt-1 mb-0 list-disc pl-5">{pack.missing_inputs.map((item) => <li key={item}>{item}</li>)}</ul></div>}
      {pack.blocking_reasons.length > 0 && <div className="mt-3 rounded-md border border-rose-800 bg-rose-950/30 p-3 text-sm text-rose-200"><p className="m-0 font-bold">Blocking reasons</p><ul className="mt-1 mb-0 list-disc pl-5">{pack.blocking_reasons.map((item) => <li key={item}>{item}</li>)}</ul></div>}
      {canWrite && <div className="mt-4 rounded-md border border-slate-800 bg-slate-900/50 p-3" aria-label="Download audit pack exports"><p className="m-0 text-xs font-bold uppercase tracking-widest text-slate-400">Download immutable snapshot</p><div className="mt-2 flex flex-wrap gap-2">{(["pdf", "xlsx", "zip"] as const).map((kind) => <button key={kind} type="button" onClick={() => void download(kind)} disabled={busy || downloading !== null} aria-label={`Download ${kind.toUpperCase()} audit pack`} className="min-h-10 rounded-md border border-slate-700 px-3 text-sm font-bold text-slate-200 disabled:opacity-60">{downloading === kind ? "Preparing…" : kind.toUpperCase()}</button>)}</div></div>}
      <div className="mt-4 flex flex-wrap items-end gap-2">{canPartner && <label className="flex min-w-[16rem] flex-1 flex-col gap-1 text-xs font-bold text-slate-400">Partner-authored opinion<input aria-label="Partner-authored opinion" value={opinion} onChange={(event) => setOpinion(event.target.value)} placeholder="e.g. qualified" className="min-h-10 rounded-md border border-slate-700 bg-slate-950 px-2 text-sm font-normal text-slate-100" /></label>}{canPartner && pack.status === "draft" && <button type="button" disabled={busy || !opinion.trim()} onClick={() => void write(() => setAuditPackOpinion(baseUrl, authFetch, engagementId, pack.id, { opinion_type: opinion }))} className="min-h-10 rounded-md border border-slate-700 px-3 text-sm font-bold text-slate-300 disabled:opacity-60">Save opinion</button>}{canPartner && pack.completeness_status === "complete" && pack.status === "draft" && <button type="button" disabled={busy} onClick={() => void write(() => approveAuditPack(baseUrl, authFetch, engagementId, pack.id))} className="min-h-10 rounded-md bg-indigo-600 px-3 text-sm font-bold text-white disabled:opacity-60">Approve</button>}{canPartner && pack.status === "approved" && <button type="button" disabled={busy} onClick={() => void write(() => issueAuditPack(baseUrl, authFetch, engagementId, pack.id))} className="min-h-10 rounded-md bg-emerald-700 px-3 text-sm font-bold text-white disabled:opacity-60">Issue</button>}{canPartner && pack.status === "issued" && <button type="button" disabled={busy} onClick={() => void write(() => lockAuditPack(baseUrl, authFetch, engagementId, pack.id))} className="min-h-10 rounded-md border border-rose-700 px-3 text-sm font-bold text-rose-200 disabled:opacity-60">Lock</button>}</div>
      <p className="mt-3 mb-0 text-xs text-slate-500">Evidence index: {pack.evidence_index.length} versioned items · Opinion: {pack.opinion_type || "not authored"}</p>
    </article>}
  </section>;
}
