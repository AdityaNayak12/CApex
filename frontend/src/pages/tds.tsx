import { useCallback, useEffect, useRef, useState } from "react";
import { Link } from "wouter";
import { Shell } from "../components/shell";
import { LoadingScreen } from "../components/LoadingScreen";
import { useSession } from "../components/session";
import { useToast } from "../components/toast";
import { Card, Chip, Empty, FlowRail, PageHeader, Pill, SegTabs, Stat, Th, Td } from "../components/ui/bits";
import {
  createTdsRun,
  exportTdsClause34,
  getTdsClause34,
  getTdsRun,
  deleteTdsSource,
  listTdsFiles,
  uploadTdsForm26as,
  uploadTdsStatement,
  listTdsChallans,
  listTdsLedgers,
  listTdsRulePacks,
  listTdsRuns,
  setTdsNatureMapping,
  updateTdsException,
  uploadTdsChallans,
} from "../audit-api";
import { canWriteAudit } from "../permissions";
import { BASE_URL, requestErrorMessage } from "../utils";
import { inr } from "../lib/format";
import { saveBlob } from "../lib/download";
import { exceptionTotals, gatePill, ledgerGaps, matchRateLabel, money, tdsCodeLabel, tdsView } from "../lib/live/tds";
import { plural } from "../lib/files";
import type { TdsChallanSource, TdsClause34, TdsException, TdsExceptionState, TdsLedger, TdsRulePack, TdsRun, TdsSourceFile, TdsView } from "../lib/live/tds";
import { AlertTriangle, Download, Play } from "lucide-react";
import { FileDrop, SourceList } from "../components/FileUploads";
import type { SourceRow } from "../components/FileUploads";

const inputCls = "rounded-md border bg-elevated px-2 py-1.5 text-[12px] outline-none placeholder:text-muted-foreground focus:ring-2 focus:ring-teal/50";
const STATES: TdsExceptionState[] = ["open", "reviewed", "resolved", "accepted"];
const EXCEPTION_PAGE_SIZE = 25;
const btnCls = "flex items-center justify-center gap-1.5 rounded-md border px-2 py-0.5 text-[11px] hover:bg-elevated disabled:opacity-50";

type Draft = { id: number; value: string; rationale: string };

