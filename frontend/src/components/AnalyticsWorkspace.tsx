import { useCallback, useEffect, useState } from "react";
import { getAnalytics, type AuthFetch } from "../audit-api";
import type { AnalyticsReport, AnalyticsRow } from "../types";
import { requestErrorMessage } from "../utils";

interface AnalyticsWorkspaceProps {
  baseUrl: string;
  authFetch: AuthFetch;
  engagementId: number | null;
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

export default function AnalyticsWorkspace({ baseUrl, authFetch, engagementId }: AnalyticsWorkspaceProps) {
  const [report, setReport] = useState<AnalyticsReport | null>(null);
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (engagementId === null) {
      setReport(null);
      return;
    }
    setIsLoading(true);
    setError(null);
    try {
      setReport(await getAnalytics(baseUrl, authFetch, engagementId));
    } catch (err: unknown) {
      setError(requestErrorMessage(err));
      setReport(null);
    } finally {
      setIsLoading(false);
    }
  }, [authFetch, baseUrl, engagementId]);

  useEffect(() => { void load(); }, [load]);

  if (engagementId === null) {
    return <section aria-labelledby="analytics-empty-title" className="rounded-lg border border-dashed border-slate-700 p-8 text-sm text-slate-400"><h2 id="analytics-empty-title" className="m-0 text-lg font-bold text-slate-200">Select an engagement</h2><p className="mt-2 mb-0">Analytics are available after choosing an engagement.</p></section>;
  }
  if (isLoading) return <div role="status" aria-live="polite" className="rounded-lg border border-slate-700 bg-slate-900/50 p-8 text-sm text-slate-400">Loading accounting analytics…</div>;
  if (error) return <div role="alert" className="rounded-lg border border-rose-800 bg-rose-950/50 p-4 text-sm text-rose-200"><p className="m-0 font-bold">Analytics could not be loaded</p><p className="mt-1 mb-3">{error}</p><button type="button" onClick={() => void load()} className="min-h-11 rounded-md bg-rose-800 px-3 font-bold text-white hover:bg-rose-700">Retry</button></div>;
  if (!report) return null;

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
