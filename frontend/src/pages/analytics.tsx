import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { FormEvent } from "react";
import { Link } from "wouter";
import { Shell } from "../components/shell";
import { useSession } from "../components/session";
import { useToast } from "../components/toast";
import { Card, Chip, Empty, FlowRail, PageHeader, Pill, Progress, Stat, Th, Td } from "../components/ui/bits";
import { createAccountMapping, getAnalytics, listAccountMappings, updateAccountMapping } from "../audit-api";
import { canWriteAudit } from "../permissions";
import { BASE_URL, requestErrorMessage } from "../utils";
import {
  ageingView,
  analyticsStats,
  asAtLabel,
  deltaPct,
  mappingExceptionRows,
  monthlyTrendRows,
  movementVsPriorYear,
  profitLossRows,
  rollforwardRows,
  scheduleIII,
  varianceItems,
} from "../lib/live/analytics";
import type { ScheduleRow } from "../lib/live/analytics";
import type { AccountMapping, AnalyticsReport } from "../types";
import { crore, inr, monthlyTrend } from "../lib/mock";
import { cn } from "@/lib/utils";
import { ArrowRight, Download, Info } from "lucide-react";

const tabs = ["Schedule III", "Ageing", "Trends", "Ratios"] as const;
type Statement = "balance_sheet" | "profit_loss";

const inputCls = "w-full rounded-md border bg-elevated px-2 py-1.5 text-[12px] outline-none placeholder:text-muted-foreground focus:ring-2 focus:ring-teal/50";
const btnCls = "flex items-center justify-center gap-1.5 rounded-md border px-2 py-0.5 text-[11px] hover:bg-elevated disabled:opacity-50";

const money = (n: number | null) => (n === null ? "—" : Math.abs(n) >= 10000000 ? crore(n) : inr(n));
const fyShort = (fy: number | null) => (fy === null ? "" : ` FY${String(fy).slice(-2)}`);

