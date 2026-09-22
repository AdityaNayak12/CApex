import { useState } from "react";
import { approveEngagement, lockEngagement, type AuthFetch } from "../audit-api";
import type { PlanningRole } from "../types";
import { requestErrorMessage } from "../utils";

interface PartnerApprovalProps {
  baseUrl: string;
  authFetch: AuthFetch;
  engagementId: number | null;
  role: PlanningRole | null;
}

export default function PartnerApproval({ baseUrl, authFetch, engagementId, role }: PartnerApprovalProps) {
  const [status, setStatus] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const canApprove = role === "partner" || role === "admin";

  const approve = async () => {
    if (engagementId === null || !canApprove) return;
    setBusy(true); setError(null);
    try { setStatus((await approveEngagement(baseUrl, authFetch, engagementId)).status); }
    catch (err: unknown) { setError(requestErrorMessage(err)); }
    finally { setBusy(false); }
  };

  const lock = async () => {
    if (engagementId === null || !canApprove) return;
    setBusy(true); setError(null);
    try { setStatus((await lockEngagement(baseUrl, authFetch, engagementId)).status); }
    catch (err: unknown) { setError(requestErrorMessage(err)); }
    finally { setBusy(false); }
  };

  if (engagementId === null) return null;
  return <section aria-labelledby="partner-approval-title" className="flex flex-col gap-3"><div><p className="m-0 text-xs font-bold uppercase tracking-widest text-indigo-300">Partner sign-off</p><h2 id="partner-approval-title" className="mt-1 text-xl font-bold text-slate-100">Approval and lock</h2><p className="mt-1 text-sm text-slate-400">Partners and administrators can approve and lock the audit file.</p></div>{error && <div role="alert" className="rounded-md border border-rose-800 bg-rose-950/40 p-3 text-sm text-rose-200">{error}</div>}<div className="flex flex-wrap items-center gap-2"><button type="button" onClick={() => void approve()} disabled={busy || !canApprove} className="min-h-10 rounded-md bg-indigo-600 px-3 text-sm font-bold text-white disabled:cursor-not-allowed disabled:opacity-50">{busy ? "Saving…" : "Approve engagement"}</button><button type="button" onClick={() => void lock()} disabled={busy || !canApprove} className="min-h-10 rounded-md border border-rose-700 px-3 text-sm font-bold text-rose-200 disabled:cursor-not-allowed disabled:opacity-50">Lock audit file</button>{status && <span role="status" className="text-sm text-slate-300">Status: {status}</span>}</div></section>;
}
