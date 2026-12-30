import { Fragment, useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { FormEvent } from "react";
import { Link, useParams } from "wouter";
import { Shell } from "../components/shell";
import { LoadingScreen } from "../components/LoadingScreen";
import { useSession } from "../components/session";
import { useToast } from "../components/toast";
import { Card, Chip, Empty, FlowRail, PageHeader, Pill, Progress, StateFlow, Stat, Th, Td, SegTabs } from "../components/ui/bits";
import {
  addReconciliationBooks,
  createReconciliation,
  discardReconciliation,
  exportReconciliation,
  getReconciliation,
  importReconciliation,
  isReconciliationKind,
  listBankLedgers,
  listReconciliations,
  runReconciliation,
  transitionReconciliation,
  updateReconciliationException,
} from "../audit-api";
import { canWriteAudit } from "../permissions";
import { BASE_URL, requestErrorMessage } from "../utils";
import {
  RECON_GUIDES,
  RECON_KIND_OPTIONS,
  bankStatementLines,
  bookFileLabel,
  booksFileRequired,
  canDiscardRecon,
  exceptionReasonCounts,
  exceptionRows,
  groupReconRows,
  fileNotes,
  matchNotes,
  isEvidenceOnly,
  needsBooksFile,
  TALLY_BOOK_KINDS,
  nextReconStatuses,
  parseRowsJson,
  reconCode,
  reconKindLabel,
  reconRow,
  reconStats,
  reconTransitionAllowed,
  returnSummaries,
  sourceFileLabel,
} from "../lib/live/reconciliations";
import type { ReconGuide } from "../lib/live/reconciliations";
import { saveBlob } from "../lib/download";
import type { BankLedger, Reconciliation, ReconciliationKind, ReconciliationStatus } from "../types";
import { inr } from "../lib/format";
import { cn } from "@/lib/utils";
import { plural } from "../lib/files";
import { formatBytes } from "../lib/live/evidence";
import { FileDrop, SourceList } from "../components/FileUploads";
import { ArrowLeft, ArrowRight, Check, Download, FileUp, GitCompareArrows, Settings2, Trash2, Upload } from "lucide-react";

const inputCls = "w-full rounded-md border bg-elevated px-2 py-1.5 text-[12px] outline-none placeholder:text-muted-foreground focus:ring-2 focus:ring-teal/50";
const labelCls = "flex flex-col gap-1 text-[12px] text-muted-foreground";

const newIdempotencyKey = () => (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function" ? crypto.randomUUID() : `${Date.now()}-${Math.random()}`);

export default function ReconciliationsPage() {
  const { authFetch, user, activeEngagement, loading: sessionLoading } = useSession();
  const { toast } = useToast();
  const engagementId = activeEngagement?.id ?? null;
  const engagementRef = useRef(engagementId);
  engagementRef.current = engagementId;
  const canWrite = canWriteAudit(user?.role ?? null);

  const [recons, setRecons] = useState<Reconciliation[]>([]);
  const [loading, setLoading] = useState(false);
  const [showDiscarded, setShowDiscarded] = useState(false);
  const [panel, setPanel] = useState(false);
  const [mode, setMode] = useState<"files" | "rows">("files");
  const [kind, setKind] = useState<ReconciliationKind>("gst_2b_purchases");
  const [sourceFiles, setSourceFiles] = useState<File[]>([]);
  const [bookFiles, setBookFiles] = useState<File[]>([]);
  const [bankLedgers, setBankLedgers] = useState<BankLedger[]>([]);
  const [bookLedgerId, setBookLedgerId] = useState<number | null>(null);
  const [amountTolerance, setAmountTolerance] = useState("0.01");
  const [sourceJson, setSourceJson] = useState("");
  const [bookJson, setBookJson] = useState("");
  const [idempotencyKey, setIdempotencyKey] = useState(newIdempotencyKey);
  const [fileInputs, setFileInputs] = useState(0);
  const [importing, setImporting] = useState(false);
  const requestSequence = useRef(0);

  const load = useCallback(async () => {
    const requestId = ++requestSequence.current;
    if (engagementId === null) {
      setRecons([]);
      setLoading(false);
      return;
    }
    setLoading(true);
    try {
      const rows = await listReconciliations(BASE_URL, authFetch, engagementId, showDiscarded);
      if (requestId === requestSequence.current) setRecons(rows);
    } catch (err: unknown) {
      if (requestId === requestSequence.current) {
        setRecons([]);
        toast("Could not load reconciliations", requestErrorMessage(err), "info");
      }
    } finally {
      if (requestId === requestSequence.current) setLoading(false);
    }
  }, [authFetch, engagementId, showDiscarded, toast]);

  useEffect(() => {
    setPanel(false);
    void load();
  }, [load]);

  // The books side of a bank reconciliation can be an imported bank ledger instead of a file.
  useEffect(() => {
    setBookLedgerId(null);
    if (!panel || kind !== "bank" || engagementId === null) return;
    let live = true;
    listBankLedgers(BASE_URL, authFetch, engagementId)
      .then((rows) => live && setBankLedgers(rows))
      .catch(() => live && setBankLedgers([]));
    return () => {
      live = false;
    };
  }, [authFetch, engagementId, kind, panel]);
  const ledgerBooks = kind === "bank" && bookLedgerId !== null;
  // GST and TDS kinds read their books from the imported Tally vouchers unless a books file is chosen.
  const fromTally = TALLY_BOOK_KINDS.has(kind);

  const stats = useMemo(() => reconStats(recons), [recons]);
  const groups = useMemo(() => groupReconRows(recons), [recons]);

  const openPanel = (k?: ReconciliationKind) => {
    if (k) setKind(k);
    setPanel(true);
  };

  const changeKind = (value: string) => {
    if (!isReconciliationKind(value)) {
      toast("Unsupported reconciliation kind", undefined, "info");
      return;
    }
    setKind(value);
    if (value === "bank") setSourceFiles((prev) => prev.slice(0, 1)); // a bank statement is matched one file at a time
    setIdempotencyKey(newIdempotencyKey());
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (engagementId === null || !canWrite) return;
    const engagementAtStart = engagementId;
    if (mode === "files" && sourceFiles.length === 0) {
      toast("Source file required", "Choose a CSV, XLSX, or PDF evidence file first.", "info");
      return;
    }
    if (mode === "files" && !bookFiles.length && !ledgerBooks && !fromTally && sourceFiles.some((f) => booksFileRequired(f.name))) {
      toast(`${bookFileLabel(kind)} required`, "Without it every source row is reported as missing. It is optional only for a PDF source.", "info");
      return;
    }
    const amount = amountTolerance.trim() || "0";
    if (!/^\d+(\.\d{1,2})?$/.test(amount)) {
      toast("Check the tolerance", "Amount: rupees, up to 2 decimals.", "info");
      return;
    }
    let sourceRows: Array<Record<string, unknown>> = [];
    let bookRows: Array<Record<string, unknown>> = [];
    if (mode === "rows") {
      const s = parseRowsJson(sourceJson);
      const b = parseRowsJson(bookJson);
      if (!s.ok || !b.ok) {
        toast("Invalid rows", (!s.ok ? s.error : !b.ok ? b.error : "") || undefined, "info");
        return;
      }
      sourceRows = s.rows;
      bookRows = b.rows;
    }
    setImporting(true);
    try {
      if (mode === "files" && sourceFiles.length) await importReconciliation(BASE_URL, authFetch, engagementId, kind, sourceFiles, ledgerBooks ? [] : bookFiles, idempotencyKey, ledgerBooks ? bookLedgerId : null, { amount }, fromTally);
      else await createReconciliation(BASE_URL, authFetch, engagementId, { kind, source_rows: sourceRows, book_rows: bookRows, idempotency_key: idempotencyKey });
      toast(mode === "files" ? "Reconciliation imported" : "Reconciliation created");
      setSourceFiles([]);
      setBookFiles([]);
      setSourceJson("");
      setBookJson("");
      setFileInputs((n) => n + 1);
      setIdempotencyKey(newIdempotencyKey());
      if (engagementRef.current === engagementAtStart) await load();
    } catch (err: unknown) {
      toast("Reconciliation failed", requestErrorMessage(err), "info");
    } finally {
      setImporting(false);
    }
  };

  if (!activeEngagement) {
    return (
      <Shell>
        <FlowRail active="analytics" />
        <PageHeader title="Reconciliations" />
        {sessionLoading ? (
          <div className="text-sm text-muted-foreground">Loading engagement…</div>
        ) : (
          <>
            <Empty text="No engagement yet. Create one in Setup to run reconciliations." />
            <Link to="/setup" className="mt-3 inline-block text-[12px] text-teal hover:underline">
              Go to setup →
            </Link>
          </>
        )}
      </Shell>
    );
  }

  return (
    <Shell>
      <LoadingScreen title={importing ? "Matching with the books…" : null} />
      <FlowRail active="analytics" />
      <PageHeader
        title="Reconciliations"
        desc="File-based only. Upload GSTR-2B / 2A / 1 / 3B exports, Form 26Q, challans and bank statements; CAPEX matches them against your books with configurable tolerances. No live GST or bank connection."
        actions={
          <button
            onClick={() => (panel ? setPanel(false) : openPanel())}
            disabled={!canWrite}
            title={canWrite ? undefined : "This role has read-only access to reconciliations"}
            className="flex items-center gap-1.5 rounded-md bg-teal px-3 py-2 text-sm font-semibold text-ink-900 hover:bg-teal/90 disabled:cursor-not-allowed disabled:opacity-50"
          >
            <Upload className="size-4" /> Upload recon input
          </button>
        }
      />
      <div className="grid gap-4 @lg:grid-cols-2 @5xl:grid-cols-4">
        <Stat label="Reconciliations" value={loading && !recons.length ? "—" : stats.count} sub={`${stats.approved} approved by partner`} />
        <Stat label="Open exceptions" value={loading && !recons.length ? "—" : (stats.openExceptions ?? "—")} tone="high" sub="Across all recons" />
        <Stat label="Match rate" value={stats.matchRate ?? "—"} tone="success" sub="Weighted by line count" />
        <Stat label="Tolerance" value={stats.tolerance ?? "—"} sub="Tax value · configurable per recon" />
      </div>

      {panel && canWrite && (
        <Card
          className="mt-4"
          title="Upload recon input"
          action={
            <SegTabs
              tabs={[
                { key: "files", label: "Import files" },
                { key: "rows", label: "Create from rows" },
              ]}
              cur={mode}
              set={setMode}
            />
          }
        >
          <form onSubmit={submit} className="grid gap-3 @lg:grid-cols-2">
            <label className={labelCls}>
              Reconciliation kind
              <select value={kind} onChange={(e) => changeKind(e.target.value)} className={inputCls}>
                {RECON_KIND_OPTIONS.map((o) => (
                  <option key={o.value} value={o.value}>
                    {o.label}
                  </option>
                ))}
              </select>
            </label>
            <ReconGuideBox guide={RECON_GUIDES[kind]} className="@lg:col-span-2" />
            {mode === "files" ? (
              <>
                <div className={cn(labelCls, "@lg:col-span-2")}>
                  <span>{sourceFileLabel(kind)}</span>
                  <FileDrop
                    accept=".csv,.xlsx,.pdf"
                    multiple={kind !== "bank"}
                    disabled={importing}
                    hint={kind === "bank" ? "One statement per reconciliation." : "Pick several return periods at once, e.g. one GSTR-2B per month. Upload PDF returns and CSV / XLSX exports as separate reconciliations."}
                    onFiles={(files, skipped) => {
                      if (skipped.length) toast(`${plural(skipped.length, "file")} skipped`, `Not a CSV, XLSX or PDF: ${skipped.slice(0, 3).join(", ")}${skipped.length > 3 ? " …" : ""}`, "info");
                      if (!files.length) return;
                      setSourceFiles((prev) => (kind === "bank" ? files : [...prev, ...files.filter((f) => !prev.some((p) => p.name === f.name && p.size === f.size))]));
                      setIdempotencyKey(newIdempotencyKey());
                    }}
                  />
                  {sourceFiles.length > 0 && (
                    <SourceList
                      rows={sourceFiles.map((f, i) => ({ id: i, name: f.name, details: <Chip>{formatBytes(f.size)}</Chip> }))}
                      onRemove={(row) => {
                        setSourceFiles((prev) => prev.filter((_, i) => i !== row.id));
                        setIdempotencyKey(newIdempotencyKey());
                      }}
                      disabled={importing}
                    />
                  )}
                </div>
                {kind === "bank" && (
                  <label className={labelCls}>
                    Bank ledger from the imported books
                    <select
                      value={bookLedgerId ?? ""}
                      onChange={(e) => {
                        setBookLedgerId(e.target.value ? Number(e.target.value) : null);
                        setIdempotencyKey(newIdempotencyKey());
                      }}
                      className={inputCls}
                    >
                      <option value="">{bankLedgers.length ? "None: upload a books file below" : "No bank ledgers imported: upload a books file below"}</option>
                      {bankLedgers.map((l) => (
                        <option key={l.id} value={l.id}>
                          {l.name}
                          {l.group_name ? ` · ${l.group_name}` : ""}
                        </option>
                      ))}
                    </select>
                  </label>
                )}
                <label className={cn(labelCls, ledgerBooks && "opacity-50")}>
                  <span>
                    {bookFileLabel(kind)}{" "}
                    {ledgerBooks ? (
                      <span>(not needed: using the bank ledger)</span>
                    ) : fromTally ? (
                      <span>(optional: taken from the imported Tally books unless a file is chosen)</span>
                    ) : sourceFiles.some((f) => booksFileRequired(f.name)) ? (
                      <span className="text-high">*</span>
                    ) : (
                      <span>(optional for a PDF source)</span>
                    )}
                  </span>
                  <input
                    key={`b${fileInputs}`}
                    type="file"
                    accept=".csv,.xlsx,.pdf"
                    multiple={kind !== "bank"}
                    disabled={ledgerBooks}
                    className={inputCls}
                    onChange={(e) => {
                      setBookFiles(Array.from(e.target.files ?? []));
                      setIdempotencyKey(newIdempotencyKey());
                    }}
                  />
                </label>
              </>
            ) : (
              <>
                <label className={labelCls}>
                  Source rows (JSON array)
                  <textarea rows={4} value={sourceJson} onChange={(e) => setSourceJson(e.target.value)} placeholder='[{"gstin":"…","invoice_number":"…","total_amount":"…"}]' className={cn(inputCls, "mono")} />
                </label>
                <label className={labelCls}>
                  Book rows (JSON array)
                  <textarea rows={4} value={bookJson} onChange={(e) => setBookJson(e.target.value)} placeholder="[]" className={cn(inputCls, "mono")} />
                </label>
              </>
            )}
            {mode === "files" && (
              <div className="grid grid-cols-2 gap-3 @lg:col-span-2">
                <label className={labelCls}>
                  Amount tolerance (₹)
                  <input inputMode="decimal" value={amountTolerance} onChange={(e) => setAmountTolerance(e.target.value)} className={cn(inputCls, "mono")} />
                  <span className="text-[11px]">Differences up to this amount count as matched. Use 1 or 10 to absorb rounding.</span>
                </label>
              </div>
            )}
            <div className="flex items-end @lg:col-span-2">
              <button type="submit" disabled={importing} className="flex items-center gap-1.5 rounded-md bg-teal px-3 py-2 text-sm font-semibold text-ink-900 hover:bg-teal/90 disabled:opacity-50">
                <Upload className="size-4" /> {importing ? "Working…" : mode === "files" ? "Import and reconcile" : "Create and reconcile"}
              </button>
            </div>
          </form>
        </Card>
      )}
      {!canWrite && <div className="mt-4 text-[12px] text-muted-foreground">This role has read-only access to reconciliation results.</div>}
      <label className="mt-4 flex w-fit items-center gap-2 text-[12px] text-muted-foreground">
        <input type="checkbox" checked={showDiscarded} onChange={(e) => setShowDiscarded(e.target.checked)} /> Show discarded reconciliations
      </label>

      {loading && !recons.length ? (
        <div className="mt-4 text-sm text-muted-foreground">Loading reconciliations…</div>
      ) : recons.length === 0 ? (
        <div className="mt-4">
          <Empty text="No reconciliations yet. Click Upload recon input and pick a kind: it lists the files that kind needs." />
        </div>
      ) : (
        <div className="mt-4 space-y-4">
          {groups.map((g) => (
            <Card key={g.label} title={g.label} pad={false}>
              {g.rows.length === 0 ? (
                <div className="p-4 text-[12px] text-muted-foreground">No reconciliations in this group yet.</div>
              ) : (
                <table className="w-full">
                  <thead>
                    <tr className="border-b">
                      <Th>Reconciliation</Th>
                      <Th right>Books</Th>
                      <Th right>Source</Th>
                      <Th right>Matched</Th>
                      <Th right>Exceptions</Th>
                      <Th className="w-40">Progress</Th>
                      <Th>Status</Th>
                      <Th>Input</Th>
                      <Th />
                    </tr>
                  </thead>
                  <tbody>
                    {g.rows.map((r) => (
                      <tr key={r.id} className={cn("border-b last:border-0 hover:bg-elevated/60", r.status === "discarded" && "opacity-60")}>
                        <Td>
                          <Link to={`/app/reconciliations/${r.id}`} className="font-medium hover:text-teal">
                            {r.name}
                          </Link>
                          <div className="mono text-[11px] text-muted-foreground">{r.code}</div>
                        </Td>
                        <Td right mono>
                          {r.books || "—"}
                        </Td>
                        <Td right mono>
                          {r.source || "—"}
                        </Td>
                        <Td right mono>
                          {r.matched || "—"}
                        </Td>
                        <Td right mono className={r.exceptions ? "text-high font-semibold" : ""}>
                          {!r.notMatched ? (
                            r.exceptions
                          ) : r.tdsPage ? (
                            <Link to="/app/tds?view=26as" className="text-[12px] text-teal hover:underline" title="The 26AS PDF is read and reconciled on the TDS page.">
                              TDS page
                            </Link>
                          ) : (
                            <span title="Not matched: the source has no rows to compare.">—</span>
                          )}
                        </Td>
                        <Td>
                          <Progress value={r.pct} tone={r.pct === 100 ? "success" : "teal"} />
                        </Td>
                        <Td>
                          <Pill state={r.status} />
                        </Td>
                        <Td>
                          {r.input === "—" ? (
                            canWrite ? (
                              <button onClick={() => openPanel(recons.find((x) => x.id === r.id)?.kind)} className="flex items-center gap-1 text-[12px] text-teal hover:underline">
                                <FileUp className="size-3.5" /> Upload
                              </button>
                            ) : (
                              "—"
                            )
                          ) : (
                            <Chip>{r.input}</Chip>
                          )}
                        </Td>
                        <Td>
                          <Link to={`/app/reconciliations/${r.id}`} className="text-muted-foreground hover:text-teal">
                            <ArrowRight className="size-4" />
                          </Link>
                        </Td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </Card>
          ))}
        </div>
      )}
    </Shell>
  );
}

export function ReconDetailPage() {
  const params = useParams<{ id: string }>();
  const reconId = /^\d+$/.test(params.id ?? "") ? Number(params.id) : null;
  const { authFetch, user, activeEngagement, loading: sessionLoading } = useSession();
  const { toast } = useToast();
  const engagementId = activeEngagement?.id ?? null;
  const engagementRef = useRef(engagementId);
  engagementRef.current = engagementId;
  const role = user?.role ?? null;
  const canWrite = canWriteAudit(role);

  const [recon, setRecon] = useState<Reconciliation | null>(null);
  const [loading, setLoading] = useState(false);
  const [working, setWorking] = useState<string | null>(null); // what is running, for the loading screen
  const saving = working !== null;
  const [side, setSide] = useState<"reasons" | "inputs">("reasons");
  const [explainId, setExplainId] = useState<number | null>(null);
  const [explainText, setExplainText] = useState("");
  const [booksFiles, setBooksFiles] = useState<File[]>([]);
  const [booksInput, setBooksInput] = useState(0);
  const requestSequence = useRef(0);

  const load = useCallback(async () => {
    const requestId = ++requestSequence.current;
    if (engagementId === null || reconId === null) {
      setRecon(null);
      setLoading(false);
      return;
    }
    setLoading(true);
    try {
      const row = await getReconciliation(BASE_URL, authFetch, engagementId, reconId);
      if (requestId === requestSequence.current) setRecon(row);
    } catch (err: unknown) {
      if (requestId === requestSequence.current) {
        setRecon(null);
        toast("Could not load reconciliation", requestErrorMessage(err), "info");
      }
    } finally {
      if (requestId === requestSequence.current) setLoading(false);
    }
  }, [authFetch, engagementId, reconId, toast]);

  useEffect(() => {
    setExplainId(null);
    void load();
  }, [load]);

  const run = async (action: () => Promise<unknown>, done: string, title = "Working…"): Promise<boolean> => {
    if (engagementId === null || !canWrite) return false;
    const engagementAtStart = engagementId;
    setWorking(title);
    try {
      await action();
      toast(done);
      if (engagementRef.current === engagementAtStart) await load();
      return true;
    } catch (err: unknown) {
      toast("Reconciliation update failed", requestErrorMessage(err), "info");
      return false;
    } finally {
      setWorking(null);
    }
  };

  const row = useMemo(() => (recon ? reconRow(recon) : null), [recon]);
  const exceptions = useMemo(() => (recon ? exceptionRows(recon) : []), [recon]);
  const reasons = useMemo(() => (recon ? exceptionReasonCounts(recon) : []), [recon]);
  const amountOnly = useMemo(() => (recon ? matchNotes(recon) : []), [recon]);

  if (!activeEngagement || reconId === null || !recon || !row) {
    return (
      <Shell>
        <FlowRail active="analytics" />
        <Link to="/app/reconciliations" className="mb-3 flex items-center gap-1 text-[12px] text-muted-foreground hover:text-teal">
          <ArrowLeft className="size-3.5" /> Reconciliations
        </Link>
        {sessionLoading || loading ? (
          <div className="text-sm text-muted-foreground">Loading reconciliation…</div>
        ) : (
          <Empty text={!activeEngagement ? "No engagement yet. Create one in Setup." : "Reconciliation not found for this engagement."} />
        )}
      </Shell>
    );
  }

  const status = recon.status;
  const next = nextReconStatuses(status);
  const reviewStep = next.find((s) => s === "reviewed" || s === "approved") ?? null;
  const reviewAllowed = reviewStep !== null && reconTransitionAllowed(role, reviewStep);
  // Matched / exceptions are set by the matcher. Only a PDF kept as evidence needs the reviewer to record the outcome.
  const evidenceOnly = isEvidenceOnly(recon);
  const otherSteps = evidenceOnly ? next.filter((s) => s !== reviewStep && reconTransitionAllowed(role, s)) : [];
  const stepLabel = (s: ReconciliationStatus) => (s === "matched" ? "Figures agree with books" : s === "exceptions" ? "Differences found" : `Mark ${s.replace(/_/g, " ")}`);
  const guide = RECON_GUIDES[recon.kind];
  const isGst = recon.kind.startsWith("gst");
  const summaries = returnSummaries(recon);
  const exportXlsx = () => {
    if (engagementId === null) return;
    setWorking("Preparing the Excel file…");
    void exportReconciliation(BASE_URL, authFetch, engagementId, recon.id)
      .then((blob) => saveBlob(blob, `${reconCode(recon.id)}-${recon.kind}.xlsx`))
      .catch((err: unknown) => toast("Export failed", requestErrorMessage(err), "info"))
      .finally(() => setWorking(null));
  };
  const transition = (s: ReconciliationStatus) => {
    if (engagementId === null) return;
    void run(() => transitionReconciliation(BASE_URL, authFetch, engagementId, recon.id, s), `Marked ${s.replace(/_/g, " ")}`);
  };
  const closed = status === "approved" || status === "discarded";
  const discard = () => {
    if (engagementId === null) return;
    const reason = window.prompt("Why discard this reconciliation? Its files and results are kept for the audit trail and it stops counting towards the audit pack.")?.trim();
    if (reason === undefined) return;
    if (reason.length < 3) {
      toast("Reason required", "Say why this reconciliation is being discarded.", "info");
      return;
    }
    void run(() => discardReconciliation(BASE_URL, authFetch, engagementId, recon.id, reason), "Reconciliation discarded");
  };
  const tolRaw = recon.tolerance_config?.amount_tolerance;
  const tol = tolRaw === undefined || tolRaw === null || tolRaw === "" ? null : Number(tolRaw);
  const open = row.openExceptions;
  const explained = row.exceptions - open;

  const addBooks = async () => {
    if (engagementId === null || !booksFiles.length) return;
    if (explained > 0 && !window.confirm("Adding the books file re-matches this reconciliation and clears the explanations already given. Continue?")) return;
    const ok = await run(() => addReconciliationBooks(BASE_URL, authFetch, engagementId, recon.id, booksFiles), booksFiles.length > 1 ? "Books files added and re-matched" : "Books file added and re-matched", "Reading the books and matching again…");
    if (ok) {
      setBooksFiles([]);
      setBooksInput((n) => n + 1);
    }
  };

  const saveExplain = async (id: number) => {
    if (engagementId === null) return;
    if (!explainText.trim()) {
      toast("Explanation required", "Describe why this exception is acceptable.", "info");
      return;
    }
    const ok = await run(() => updateReconciliationException(BASE_URL, authFetch, engagementId, recon.id, id, { status: "resolved", explanation: explainText.trim() }), "Exception explained");
    if (ok) {
      setExplainId(null);
      setExplainText("");
    }
  };

  return (
    <Shell>
      <LoadingScreen title={working} />
      <FlowRail active="analytics" />
      <Link to="/app/reconciliations" className="mb-3 flex items-center gap-1 text-[12px] text-muted-foreground hover:text-teal">
        <ArrowLeft className="size-3.5" /> Reconciliations
      </Link>
      <PageHeader
        eyebrow={`${reconCode(recon.id)} · input ${row.input}`}
        title={reconKindLabel(recon.kind)}
        desc={`${guide.books} Matched on: ${guide.matchedOn}`}
        actions={
          <>
            <button onClick={exportXlsx} className="flex items-center gap-1.5 rounded-md border px-3 py-2 text-sm hover:bg-elevated">
              <Download className="size-4" /> Export XLSX
            </button>
            {reviewStep && reviewAllowed && (
              <button
                disabled={saving}
                onClick={() => transition(reviewStep)}
                className={cn("flex items-center gap-1.5 rounded-md px-3 py-2 text-sm font-semibold disabled:opacity-50", reviewStep === "approved" ? "bg-success text-ink-900" : "bg-teal text-ink-900 hover:bg-teal/90")}
              >
                <Check className="size-4" /> {reviewStep === "approved" ? "Partner approve" : "Mark reviewed"}
              </button>
            )}
          </>
        }
      />

      <Card className="mb-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <StateFlow states={["not_started", "imported", "matched", "exceptions", "reviewed", "approved"]} current={status} branches={status === "discarded" ? ["discarded"] : undefined} />
          <div className="flex flex-wrap items-center gap-2 text-[12px]">
            <Settings2 className="size-4 text-muted-foreground" />
            <span className="text-muted-foreground">Tolerance</span>
            <Chip>{tol === null ? "—" : `±₹${tol}`}</Chip>
            {otherSteps.map((s) => (
              <button key={s} disabled={saving} onClick={() => transition(s)} className="rounded-md border px-2 py-1 hover:bg-elevated disabled:opacity-50">
                {stepLabel(s)}
              </button>
            ))}
            {canWrite && !closed && (
              <button disabled={saving} onClick={() => {
                  if (!window.confirm("Re-matching rebuilds exceptions and clears explanations and review status. Continue?")) return;
                  void run(() => runReconciliation(BASE_URL, authFetch, engagementId!, recon.id), "Re-matched", "Matching with the books…");
                }} className="rounded-md border px-2 py-1 hover:bg-elevated disabled:opacity-50">
                Re-match
              </button>
            )}
            {canWrite && canDiscardRecon(status) && (
              <button disabled={saving} onClick={discard} className="flex items-center gap-1 rounded-md border px-2 py-1 text-high hover:bg-elevated disabled:opacity-50">
                <Trash2 className="size-3.5" /> Discard
              </button>
            )}
          </div>
        </div>
      </Card>

      {status === "discarded" && (
        <Card className="mb-4">
          <div className="text-[12px]">
            <div className="font-semibold">Discarded{recon.discarded_at ? ` on ${new Date(recon.discarded_at).toLocaleDateString()}` : ""}</div>
            <div className="text-muted-foreground">{recon.discard_reason ?? "No reason recorded."} Kept for the audit trail; it no longer counts towards the audit pack. Import a new reconciliation to redo it.</div>
          </div>
        </Card>
      )}

      {fileNotes(recon).map(({ file, notes }) => (
        <Card key={file} className="mb-4 border-high/50">
          <div className="text-[12px]">
            <div className="font-semibold wrap-anywhere">Check this file: {file}</div>
            <ul className="mt-1 list-disc space-y-1 pl-4 text-muted-foreground wrap-anywhere">
              {notes.map((note) => <li key={note}>{note}</li>)}
            </ul>
          </div>
        </Card>
      ))}

      {amountOnly.length > 0 && (
        <Card className="mb-4 border-high/50">
          <div className="text-[12px]">
            <div className="font-semibold">Matched on the amount: check {amountOnly.length === 1 ? "this pair" : `these ${amountOnly.length} pairs`}</div>
            <div className="text-muted-foreground">The invoice number differs, or a GSTIN is missing and the name differs too. Make sure each pair is the same invoice.</div>
            <ul className="mt-1 max-h-48 list-disc space-y-1 overflow-y-auto pl-4 text-muted-foreground wrap-anywhere">
              {amountOnly.map((note) => <li key={note}>{note}</li>)}
            </ul>
          </div>
        </Card>
      )}

      {canWrite && needsBooksFile(recon) && (
        <Card className="mb-4 border-high/50">
          <div className="flex flex-wrap items-end justify-between gap-3">
            <div className="text-[12px]">
              <div className="font-semibold">No {bookFileLabel(recon.kind).toLowerCase()} on this reconciliation</div>
              <div className="text-muted-foreground">Every source row is reported as missing until the books file is added. Adding it re-matches this reconciliation.</div>
            </div>
            <div className="flex items-end gap-2">
              <label className={labelCls}>
                {bookFileLabel(recon.kind)}
                <input key={`books${booksInput}`} type="file" accept=".csv,.xlsx" multiple={recon.kind !== "bank"} className={inputCls} onChange={(e) => setBooksFiles(Array.from(e.target.files ?? []))} />
              </label>
              <button disabled={saving || !booksFiles.length} onClick={() => void addBooks()} className="flex items-center gap-1.5 rounded-md bg-teal px-3 py-1.5 text-sm font-semibold text-ink-900 hover:bg-teal/90 disabled:opacity-50">
                <Upload className="size-4" /> Add and re-match
              </button>
            </div>
          </div>
        </Card>
      )}

      <div className="grid gap-4 @lg:grid-cols-4">
        <Stat label="Books lines" value={row.books} sub="From books source" />
        <Stat label="Source lines" value={row.source} sub={`From ${row.input}`} />
        <Stat label="Matched" value={row.matched} tone="success" sub={`${row.pct}% of lines`} />
        <Stat label="Exceptions" value={row.notMatched ? "—" : open} tone={row.notMatched ? undefined : "high"} sub={row.notMatched ? "Not matched" : `${explained} explained`} />
      </div>

      {summaries.map((sum) => (
        <Card key={sum.file} className="mt-4" title={sum.form ? `${sum.form} figures read from the PDF` : "PDF kept as evidence"} action={<Chip>{sum.file}</Chip>} pad={false}>
          <div className="px-4 py-3 text-[12px] text-muted-foreground">
            {sum.error ??
              `${sum.gstin ?? "GSTIN not read"} · ${sum.period ?? "period not read"}. A PDF is not matched line by line: ${sum.hasBooks ? `the books figures under each table are ${sum.booksFrom}; figures in red differ. Review them` : "compare these totals with the books"}, then record the outcome above. To match invoice by invoice, upload the portal Excel export as its own reconciliation.`}
            {sum.booksNote && <div className="mt-1 text-high">{sum.booksNote}</div>}
            {sum.notRead && <div className="mt-1">{sum.notRead}</div>}
          </div>
          {sum.rows.length > 0 && (
            <table className="w-full">
              <thead>
                <tr className="border-y">
                  <Th>Table</Th>
                  {sum.columns.map((c) => (
                    <Th key={c.key} right>
                      {c.label}
                    </Th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {sum.rows.map((r) => (
                  <Fragment key={r.code}>
                    <tr className={cn(!r.books && "border-b last:border-0")}>
                      <Td>
                        <span className="mono mr-2 text-muted-foreground">{r.code}</span>
                        {r.label}
                      </Td>
                      {sum.columns.map((c) => (
                        <Td key={c.key} right mono>
                          {r.values[c.key] === null || r.values[c.key] === undefined ? "—" : inr(Number(r.values[c.key]))}
                        </Td>
                      ))}
                    </tr>
                    {r.books && (
                      <tr className="border-b text-[12px] text-muted-foreground last:border-0">
                        <Td>
                          <span className="ml-8">Books (Tally)</span>
                          {r.ledger && <div className="ml-8 text-[11px]">Ledgers: {r.ledger}</div>}
                        </Td>
                        {sum.columns.map((c) => (
                          <Td key={c.key} right mono>
                            <span className={cn(r.differs.includes(c.key) && "font-semibold text-high")}>{r.books?.[c.key] == null ? "—" : inr(Number(r.books[c.key]))}</span>
                          </Td>
                        ))}
                      </tr>
                    )}
                  </Fragment>
                ))}
              </tbody>
            </table>
          )}
        </Card>
      ))}

      {recon.bank_summary && (
        <Card className="mt-4" title="Bank reconciliation statement" pad={false}>
          <table className="w-full text-[12px]">
            <tbody>
              {bankStatementLines(recon.bank_summary).map((line) => (
                <tr key={line.label} className={cn("border-b last:border-0", line.total && "font-semibold")}>
                  <Td>{line.label}</Td>
                  <Td right mono>{line.value === null ? "—" : `₹${Number(line.value).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`}</Td>
                </tr>
              ))}
            </tbody>
          </table>
          {recon.bank_summary.book_closing_balance === null && (
            <div className="p-3 text-[12px] text-muted-foreground">Balance per books needs the books from an imported bank ledger with a trial balance for this period.</div>
          )}
        </Card>
      )}

      <div className="mt-4 grid gap-4 @5xl:grid-cols-[1fr_320px]">
        <Card title="Exceptions" action={<span className="text-[12px] text-muted-foreground">Showing {exceptions.length} of {row.exceptions}</span>} pad={false}>
          {exceptions.length === 0 ? (
            <div className="p-4 text-[12px] text-muted-foreground">
              {!row.notMatched ? (
                "No exceptions on this reconciliation."
              ) : row.tdsPage ? (
                <>
                  Nothing was matched here: the 26AS PDF is kept as evidence. The TDS page reads it and checks it against the TDS receivable in books.{" "}
                  <Link to="/app/tds?view=26as" className="text-teal hover:underline">
                    Open the TDS page
                  </Link>
                </>
              ) : evidenceOnly ? (
                "Nothing was matched: the source file is kept as evidence, so no rows were compared."
              ) : (
                "Nothing was matched yet, so there are no exceptions to show."
              )}
            </div>
          ) : (
            <table className="w-full">
              <thead>
                <tr className="border-b">
                  <Th>Reference</Th>
                  <Th>Month</Th>
                  {isGst && <Th>Books ledger</Th>}
                  <Th right>Books</Th>
                  <Th right>Source</Th>
                  <Th right>Δ</Th>
                  <Th>Reason</Th>
                  <Th>Action</Th>
                </tr>
              </thead>
              <tbody>
                {exceptions.map((e) => {
                  const d = e.delta;
                  return (
                    <tr key={e.id} className={cn("border-b last:border-0 hover:bg-elevated/60", e.explained && "opacity-50")}>
                      {e.gst ? (
                        <Td>
                          {e.gst.party}
                          {e.gst.gstin && <div className="mono text-[11px] text-muted-foreground">{e.gst.gstin}</div>}
                          {e.gst.lines.map((l) => (
                            <div key={l.from} className="mt-1 text-[11px] text-muted-foreground">
                              {l.from}: {l.party && `${l.party}, `}
                              {l.gstin && <span className="mono">{l.gstin}, </span>}
                              {l.number ? <span className="mono text-foreground">{l.number}</span> : "no invoice number"}
                              {l.date && <div className="whitespace-nowrap">Invoice date {l.date}</div>}
                            </div>
                          ))}
                        </Td>
                      ) : (
                        <Td mono>{e.ref}</Td>
                      )}
                      <Td className="whitespace-nowrap">{e.month ?? "—"}</Td>
                      {isGst && (
                        <Td>
                          {e.ledger ?? (e.inBooks ? "—" : <span className="text-muted-foreground">Not in books</span>)}
                          {e.voucher && <div className="text-[11px] text-muted-foreground">Voucher {e.voucher}</div>}
                          {e.posted && <div className="text-[11px] text-muted-foreground">Posted {e.posted}</div>}
                        </Td>
                      )}
                      <Td right mono>
                        {e.books ? inr(e.books) : "—"}
                      </Td>
                      <Td right mono>
                        {e.source ? inr(e.source) : "—"}
                      </Td>
                      <Td right mono className={d ? (tol !== null && Math.abs(d) <= tol ? "text-success" : "text-high") : "text-muted-foreground"}>
                        {d === null ? "—" : d ? inr(d) : "0"}
                      </Td>
                      <Td>{e.reason}</Td>
                      <Td>
                        {e.explained ? (
                          <Pill state="resolved">{e.status === "resolved" ? "explained" : e.status}</Pill>
                        ) : explainId === e.id ? (
                          <div className="flex flex-col gap-1">
                            <input aria-label="Exception explanation" value={explainText} onChange={(ev) => setExplainText(ev.target.value)} placeholder="Explanation" className={inputCls} />
                            <div className="flex gap-1">
                              <button disabled={saving} onClick={() => void saveExplain(e.id)} className="rounded-md border px-2 py-0.5 text-[11px] hover:bg-elevated disabled:opacity-50">
                                Save
                              </button>
                              <button onClick={() => setExplainId(null)} className="rounded-md border px-2 py-0.5 text-[11px] hover:bg-elevated">
                                Cancel
                              </button>
                            </div>
                          </div>
                        ) : (
                          <div className="flex flex-wrap gap-1">
                            {canWrite && !closed && (
                              <button
                                onClick={() => {
                                  setExplainId(e.id);
                                  setExplainText("");
                                }}
                                className="rounded-md border px-2 py-0.5 text-[11px] hover:bg-elevated"
                              >
                                Explain
                              </button>
                            )}
                            <Link to={`/app/evidence?ask=${encodeURIComponent(`${e.ref}: ${e.reason}`.slice(0, 255))}`} className="whitespace-nowrap rounded-md border px-2 py-0.5 text-[11px] hover:bg-elevated">
                              Ask client
                            </Link>
                          </div>
                        )}
                      </Td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )}
        </Card>

        <Card
          title={side === "reasons" ? "Exception reasons" : "Inputs"}
          action={<SegTabs tabs={[{ key: "reasons", label: "Reasons" }, { key: "inputs", label: "Inputs" }]} cur={side} set={setSide} />}
        >
          {side === "reasons" && (
            <div>
              {reasons.length === 0 && <div className="text-[12px] text-muted-foreground">No exceptions to group.</div>}
              {reasons.map((r) => (
                <div key={r.code} className="mb-2">
                  <div className="flex justify-between text-[12px]">
                    <span>{r.label}</span>
                    <span className="mono text-muted-foreground">{r.count}</span>
                  </div>
                  <Progress value={(r.count / row.exceptions) * 100} tone="high" className="mt-1" />
                </div>
              ))}
            </div>
          )}
          {side === "inputs" && (
            <div>
              <ul className="space-y-2 text-[12px]">
                {recon.sources.map((s) => (
                  <li key={s.id} className="flex items-center justify-between gap-2">
                    <span className="shrink-0">{s.source_role === "book" ? "Books" : "Source"} · {s.row_count} rows</span>
                    <Chip className="wrap-anywhere">{s.original_filename}</Chip>
                  </li>
                ))}
                <li className="flex items-center justify-between">
                  <span>Workpaper</span>
                  <Link to="/app/workpapers" className="text-teal hover:underline">
                    Open workpapers
                  </Link>
                </li>
              </ul>
              <div className="mt-3 flex items-center gap-2 rounded-md border border-dashed p-2 text-[11px] text-muted-foreground">
                <GitCompareArrows className="size-4" /> Re-uploading a source file creates a new input batch; the recon reruns and its exceptions are rebuilt.
              </div>
            </div>
          )}
        </Card>
      </div>
    </Shell>
  );
}

function ReconGuideBox({ guide, className }: { guide: ReconGuide; className?: string }) {
  return (
    <div className={cn("rounded-md border bg-elevated/50 p-3 text-[12px]", className)}>
      <div className="caps mb-1.5 text-[10px]">What you need</div>
      <dl className="grid gap-1.5 @lg:grid-cols-[110px_1fr]">
        <dt className="text-muted-foreground">Source file</dt>
        <dd>{guide.source}</dd>
        <dt className="text-muted-foreground">Books side</dt>
        <dd>{guide.books}</dd>
        <dt className="text-muted-foreground">Matched on</dt>
        <dd>{guide.matchedOn}</dd>
      </dl>
      {guide.note && (
        <div className="mt-2 text-muted-foreground">
          {guide.note.text}{" "}
          <Link to={guide.note.to} className="text-teal hover:underline">
            {guide.note.link} →
          </Link>
        </div>
      )}
    </div>
  );
}
