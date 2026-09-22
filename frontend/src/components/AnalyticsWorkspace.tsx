import { useCallback, useEffect, useState } from "react";
import { createAccountMapping, getAnalytics, listAccountMappings, updateAccountMapping, type AuthFetch } from "../audit-api";
import type { AccountMapping, AnalyticsReport, AnalyticsRow, PlanningRole } from "../types";
import { canWriteAudit } from "../permissions";
import { requestErrorMessage } from "../utils";

interface AnalyticsWorkspaceProps {
  baseUrl: string;
  authFetch: AuthFetch;
  engagementId: number | null;
  role: PlanningRole | null;
}

const money = (value: unknown) => {
  if (value === null || value === undefined || value === "") return "—";
  return String(value);
};

function LeadSchedule({ title, rows }: { title: string; rows: AnalyticsRow[] }) {
  return (
    <section aria-labelledby={`${title}-title`} className="rounded-lg border border-slate-700 bg-slate-900/60 p-4">
      <h3 id={`${title}-title`} className="m-0 text-base font-bold text-slate-100">{title}</h3>
      {rows.length === 0 ? (
        <p className="mt-3 mb-0 text-sm text-slate-500">No mapped balances are available.</p>
      ) : (
        <div className="mt-3 overflow-x-auto">
          <table className="w-full min-w-[32rem] text-left text-sm">
            <thead className="text-xs uppercase tracking-wide text-slate-500">
              <tr>
                <th className="px-2 py-2">Line item</th>
                <th className="px-2 py-2 text-right">Opening</th>
                <th className="px-2 py-2 text-right">Movement</th>
                <th className="px-2 py-2 text-right">Closing</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row, index) => (
                <tr key={`${String(row.line_item)}-${index}`} className="border-t border-slate-800">
                  <td className="px-2 py-2 text-slate-200">{String(row.line_item || "Unmapped")}</td>
                  <td className="px-2 py-2 text-right text-slate-300">{money(row.opening_balance)}</td>
                  <td className="px-2 py-2 text-right text-slate-300">{money(row.period_movement)}</td>
                  <td className="px-2 py-2 text-right font-bold text-slate-100">{money(row.closing_balance)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

export default function AnalyticsWorkspace({ baseUrl, authFetch, engagementId, role }: AnalyticsWorkspaceProps) {
  const [report, setReport] = useState<AnalyticsReport | null>(null);
  const [mappings, setMappings] = useState<AccountMapping[]>([]);
  const [isLoading, setIsLoading] = useState(false);
  const [mappingLoading, setMappingLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [mappingError, setMappingError] = useState<string | null>(null);
  const [editingMappingId, setEditingMappingId] = useState<number | null>(null);
  const [creatingAccountId, setCreatingAccountId] = useState<number | null>(null);
  const [draftLineItem, setDraftLineItem] = useState("");
  const [draftStatement, setDraftStatement] = useState<"balance_sheet" | "profit_loss">("balance_sheet");
  const [savingMappingId, setSavingMappingId] = useState<number | null>(null);
  const canWrite = canWriteAudit(role);

  const load = useCallback(async () => {
    if (engagementId === null) {
      setReport(null);
      setMappings([]);
      return;
    }
    setIsLoading(true);
    setMappingLoading(true);
    setError(null);
    setMappingError(null);
    try {
      setReport(await getAnalytics(baseUrl, authFetch, engagementId));
    } catch (err: unknown) {
      setError(requestErrorMessage(err));
      setReport(null);
    } finally {
      setIsLoading(false);
    }
    try {
      setMappings(await listAccountMappings(baseUrl, authFetch, engagementId));
    } catch (err: unknown) {
      setMappingError(requestErrorMessage(err));
      setMappings([]);
    } finally {
      setMappingLoading(false);
    }
  }, [authFetch, baseUrl, engagementId]);

  useEffect(() => { void load(); }, [load]);

  if (engagementId === null) {
    return <section aria-labelledby="analytics-empty-title" className="rounded-lg border border-dashed border-slate-700 p-8 text-sm text-slate-400"><h2 id="analytics-empty-title" className="m-0 text-lg font-bold text-slate-200">Select an engagement</h2><p className="mt-2 mb-0">Analytics are available after choosing an engagement.</p></section>;
  }
  if (isLoading) return <div role="status" aria-live="polite" className="rounded-lg border border-slate-700 bg-slate-900/50 p-8 text-sm text-slate-400">Loading accounting analytics…</div>;
  if (error) return <div role="alert" className="rounded-lg border border-rose-800 bg-rose-950/50 p-4 text-sm text-rose-200"><p className="m-0 font-bold">Analytics could not be loaded</p><p className="mt-1 mb-3">{error}</p><button type="button" onClick={() => void load()} className="min-h-11 rounded-md bg-rose-800 px-3 font-bold text-white hover:bg-rose-700">Retry</button></div>;
  if (!report) return null;

  const saveNewMapping = async (accountId: number) => {
    if (!canWrite) return;
    if (!draftLineItem.trim()) {
      setMappingError("Enter a Schedule III line item before saving.");
      return;
    }
    setSavingMappingId(accountId);
    setMappingError(null);
    try {
      const created = await createAccountMapping(baseUrl, authFetch, engagementId, {
        ledger_account_id: accountId,
        statement_section: draftStatement,
        line_item: draftLineItem.trim(),
        review_state: "PENDING",
      });
      setMappings((current) => [...current, created]);
      setCreatingAccountId(null);
      setDraftLineItem("");
    } catch (err: unknown) {
      setMappingError(requestErrorMessage(err));
    } finally {
      setSavingMappingId(null);
    }
  };

  const updateReviewState = async (mapping: AccountMapping, reviewState: string) => {
    if (!canWrite) return;
    setSavingMappingId(mapping.id);
    setMappingError(null);
    try {
      const updated = await updateAccountMapping(baseUrl, authFetch, engagementId, mapping.id, { review_state: reviewState });
      setMappings((current) => current.map((row) => row.id === updated.id ? updated : row));
    } catch (err: unknown) {
      setMappingError(requestErrorMessage(err));
    } finally {
      setSavingMappingId(null);
    }
  };

  const saveEditedMapping = async (mapping: AccountMapping, lineItem: string, statement: "balance_sheet" | "profit_loss") => {
    if (!canWrite) return;
    if (!lineItem.trim()) {
      setMappingError("Enter a Schedule III line item before saving.");
      return;
    }
    setSavingMappingId(mapping.id);
    setMappingError(null);
    try {
      const updated = await updateAccountMapping(baseUrl, authFetch, engagementId, mapping.id, { line_item: lineItem.trim(), statement_section: statement });
      setMappings((current) => current.map((row) => row.id === updated.id ? updated : row));
      setEditingMappingId(null);
    } catch (err: unknown) {
      setMappingError(requestErrorMessage(err));
    } finally {
      setSavingMappingId(null);
    }
  };

  return (
    <section aria-labelledby="analytics-title" className="analytics-workspace flex flex-col gap-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <p className="m-0 text-xs font-bold uppercase tracking-widest text-indigo-300">Phase 4 accounting analytics</p>
          <h2 id="analytics-title" className="mt-1 text-2xl font-bold text-slate-100">Schedule III workpaper</h2>
          <p className="mt-1 max-w-2xl text-sm text-slate-400">Canonical balances, reviewed mappings, and source-backed analytics for the selected engagement.</p>
        </div>
        <span className={`rounded-full border px-3 py-1 text-xs font-bold uppercase tracking-wide ${report.status === "ready" ? "border-emerald-700 text-emerald-300" : "border-amber-700 text-amber-300"}`}>{report.status}</span>
      </div>

      {(report.missing_inputs.length > 0 || report.mapping_exceptions.length > 0) && (
        <div role="status" className="rounded-lg border border-amber-800 bg-amber-950/30 p-4 text-sm text-amber-200">
          <p className="m-0 font-bold">Review inputs before relying on this workpaper</p>
          <p className="mt-1 mb-0">{report.mapping_exceptions.length} mapping exception(s); {report.missing_inputs.length} missing input(s). Unsupported schedules stay visible below.</p>
        </div>
      )}

      <div className="grid gap-4 xl:grid-cols-2">
        <LeadSchedule title="Balance sheet" rows={report.balance_sheet} />
        <LeadSchedule title="Profit and loss" rows={report.profit_and_loss} />
      </div>

      <section aria-labelledby="mapping-review-title" className="rounded-lg border border-slate-700 bg-slate-900/60 p-4">
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div>
            <h3 id="mapping-review-title" className="m-0 text-base font-bold text-slate-100">Account mapping review</h3>
            <p className="mt-1 mb-0 text-sm text-slate-400">Only approved mappings classify balances into Schedule III lead schedules.</p>
          </div>
          {mappingLoading && <span role="status" className="text-xs text-slate-500">Loading mappings…</span>}
        </div>
        {mappingError && <div role="alert" className="mt-3 rounded-md border border-rose-800 bg-rose-950/40 p-3 text-sm text-rose-200">{mappingError}</div>}
        {!mappingLoading && mappings.length === 0 && report.mapping_exceptions.length === 0 && <p className="mt-3 mb-0 text-sm text-slate-500">No account mapping rows are available.</p>}
        {mappings.length > 0 && <div className="mt-3 overflow-x-auto">
          <table className="w-full min-w-[42rem] text-left text-sm">
            <thead className="text-xs uppercase tracking-wide text-slate-500"><tr><th className="px-2 py-2">Account</th><th className="px-2 py-2">Statement</th><th className="px-2 py-2">Line item</th><th className="px-2 py-2">Review</th><th className="px-2 py-2">Actions</th></tr></thead>
            <tbody>
              {mappings.map((mapping) => <MappingRow key={mapping.id} mapping={mapping} canWrite={canWrite} editing={editingMappingId === mapping.id} saving={savingMappingId === mapping.id} onEdit={() => setEditingMappingId(mapping.id)} onCancel={() => setEditingMappingId(null)} onSave={saveEditedMapping} onReview={updateReviewState} />)}
            </tbody>
          </table>
        </div>}
        {report.mapping_exceptions.length > 0 && <div className="mt-4 space-y-2">
          <h4 className="m-0 text-sm font-bold text-amber-200">Unmapped accounts</h4>
          {report.mapping_exceptions.map((row, index) => {
            const accountId = Number(row.account_id ?? row.ledger_account_id);
            const open = creatingAccountId === accountId;
            return <div key={`${String(row.account_id)}-${index}`} className="rounded-md border border-amber-900/60 bg-amber-950/20 p-3 text-sm text-amber-100">
              <div className="flex flex-wrap items-center justify-between gap-2"><span>{String(row.account_name || row.account_id || "Unmapped account")}</span>{canWrite ? <button type="button" className="min-h-10 rounded-md border border-amber-700 px-3 text-xs font-bold hover:bg-amber-900/50" onClick={() => { setCreatingAccountId(open ? null : accountId); setDraftLineItem(""); }}>Create mapping</button> : <span className="text-xs text-amber-300">Read-only for this role</span>}</div>
              {open && canWrite && <form className="mt-3 grid gap-2 sm:grid-cols-[10rem_1fr_auto]" onSubmit={(event) => { event.preventDefault(); void saveNewMapping(accountId); }}>
                <label className="flex flex-col gap-1 text-xs text-amber-200">Statement<select aria-label="New mapping statement" value={draftStatement} onChange={(event) => setDraftStatement(event.target.value as "balance_sheet" | "profit_loss")} className="min-h-10 rounded-md border border-amber-800 bg-slate-950 px-2 text-sm text-slate-100"><option value="balance_sheet">Balance sheet</option><option value="profit_loss">Profit and loss</option></select></label>
                <label className="flex flex-col gap-1 text-xs text-amber-200">Schedule III line item<input aria-label="New mapping line item" value={draftLineItem} onChange={(event) => setDraftLineItem(event.target.value)} className="min-h-10 rounded-md border border-amber-800 bg-slate-950 px-2 text-sm text-slate-100" /></label>
                <button type="submit" disabled={savingMappingId === accountId} className="min-h-10 self-end rounded-md bg-amber-700 px-3 text-xs font-bold text-white hover:bg-amber-600 disabled:opacity-60">{savingMappingId === accountId ? "Saving…" : "Save pending"}</button>
              </form>}
            </div>;
          })}
        </div>}
      </section>

      <section aria-labelledby="analytics-unsupported-title" className="rounded-lg border border-slate-700 bg-slate-900/60 p-4">
        <h3 id="analytics-unsupported-title" className="m-0 text-base font-bold text-slate-100">Source coverage</h3>
        <div className="mt-3 grid gap-2 text-sm text-slate-300 sm:grid-cols-2 lg:grid-cols-3">
          {(["receivables_ageing", "payables_ageing", "fixed_assets", "bank_reconciliation", "related_party", "loans_advances", "contingent_liabilities"] as const).map((key) => {
            const item = report[key];
            return <div key={key} className="rounded-md border border-slate-800 bg-slate-950/40 p-3"><span className="block font-bold capitalize text-slate-200">{key.replaceAll("_", " ")}</span><span className="mt-1 block text-xs uppercase tracking-wide text-slate-500">{String(item.status || "unsupported")}</span></div>;
          })}
        </div>
      </section>
    </section>
  );
}

function MappingRow({ mapping, canWrite, editing, saving, onEdit, onCancel, onSave, onReview }: {
  mapping: AccountMapping;
  canWrite: boolean;
  editing: boolean;
  saving: boolean;
  onEdit: () => void;
  onCancel: () => void;
  onSave: (mapping: AccountMapping, lineItem: string, statement: "balance_sheet" | "profit_loss") => Promise<void>;
  onReview: (mapping: AccountMapping, reviewState: string) => Promise<void>;
}) {
  const [lineItem, setLineItem] = useState(mapping.line_item || "");
  const [statement, setStatement] = useState<"balance_sheet" | "profit_loss">(mapping.statement_section || "balance_sheet");
  const isGlobal = mapping.engagement_id === null;
  useEffect(() => { setLineItem(mapping.line_item || ""); setStatement(mapping.statement_section || "balance_sheet"); }, [mapping.line_item, mapping.statement_section]);
  return <tr className="border-t border-slate-800 align-top">
    <td className="px-2 py-2 text-slate-200">{mapping.ledger_account_id}</td>
    <td className="px-2 py-2 text-slate-300">{editing && canWrite ? <select aria-label={`Statement for mapping ${mapping.id}`} value={statement} onChange={(event) => setStatement(event.target.value as "balance_sheet" | "profit_loss")} className="min-h-9 rounded border border-slate-700 bg-slate-950 px-2"><option value="balance_sheet">Balance sheet</option><option value="profit_loss">Profit and loss</option></select> : mapping.statement_section || "—"}</td>
    <td className="px-2 py-2 text-slate-300">{editing && canWrite ? <input aria-label={`Line item for mapping ${mapping.id}`} value={lineItem} onChange={(event) => setLineItem(event.target.value)} className="min-h-9 rounded border border-slate-700 bg-slate-950 px-2" /> : mapping.line_item || "—"}</td>
    <td className="px-2 py-2"><span className="rounded-full border border-slate-700 px-2 py-1 text-xs uppercase text-slate-300">{mapping.review_state}</span></td>
    <td className="px-2 py-2"><div className="flex flex-wrap gap-2">{isGlobal || !canWrite ? <span className="text-xs text-slate-500">{isGlobal ? "Global · read-only" : "Read-only for this role"}</span> : editing ? <><button type="button" disabled={saving} onClick={() => void onSave(mapping, lineItem, statement)} className="min-h-9 rounded bg-indigo-700 px-2 text-xs font-bold text-white disabled:opacity-60">Save</button><button type="button" onClick={onCancel} className="min-h-9 rounded border border-slate-700 px-2 text-xs">Cancel</button></> : <button type="button" onClick={onEdit} className="min-h-9 rounded border border-slate-700 px-2 text-xs">Edit</button>}{!isGlobal && canWrite && mapping.review_state.toUpperCase() !== "APPROVED" && <button type="button" disabled={saving} onClick={() => void onReview(mapping, "APPROVED")} className="min-h-9 rounded bg-emerald-800 px-2 text-xs font-bold text-white disabled:opacity-60">Approve</button>}{!isGlobal && canWrite && mapping.review_state.toUpperCase() !== "REJECTED" && <button type="button" disabled={saving} onClick={() => void onReview(mapping, "REJECTED")} className="min-h-9 rounded bg-rose-900 px-2 text-xs font-bold text-white disabled:opacity-60">Reject</button>}</div></td>
  </tr>;
}
