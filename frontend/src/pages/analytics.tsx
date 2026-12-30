import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link } from "wouter";
import { Shell } from "../components/shell";
import { LoadingScreen } from "../components/LoadingScreen";
import { useLeaveSignal } from "../components/use-leave-signal";
import { useSession } from "../components/session";
import { useToast } from "../components/toast";
import { Alert, Card, Chip, Empty, FlowRail, PageHeader, Pill, Progress, Stat, Th, Td } from "../components/ui/bits";
import { acceptFsSuggestions, getAnalytics, getFsMapping, getFsStatements, listAccountMappings, listFsFormatPacks, updateAccountMapping } from "../audit-api";
import { canWriteAudit } from "../permissions";
import ClientTrialBalanceCheck from "../components/ClientTrialBalanceCheck";
import { BASE_URL, requestErrorMessage } from "../utils";
import {
  ageingView,
  analyticsStats,
  asAtLabel,
  deltaPct,
  inputLabels,
  mappingExceptionRows,
  monthlyTrendRows,
  movementVsPriorYear,
  profitLossRows,
  ratioCards,
  reviewInputsDetails,
  reviewInputsText,
  rollforwardRows,
  scheduleIII,
  varianceItems,
} from "../lib/live/analytics";
import type { ScheduleRow } from "../lib/live/analytics";
import { hasOpenSuggestions, packForConstitution } from "../lib/live/financials";
import type { FsMappingRow, FsRatio } from "../lib/live/financials";
import type { AccountMapping, AnalyticsReport } from "../types";
import { crore, inr } from "../lib/format";
import { cn } from "@/lib/utils";
import { ArrowRight, Download, Info } from "lucide-react";

const tabs = ["Schedule III", "Ageing", "Trends", "Ratios"] as const;

const inputCls = "w-full rounded-md border bg-elevated px-2 py-1.5 text-[12px] outline-none placeholder:text-muted-foreground focus:ring-2 focus:ring-teal/50";
const btnCls = "flex items-center justify-center gap-1.5 rounded-md border px-2 py-0.5 text-[11px] hover:bg-elevated disabled:opacity-50";

const MAPPING_PAGE_SIZE = 25;

const money = (n: number | null) => (n === null ? "—" : Math.abs(n) >= 10000000 ? crore(n) : inr(n));
const fyShort = (fy: number | null) => (fy === null ? "" : ` FY${String(fy).slice(-2)}`);