export default function TdsPage() {
  const { authFetch, user, activeEngagement, loading: sessionLoading } = useSession();
  const { toast } = useToast();
  const engagementId = activeEngagement?.id ?? null;
  const canWrite = canWriteAudit(user?.role ?? null);

  const [pack, setPack] = useState<TdsRulePack | null>(null);
  const [ledgers, setLedgers] = useState<TdsLedger[]>([]);
  const [challans, setChallans] = useState<TdsChallanSource[]>([]);
  const [run, setRun] = useState<TdsRun | null>(null);
  const [loading, setLoading] = useState(false);
  const [working, setWorking] = useState<string | null>(null); // what is running, for the loading screen
  const busy = working !== null;
  const [mapping, setMapping] = useState<Draft | null>(null);
  const [disposition, setDisposition] = useState<Draft | null>(null);
  const [statements, setStatements] = useState<TdsSourceFile[]>([]);
  const [form26as, setForm26as] = useState<TdsSourceFile[]>([]);
  const [clause34, setClause34] = useState<TdsClause34 | null>(null);
  const [filedOn, setFiledOn] = useState("");
  const [asOf, setAsOf] = useState("");
  const [pdfPassword, setPdfPassword] = useState("");
  const [excPage, setExcPage] = useState(1);
  const [view, setView] = useState<TdsView | "ledgers">(() => {
    const asked = new URLSearchParams(window.location.search).get("view");
    return asked === "challans" || asked === "26as" || asked === "ledgers" ? asked : "26q";
  });
  const sequence = useRef(0);

  const load = useCallback(async () => {
    const requestId = ++sequence.current;
    if (engagementId === null) return;
    setLoading(true);
    try {
      const [packs, ledgerRows, challanRows, runs, statementRows, form26asRows] = await Promise.all([
        listTdsRulePacks(BASE_URL, authFetch),
        listTdsLedgers(BASE_URL, authFetch, engagementId),
        listTdsChallans(BASE_URL, authFetch, engagementId),
        listTdsRuns(BASE_URL, authFetch, engagementId),
        listTdsFiles(BASE_URL, authFetch, engagementId, "statements"),
        listTdsFiles(BASE_URL, authFetch, engagementId, "form26as"),
      ]);
      const latest = runs[0] ? await getTdsRun(BASE_URL, authFetch, engagementId, runs[0].id) : null;
      const schedule = latest ? await getTdsClause34(BASE_URL, authFetch, engagementId, latest.id) : null;
      if (requestId !== sequence.current) return;
      const start = activeEngagement?.period_start ?? "";
      setPack(packs.find((p) => p.effective_from <= start && start <= p.effective_to) ?? null);
      setLedgers(ledgerRows);
      setChallans(challanRows);
      setRun(latest);
      setStatements(statementRows);
      setForm26as(form26asRows);
      setClause34(schedule);
    } catch (err: unknown) {
      if (requestId === sequence.current) toast("Could not load TDS data", requestErrorMessage(err), "info");
    } finally {
      if (requestId === sequence.current) setLoading(false);
    }
  }, [authFetch, engagementId, activeEngagement?.period_start, toast]);

  useEffect(() => {
    void load();
  }, [load]);

  const act = async (label: string, fn: () => Promise<unknown>, title = "Working…") => {
    setWorking(title);
    try {
      await fn();
      toast(label);
      await load();
      return true;
    } catch (err: unknown) {
      toast(`${label} failed`, requestErrorMessage(err), "info");
      return false;
    } finally {
      setWorking(null);
    }
  };

  if (!activeEngagement || engagementId === null) {
    return (
      <Shell>
        <FlowRail active="analytics" />
        <PageHeader eyebrow="Direct tax" title="TDS reconciliation" />
        {sessionLoading ? (
          <div className="text-sm text-muted-foreground">Loading engagement…</div>
        ) : (
          <>
            <Empty text="No engagement yet. Create one in Setup to reconcile TDS." />
            <Link to="/setup" className="mt-3 inline-block text-[12px] text-teal hover:underline">
              Go to setup →
            </Link>
          </>
        )}
      </Shell>
    );
  }

  const upload = (what: string, files: File[], skipped: string[], fn: () => Promise<unknown>) => {
    if (skipped.length) toast(`${plural(skipped.length, "file")} skipped`, `Not a supported type: ${skipped.slice(0, 3).join(", ")}${skipped.length > 3 ? " …" : ""}`, "info");
    if (files.length) void act(`${plural(files.length, what)} uploaded`, fn, `Reading ${plural(files.length, what)}…`);
  };

  const remove = (row: SourceRow) => {
    if (!window.confirm(`Remove ${row.name}? The next TDS run will not use it; earlier runs keep their results.`)) return;
    void act(`${row.name} removed`, () => deleteTdsSource(BASE_URL, authFetch, engagementId, row.id));
  };

  const challanCount = challans.reduce((sum, c) => sum + c.row_count, 0);
  const challanTotal = challans.reduce((sum, c) => sum + c.rows.reduce((s2, r) => s2 + money(r.tax_amount), 0), 0);
  const latestAsOf = form26as.reduce<string | undefined>((max, f) => (f.meta.as_of && (!max || f.meta.as_of > max) ? f.meta.as_of : max), undefined);
  const latestStatement = new Map(statements.map((f) => [f.meta.quarter, f.id])); // listed oldest first, so the last upload per quarter wins

  const gaps = ledgerGaps(ledgers);
  const exceptions = run?.exceptions ?? [];
  const shown = exceptions.filter((e) => tdsView(e.code) === view);
  const viewTotals = exceptionTotals(shown);
  const excPages = Math.max(1, Math.ceil(shown.length / EXCEPTION_PAGE_SIZE));
  const excPageSafe = Math.min(excPage, excPages);
  const excSlice = shown.slice((excPageSafe - 1) * EXCEPTION_PAGE_SIZE, excPageSafe * EXCEPTION_PAGE_SIZE);
  const openIn = (v: TdsView) => exceptionTotals(exceptions.filter((e) => tdsView(e.code) === v)).open;
  const receivable = run?.summary.receivable ?? null;
  const yearEnd = run?.summary.year_end_payable ?? null;
  const natures = pack ? Object.entries(pack.natures) : [];

  const saveMapping = () => {
    if (!mapping || mapping.rationale.trim().length < 3) return;
    void act("Nature mapping saved", () =>
      setTdsNatureMapping(BASE_URL, authFetch, engagementId, { ledger_account_id: mapping.id, nature_code: mapping.value || null, rationale: mapping.rationale.trim() }),
    ).then((ok) => ok && setMapping(null));
  };

  const saveDisposition = () => {
    if (!disposition || disposition.rationale.trim().length < 3) return;
    void act("Exception updated", () =>
      updateTdsException(BASE_URL, authFetch, engagementId, disposition.id, { state: disposition.value as TdsExceptionState, rationale: disposition.rationale.trim() }),
    ).then((ok) => ok && setDisposition(null));
  };

  return (
    <Shell>
      <LoadingScreen title={working ?? (loading && !pack ? "Loading…" : null)} />
      <FlowRail active="analytics" />
      <PageHeader
        eyebrow="Direct tax"
        title="TDS reconciliation"
        desc="Starts from the books: TDS liability per deductee and nature of payment from Tally ledgers, matched to TDS deducted, uploaded challans and 26Q statements, with 201(1A) interest, 234E fees and the five reconciliation gates. Form 26AS checks TDS deducted from this entity. Output: Form 3CD Clause 34 and 21(b)."
        actions={
          <button
            onClick={() => void act("TDS run complete", () => createTdsRun(BASE_URL, authFetch, engagementId), "Matching TDS with the books…")}
            disabled={!canWrite || busy || !pack}
            title={canWrite ? undefined : "This role has read-only access to TDS"}
            className="flex items-center gap-1.5 rounded-md bg-teal px-3 py-2 text-sm font-semibold text-ink-900 hover:bg-teal/90 disabled:cursor-not-allowed disabled:opacity-50"
          >
            <Play className="size-4" /> Run TDS reconciliation
          </button>
        }
      />

      {pack && !pack.signed_off && (
        <div role="status" className="mb-4 flex items-start gap-2 rounded-md border border-high/40 bg-high/10 p-3 text-[12px]">
          <AlertTriangle className="mt-0.5 size-4 shrink-0 text-high" />
          <span>
            Rule pack <span className="mono">{pack.pack} {pack.version}</span> is not signed off by a CA. Rates and thresholds must be verified before results go into an issued audit.
          </span>
        </div>
      )}
      {!pack && !loading && <Empty text="No TDS rule pack covers this engagement's period start." />}

      <div className="mb-4">
        <SegTabs
          tabs={[
            { key: "26q", label: "26Q · TDS deducted by this entity", count: run ? openIn("26q") : undefined },
            { key: "challans", label: "Challans · TDS deposited", count: run ? openIn("challans") : undefined },
            { key: "26as", label: "26AS · TDS deducted from this entity", count: run ? openIn("26as") : undefined },
            { key: "ledgers", label: "Ledgers from Tally", count: gaps.partiesWithoutPan + gaps.unmappedExpenses || undefined },
          ]}
          cur={view}
          set={(v) => {
            setView(v);
            setExcPage(1);
          }}
        />
      </div>
      {view === "26q" && (
        <>
          <div className="grid gap-4 @lg:grid-cols-2 @5xl:grid-cols-4">
            <Stat label="TDS required (books)" value={run ? inr(money(run.summary.tds_required)) : "—"} sub={run ? `on ${inr(money(run.summary.liable_amount))} liable` : "Run to compute"} />
            <Stat label="TDS deducted" value={run ? inr(money(run.summary.tds_deducted)) : "—"} sub={run ? `challans ${inr(money(run.summary.challan_total))}` : undefined} />
            <Stat label="Deposit match" value={run ? matchRateLabel(run.summary.deposit_match_rate) : "—"} tone="success" sub="Deducted TDS covered by challans" />
            <Stat label="Open exceptions" value={run ? viewTotals.open : "—"} tone="high" sub={run ? `interest ${inr(viewTotals.interest)}` : undefined} />
          </div>
        </>
      )}
      {view === "challans" && (
        <div className="grid gap-4 @lg:grid-cols-2 @5xl:grid-cols-4">
          <Stat label="TDS deducted" value={run ? inr(money(run.summary.tds_deducted)) : "—"} sub={run ? undefined : "Run to compute"} />
          <Stat label="Challans" value={run ? inr(money(run.summary.challan_total)) : "—"} sub={plural(challanCount, "challan")} />
          <Stat label="Deposit match" value={run ? matchRateLabel(run.summary.deposit_match_rate) : "—"} tone="success" sub="Deducted TDS covered by challans" />
          <Stat label="Open exceptions" value={run ? viewTotals.open : "—"} tone="high" sub={run ? `interest ${inr(viewTotals.interest)}` : undefined} />
          {yearEnd && (
            <Stat
              label="TDS Payable at year end"
              value={yearEnd.payable === null ? "—" : inr(money(yearEnd.payable))}
              tone={yearEnd.difference !== null && money(yearEnd.difference) === 0 ? "success" : "high"}
              sub={yearEnd.payable === null ? `No closing balance for ${yearEnd.missing_balance.join(", ")}` : `challans ${yearEnd.from} to ${yearEnd.to}: ${inr(money(yearEnd.challans))}`}
            />
          )}
        </div>
      )}
      {view === "26as" && (
        <>
          <div className="grid gap-4 @lg:grid-cols-2 @5xl:grid-cols-4">
            <Stat label="TDS receivable (books)" value={receivable ? inr(money(receivable.books)) : "—"} sub={run ? undefined : "Run to compute"} />
            <Stat label="26AS credit" value={receivable?.form26as ? inr(money(receivable.form26as)) : "—"} sub={receivable?.as_of ? `downloaded ${receivable.as_of}` : "No 26AS read"} />
            <Stat label="Not final in 26AS" value={receivable ? inr(money(receivable.not_final)) : "—"} sub="Credits not yet booked final" />
            <Stat label="Open exceptions" value={run ? viewTotals.open : "—"} tone="high" />
          </div>
        </>
      )}

      {view !== "ledgers" && (
      <Card className="mt-4" title="Exceptions" action={run && <Chip>run #{run.id} · as of {run.config.as_of}</Chip>} pad={false}>
        {view === "26q" && gaps.unmappedExpenses > 0 && (
          <div className="border-b px-4 py-2 text-[12px] text-muted-foreground">
            {plural(gaps.unmappedExpenses, "expense ledger")} without a nature of payment, so their TDS is not checked.{" "}
            <button onClick={() => setView("ledgers")} className="text-teal hover:underline">
              Set natures in Ledgers from Tally
            </button>
          </div>
        )}
        {!run ? (
          <div className="p-4 text-[12px] text-muted-foreground">No run yet.</div>
        ) : shown.length === 0 ? (
          <div className="p-4 text-[12px] text-muted-foreground">{view === "26as"
              ? "No exceptions: 26AS credits agree with the TDS receivable in books."
              : view === "challans"
                ? "No exceptions: every deduction is covered by a challan deposited on time, and every challan is matched."
                : "No exceptions: books liability, deduction and 26Q statements agree."}</div>
        ) : (
          <>
            <div className="overflow-x-auto">
              <table className="w-full">
                <thead>
                  <tr className="border-b">
                    <Th>Code</Th>
                    <Th>Deductee / section</Th>
                    <Th>Period</Th>
                    <Th right>Amount</Th>
                    <Th right>Interest</Th>
                    <Th>Explanation</Th>
                    <Th>State</Th>
                  </tr>
                </thead>
                <tbody>
                  {excSlice.map((e: TdsException) => (
                    <tr key={e.id} className="border-b align-top last:border-0">
                      <Td>
                        <div className="font-medium">{tdsCodeLabel(e.code)}</div>
                        <div className="mono text-[11px] text-muted-foreground">owner: {e.owner}</div>
                      </Td>
                      <Td>
                        {e.party ?? "—"}
                        <div className="mono text-[11px] text-muted-foreground">{e.section ?? ""}</div>
                      </Td>
                      <Td mono>{e.period ?? "FY"}</Td>
                      <Td right mono>{inr(money(e.amount))}</Td>
                      <Td right mono>{money(e.interest) ? inr(money(e.interest)) : "—"}</Td>
                      <Td className="max-w-md text-[12px] text-muted-foreground">
                        {e.explanation}
                        {e.rationale && <div className="mt-1 text-foreground">Disposition: {e.rationale}</div>}
                      </Td>
                      <Td>
                        {disposition?.id === e.id ? (
                          <div className="flex min-w-56 flex-col gap-1">
                            <label className="sr-only" htmlFor={`state-${e.id}`}>State</label>
                            <select id={`state-${e.id}`} value={disposition.value} onChange={(ev) => setDisposition({ ...disposition, value: ev.target.value })} className={inputCls}>
                              {STATES.map((s) => (
                                <option key={s} value={s}>{s}</option>
                              ))}
                            </select>
                            <label className="sr-only" htmlFor={`rationale-${e.id}`}>Rationale</label>
                            <input id={`rationale-${e.id}`} value={disposition.rationale} onChange={(ev) => setDisposition({ ...disposition, rationale: ev.target.value })} placeholder="Rationale (required)" className={inputCls} />
                            <div className="flex gap-2">
                              <button onClick={saveDisposition} disabled={busy || disposition.rationale.trim().length < 3} className="text-[12px] font-semibold text-teal disabled:opacity-50">Save</button>
                              <button onClick={() => setDisposition(null)} className="text-[12px] text-muted-foreground">Cancel</button>
                            </div>
                          </div>
                        ) : (
                          <div className="flex flex-col items-start gap-1">
                            <Pill state={e.state} />
                            {canWrite && (
                              <button onClick={() => setDisposition({ id: e.id, value: e.state, rationale: "" })} className="text-[12px] text-teal hover:underline">
                                Disposition
                              </button>
                            )}
                          </div>
                        )}
                      </Td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {excPages > 1 && (
              <div className="flex items-center justify-between gap-2 border-t px-3 py-2 text-[12px] text-muted-foreground">
                <span>
                  {(excPageSafe - 1) * EXCEPTION_PAGE_SIZE + 1}–{Math.min(excPageSafe * EXCEPTION_PAGE_SIZE, shown.length)} of {shown.length}
                </span>
                <div className="flex items-center gap-2">
                  <button type="button" className={btnCls} disabled={excPageSafe <= 1} onClick={() => setExcPage(excPageSafe - 1)}>
                    Previous
                  </button>
                  <span>
                    Page {excPageSafe} of {excPages}
                  </span>
                  <button type="button" className={btnCls} disabled={excPageSafe >= excPages} onClick={() => setExcPage(excPageSafe + 1)}>
                    Next
                  </button>
                </div>
              </div>
            )}
          </>
        )}
      </Card>
      )}

      {view === "26q" && (
        <>
          <Card className="mt-4" title="Quarterly statements (26Q text / FVU)">
            <div className="space-y-3">
              {canWrite && (
                <div className="space-y-2">
                  <label className="flex items-center gap-2 text-[12px] text-muted-foreground">
                    Filed on
                    <input type="date" value={filedOn} onChange={(ev) => setFiledOn(ev.target.value)} className={inputCls} />
                  </label>
                  <FileDrop
                    accept=".txt,.fvu"
                    multiple={false}
                    disabled={busy || !filedOn}
                    hint={filedOn ? "One quarter's statement text file per upload." : "Set the filing date first."}
                    onFiles={(files, skipped) => upload("statement", files, skipped, () => uploadTdsStatement(BASE_URL, authFetch, engagementId, files[0], filedOn))}
                  />
                </div>
              )}
              {statements.length === 0 ? (
                <div className="text-[12px] text-muted-foreground">No 26Q statements yet.</div>
              ) : (
                <SourceList
                  rows={statements.map((f) => ({
                    id: f.id,
                    name: f.original_filename,
                    muted: f.id !== latestStatement.get(f.meta.quarter),
                    details: (
                      <>
                        {f.id !== latestStatement.get(f.meta.quarter) && <Chip>replaced</Chip>}
                        <Chip>
                          {f.meta.quarter} · due {f.meta.due_date} · filed {f.meta.filed_on}
                        </Chip>
                        <Chip>{plural(f.row_count, "row")}</Chip>
                      </>
                    ),
                  }))}
                  onRemove={canWrite ? remove : undefined}
                  disabled={busy}
                />
              )}
              <div className="text-[12px] text-muted-foreground">A revised statement replaces the earlier upload for that quarter.</div>
            </div>
          </Card>

          {run?.gates && (
            <Card className="mt-4" title="Reconciliation gates" action={<Pill state={run.reconciled ? "pass" : "fail"}>{run.reconciled ? "Reconciled" : "Not reconciled"}</Pill>}>
              <ul className="space-y-2 text-[12px]">
                {run.gates.map((g) => (
                  <li key={g.key} className="flex flex-wrap items-center gap-2">
                    <Pill state={gatePill(g.status)}>{g.status}</Pill>
                    <span className="font-medium">{g.label}</span>
                    <span className="text-muted-foreground">{g.detail}</span>
                  </li>
                ))}
              </ul>
              <p className="mt-2 text-[11px] text-muted-foreground">A failed gate is waived once every exception behind it is dispositioned. Column arithmetic can never be waived.</p>
            </Card>
          )}
        </>
      )}
      {view === "challans" && (
        <Card
          className="mt-4"
          title="Challans"
          action={
            challans.length > 0 && (
              <span className="text-[12px] text-muted-foreground">
                {plural(challans.length, "file")} · {plural(challanCount, "challan")} · {inr(challanTotal)}
              </span>
            )
          }
        >
          <div className="space-y-3">
            {canWrite && (
              <FileDrop
                accept=".csv,.xlsx,.pdf"
                disabled={busy}
                hint="OLTAS / TRACES export (CSV, XLSX) or e-Pay Tax challan receipts (PDF). Select or drop several at once."
                onFiles={(files, skipped) => upload("challan file", files, skipped, () => uploadTdsChallans(BASE_URL, authFetch, engagementId, files))}
              />
            )}
            {challans.length === 0 ? (
              <div className="text-[12px] text-muted-foreground">No challans yet. An export needs BSR Code, Date of Deposit, Challan Serial No, Section and TDS (or Total) columns; minor head 400 rows are skipped.</div>
            ) : (
              <SourceList
                rows={challans.map((c) => ({
                  id: c.id,
                  name: c.original_filename,
                  details: (
                    <>
                      <Chip>{c.row_count === 1 ? `${c.rows[0].section_code} · ${c.rows[0].deposit_date}` : plural(c.row_count, "challan")}</Chip>
                      <Chip>{inr(c.rows.reduce((sum, r) => sum + money(r.tax_amount), 0))}</Chip>
                    </>
                  ),
                }))}
                onRemove={canWrite ? remove : undefined}
                disabled={busy}
              />
            )}
          </div>
        </Card>
      )}
      {view === "26as" && (
        <>
          <Card className="mt-4" title="Form 26AS (TDS deducted from this entity)">
            <div className="space-y-3">
              {canWrite && (
                <div className="space-y-2">
                  <label className="flex items-center gap-2 text-[12px] text-muted-foreground">
                    Downloaded on
                    <input type="date" value={asOf} onChange={(ev) => setAsOf(ev.target.value)} className={inputCls} />
                  </label>
                  <label className="flex items-center gap-2 text-[12px] text-muted-foreground">
                    PDF password
                    <input
                      type="password"
                      autoComplete="off"
                      value={pdfPassword}
                      onChange={(ev) => setPdfPassword(ev.target.value)}
                      placeholder="Date of birth / incorporation (DDMMYYYY)"
                      className={`${inputCls} w-72`}
                    />
                  </label>
                  <FileDrop
                    accept=".txt,.pdf,.csv,.xlsx"
                    disabled={busy || !asOf}
                    hint={asOf ? "TRACES text file, 26AS PDF, or a CSV / XLSX conversion. Parts of one download can go together. The PDF password is used once and not stored." : "Set the download date first."}
                    onFiles={(files, skipped) => upload("26AS file", files, skipped, () => uploadTdsForm26as(BASE_URL, authFetch, engagementId, files, asOf, pdfPassword))}
                  />
                </div>
              )}
              {form26as.length === 0 ? (
                <div className="text-[12px] text-muted-foreground">No 26AS yet.</div>
              ) : (
                <SourceList
                  rows={form26as.map((f) => ({
                    id: f.id,
                    name: f.original_filename,
                    muted: f.meta.as_of !== latestAsOf,
                    details: (
                      <>
                        {f.meta.as_of !== latestAsOf && <Chip>superseded</Chip>}
                        <Chip>downloaded {f.meta.as_of}</Chip>
                        <Chip>{plural(f.row_count, "row")}</Chip>
                      </>
                    ),
                  }))}
                  onRemove={canWrite ? remove : undefined}
                  disabled={busy}
                />
              )}
              <div className="text-[12px] text-muted-foreground">Files with the latest download date are read together as one 26AS; earlier downloads are kept but not used.</div>
            </div>
          </Card>
        </>
      )}

      {view === "ledgers" && (
        <>
          <Card
            title="Ledger data from Tally"
            action={<Chip>{gaps.partiesWithoutPan} parties without PAN · {gaps.unmappedExpenses} unmapped expense ledgers</Chip>}
            pad={false}
          >
            {ledgers.length === 0 ? (
              <div className="p-4 text-[12px] text-muted-foreground">No ledger carries PAN or TDS details yet. Sync the company from the Tally connector; TDS fields come from the ledger masters.</div>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full">
                  <thead>
                    <tr className="border-b">
                      <Th>Ledger</Th>
                      <Th>Role</Th>
                      <Th>PAN</Th>
                      <Th>Deductee type</Th>
                      <Th>Tally nature of payment</Th>
                      <Th>Nature used</Th>
                    </tr>
                  </thead>
                  <tbody>
                    {ledgers.map((l) => (
                      <tr key={l.ledger_account_id} className="border-b align-top last:border-0">
                        <Td>
                          <div className="font-medium">{l.name}</div>
                          <div className="text-[11px] text-muted-foreground">{l.group_name}</div>
                        </Td>
                        <Td>{l.role === "tds_duty" ? "TDS ledger" : l.role}</Td>
                        <Td mono className={l.pan_missing ? "text-high" : ""}>{l.pan ?? (l.role === "party" ? "missing" : "—")}</Td>
                        <Td>{l.deductee_type ?? "—"}</Td>
                        <Td>{l.tally_nature_of_payment ?? "—"}</Td>
                        <Td>
                          {l.role !== "expense" ? (
                            "—"
                          ) : mapping?.id === l.ledger_account_id ? (
                            <div className="flex min-w-56 flex-col gap-1">
                              <label className="sr-only" htmlFor={`nature-${l.ledger_account_id}`}>Nature of payment</label>
                              <select id={`nature-${l.ledger_account_id}`} value={mapping.value} onChange={(ev) => setMapping({ ...mapping, value: ev.target.value })} className={inputCls}>
                                <option value="">Not applicable</option>
                                {natures.map(([code, n]) => (
                                  <option key={code} value={code}>{n.section} · {code}</option>
                                ))}
                              </select>
                              <label className="sr-only" htmlFor={`why-${l.ledger_account_id}`}>Rationale</label>
                              <input id={`why-${l.ledger_account_id}`} value={mapping.rationale} onChange={(ev) => setMapping({ ...mapping, rationale: ev.target.value })} placeholder="Why (required)" className={inputCls} />
                              <div className="flex gap-2">
                                <button onClick={saveMapping} disabled={busy || mapping.rationale.trim().length < 3} className="text-[12px] font-semibold text-teal disabled:opacity-50">Save</button>
                                <button onClick={() => setMapping(null)} className="text-[12px] text-muted-foreground">Cancel</button>
                              </div>
                            </div>
                          ) : (
                            <div className="flex flex-col items-start gap-1">
                              <span className={l.nature_code ? "" : "text-high"}>{l.nature_code ? `${l.section} · ${l.nature_code}` : l.mapping_source === "user" ? "Not applicable" : "Unmapped"}</span>
                              {l.mapping_source === "user" && <span className="text-[11px] text-muted-foreground">by user: {l.mapping_rationale}</span>}
                              {canWrite && (
                                <button onClick={() => setMapping({ id: l.ledger_account_id, value: l.nature_code ?? "", rationale: "" })} className="text-[12px] text-teal hover:underline">
                                  Change
                                </button>
                              )}
                            </div>
                          )}
                        </Td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Card>
        </>
      )}

      {view === "26q" && (
        <>
          {run?.liabilities && run.liabilities.length > 0 && (
            <Card className="mt-4" title="Liability by deductee and nature" pad={false}>
              <div className="overflow-x-auto">
                <table className="w-full">
                  <thead>
                    <tr className="border-b">
                      <Th>Deductee</Th>
                      <Th>Section</Th>
                      <Th right>Rate</Th>
                      <Th right>Booked</Th>
                      <Th right>Liable</Th>
                      <Th right>Required</Th>
                      <Th right>Deducted</Th>
                    </tr>
                  </thead>
                  <tbody>
                    {run.liabilities.map((row) => (
                      <tr key={`${row.party}-${row.nature_code}`} className="border-b last:border-0">
                        <Td>{row.party}</Td>
                        <Td mono>{row.section}</Td>
                        <Td right mono>
                          {row.rate}%{row.rate_basis !== "pack" && <span className="block text-[11px] text-high">{row.rate_basis === "206AA_no_pan" ? "206AA" : "lower rate"}</span>}
                        </Td>
                        <Td right mono>{inr(money(row.booked_amount))}</Td>
                        <Td right mono>{inr(money(row.liable_amount))}</Td>
                        <Td right mono>{inr(money(row.tds_required))}</Td>
                        <Td right mono>{inr(money(row.tds_deducted))}</Td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </Card>
          )}
          {run && clause34 && (
            <Card
              className="mt-4"
              title="Form 3CD Clause 34 and 21(b)"
              action={
                <button
                  onClick={() => void act("Clause 34 downloaded", async () => saveBlob(await exportTdsClause34(BASE_URL, authFetch, engagementId, run.id), `clause34-run-${run.id}.xlsx`), "Preparing the Excel file…")}
                  className="flex items-center gap-1 text-[12px] text-teal hover:underline"
                >
                  <Download className="size-3.5" /> Export XLSX
                </button>
              }
              pad={false}
            >
              {clause34.notes.map((note) => (
                <div key={note} className="border-b px-4 py-2 text-[12px] text-high">{note}</div>
              ))}
              <div className="overflow-x-auto">
                <table className="w-full">
                  <thead>
                    <tr className="border-b">
                      <Th>Section</Th>
                      <Th>Nature</Th>
                      <Th right>(4) Paid</Th>
                      <Th right>(5) Liable</Th>
                      <Th right>(7) Deducted at rate</Th>
                      <Th right>(9) Deducted below rate</Th>
                      <Th right>(10) Not deposited</Th>
                    </tr>
                  </thead>
                  <tbody>
                    {clause34.clause_34a.map((row) => (
                      <tr key={`${row.section}-${row.nature}`} className="border-b last:border-0">
                        <Td mono>{row.section}</Td>
                        <Td>{row.nature}</Td>
                        <Td right mono>{inr(money(row.col_4))}</Td>
                        <Td right mono>{inr(money(row.col_5))}</Td>
                        <Td right mono>{inr(money(row.col_7))}</Td>
                        <Td right mono>{inr(money(row.col_9))}</Td>
                        <Td right mono>{inr(money(row.col_10))}</Td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <div className="flex flex-wrap gap-4 px-4 py-3 text-[12px] text-muted-foreground">
                <span>34(b): {clause34.clause_34b.length} statements, {clause34.clause_34b.filter((r) => !r.all_transactions_reported).length} incomplete</span>
                <span>34(c): interest {inr(clause34.clause_34c.reduce((sum, r) => sum + money(r.interest_payable_201_1a), 0))} payable, {inr(clause34.clause_34c.reduce((sum, r) => sum + money(r.interest_paid), 0))} paid</span>
                <span>21(b): disallowance {inr(clause34.clause_21b.reduce((sum, r) => sum + money(r.disallowance), 0))}</span>
              </div>
            </Card>
          )}
        </>
      )}
    </Shell>
  );
}
