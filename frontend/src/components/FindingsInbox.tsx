import { useCallback, useEffect, useState } from "react";
import { listFindings, updateFinding, type AuthFetch } from "../audit-api";
import type { Finding, PlanningRole } from "../types";
import { canWriteAudit } from "../permissions";
import { requestErrorMessage } from "../utils";

interface FindingsInboxProps {
  baseUrl: string;
  authFetch: AuthFetch;
  engagementId: number | null;
  role: PlanningRole | null;
}

const states = ["open", "assigned", "investigating", "client_query", "resolved", "accepted_risk", "false_positive"];

export default function FindingsInbox({ baseUrl, authFetch, engagementId, role }: FindingsInboxProps) {
  const [findings, setFindings] = useState<Finding[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const canWrite = canWriteAudit(role);

  const refresh = useCallback(async () => {
    if (engagementId === null) return;
    try {
      setLoading(true);
      setError(null);
      setFindings(await listFindings(baseUrl, authFetch, engagementId));
    } catch (err: unknown) {
      setError(requestErrorMessage(err));
    } finally {
      setLoading(false);
    }
  }, [authFetch, baseUrl, engagementId]);

  useEffect(() => { void refresh(); }, [refresh]);

  const changeState = async (finding: Finding, state: string) => {
    if (engagementId === null || !canWrite) return;
    try {
      const updated = await updateFinding(baseUrl, authFetch, engagementId, finding.id, { status: state, auditor_notes: finding.auditor_notes });
      setFindings((current) => current.map((item) => item.id === updated.id ? updated : item));
    } catch (err: unknown) {
      setError(requestErrorMessage(err));
    }
  };

  if (engagementId === null) return null;
  return (
    <section aria-labelledby="findings-inbox-title" className="flex flex-col gap-4">
      <div>
        <p className="m-0 text-xs font-bold uppercase tracking-widest text-indigo-300">Phase 3 scrutiny</p>
        <h2 id="findings-inbox-title" className="mt-1 text-2xl font-bold text-slate-100">Findings inbox</h2>
        <p className="mt-1 text-sm text-slate-400">Deterministic forensic signals linked to canonical journal and evidence rows.</p>
      </div>
      {error && <div role="alert" className="rounded-lg border border-rose-800 bg-rose-950/50 p-3 text-sm text-rose-200">{error}</div>}
      {loading ? <div role="status" aria-live="polite" className="rounded-lg border border-slate-700 bg-slate-900/50 p-6 text-sm text-slate-400">Loading findings…</div> : findings.length === 0 ? <div className="rounded-lg border border-dashed border-slate-700 bg-slate-900/40 p-6 text-sm text-slate-400">No findings for this engagement.</div> : (
        <ul className="m-0 grid list-none gap-3 p-0">
          {findings.map((finding) => (
            <li key={finding.id} className="rounded-lg border border-slate-700 bg-slate-900/60 p-4">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div>
                  <p className="m-0 text-xs font-bold uppercase tracking-wide text-indigo-300">{finding.rule_id || finding.rule_name}</p>
                  <h3 className="mt-1 text-sm font-bold text-slate-100">{finding.explanation || finding.message}</h3>
                </div>
                <span className="rounded-full border border-slate-600 px-2 py-1 text-xs font-bold uppercase text-slate-300">{finding.severity}</span>
              </div>
              {finding.suggested_action && <p className="mt-3 mb-0 text-xs text-slate-400">Next: {finding.suggested_action}</p>}
              <p className="mt-2 mb-0 text-xs text-slate-500">
                {finding.evidence_refs?.length ? `${finding.evidence_refs.length} evidence link${finding.evidence_refs.length === 1 ? "" : "s"}` : "No evidence linked"}
              </p>
              {canWrite ? <label className="mt-3 flex items-center gap-2 text-xs text-slate-400">State
                <select value={finding.status} onChange={(event) => void changeState(finding, event.target.value)} className="min-h-10 rounded-md border border-slate-700 bg-slate-950 px-2 text-slate-100">
                  {states.map((state) => <option key={state} value={state}>{state.replace("_", " ")}</option>)}
                </select>
              </label> : <p className="mt-3 mb-0 text-xs text-slate-500">Read-only for this role · State: {finding.status}</p>}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