export default function AnalyticsPage() {
  const { authFetch, user, activeEngagement, activeEntity, loading: sessionLoading } = useSession();
  // Statements (and so ratios) need a format pack, which the entity's constitution picks; without it the API says 409.
  const constitution = activeEntity?.constitution ?? null;
  const { toast } = useToast();
  const engagementId = activeEngagement?.id ?? null;
  const engagementRef = useRef(engagementId);
  engagementRef.current = engagementId;
  const canWrite = canWriteAudit(user?.role ?? null);
  const canMap = canWrite && activeEngagement?.status !== "locked";

  const [tab, setTab] = useState<(typeof tabs)[number]>("Schedule III");
  const [report, setReport] = useState<AnalyticsReport | null>(null);
  const [mappings, setMappings] = useState<AccountMapping[]>([]);
  // Engine suggestions (same ones the Financials mapping tab shows) and the pack's line labels; empty until a constitution picks a pack.
  const [fsRows, setFsRows] = useState<FsMappingRow[]>([]);
  const [lineLabel, setLineLabel] = useState<Record<string, string>>({});
  const [ratios, setRatios] = useState<FsRatio[] | null>(null);
  const [ratiosFailed, setRatiosFailed] = useState(false);
  // Ratios need the full statements build (~11 s on a full year), so they load only when the Ratios tab opens.
  // dataVersion bumps on every load, so ratios fetched before a mapping change are fetched again.
  const [ratiosPending, setRatiosPending] = useState(false);
  const [dataVersion, setDataVersion] = useState(0);
  const ratiosVersion = useRef<number | null>(null);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState<number | null>(null);
  const [mappingQuery, setMappingQuery] = useState("");
  const [mappingPage, setMappingPage] = useState(1);
  const [rollPage, setRollPage] = useState(1);
  const [reloads, setReloads] = useState(0);
  const requestSequence = useRef(0);

  const leaveSignal = useLeaveSignal(engagementId);

  const load = useCallback(async () => {
    const requestId = ++requestSequence.current;
    const signal = leaveSignal();
    const superseded = () => requestId !== requestSequence.current || signal.aborted;
    if (engagementId === null) {
      setReport(null);
      setMappings([]);
      setFsRows([]);
      setLineLabel({});
      setRatios(null);
      setRatiosFailed(false);
      setRatiosPending(false);
      setLoading(false);
      return;
    }
    setLoading(true);
    setDataVersion((v) => v + 1);
    setRatios(null);
    setRatiosFailed(false);
    setRatiosPending(!!constitution);
    // Start every request now, but paint the report as soon as analytics and mappings are in; suggestions follow.
    const core = Promise.allSettled([getAnalytics(BASE_URL, authFetch, engagementId, signal), listAccountMappings(BASE_URL, authFetch, engagementId, signal)]);
    const extra = Promise.allSettled([constitution ? getFsMapping(BASE_URL, authFetch, engagementId, signal) : Promise.resolve(null), constitution ? listFsFormatPacks(BASE_URL, authFetch) : Promise.resolve(null)]);
    const [analytics, maps] = await core;
    if (superseded()) return;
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
    const [suggestions, packs] = await extra;
    if (superseded()) return;
    // Suggested heads are mapped without a click; the report above was read before them, so it is read again.
    if (canMap && suggestions.status === "fulfilled" && hasOpenSuggestions(suggestions.value?.rows ?? [])) {
      try {
        const { accepted } = await acceptFsSuggestions(BASE_URL, authFetch, engagementId);
        if (superseded()) return;
        if (accepted.length > 0) return setReloads((n) => n + 1);
      } catch (err: unknown) {
        if (superseded()) return;
        toast("Could not map the suggested heads", requestErrorMessage(err), "info");
      }
    }
    if (suggestions.status === "fulfilled" && packs.status === "fulfilled") {
      setFsRows(suggestions.value?.rows ?? []);
      setLineLabel(Object.fromEntries((packForConstitution(packs.value ?? [], constitution)?.line_items ?? []).map((l) => [l.code, l.label])));
    } else {
      setFsRows([]);
      setLineLabel({});
      const failed = suggestions.status === "rejected" ? suggestions.reason : packs.status === "rejected" ? packs.reason : null;
      if (failed) toast("Could not load mapping suggestions", requestErrorMessage(failed), "info");
    }
    setLoading(false);
  }, [authFetch, engagementId, constitution, canMap, leaveSignal, toast]);

  useEffect(() => {
    void load();
  }, [load, reloads]);

  useEffect(() => {
    if (tab !== "Ratios" || engagementId === null || !constitution || ratiosVersion.current === dataVersion) return;
    const version = dataVersion;
    ratiosVersion.current = version;
    // A newer load (another engagement, a mapping change) supersedes this request; leaving the tab does not.
    const signal = leaveSignal();
    const current = () => ratiosVersion.current === version && !signal.aborted;
    getFsStatements(BASE_URL, authFetch, engagementId, false, signal).then(
      (statements) => {
        if (!current()) return;
        setRatios(statements.notes.find((n) => n.ratios)?.ratios ?? null);
        setRatiosFailed(false);
        setRatiosPending(false);
      },
      (err: unknown) => {
        if (!current()) return;
        setRatios(null);
        setRatiosFailed(true);
        setRatiosPending(false);
        toast("Could not load ratios", requestErrorMessage(err), "info");
      },
    );
  }, [tab, engagementId, constitution, dataVersion, authFetch, leaveSignal, toast]);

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

  const ratioView = useMemo(() => (ratios ? ratioCards(ratios) : []), [ratios]);

  const accountNames = useMemo(() => {
    const map = new Map<string, string>();
    for (const r of report?.rollforward ?? []) if (r.account_id !== undefined && r.account_name) map.set(String(r.account_id), String(r.account_name));
    return map;
  }, [report]);

  const mappingRows = useMemo(() => {
    const q = mappingQuery.trim().toLowerCase();
    const rows = mappings.map((m) => ({ m, name: accountNames.get(String(m.ledger_account_id)) ?? `Account #${m.ledger_account_id}` }));
    if (!q) return rows;
    return rows.filter(({ m, name }) => [name, m.line_item, m.statement_section, m.review_state].some((v) => v?.toLowerCase().includes(q)));
  }, [mappings, accountNames, mappingQuery]);
  const mappingPages = Math.max(1, Math.ceil(mappingRows.length / MAPPING_PAGE_SIZE));
  const mappingPageSafe = Math.min(mappingPage, mappingPages);
  const mappingSlice = mappingRows.slice((mappingPageSafe - 1) * MAPPING_PAGE_SIZE, mappingPageSafe * MAPPING_PAGE_SIZE);

  const rollAll = view?.roll ?? [];
  // Books built from vouchers carry only the net change, on one side: nothing more to show than Movement.
  const hasTurnover = rollAll.some((r) => r.debits && r.credits);
  const rollPages = Math.max(1, Math.ceil(rollAll.length / MAPPING_PAGE_SIZE));
  const rollPageSafe = Math.min(rollPage, rollPages);
  const rollSlice = rollAll.slice((rollPageSafe - 1) * MAPPING_PAGE_SIZE, rollPageSafe * MAPPING_PAGE_SIZE);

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

  const suggestionFor = useMemo(() => new Map(fsRows.filter((r) => !r.line_code && r.suggested_code).map((r) => [r.ledger_account_id, r])), [fsRows]);

  const setReview = (m: AccountMapping, state: string) => {
    if (engagementId === null) return;
    void run(m.id, () => updateAccountMapping(BASE_URL, authFetch, engagementId, m.id, { review_state: state }), `Mapping ${state.toLowerCase()}`);
  };

  if (!activeEngagement) {
    return (
      <Shell>
        <FlowRail active="analytics" />
        <PageHeader title="Analytics" />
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
      <LoadingScreen title={saving !== null ? "Working…" : null} />
      <FlowRail active="analytics" />
      <PageHeader
        title="Analytics"
        desc="Calculated directly from your imported ledger: Schedule III mapping, ageing, monthly trends and ratios. Every number links back to ledger lines."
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

      <div className="grid gap-4 @lg:grid-cols-2 @5xl:grid-cols-4">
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
        <Alert
          className="mt-4"
          title="Review inputs before relying on this workpaper"
          summary={reviewInputsText(report.missing_inputs, report.mapping_exceptions.length)}
          detailsTitle="What needs your attention"
        >
          <ul className="space-y-3">
            {reviewInputsDetails(report.missing_inputs, report.mapping_exceptions.length).map((r) => (
              <li key={r.title}>
                <div className="font-medium">{r.title}</div>
                <div className="text-muted-foreground">{r.hint}</div>
              </li>
            ))}
          </ul>
        </Alert>
      )}

      <div className="mt-4 flex gap-1 rounded-[10px] border bg-card p-1 w-fit">
        {tabs.map((t) => (
          <button key={t} onClick={() => setTab(t)} className={cn("rounded-md px-3 py-1.5 text-[13px]", tab === t ? "bg-teal/15 font-semibold text-teal" : "text-muted-foreground hover:bg-elevated")}>
            {t}
          </button>
        ))}
      </div>

      {pending && tab !== "Ratios" && <div className="mt-4 text-sm text-muted-foreground">Loading accounting analytics…</div>}
      {!pending && !view && tab !== "Ratios" && (
        <div className="mt-4">
          <Empty text="Analytics could not be loaded for this engagement." />
        </div>
      )}

      {view && sched && tab === "Schedule III" && (
        <div className="mt-4 grid gap-4 @5xl:grid-cols-2">
          {sched.assets.length === 0 && sched.liabilities.length === 0 ? (
            <div className="@5xl:col-span-2">
              <Empty text="No approved Schedule III mappings yet. Approve account mappings below to build the lead schedules." />
            </div>
          ) : (
            <>
              <ScheduleTable title="Assets" rows={sched.assets} total={sched.totalAssets} totalPy={sched.totalAssetsPy} asAt={asAt} asAtPy={asAtPy} />
              <ScheduleTable title="Equity & liabilities" rows={sched.liabilities} total={sched.totalLiabilities} totalPy={sched.totalLiabilitiesPy} asAt={asAt} asAtPy={asAtPy} />
            </>
          )}
          <div className="text-[12px] text-muted-foreground @5xl:col-span-2">Classified by balance sign; contra balances may appear under the opposite heading.</div>

          <Card className="@5xl:col-span-2" title="Profit and loss" pad={false}>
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

          <Card className="@5xl:col-span-2" title="Mapping exceptions" action={<div className="flex items-center gap-2"><Pill state={view.exceptions.length ? "warn" : "pass"}>{view.exceptions.length} account{view.exceptions.length === 1 ? "" : "s"}</Pill></div>}>
            {view.exceptions.length === 0 ? (
              <div className="text-[12px] text-muted-foreground">Every account has a reviewed Schedule III mapping.</div>
            ) : (
              <ul className="grid gap-2 text-[12px] @lg:grid-cols-2">
                {view.exceptions.map((x, i) => {
                  const suggestion = x.accountId !== null ? suggestionFor.get(x.accountId) : undefined;
                  return (
                    <li key={`${x.accountId}-${i}`} className="flex items-start gap-2 rounded-md border p-3">
                      <Info className="mt-0.5 size-4 text-high" />
                      <div className="min-w-0 flex-1">
                        <div className="font-medium">{x.name}</div>
                        <div className="text-muted-foreground">No reviewed Schedule III mapping. Map to a Schedule III note or split.</div>
                        {suggestion && (
                          <div className="mt-1 flex flex-wrap items-center gap-2">
                            <span>Suggested: <span className="font-medium">{lineLabel[suggestion.suggested_code!] ?? suggestion.suggested_code}</span> <span className="text-muted-foreground">({suggestion.suggestion_source.replace("_", " ")})</span></span>
                          </div>
                        )}
                        {canWrite && x.accountId !== null ? (
                          <Link to="/app/financials" className="mt-1 inline-block text-teal hover:underline">
                            Map in Financial statements →
                          </Link>
                        ) : (
                          <div className="mt-1 text-muted-foreground">Read-only for this role</div>
                        )}
                      </div>
                    </li>
                  );
                })}
              </ul>
            )}
          </Card>

          <Card className="@5xl:col-span-2" title="Account mappings" action={<span className="text-[12px] text-muted-foreground">Only approved mappings classify balances. Change a head in <Link to="/app/financials" className="text-teal hover:underline">Financial statements</Link></span>} pad={false}>
            {mappings.length === 0 ? (
              <div className="p-4 text-[12px] text-muted-foreground">No account mapping rows are available.</div>
            ) : (
              <>
              <div className="border-b p-3">
                <input
                  type="search"
                  aria-label="Search account mappings"
                  value={mappingQuery}
                  onChange={(e) => {
                    setMappingQuery(e.target.value);
                    setMappingPage(1);
                  }}
                  placeholder="Search by account, line item, statement or review state"
                  className={inputCls}
                />
              </div>
              {mappingRows.length === 0 ? (
                <div className="p-4 text-[12px] text-muted-foreground">No account mappings match “{mappingQuery.trim()}”.</div>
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
                  {mappingSlice.map(({ m, name }) => (
                    <MappingRow
                      key={m.id}
                      mapping={m}
                      accountName={name}
                      canWrite={canWrite}
                      saving={saving === m.id}
                      onReview={setReview}
                    />
                  ))}
                </tbody>
              </table>
              )}
              <div className="flex items-center justify-between gap-2 border-t px-3 py-2 text-[12px] text-muted-foreground">
                <span>
                  {mappingRows.length === 0 ? "0" : `${(mappingPageSafe - 1) * MAPPING_PAGE_SIZE + 1}–${Math.min(mappingPageSafe * MAPPING_PAGE_SIZE, mappingRows.length)}`} of {mappingRows.length}
                  {mappingRows.length !== mappings.length && ` (filtered from ${mappings.length})`}
                </span>
                {mappingPages > 1 && (
                  <div className="flex items-center gap-2">
                    <button type="button" className={btnCls} disabled={mappingPageSafe <= 1} onClick={() => setMappingPage(mappingPageSafe - 1)}>
                      Previous
                    </button>
                    <span>
                      Page {mappingPageSafe} of {mappingPages}
                    </span>
                    <button type="button" className={btnCls} disabled={mappingPageSafe >= mappingPages} onClick={() => setMappingPage(mappingPageSafe + 1)}>
                      Next
                    </button>
                  </div>
                )}
              </div>
              </>
            )}
          </Card>

          <Card className="@5xl:col-span-2" title="Account roll-forward" action={<span className="text-[12px] text-muted-foreground">Opening + movement = closing</span>} pad={false}>
            {view.roll.length === 0 ? (
              <div className="p-4 text-[12px] text-muted-foreground">No trial balance snapshots are available for this engagement.</div>
            ) : (
              <>
              <table className="w-full">
                <thead>
                  <tr className="border-b">
                    <Th>Account</Th>
                    <Th>Line item</Th>
                    <Th right>Opening</Th>
                    {hasTurnover && <Th right>Debit</Th>}
                    {hasTurnover && <Th right>Credit</Th>}
                    <Th right>Movement</Th>
                    <Th right>Closing</Th>
                    <Th>Mapping</Th>
                  </tr>
                </thead>
                <tbody>
                  {rollSlice.map((r) => (
                    <tr key={r.id} className="border-b last:border-0 hover:bg-elevated/60">
                      <Td>
                        {r.name}
                        <div className="mono text-[11px] text-muted-foreground">{r.code}</div>
                      </Td>
                      <Td className="text-muted-foreground">{r.lineItem ?? "—"}</Td>
                      <Td right mono className="text-muted-foreground">
                        {r.opening === null ? "—" : inr(r.opening)}
                      </Td>
                      {hasTurnover && <Td right mono>{r.debits === null ? "—" : inr(r.debits)}</Td>}
                      {hasTurnover && <Td right mono>{r.credits === null ? "—" : inr(r.credits)}</Td>}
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
              <div className="flex items-center justify-between gap-2 border-t px-3 py-2 text-[12px] text-muted-foreground">
                <span>
                  {(rollPageSafe - 1) * MAPPING_PAGE_SIZE + 1}–{Math.min(rollPageSafe * MAPPING_PAGE_SIZE, rollAll.length)} of {rollAll.length}
                </span>
                {rollPages > 1 && (
                  <div className="flex items-center gap-2">
                    <button type="button" className={btnCls} disabled={rollPageSafe <= 1} onClick={() => setRollPage(rollPageSafe - 1)}>
                      Previous
                    </button>
                    <span>
                      Page {rollPageSafe} of {rollPages}
                    </span>
                    <button type="button" className={btnCls} disabled={rollPageSafe >= rollPages} onClick={() => setRollPage(rollPageSafe + 1)}>
                      Next
                    </button>
                  </div>
                )}
              </div>
              </>
            )}
          </Card>

          {engagementId !== null && <ClientTrialBalanceCheck engagementId={engagementId} canWrite={canWrite} />}
        </div>
      )}

      {view && tab === "Ageing" && (
        <div className="mt-4 grid gap-4 @5xl:grid-cols-[1fr_380px]">
          <Card title={`Trade receivables ageing${asAt ? ` · ${asAt}` : ""}`} action={view.receivables.ready ? <span className="mono text-[12px] text-muted-foreground">Total {money(view.receivables.total)}</span> : undefined}>
            {!view.receivables.ready ? (
              <Empty text={`Receivables ageing is not available${view.receivables.missing.length ? `: needs ${inputLabels(view.receivables.missing)}` : ""}.`} />
            ) : (
              <>
                {view.receivables.basisNote && <div className="mb-3 text-[11px] text-muted-foreground">{view.receivables.basisNote}</div>}
                {view.receivables.oppositeSide > 0 && <div className="mb-3 text-[11px] text-high">{money(view.receivables.oppositeSide)} sits on credit balances of debtors and is not aged.</div>}
                {view.receivables.unidentified > 0 && <div className="mb-3 text-[11px] text-high">{money(view.receivables.unidentified)} {NO_PARTY_TEXT}</div>}
                <ReceivablesAgeing view={view.receivables} />
              </>
            )}
          </Card>
          <div className="space-y-4">
            <Card title="Top overdue parties">
              {view.receivables.parties.length === 0 ? (
                <div className="text-[12px] text-muted-foreground">{view.receivables.ready ? "No overdue receivable parties." : "Not available yet."}</div>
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
                <div className="text-[12px] text-muted-foreground">Not available yet{view.payables.missing.length ? `: needs ${inputLabels(view.payables.missing)}` : ""}.</div>
              ) : (
                <>
                  <div className="text-[12px] text-muted-foreground">Trade payables {money(view.payables.total)}</div>
                  {view.payables.basisNote && <div className="mt-1 text-[11px] text-muted-foreground">{view.payables.basisNote}</div>}
                  {view.payables.oppositeSide > 0 && <div className="mt-1 text-[11px] text-high">{money(view.payables.oppositeSide)} sits on debit balances of creditors and is not aged.</div>}
                  {view.payables.unidentified > 0 && <div className="mt-1 text-[11px] text-high">{money(view.payables.unidentified)} {NO_PARTY_TEXT}</div>}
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
        <div className="mt-4 grid gap-4 @5xl:grid-cols-[1fr_340px]">
          <Card title="Monthly net movement">
            {view.monthly.length === 0 ? (
              <div className="mt-2 rounded-md border p-2 text-[12px] text-muted-foreground">Monthly movement is not available from the API (needs journal entries with posting dates).</div>
            ) : (
              <div className="mt-3 grid gap-2 text-[12px] @lg:grid-cols-3">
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

      {tab === "Ratios" && (
        <div className="mt-4">
          {ratiosPending ? (
            <div className="text-sm text-muted-foreground">Loading ratios…</div>
          ) : ratioView.length === 0 ? (
            <>
              <Empty text={ratiosFailed ? "Financial statements could not be loaded, so ratios are unavailable." : !constitution ? "Set the entity's constitution on the Financial statements page to see ratios." : "No ratios for this pack. Ratios apply to companies under Schedule III Division I."} />
              <Link to="/app/financials" className="mt-3 inline-block text-[12px] text-teal hover:underline">
                Go to Financial statements →
              </Link>
            </>
          ) : (
            <div className="grid gap-4 @lg:grid-cols-2 @5xl:grid-cols-4">
              {ratioView.map((c) => (
                <div key={c.key} className="rounded-lg border bg-card p-4">
                  <div className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">{c.label}</div>
                  <div className="mono mt-1 text-2xl font-semibold">{c.current}</div>
                  <div className="mono text-[12px] text-muted-foreground">PY {c.prior}{c.change ? ` · ${c.change}` : ""}</div>
                  <div className="mt-2 flex items-center gap-2 text-[12px]">
                    <Pill state={c.tone === "attention" ? "fail" : c.tone === "monitor" ? "warn" : "pass"}>{c.needsReason ? "Needs a reason" : c.tone === "monitor" ? "Monitor" : "OK"}</Pill>
                    {c.detail && <span className="text-muted-foreground">{c.detail}</span>}
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </Shell>
  );
}

const NO_PARTY_TEXT = "is not linked to a party in the books (opening balance or entries with no name). It is aged by ledger, so its age is an estimate.";

function ReceivablesAgeing({ view }: { view: ReturnType<typeof ageingView> }) {
  const max = Math.max(...view.buckets.map((b) => b.amount), 1);
  return (
    <>
      <div className="flex h-56 items-end gap-3 border-b px-2 pb-2">
        {view.buckets.map((b, i) => {
          const h = (b.amount / max) * 100;
          const risky = i >= 3;
          return (
            <div key={b.bucket} className="group flex h-full flex-1 flex-col items-center justify-end gap-1">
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
  saving,
  onReview,
}: {
  mapping: AccountMapping;
  accountName: string;
  canWrite: boolean;
  saving: boolean;
  onReview: (mapping: AccountMapping, reviewState: string) => void;
}) {
  const isGlobal = mapping.engagement_id === null;
  return (
    <tr className="border-b align-top last:border-0 hover:bg-elevated/60">
      <Td>{accountName}</Td>
      <Td className="text-muted-foreground">{mapping.statement_section || "—"}</Td>
      <Td>{mapping.line_item || "—"}</Td>
      <Td>
        <Pill state={mapping.review_state.toLowerCase() === "approved" ? "pass" : mapping.review_state.toLowerCase() === "rejected" ? "fail" : "warn"}>{mapping.review_state.toLowerCase()}</Pill>
      </Td>
      <Td>
        <div className="flex flex-wrap gap-1">
          {(isGlobal || !canWrite) && <span className="text-[11px] text-muted-foreground">{isGlobal ? "Global · read-only" : "Read-only for this role"}</span>}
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
    <Card title={title} pad={false}>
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
