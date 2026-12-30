import { useCallback, useEffect, useRef, useState } from "react";
import { Link } from "wouter";
import { AlertTriangle, Download, Play } from "lucide-react";
import { Shell } from "../components/shell";
import { LoadingScreen } from "../components/LoadingScreen";
import { useSession } from "../components/session";
import { useToast } from "../components/toast";
import { Card, Chip, Empty, FlowRail, PageHeader, Pill, SegTabs, Stat, Th, Td } from "../components/ui/bits";
import { FileDrop, SourceList } from "../components/FileUploads";
import type { SourceRow } from "../components/FileUploads";
import {
  createPayrollRun,
  deletePayrollSource,
  exportPayrollTaxSchedule,
  getPayrollRun,
  getPayrollTaxSchedule,
  listPayrollLedgers,
  listPayrollRulePacks,
  listPayrollRuns,
  listPayrollSources,
  setPayrollLedgerMapping,
  updatePayrollException,
  uploadPayrollChallans,
  uploadPayrollRegister,
  uploadPayrollReturn,
} from "../audit-api";
import { canWriteAudit } from "../permissions";
import { BASE_URL, requestErrorMessage } from "../utils";
import { inr } from "../lib/format";
import { saveBlob } from "../lib/download";
import { plural } from "../lib/files";
import { SCHEME_LABELS, accountLines, booksRows, exceptionTotals, gatePill, money, monthsWithoutReturn, packFor, payrollCodeLabel, splitSources } from "../lib/live/payroll";
import type { PayrollException, PayrollExceptionState, PayrollLedger, PayrollRulePack, PayrollRun, PayrollScheme, PayrollSource, PayrollTaxSchedule } from "../lib/live/payroll";

const inputCls = "rounded-md border bg-elevated px-2 py-1.5 text-[12px] outline-none placeholder:text-muted-foreground focus:ring-2 focus:ring-teal/50";
const STATES: PayrollExceptionState[] = ["open", "reviewed", "resolved", "accepted"];
const ROLES: Array<{ value: PayrollLedger["role"]; label: string }> = [
  { value: "pf_payable", label: "PF payable" },
  { value: "esi_payable", label: "ESI payable" },
  { value: "pf_expense", label: "PF expense (employer)" },
  { value: "esi_expense", label: "ESI expense (employer)" },
  { value: "salary", label: "Salaries and wages" },
  { value: "none", label: "Not a payroll ledger" },
];
const SCHEMES: PayrollScheme[] = ["pf", "esi"];
type View = PayrollScheme | "ledgers" | "schedule";
type Draft = { id: number; value: string; rationale: string };
type SchemeData = { pack: PayrollRulePack | null; sources: PayrollSource[]; run: PayrollRun | null };
const EMPTY: Record<PayrollScheme, SchemeData> = { pf: { pack: null, sources: [], run: null }, esi: { pack: null, sources: [], run: null } };