export default function AnalyticsPage() {
  const { authFetch, user, activeEngagement, loading: sessionLoading } = useSession();
  const { toast } = useToast();
  const engagementId = activeEngagement?.id ?? null;
  const engagementRef = useRef(engagementId);
  engagementRef.current = engagementId;
  const canWrite = canWriteAudit(user?.role ?? null);

  const [tab, setTab] = useState<(typeof tabs)[number]>("Schedule III");
  const [report, setReport] = useState<AnalyticsReport | null>(null);
  const [mappings, setMappings] = useState<AccountMapping[]>([]);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState<number | null>(null);
  const [creating, setCreating] = useState<number | null>(null);
  const [editing, setEditing] = useState<number | null>(null);
  const [draftLine, setDraftLine] = useState("");
  const [draftStatement, setDraftStatement] = useState<Statement>("balance_sheet");
  const requestSequence = useRef(0);

  const load = useCallback(async () => {
    const requestId = ++requestSequence.current;
    if (engagementId === null) {
      setReport(null);
      setMappings([]);
      setLoading(false);
      return;
    }
    setLoading(true);
    const [analytics, maps] = await Promise.allSettled([getAnalytics(BASE_URL, authFetch, engagementId), listAccountMappings(BASE_URL, authFetch, engagementId)]);
    if (requestId !== requestSequence.current) return;
    if (analytics.status === "fulfilled") setReport(analytics.value);
    else {
      setReport(null);
      toast("Could not load analytics", requestErrorMessage(analytics.reason), "info");
    }
    if (maps.status === "fulfilled") setMappings(maps.value);
    else {
      setMappings([]);
      toast("Could not load account mappings", requestErrorMessage(maps.reason), "info");
    }
    setLoading(false);
  }, [authFetch, engagementId, toast]);

  useEffect(() => {
    setCreating(null);
    setEditing(null);
    void load();
  }, [load]);

  const view = useMemo(() => {
    if (!report) return null;
    return {
      schedule: scheduleIII(report),
      pl: profitLossRows(report),
      roll: rollforwardRows(report),
      stats: analyticsStats(report),
      receivables: ageingView(report.receivables_ageing),
      payables: ageingView(report.payables_ageing),
      movement: movementVsPriorYear(report),
      monthly: monthlyTrendRows(report),
      variance: varianceItems(report),
      exceptions: mappingExceptionRows(report),
    };
  }, [report]);

  const accountNames = useMemo(() => {
    const map = new Map<string, string>();
    for (const r of report?.rollforward ?? []) if (r.account_id !== undefined && r.account_name) map.set(String(r.account_id), String(r.account_name));
    return map;
  }, [report]);

  // Shared write wrapper for mapping changes: saving flag, error toast, reload analytics so lead schedules follow.
  const run = async (key: number, action: () => Promise<unknown>, done: string): Promise<boolean> => {
    if (engagementId === null || !canWrite) return false;
    const engagementAtStart = engagementId;
    setSaving(key);
    try {
      await action();
      toast(done);
      if (engagementRef.current === engagementAtStart) await load();
      return true;
    } catch (err: unknown) {
      toast("Mapping update failed", requestErrorMessage(err), "info");
      return false;
    } finally {
      setSaving(null);
    }
  };

  const saveNew = async (e: FormEvent, accountId: number) => {
    e.preventDefault();
    if (engagementId === null) return;
    if (!draftLine.trim()) {
      toast("Line item required", "Enter a Schedule III line item before saving.", "info");
      return;
    }
    const ok = await run(accountId, () => createAccountMapping(BASE_URL, authFetch, engagementId, { ledger_account_id: accountId, statement_section: draftStatement, line_item: draftLine.trim(), review_state: "PENDING" }), "Mapping saved as pending");
    if (ok) {
      setCreating(null);
      setDraftLine("");
    }
  };

  const setReview = (m: AccountMapping, state: string) => {
    if (engagementId === null) return;
    void run(m.id, () => updateAccountMapping(BASE_URL, authFetch, engagementId, m.id, { review_state: state }), `Mapping ${state.toLowerCase()}`);
  };

  const saveEdit = async (m: AccountMapping, lineItem: string, statement: Statement) => {
    if (engagementId === null) return;
    if (!lineItem.trim()) {
      toast("Line item required", "Enter a Schedule III line item before saving.", "info");
      return;
    }
    const ok = await run(m.id, () => updateAccountMapping(BASE_URL, authFetch, engagementId, m.id, { line_item: lineItem.trim(), statement_section: statement }), "Mapping updated");
    if (ok) setEditing(null);
  };

  if (!activeEngagement) {
    return (
      <Shell>
        <FlowRail active="analytics" />
        <PageHeader eyebrow="Step 8 of the flow" title="Analytics" />
        {sessionLoading ? (
          <div className="text-sm text-muted-foreground">Loading engagement…</div>
        ) : (
          <>
            <Empty text="No engagement yet. Create one in Setup to see its analytics." />
            <Link to="/setup" className="mt-3 inline-block text-[12px] text-teal hover:underline">
              Go to setup →
            </Link>
          </>
        )}
      </Shell>
    );
  }

  const asAt = asAtLabel(activeEngagement.period_end);
  const asAtPy = asAtLabel(activeEngagement.period_end, 1);
  const stats = view?.stats;
  const sched = view?.schedule;
  const pending = loading && !report;

  return (
    <Shell>
      <FlowRail active="analytics" />
      <PageHeader
        eyebrow="Step 8 of the flow"
        title="Analytics"
        desc="Deterministic computations over the canonical journal: Schedule III mapping, ageing, monthly trends and ratios. Every number links back to ledger lines."
        actions={
          <>
            <button disabled title="Not available from API" className="flex items-center gap-1.5 rounded-md border px-3 py-2 text-sm hover:bg-elevated disabled:cursor-not-allowed disabled:opacity-50">
              <Download className="size-4" /> Export workpaper
            </button>
            <Link to="/app/reconciliations" className="flex items-center gap-1.5 rounded-md bg-teal px-3 py-2 text-sm font-semibold text-ink-900 hover:bg-teal/90">
              Reconciliations <ArrowRight className="size-4" />
            </Link>
          </>
        }
      />

      <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-4">
        <Stat label="Total assets" value={pending ? "—" : money(stats?.totalAssets ?? null)} sub={asAt ? `As at ${asAt}` : "Approved Schedule III mappings"} />
        <Stat label={`Revenue${fyShort(report?.financial_year ?? null)}`} value={pending ? "—" : money(stats?.revenue ?? null)} tone="teal" sub={stats?.revenueLines ? `${stats.revenueLines} revenue line${stats.revenueLines === 1 ? "" : "s"} in P&L schedule` : "No mapped revenue line"} />
        <Stat
          label="Receivables > 180 days"
          value={pending ? "—" : stats?.receivablesOver180 ? inr(stats.receivablesOver180.amount) : "—"}
          tone="high"
          sub={stats?.receivablesOver180 ? `${stats.receivablesOver180.pct}% of trade receivables` : "Needs due dates on receivable lines"}
        />
        <Stat
          label="Schedule III mapped"
          value={pending || stats?.mappedPct == null ? "—" : `${stats.mappedPct}%`}
          tone="success"
          sub={stats ? `${stats.unmapped} account${stats.unmapped === 1 ? "" : "s"} unmapped` : "Reviewed account mappings"}
        />
      </div>

      {report && (report.missing_inputs.length > 0 || report.mapping_exceptions.length > 0) && (
        <div className="mt-4 rounded-md border border-high/40 bg-high/5 p-2 text-[12px]">
          <div className="font-medium">Review inputs before relying on this workpaper</div>
          <div className="text-muted-foreground">
            {report.mapping_exceptions.length} mapping exception(s); {report.missing_inputs.length} missing input(s){report.missing_inputs.length ? `: ${report.missing_inputs.join(", ")}` : ""}.
          </div>
        </div>
      )}

      <div className="mt-4 flex gap-1 rounded-[10px] border bg-card p-1 w-fit">
        {tabs.map((t) => (
          <button key={t} onClick={() => setTab(t)} className={cn("rounded-md px-3 py-1.5 text-[13px]", tab === t ? "bg-teal/15 font-semibold text-teal" : "text-muted-foreground hover:bg-elevated")}>
            {t}
          </button>
        ))}
      </div>

      {pending && <div className="mt-4 text-sm text-muted-foreground">Loading accounting analytics…</div>}
      {!pending && !view && (
        <div className="mt-4">
          <Empty text="Analytics could not be loaded for this engagement." />
        </div>
      )}

      {view && sched && tab === "Schedule III" && (
        <div className="mt-4 grid gap-4 xl:grid-cols-2">
          {sched.assets.length === 0 && sched.liabilities.length === 0 ? (
            <div className="xl:col-span-2">
              <Empty text="No approved Schedule III mappings yet. Approve account mappings below to build the lead schedules." />
            </div>
          ) : (
            <>
              <ScheduleTable title="Assets" rows={sched.assets} total={sched.totalAssets} totalPy={sched.totalAssetsPy} asAt={asAt} asAtPy={asAtPy} />
              <ScheduleTable title="Equity & liabilities" rows={sched.liabilities} total={sched.totalLiabilities} totalPy={sched.totalLiabilitiesPy} asAt={asAt} asAtPy={asAtPy} />
            </>
          )}
          <div className="text-[12px] text-muted-foreground xl:col-span-2">Classified by balance sign; contra balances may appear under the opposite heading.</div>

          <Card className="xl:col-span-2" title="Profit and loss" action={<Chip>Lead schedule</Chip>} pad={false}>
            {view.pl.length === 0 ? (
              <div className="p-4 text-[12px] text-muted-foreground">No mapped profit and loss balances are available.</div>
            ) : (
              <table className="w-full">
                <thead>
                  <tr className="border-b">
                    <Th>Line item</Th>
                    <Th right>Opening</Th>
                    <Th right>Movement</Th>
                    <Th right>Closing</Th>
                  </tr>
                </thead>
                <tbody>
                  {view.pl.map((r) => (
                    <tr key={r.head} className="border-b last:border-0 hover:bg-elevated/60">
                      <Td>{r.head}</Td>
                      <Td right mono className="text-muted-foreground">
                        {r.opening === null ? "—" : inr(r.opening)}
                      </Td>
                      <Td right mono>
                        {r.movement === null ? "—" : inr(r.movement)}
                      </Td>
                      <Td right mono>
                        {inr(r.closing)}
                      </Td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </Card>

          <Card className="xl:col-span-2" title="Mapping exceptions" action={<Pill state={view.exceptions.length ? "warn" : "pass"}>{view.exceptions.length} account{view.exceptions.length === 1 ? "" : "s"}</Pill>}>
            {view.exceptions.length === 0 ? (
              <div className="text-[12px] text-muted-foreground">Every account has a reviewed Schedule III mapping.</div>
            ) : (
              <ul className="grid gap-2 text-[12px] md:grid-cols-2">
                {view.exceptions.map((x, i) => {
                  const open = x.accountId !== null && creating === x.accountId;
                  return (
                    <li key={`${x.accountId}-${i}`} className="flex items-start gap-2 rounded-md border p-3">
                      <Info className="mt-0.5 size-4 text-high" />
                      <div className="min-w-0 flex-1">
                        <div className="font-medium">{x.name}</div>
                        <div className="text-muted-foreground">No reviewed Schedule III mapping. Map to a Schedule III note or split.</div>
                        {canWrite && x.accountId !== null ? (
                          <button
                            onClick={() => {
                              setCreating(open ? null : x.accountId);
                              setDraftLine("");
                            }}
                            className="mt-1 inline-block text-teal hover:underline"
                          >
                            {open ? "Cancel" : "Create mapping →"}
                          </button>
                        ) : (
                          <div className="mt-1 text-muted-foreground">Read-only for this role</div>
                        )}
                        {open && canWrite && x.accountId !== null && (
                          <form className="mt-2 grid gap-2" onSubmit={(e) => void saveNew(e, x.accountId!)}>
                            <select aria-label="New mapping statement" value={draftStatement} onChange={(e) => setDraftStatement(e.target.value as Statement)} className={inputCls}>
                              <option value="balance_sheet">Balance sheet</option>
                              <option value="profit_loss">Profit and loss</option>
                            </select>
                            <input aria-label="New mapping line item" value={draftLine} onChange={(e) => setDraftLine(e.target.value)} placeholder="Schedule III line item" className={inputCls} />
                            <button type="submit" disabled={saving === x.accountId} className="rounded-md bg-teal px-3 py-1.5 text-[12px] font-semibold text-ink-900 hover:bg-teal/90 disabled:opacity-50">
                              {saving === x.accountId ? "Saving…" : "Save pending"}
                            </button>
                          </form>
                        )}
                      </div>
                    </li>
                  );
                })}
              </ul>
            )}
          </Card>

          <Card className="xl:col-span-2" title="Account mappings" action={<span className="text-[12px] text-muted-foreground">Only approved mappings classify balances</span>} pad={false}>
            {mappings.length === 0 ? (
              <div className="p-4 text-[12px] text-muted-foreground">No account mapping rows are available.</div>
            ) : (
              <table className="w-full">
                <thead>
                  <tr className="border-b">
                    <Th>Account</Th>
                    <Th>Statement</Th>
                    <Th>Line item</Th>
                    <Th>Review</Th>
                    <Th>Actions</Th>
                  </tr>
                </thead>
                <tbody>
                  {mappings.map((m) => (
                    <MappingRow
                      key={m.id}
                      mapping={m}
                      accountName={accountNames.get(String(m.ledger_account_id)) ?? `Account #${m.ledger_account_id}`}
                      canWrite={canWrite}
                      editing={editing === m.id}
                      saving={saving === m.id}
                      onEdit={() => setEditing(m.id)}
                      onCancel={() => setEditing(null)}
                      onSave={saveEdit}
                      onReview={setReview}
                    />
                  ))}
                </tbody>
              </table>
            )}
          </Card>

          <Card className="xl:col-span-2" title="Account roll-forward" action={<span className="text-[12px] text-muted-foreground">Opening + movement = closing</span>} pad={false}>
            {view.roll.length === 0 ? (
              <div className="p-4 text-[12px] text-muted-foreground">No trial balance snapshots are available for this engagement.</div>
            ) : (
              <table className="w-full">
                <thead>
                  <tr className="border-b">
                    <Th>Account</Th>
                    <Th>Line item</Th>
                    <Th right>Opening</Th>
                    <Th right>Movement</Th>
                    <Th right>Closing</Th>
                    <Th>Mapping</Th>
                  </tr>
                </thead>
                <tbody>
                  {view.roll.map((r) => (
                    <tr key={r.id} className="border-b last:border-0 hover:bg-elevated/60">
                      <Td>
                        {r.name}
                        <div className="mono text-[11px] text-muted-foreground">{r.code}</div>
                      </Td>
                      <Td className="text-muted-foreground">{r.lineItem ?? "—"}</Td>
                      <Td right mono className="text-muted-foreground">
                        {r.opening === null ? "—" : inr(r.opening)}
                      </Td>
                      <Td right mono>
                        {r.movement === null ? "—" : inr(r.movement)}
                      </Td>
                      <Td right mono>
                        {r.closing === null ? "—" : inr(r.closing)}
                      </Td>
                      <Td>
                        <Chip>{r.state}</Chip>
                      </Td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </Card>
        </div>
      )}

      {view && tab === "Ageing" && (
        <div className="mt-4 grid gap-4 xl:grid-cols-[1fr_380px]">
          <Card title={`Trade receivables ageing${asAt ? ` · ${asAt}` : ""}`} action={view.receivables.ready ? <span className="mono text-[12px] text-muted-foreground">Total {money(view.receivables.total)}</span> : undefined}>
            {!view.receivables.ready ? (
              <Empty text={`Receivables ageing is not available${view.receivables.missing.length ? `: needs ${view.receivables.missing.join(", ").replace(/_/g, " ")}` : ""}.`} />
            ) : (
              <ReceivablesAgeing view={view.receivables} />
            )}
          </Card>
          <div className="space-y-4">
            <Card title="Top overdue parties">
              {view.receivables.parties.length === 0 ? (
                <div className="text-[12px] text-muted-foreground">{view.receivables.ready ? "No overdue receivable parties." : "Not available from API."}</div>
              ) : (
                view.receivables.parties.map((p) => (
                  <div key={p.name} className="flex items-center justify-between border-b py-2 text-[12px] last:border-0">
                    <div>
                      <div className="font-medium">{p.name}</div>
                      <div className="text-muted-foreground">{p.days} days</div>
                    </div>
                    <span className="mono">{inr(p.amount)}</span>
                  </div>
                ))
              )}
            </Card>
            <Card title="Payables ageing">
              {!view.payables.ready ? (
                <div className="text-[12px] text-muted-foreground">Not available from API{view.payables.missing.length ? `: needs ${view.payables.missing.join(", ").replace(/_/g, " ")}` : ""}.</div>
              ) : (
                <>
                  <div className="text-[12px] text-muted-foreground">Trade payables {money(view.payables.total)}</div>
                  <div className="mt-2 flex h-3 overflow-hidden rounded-full">
                    {view.payables.buckets.map((b, i) => (
                      <div key={b.bucket} className={cn(i < 2 ? "bg-teal" : i < 4 ? "bg-teal/60" : i === 4 ? "bg-high" : "bg-critical")} style={{ width: `${view.payables.total ? (b.amount / view.payables.total) * 100 : 0}%` }} />
                    ))}
                  </div>
                  <div className="mt-2 grid grid-cols-3 gap-1 text-[10px] text-muted-foreground">
                    {view.payables.buckets.map((b) => (
                      <span key={b.bucket}>
                        {b.bucket} {view.payables.total ? Math.round((b.amount / view.payables.total) * 100) : 0}%
                      </span>
                    ))}
                  </div>
                </>
              )}
            </Card>
          </div>
        </div>
      )}

      {view && tab === "Trends" && (
        <div className="mt-4 grid gap-4 xl:grid-cols-[1fr_340px]">
          <Card
            title="Monthly revenue vs expenses · ₹ lakh"
            action={
              <div className="flex items-center gap-3 text-[11px] text-muted-foreground">
                <Chip>Sample data</Chip>
                <span className="flex items-center gap-1">
                  <span className="size-2 rounded-sm bg-teal" /> Revenue
                </span>
                <span className="flex items-center gap-1">
                  <span className="size-2 rounded-sm bg-muted-foreground/50" /> Expenses
                </span>
              </div>
            }
          >
            <TrendChart />
            <div className="mt-3 text-[12px] text-muted-foreground">The chart above is illustrative. The API returns net journal movement per month, listed below.</div>
            {view.monthly.length === 0 ? (
              <div className="mt-2 rounded-md border p-2 text-[12px] text-muted-foreground">Monthly movement is not available from the API (needs journal entries with posting dates).</div>
            ) : (
              <div className="mt-3 grid gap-2 text-[12px] md:grid-cols-3">
                {view.monthly.map((m) => (
                  <div key={m.period} className="rounded-md border p-2">
                    <div className="font-medium">{m.period}</div>
                    <div className="mono text-muted-foreground">Net movement {inr(m.net)}</div>
                  </div>
                ))}
              </div>
            )}
          </Card>
          <div className="space-y-4">
            <Card title="Movement vs prior year">
              {view.movement.length === 0 ? (
                <div className="text-[12px] text-muted-foreground">Prior-period comparison is not available from API.</div>
              ) : (
                view.movement.map((s) => (
                  <div key={s.name} className="flex items-center justify-between border-b py-2 text-[12px] last:border-0">
                    <span className="truncate">{s.name}</span>
                    <span className={cn("mono", Math.abs(s.pct) > 15 ? "text-high" : "text-muted-foreground")}>
                      {s.pct > 0 ? "+" : ""}
                      {s.pct.toFixed(1)}%
                    </span>
                  </div>
                ))
              )}
            </Card>
            <Card title="Variance findings" action={<Pill state={view.variance.length ? "warn" : "pass"}>{view.variance.length}</Pill>}>
              {view.variance.length === 0 ? (
                <div className="text-[12px] text-muted-foreground">No variances above the configured threshold.</div>
              ) : (
                <ul className="space-y-2 text-[12px]">
                  {view.variance.map((v, i) => (
                    <li key={i} className="rounded-md border border-high/40 bg-high/5 p-2">
                      <div className="font-medium">{v.message}</div>
                      <div className="text-muted-foreground">{v.explanation}</div>
                    </li>
                  ))}
                </ul>
              )}
            </Card>
          </div>
        </div>
      )}

      {view && tab === "Ratios" && (
        <>
          <div className="mt-4 flex items-center gap-2 text-[12px] text-muted-foreground">
            <Chip>Sample data</Chip> Ratios are not computed by the API; the tiles below are illustrative.
          </div>
          <div className="mt-2 grid gap-4 md:grid-cols-2 xl:grid-cols-3">
            {[
              ["Current ratio", "0.87", "1.12", "SA 570 indicator", "high"],
              ["Debt-equity", "0.89", "1.07", "Improving", "success"],
              ["Debtor days", "46.6", "44.1", "Within sector band 40–55", "teal"],
              ["Creditor days", "71.2", "58.9", "Stretching · MSME 45-day check", "high"],
              ["Inventory days", "78.4", "74.0", "Q4 count pending", "teal"],
              ["Gross margin", "27.8%", "26.9%", "Stable", "success"],
              ["Net margin", "8.1%", "7.4%", "Stable", "success"],
              ["Return on equity", "12.6%", "11.8%", "Stable", "success"],
              ["Interest coverage", "3.4×", "2.9×", "Improving", "success"],
            ].map(([k, cy, py, note, tone]) => (
              <div key={String(k)} className="card rise p-4">
                <div className="caps">{k}</div>
                <div className="mt-2 flex items-baseline gap-3">
                  <span className="mono text-2xl font-semibold">{cy}</span>
                  <span className="mono text-[12px] text-muted-foreground">PY {py}</span>
                </div>
                <div className="mt-2 flex items-center gap-2 text-[12px]">
                  <Pill state={tone === "high" ? "High" : tone === "success" ? "pass" : "Medium"}>{tone === "high" ? "attention" : tone === "success" ? "ok" : "monitor"}</Pill>
                  <span className="text-muted-foreground">{note}</span>
                </div>
              </div>
            ))}
          </div>
        </>
      )}
    </Shell>
  );
}

function ReceivablesAgeing({ view }: { view: ReturnType<typeof ageingView> }) {
  const max = Math.max(...view.buckets.map((b) => b.amount), 1);
  return (
    <>
      <div className="flex h-56 items-end gap-3 border-b px-2 pb-2">
        {view.buckets.map((b, i) => {
          const h = (b.amount / max) * 100;
          const risky = i >= 3;
          return (
            <div key={b.bucket} className="group flex flex-1 flex-col items-center justify-end gap-1">
              <div className="mono text-[11px] text-muted-foreground opacity-0 transition-opacity group-hover:opacity-100">{money(b.amount)}</div>
              <div className={cn("w-full rounded-t-md transition-all", risky ? "bg-high" : "bg-teal")} style={{ height: `${h}%` }} />
            </div>
          );
        })}
      </div>
      <div className="flex gap-3 px-2 pt-2">
        {view.buckets.map((b) => (
          <div key={b.bucket} className="mono flex-1 text-center text-[11px] text-muted-foreground">
            {b.bucket}
          </div>
        ))}
      </div>
      <table className="mt-4 w-full">
        <thead>
          <tr className="border-b">
            <Th>Bucket (days)</Th>
            <Th right>Amount</Th>
            <Th right>% of total</Th>
            <Th>Share</Th>
            <Th>Items</Th>
          </tr>
        </thead>
        <tbody>
          {view.buckets.map((b, i) => {
            const pct = view.total ? (b.amount / view.total) * 100 : 0;
            return (
              <tr key={b.bucket} className="border-b last:border-0">
                <Td mono>{b.bucket}</Td>
                <Td right mono>
                  {inr(b.amount)}
                </Td>
                <Td right mono>
                  {pct.toFixed(1)}%
                </Td>
                <Td>
                  <Progress value={pct} tone={i >= 3 ? "high" : "teal"} />
                </Td>
                <Td className="text-muted-foreground">
                  {b.count} line{b.count === 1 ? "" : "s"}
                </Td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </>
  );
}

function MappingRow({
  mapping,
  accountName,
  canWrite,
  editing,
  saving,
  onEdit,
  onCancel,
  onSave,
  onReview,
}: {
  mapping: AccountMapping;
  accountName: string;
  canWrite: boolean;
  editing: boolean;
  saving: boolean;
  onEdit: () => void;
  onCancel: () => void;
  onSave: (mapping: AccountMapping, lineItem: string, statement: Statement) => Promise<void>;
  onReview: (mapping: AccountMapping, reviewState: string) => void;
}) {
  const [lineItem, setLineItem] = useState(mapping.line_item || "");
  const [statement, setStatement] = useState<Statement>(mapping.statement_section || "balance_sheet");
  const isGlobal = mapping.engagement_id === null;
  useEffect(() => {
    setLineItem(mapping.line_item || "");
    setStatement(mapping.statement_section || "balance_sheet");
  }, [mapping.line_item, mapping.statement_section]);
  return (
    <tr className="border-b align-top last:border-0 hover:bg-elevated/60">
      <Td>{accountName}</Td>
      <Td className="text-muted-foreground">
        {editing && canWrite ? (
          <select aria-label={`Statement for mapping ${mapping.id}`} value={statement} onChange={(e) => setStatement(e.target.value as Statement)} className={inputCls}>
            <option value="balance_sheet">Balance sheet</option>
            <option value="profit_loss">Profit and loss</option>
          </select>
        ) : (
          mapping.statement_section || "—"
        )}
      </Td>
      <Td>{editing && canWrite ? <input aria-label={`Line item for mapping ${mapping.id}`} value={lineItem} onChange={(e) => setLineItem(e.target.value)} className={inputCls} /> : mapping.line_item || "—"}</Td>
      <Td>
        <Pill state={mapping.review_state.toLowerCase() === "approved" ? "pass" : mapping.review_state.toLowerCase() === "rejected" ? "fail" : "warn"}>{mapping.review_state.toLowerCase()}</Pill>
      </Td>
      <Td>
        <div className="flex flex-wrap gap-1">
          {isGlobal || !canWrite ? (
            <span className="text-[11px] text-muted-foreground">{isGlobal ? "Global · read-only" : "Read-only for this role"}</span>
          ) : editing ? (
            <>
              <button type="button" disabled={saving} onClick={() => void onSave(mapping, lineItem, statement)} className={btnCls}>
                Save
              </button>
              <button type="button" onClick={onCancel} className={btnCls}>
                Cancel
              </button>
            </>
          ) : (
            <button type="button" onClick={onEdit} className={btnCls}>
              Edit
            </button>
          )}
          {!isGlobal && canWrite && mapping.review_state.toUpperCase() !== "APPROVED" && (
            <button type="button" disabled={saving} onClick={() => onReview(mapping, "APPROVED")} className={btnCls}>
              Approve
            </button>
          )}
          {!isGlobal && canWrite && mapping.review_state.toUpperCase() !== "REJECTED" && (
            <button type="button" disabled={saving} onClick={() => onReview(mapping, "REJECTED")} className={btnCls}>
              Reject
            </button>
          )}
        </div>
      </Td>
    </tr>
  );
}

function ScheduleTable({ title, rows, total, totalPy, asAt, asAtPy }: { title: string; rows: ScheduleRow[]; total: number; totalPy: number | null; asAt: string | null; asAtPy: string | null }) {
  return (
    <Card title={title} action={<Chip>Div II · Ind AS</Chip>} pad={false}>
      <table className="w-full">
        <thead>
          <tr className="border-b">
            <Th>Head</Th>
            <Th right>{asAt ?? "Current"}</Th>
            <Th right>{asAtPy ?? "Prior"}</Th>
            <Th right>Δ%</Th>
            <Th>Mapped</Th>
          </tr>
        </thead>
        <tbody>
          {rows.map((s) => {
            const d = deltaPct(s.cy, s.py);
            return (
              <tr key={s.head} className="border-b hover:bg-elevated/60">
                <Td>{s.head}</Td>
                <Td right mono>
                  {inr(s.cy)}
                </Td>
                <Td right mono className="text-muted-foreground">
                  {s.py === null ? "—" : inr(s.py)}
                </Td>
                <Td right mono className={d !== null && Math.abs(d) > 15 ? "text-high" : ""}>
                  {d === null ? "—" : `${d > 0 ? "+" : ""}${d.toFixed(1)}%`}
                </Td>
                <Td>
                  <div className="flex items-center gap-2">
                    <Progress value={100} tone="success" className="w-16" />
                    <span className="mono text-[11px] text-muted-foreground">{s.accounts} a/c</span>
                  </div>
                </Td>
              </tr>
            );
          })}
          <tr className="bg-elevated/40 font-semibold">
            <Td>Total</Td>
            <Td right mono>
              {inr(total)}
            </Td>
            <Td right mono className="text-muted-foreground">
              {totalPy === null ? "—" : inr(totalPy)}
            </Td>
            <Td />
            <Td />
          </tr>
        </tbody>
      </table>
    </Card>
  );
}

// Decoration only: the API has no revenue/expense series, so this chart always renders the CAPEX sample data.
function TrendChart() {
  const w = 720;
  const h = 220;
  const pad = 28;
  const max = 60;
  const x = (i: number) => pad + (i / (monthlyTrend.length - 1)) * (w - pad * 2);
  const y = (v: number) => h - pad - (v / max) * (h - pad * 2);
  const path = (k: "rev" | "exp") => monthlyTrend.map((m, i) => `${i === 0 ? "M" : "L"}${x(i)},${y(m[k])}`).join(" ");
  return (
    <svg viewBox={`0 0 ${w} ${h}`} className="w-full">
      {[0, 20, 40, 60].map((g) => (
        <g key={g}>
          <line x1={pad} x2={w - pad} y1={y(g)} y2={y(g)} className="stroke-border" strokeDasharray="3 3" />
          <text x={4} y={y(g) + 3} className="mono fill-muted-foreground" fontSize={9}>
            {g}
          </text>
        </g>
      ))}
      <path d={path("exp")} fill="none" className="stroke-muted-foreground/50" strokeWidth={2} />
      <path d={`${path("rev")} L${x(11)},${y(0)} L${x(0)},${y(0)} Z`} className="fill-teal/10" />
      <path d={path("rev")} fill="none" className="stroke-teal" strokeWidth={2.5} />
      {monthlyTrend.map((m, i) => (
        <g key={m.m}>
          <circle cx={x(i)} cy={y(m.rev)} r={3} className="fill-teal" />
          <text x={x(i)} y={h - 8} textAnchor="middle" className="mono fill-muted-foreground" fontSize={10}>
            {m.m}
          </text>
        </g>
      ))}
    </svg>
  );
}