export default function PayrollPage() {
  const { authFetch, user, activeEngagement, loading: sessionLoading } = useSession();
  const { toast } = useToast();
  const engagementId = activeEngagement?.id ?? null;
  const canWrite = canWriteAudit(user?.role ?? null);

  const [data, setData] = useState(EMPTY);
  const [ledgers, setLedgers] = useState<PayrollLedger[]>([]);
  const [schedule, setSchedule] = useState<PayrollTaxSchedule | null>(null);
  const [scheduleError, setScheduleError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [working, setWorking] = useState<string | null>(null); // what is running, for the loading screen
  const busy = working !== null;
  const [wageMonth, setWageMonth] = useState("");
  const [mapping, setMapping] = useState<Draft | null>(null);
  const [ledgerSearch, setLedgerSearch] = useState("");
  const [foundLedgers, setFoundLedgers] = useState<PayrollLedger[] | null>(null);
  const [disposition, setDisposition] = useState<Draft | null>(null);
  const [view, setView] = useState<View>(() => {
    const asked = new URLSearchParams(window.location.search).get("view");
    return asked === "esi" || asked === "ledgers" || asked === "schedule" ? asked : "pf";
  });
  const sequence = useRef(0);

  const load = useCallback(async () => {
    const requestId = ++sequence.current;
    if (engagementId === null) return;
    setLoading(true);
    try {
      const start = activeEngagement?.period_start ?? "";
      const [packs, ledgerRows, ...perScheme] = await Promise.all([
        listPayrollRulePacks(BASE_URL, authFetch),
        listPayrollLedgers(BASE_URL, authFetch, engagementId),
        ...SCHEMES.map(async (scheme): Promise<[PayrollSource[], PayrollRun | null]> => {
          const [sources, runs] = await Promise.all([listPayrollSources(BASE_URL, authFetch, engagementId, scheme), listPayrollRuns(BASE_URL, authFetch, engagementId, scheme)]);
          return [sources, runs[0] ? await getPayrollRun(BASE_URL, authFetch, engagementId, scheme, runs[0].id) : null];
        }),
      ]);
      if (requestId !== sequence.current) return;
      const next = { ...EMPTY };
      SCHEMES.forEach((scheme, i) => {
        const [sources, run] = perScheme[i];
        next[scheme] = { pack: packFor(packs, scheme, start), sources, run };
      });
      setData(next);
      setLedgers(ledgerRows);
      setFoundLedgers(null);
      // The schedule can be refused on its own (a run used a rule pack since replaced), so it must not hold back the rest of the page.
      let built: PayrollTaxSchedule | null = null;
      let refused: string | null = null;
      if (perScheme.some(([, run]) => run)) {
        try {
          built = await getPayrollTaxSchedule(BASE_URL, authFetch, engagementId);
        } catch (err: unknown) {
          refused = requestErrorMessage(err);
        }
      }
      if (requestId !== sequence.current) return;
      setSchedule(built);
      setScheduleError(refused);
    } catch (err: unknown) {
      if (requestId === sequence.current) toast("Could not load PF and ESI data", requestErrorMessage(err), "info");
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
        <PageHeader eyebrow="Payroll compliance" title="PF & ESI audit" />
        {sessionLoading ? (
          <div className="text-sm text-muted-foreground">Loading engagement…</div>
        ) : (
          <>
            <Empty text="No engagement yet. Create one in Setup to audit PF and ESI." />
            <Link to="/setup" className="mt-3 inline-block text-[12px] text-teal hover:underline">
              Go to setup →
            </Link>
          </>
        )}
      </Shell>
    );
  }

  const scheme: PayrollScheme = view === "esi" ? "esi" : "pf";
  const labels = SCHEME_LABELS[scheme];
  const { pack, sources, run } = data[scheme];
  const { register, returns, challans } = splitSources(sources);
  const missingReturns = monthsWithoutReturn(sources);
  const canRun = register.length > 0 || returns.length > 0 || ledgers.some((l) => l.role === `${scheme}_payable`);
  const books = booksRows(run?.summary.books);
  const exceptions = run?.exceptions ?? [];
  const totals = exceptionTotals(exceptions);
  const openIn = (s: PayrollScheme) => exceptionTotals(data[s].run?.exceptions ?? []).open;

  const upload = (what: string, files: File[], skipped: string[], fn: () => Promise<unknown>) => {
    if (skipped.length) toast(`${plural(skipped.length, "file")} skipped`, `Not a supported type: ${skipped.slice(0, 3).join(", ")}${skipped.length > 3 ? " …" : ""}`, "info");
    if (files.length) void act(`${plural(files.length, what)} uploaded`, fn, `Reading ${plural(files.length, what)}…`);
  };

  // One request per file; reload even when a later file fails, so the ones already stored show.
  const uploadReturns = async (files: File[]) => {
    try {
      for (const file of files) await uploadPayrollReturn(BASE_URL, authFetch, engagementId, scheme, file, file.name.toLowerCase().endsWith(".pdf") ? "" : wageMonth);
    } catch (err: unknown) {
      await load();
      throw err;
    }
  };

  const remove = (row: SourceRow) => {
    if (!window.confirm(`Remove ${row.name}? The next run will not use it; earlier runs keep their results.`)) return;
    void act(`${row.name} removed`, () => deletePayrollSource(BASE_URL, authFetch, engagementId, scheme, row.id));
  };

  const saveDisposition = () => {
    if (!disposition || disposition.rationale.trim().length < 3) return;
    void act("Exception updated", () =>
      updatePayrollException(BASE_URL, authFetch, engagementId, scheme, disposition.id, { state: disposition.value as PayrollExceptionState, rationale: disposition.rationale.trim() }),
    ).then((ok) => ok && setDisposition(null));
  };

  const saveMapping = () => {
    if (!mapping || mapping.rationale.trim().length < 3) return;
    void act("Ledger mapping saved", () =>
      setPayrollLedgerMapping(BASE_URL, authFetch, engagementId, { ledger_account_id: mapping.id, role: mapping.value as PayrollLedger["role"], rationale: mapping.rationale.trim() }),
    ).then((ok) => ok && setMapping(null));
  };

  const findLedgers = async (ev: React.FormEvent) => {
    ev.preventDefault();
    if (!ledgerSearch.trim()) return setFoundLedgers(null);
    setWorking("Searching the ledgers…");
    try {
      setFoundLedgers(await listPayrollLedgers(BASE_URL, authFetch, engagementId, ledgerSearch.trim()));
    } catch (err: unknown) {
      toast("Ledger search failed", requestErrorMessage(err), "info");
    } finally {
      setWorking(null);
    }
  };

  const download = () =>
    void act("Tax schedule downloaded", async () => saveBlob(await exportPayrollTaxSchedule(BASE_URL, authFetch, engagementId), `payroll-tax-schedule-${engagementId}.xlsx`), "Preparing the tax schedule…");

  const sourceRows = (rows: PayrollSource[], details: (s: PayrollSource) => React.ReactNode): SourceRow[] =>
    rows.map((s) => ({ id: s.id, name: s.original_filename, details: details(s) }));

  return (
    <Shell>
      <LoadingScreen title={working ?? (loading && !pack ? "Loading…" : null)} />
      <FlowRail active="analytics" />
      <PageHeader
        eyebrow="Payroll compliance"
        title="PF & ESI audit"
        desc="Per employee and month: what the Code on Social Security requires, what payroll deducted, what the ECR or ESI contribution file shows and what the challans paid, with interest, estimated damages and the tax-audit disallowance. Output: Form 3CD clause 20(b) and 26, or Form 26 clause 27(b) and 32(a)."
        actions={
          (view === "pf" || view === "esi") && (
            <button
              onClick={() => void act(`${labels.name} run complete`, () => createPayrollRun(BASE_URL, authFetch, engagementId, scheme), `Checking ${labels.name} against the books…`)}
              disabled={!canWrite || busy || !pack || !canRun}
              title={!canWrite ? `This role has read-only access to ${labels.name}` : !canRun ? `Upload the payroll register or an ${labels.returnName}, or import books with a ${labels.name} payable ledger` : undefined}
              className="flex items-center gap-1.5 rounded-md bg-teal px-3 py-2 text-sm font-semibold text-ink-900 hover:bg-teal/90 disabled:cursor-not-allowed disabled:opacity-50"
            >
              <Play className="size-4" /> Run {labels.name} audit
            </button>
          )
        }
      />

      <div className="mb-4">
        <SegTabs
          tabs={[
            { key: "pf" as View, label: "PF", count: data.pf.run ? openIn("pf") : undefined },
            { key: "esi" as View, label: "ESI", count: data.esi.run ? openIn("esi") : undefined },
            { key: "ledgers" as View, label: "Payroll ledgers", count: ledgers.length || undefined },
            { key: "schedule" as View, label: "Tax-audit schedule" },
          ]}
          cur={view}
          set={(v) => {
            setView(v);
            setWageMonth(""); // a month set for one scheme's return must not carry over to the other's
          }}
        />
      </div>

      {(view === "pf" || view === "esi") && (
        <>
          {pack && !pack.signed_off && (
            <div role="status" className="mb-4 flex items-start gap-2 rounded-md border border-high/40 bg-high/10 p-3 text-[12px]">
              <AlertTriangle className="mt-0.5 size-4 shrink-0 text-high" />
              <span>
                Rule pack <span className="mono">{pack.pack} {pack.version}</span> is not signed off by a CA. Rates, ceilings and damages must be verified before results go into an issued audit.
              </span>
            </div>
          )}
          {pack && run && run.pack.version !== pack.version && (
            <div role="status" className="mb-4 rounded-md border p-3 text-[12px]">
              These results used rule pack <span className="mono">{run.pack.version}</span>; <span className="mono">{pack.version}</span> is now installed. Run the {labels.name} audit again to update them.
            </div>
          )}
          {run?.summary.has_register === false && (
            <div role="status" className="mb-4 rounded-md border p-3 text-[12px]">
              No payroll register was used. The payroll comes from the {labels.returnName}, and from the books for months without one.{" "}
              {scheme === "pf" ? "Deductions were tested on the wages in the ECR, so employees left out of the ECR are not seen." : "Deductions per employee were not tested."}
            </div>
          )}
          {!pack && !loading && <Empty text={`No ${labels.name} rule pack covers this engagement's period start.`} />}

          <div className="grid gap-4 @lg:grid-cols-2 @5xl:grid-cols-4">
            <Stat label="Contributions due" value={run ? inr(money(run.summary.employee_share) + money(run.summary.employer_share)) : "—"} sub={run ? `${run.summary.employees ? `${plural(run.summary.employees, "employee")} · ` : ""}${plural(run.summary.months, "month")}` : "Run to compute"} />
            <Stat label={view === "pf" ? "Contributions deposited" : "Deposited"} value={run ? inr(money(run.summary.deposited)) : "—"} sub={`${plural(challans.reduce((n, c) => n + c.row_count, 0), "challan")}`} />
            <Stat label="Interest and damages" value={run ? inr(money(run.summary.interest) + money(run.summary.damages_estimate)) : "—"} tone="high" sub={run ? `damages ${inr(money(run.summary.damages_estimate))} (estimate)` : undefined} />
            <Stat label="Employee share disallowed" value={run ? inr(money(run.summary.disallowed_employee_share)) : "—"} tone="high" sub={run ? `${totals.open} open exceptions` : undefined} />
          </div>

          <Card className="mt-4" title="Exceptions" action={run && <Chip>run #{run.id} · as of {run.config.as_of}</Chip>} pad={false}>
            {!run ? (
              <div className="p-4 text-[12px] text-muted-foreground">No run yet.</div>
            ) : exceptions.length === 0 ? (
              <div className="p-4 text-[12px] text-muted-foreground">No exceptions: deductions, the {labels.returnName}, challans{run.summary.books ? " and the books" : ""} agree.</div>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full">
                  <thead>
                    <tr className="border-b">
                      <Th>Code</Th>
                      <Th>Employee</Th>
                      <Th>Month</Th>
                      <Th right>Amount</Th>
                      <Th right>Interest</Th>
                      <Th right>Damages</Th>
                      <Th>Explanation</Th>
                      <Th>State</Th>
                    </tr>
                  </thead>
                  <tbody>
                    {exceptions.map((e: PayrollException) => (
                      <tr key={e.id} className="border-b align-top last:border-0">
                        <Td>
                          <div className="font-medium">{payrollCodeLabel(e.code)}</div>
                          <div className="mono text-[11px] text-muted-foreground">owner: {e.owner}</div>
                        </Td>
                        <Td>
                          {e.employee_name ?? e.employee_id ?? "—"}
                          {e.uan && <div className="mono text-[11px] text-muted-foreground">{labels.member} {e.uan}</div>}
                        </Td>
                        <Td mono>{e.period ?? "FY"}</Td>
                        <Td right mono>{inr(money(e.amount))}</Td>
                        <Td right mono>{money(e.interest) ? inr(money(e.interest)) : "—"}</Td>
                        <Td right mono>{money(e.damages) ? inr(money(e.damages)) : "—"}</Td>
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
            )}
          </Card>

          {run && run.gates.length > 0 && (
            <Card className="mt-4" title="Gates" action={<Pill state={run.reconciled ? "pass" : "fail"}>{!run.reconciled ? "Not reconciled" : run.summary.books ? "Reconciled" : "Reconciled, books not checked"}</Pill>}>
              <ul className="space-y-2 text-[12px]">
                {run.gates.map((g) => (
                  <li key={g.key} className="flex flex-wrap items-center gap-2">
                    <Pill state={gatePill(g.status)}>{g.status}</Pill>
                    <span className="font-medium">{g.label}</span>
                    <span className="text-muted-foreground">{g.detail}</span>
                  </li>
                ))}
              </ul>
              <p className="mt-2 text-[11px] text-muted-foreground">
                A failed gate is waived once every exception behind it is dispositioned. A missing return can never be waived.
                {!run.summary.books && ` No ${labels.name} payable ledger was found in the books, so the books are not checked. If one has another name, find it under Payroll ledgers.`}
              </p>
            </Card>
          )}

          {run?.liabilities && run.liabilities.length > 0 && (
            <Card className="mt-4" title="Month by month" pad={false}>
              <div className="overflow-x-auto">
                <table className="w-full">
                  <thead>
                    <tr className="border-b">
                      <Th>Month</Th>
                      <Th right>Employees</Th>
                      <Th right>Employee share</Th>
                      <Th right>Employer share</Th>
                      <Th right>Deposited</Th>
                      {view === "pf" && <Th>By challan account</Th>}
                      <Th>Due</Th>
                      <Th>Paid</Th>
                      <Th>{labels.returnName}</Th>
                    </tr>
                  </thead>
                  <tbody>
                    {run.liabilities.map((row) => (
                      <tr key={row.month} className="border-b last:border-0">
                        <Td mono>{row.month}</Td>
                        <Td right mono>{row.source === "books" || row.source === "challan" ? "—" : row.employees}</Td>
                        <Td right mono>{inr(money(row.employee_share))}{row.employee_share_estimated && " (est.)"}</Td>
                        <Td right mono>{inr(money(row.employer_share))}</Td>
                        <Td right mono>{inr(money(row.deposited))}</Td>
                        {view === "pf" && (
                          <Td>
                            {accountLines(row, inr).map((line) => (
                              <div key={line.label} className={`mono whitespace-nowrap text-[11px] ${line.short ? "font-medium text-high" : "text-muted-foreground"}`}>
                                {line.label}: {line.text}{line.short && " (short)"}
                              </div>
                            ))}
                          </Td>
                        )}
                        <Td mono>{row.due_date}</Td>
                        <Td mono>{row.paid_on ?? "—"}</Td>
                        <Td>{row.has_return ? "Loaded" : row.source === "books" ? "Missing: dues are from the books" : "Missing"}</Td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </Card>
          )}

          {books.length > 0 && (
            <Card className="mt-4" title="Books against challans" action={<Chip>{run?.summary.books?.basis === "trial_balance" ? "trial balance: year only" : "from vouchers"}</Chip>} pad={false}>
              <div className="overflow-x-auto">
                <table className="w-full">
                  <thead>
                    <tr className="border-b">
                      <Th>Month</Th>
                      <Th right>Salaries</Th>
                      <Th right>{labels.name} credited</Th>
                      <Th right>Employee share</Th>
                      <Th right>Employer share</Th>
                      <Th right>Paid in the books</Th>
                      <Th right>Challans paid</Th>
                      <Th right>Difference</Th>
                    </tr>
                  </thead>
                  <tbody>
                    {books.map((row) => {
                      const difference = money(row.paid) - money(row.challans);
                      return (
                        <tr key={row.month} className={`border-b last:border-0 ${row.month === "Total" ? "font-medium" : ""}`}>
                          <Td mono className="whitespace-nowrap">{row.month}</Td>
                          <Td right mono>{inr(money(row.salary))}</Td>
                          <Td right mono>{inr(money(row.credited))}</Td>
                          <Td right mono>{inr(money(row.employee_share))}{row.estimated && " (est.)"}</Td>
                          <Td right mono>{inr(money(row.employer_share))}</Td>
                          <Td right mono>{inr(money(row.paid))}</Td>
                          <Td right mono>{inr(money(row.challans))}</Td>
                          <Td right mono className={Math.abs(difference) >= 1 ? "text-high" : undefined}>{inr(difference)}</Td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
              {run?.summary.books?.closing_payable != null && run.summary.books.expected_payable != null && (
                <p className="border-t px-4 py-2 text-[12px]">
                  Payable at year end: <span className="mono">{inr(money(run.summary.books.closing_payable))}</span> in the books, <span className="mono">{inr(money(run.summary.books.expected_payable))}</span> due and not yet paid per the challans.
                </p>
              )}
              <p className="border-t px-4 py-2 text-[11px] text-muted-foreground">
                Payments and challans are placed in the month they were paid, whatever their wage month. The employee share is what was credited less the employer's expense; "est." means the books have no usable employer expense, so it is split by the statutory rates.
              </p>
            </Card>
          )}

          <div className="mt-4 grid gap-4 @5xl:grid-cols-3">
            <Card title="Payroll register" action={<span className="text-[11px] text-muted-foreground">shared by PF and ESI</span>}>
              <div className="space-y-3">
                {canWrite && (
                  <FileDrop
                    accept=".csv,.xlsx,.pdf"
                    disabled={busy}
                    hint="Optional. One row per employee per month: employee code, month (a column, or named in the title), gross, basic + DA, UAN, PF deducted, IP number, ESI deducted. A PDF must be a plain table with one line per employee."
                    onFiles={(files, skipped) => upload("register file", files, skipped, () => uploadPayrollRegister(BASE_URL, authFetch, engagementId, files))}
                  />
                )}
                {register.length === 0 ? (
                  <div className="text-[12px] text-muted-foreground">No register yet.</div>
                ) : (
                  <SourceList rows={sourceRows(register, (s) => <Chip>{plural(s.row_count, "row")}</Chip>)} onRemove={canWrite ? remove : undefined} disabled={busy} />
                )}
              </div>
            </Card>
            <Card title={`${labels.returnName}s`}>
              <div className="space-y-3">
                {canWrite && (
                  <div className="space-y-2">
                    <label className="flex items-center gap-2 text-[12px] text-muted-foreground">
                      Wage month (not needed for a PDF)
                      <input type="month" value={wageMonth} onChange={(ev) => setWageMonth(ev.target.value)} className={inputCls} />
                    </label>
                    <FileDrop
                      accept={wageMonth ? (scheme === "pf" ? ".pdf,.txt" : ".pdf,.csv,.xlsx") : ".pdf"}
                      disabled={busy}
                      hint={scheme === "pf" ? "ECR statements from the EPFO portal (PDF), any number at once. For an ECR 2.0 text file, set its wage month first." : "ESIC contribution history or monthly contribution details (PDF), any number at once. For a monthly contribution file (XLSX, CSV), set its wage month first."}
                      onFiles={(files, skipped) => upload(labels.returnName, files, skipped, () => uploadReturns(files))}
                    />
                  </div>
                )}
                {returns.length === 0 ? (
                  <div className="text-[12px] text-muted-foreground">No {labels.returnName} yet.</div>
                ) : (
                  <SourceList rows={sourceRows(returns, (s) => (<><Chip>{s.meta.wage_month}</Chip><Chip>{plural(s.row_count, "member")}</Chip></>))} onRemove={canWrite ? remove : undefined} disabled={busy} />
                )}
                {missingReturns.length > 0 && <div className="text-[12px] text-high">No {labels.returnName} for {missingReturns.join(", ")}.</div>}
              </div>
            </Card>
            <Card title="Challans">
              <div className="space-y-3">
                {canWrite && (
                  <FileDrop
                    accept=".pdf,.csv,.xlsx"
                    disabled={busy}
                    hint={labels.challanHint}
                    onFiles={(files, skipped) => upload("challan file", files, skipped, () => uploadPayrollChallans(BASE_URL, authFetch, engagementId, scheme, files))}
                  />
                )}
                {challans.length === 0 ? (
                  <div className="text-[12px] text-muted-foreground">No challans yet.</div>
                ) : (
                  <SourceList rows={sourceRows(challans, (s) => <Chip>{plural(s.row_count, "challan")}</Chip>)} onRemove={canWrite ? remove : undefined} disabled={busy} />
                )}
              </div>
            </Card>
          </div>
        </>
      )}

      {view === "ledgers" && (
        <Card title="Payroll ledgers" pad={false}>
          <div className="border-b px-4 py-2 text-[12px] text-muted-foreground">
            The payroll is built from these ledgers: PF and ESI payables, the employer's PF and ESI expense, and salaries. They are found by name and group. Change a role if the name does not say it, or set it to "Not a payroll ledger". Mappings apply to the whole entity.
          </div>
          {canWrite && (
            <form onSubmit={(ev) => void findLedgers(ev)} className="flex flex-wrap items-center gap-2 border-b px-4 py-2">
              <label htmlFor="ledger-search" className="text-[12px]">Ledger missing from this list?</label>
              <input id="ledger-search" value={ledgerSearch} onChange={(ev) => setLedgerSearch(ev.target.value)} maxLength={200} placeholder="Part of the ledger name" className={inputCls} />
              <button type="submit" disabled={busy || !ledgerSearch.trim()} className="text-[12px] font-semibold text-teal disabled:opacity-50">Find</button>
              {foundLedgers && (
                <span role="status" className="text-[12px] text-muted-foreground">
                  {foundLedgers.length === 0 ? "No other ledger has that in its name." : foundLedgers.length === 50 ? "First 50 matches are at the end of the list. Type more of the name to narrow them." : `${plural(foundLedgers.length, "other ledger")} found, at the end of the list.`}
                </span>
              )}
            </form>
          )}
          {ledgers.length === 0 && !foundLedgers?.length ? (
            <div className="p-4 text-[12px] text-muted-foreground">No payroll ledger found. Import the books first, or find the ledger by its name.</div>
          ) : (
            <table className="w-full">
              <thead>
                <tr className="border-b">
                  <Th>Ledger</Th>
                  <Th>Group</Th>
                  <Th>Role</Th>
                  <Th>Source</Th>
                </tr>
              </thead>
              <tbody>
                {[...ledgers, ...(foundLedgers ?? [])].map((l) => (
                  <tr key={l.ledger_account_id} className="border-b align-top last:border-0">
                    <Td>{l.name}</Td>
                    <Td className="text-muted-foreground">{l.group_name ?? "—"}</Td>
                    <Td>
                      {mapping?.id === l.ledger_account_id ? (
                        <div className="flex min-w-56 flex-col gap-1">
                          <label className="sr-only" htmlFor={`role-${l.ledger_account_id}`}>Role</label>
                          <select id={`role-${l.ledger_account_id}`} value={mapping.value} onChange={(ev) => setMapping({ ...mapping, value: ev.target.value })} className={inputCls}>
                            {ROLES.map((r) => (
                              <option key={r.value} value={r.value}>{r.label}</option>
                            ))}
                          </select>
                          <label className="sr-only" htmlFor={`why-${l.ledger_account_id}`}>Rationale</label>
                          <input id={`why-${l.ledger_account_id}`} value={mapping.rationale} onChange={(ev) => setMapping({ ...mapping, rationale: ev.target.value })} placeholder="Rationale (required)" className={inputCls} />
                          <div className="flex gap-2">
                            <button onClick={saveMapping} disabled={busy || mapping.rationale.trim().length < 3} className="text-[12px] font-semibold text-teal disabled:opacity-50">Save</button>
                            <button onClick={() => setMapping(null)} className="text-[12px] text-muted-foreground">Cancel</button>
                          </div>
                        </div>
                      ) : (
                        <div className="flex flex-col items-start gap-1">
                          <span>{ROLES.find((r) => r.value === l.role)?.label ?? l.role}</span>
                          {canWrite && (
                            <button onClick={() => setMapping({ id: l.ledger_account_id, value: l.role, rationale: "" })} className="text-[12px] text-teal hover:underline">
                              Change
                            </button>
                          )}
                        </div>
                      )}
                    </Td>
                    <Td className="text-[12px] text-muted-foreground">{l.mapping_source === "user" ? `Mapped: ${l.mapping_rationale}` : l.mapping_source === "name" ? "From the ledger name" : "Found by search"}</Td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Card>
      )}

      {view === "schedule" && (
        <>
          {!schedule ? (
            <Empty text={scheduleError ?? "Run PF or ESI first: the schedule is built from the latest run of each."} />
          ) : (
            <>
              <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
                <div className="text-[12px] text-muted-foreground">
                  Employee share: <span className="font-medium text-foreground">{schedule.employee_form}</span> (s.{schedule.employee_section}) · Employer share:{" "}
                  <span className="font-medium text-foreground">{schedule.employer_form}</span> (s.{schedule.employer_section})
                </div>
                <button onClick={download} disabled={busy} className="flex items-center gap-1.5 rounded-md border px-3 py-1.5 text-[12px] hover:bg-elevated disabled:opacity-50">
                  <Download className="size-4" /> Download XLSX
                </button>
              </div>
              <div className="grid gap-4 @lg:grid-cols-2">
                {schedule.totals.map((t) => (
                  <Stat key={t.fund} label={t.fund} value={inr(money(t.employee_disallowed))} tone={money(t.employee_disallowed) ? "high" : "success"} sub={`employee share disallowed · employer ${inr(money(t.employer_disallowed))}`} />
                ))}
              </div>
              <Card className="mt-4" title="Employee share" pad={false}>
                <div className="overflow-x-auto">
                  <table className="w-full">
                    <thead>
                      <tr className="border-b">
                        <Th>Fund</Th>
                        <Th>Month</Th>
                        <Th right>Sum received</Th>
                        <Th>Due date</Th>
                        <Th right>Paid</Th>
                        <Th>Date of payment</Th>
                        <Th right>Disallowed</Th>
                      </tr>
                    </thead>
                    <tbody>
                      {schedule.employee.map((r) => (
                        <tr key={`${r.scheme}-${r.month}`} className="border-b last:border-0">
                          <Td>{r.fund}</Td>
                          <Td mono>{r.month}</Td>
                          <Td right mono>{inr(money(r.sum_received))}</Td>
                          <Td mono>{r.due_date}</Td>
                          <Td right mono>{inr(money(r.amount_paid))}</Td>
                          <Td mono>{r.date_of_payment ?? "—"}</Td>
                          <Td right mono>{money(r.disallowed) ? inr(money(r.disallowed)) : "—"}</Td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </Card>
              <Card className="mt-4" title="Employer share" pad={false}>
                <div className="overflow-x-auto">
                  <table className="w-full">
                    <thead>
                      <tr className="border-b">
                        <Th>Fund</Th>
                        <Th>Month</Th>
                        <Th right>Contribution</Th>
                        <Th>Pay by</Th>
                        <Th>Paid in full on</Th>
                        <Th right>Disallowed</Th>
                      </tr>
                    </thead>
                    <tbody>
                      {schedule.employer.map((r) => (
                        <tr key={`${r.scheme}-${r.month}`} className="border-b last:border-0">
                          <Td>{r.fund}</Td>
                          <Td mono>{r.month}</Td>
                          <Td right mono>{inr(money(r.employer_share))}</Td>
                          <Td mono>{r.test_date}</Td>
                          <Td mono>{r.date_of_payment ?? "—"}</Td>
                          <Td right mono>{money(r.disallowed) ? inr(money(r.disallowed)) : "—"}</Td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </Card>
              {schedule.notes.length > 0 && (
                <Card className="mt-4" title="Notes">
                  <ul className="list-disc space-y-1 pl-5 text-[12px] text-muted-foreground">
                    {schedule.notes.map((n) => (
                      <li key={n}>{n}</li>
                    ))}
                  </ul>
                </Card>
              )}
            </>
          )}
        </>
      )}
    </Shell>
  );
}
