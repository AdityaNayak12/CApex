import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useLocation, useSearch } from "wouter";
import { Shell } from "../components/shell";
import { LoadingScreen } from "../components/LoadingScreen";
import { useSession } from "../components/session";
import { useToast } from "../components/toast";
import { Card, Empty, FlowRail, PageHeader, Pill, Progress, Td, Th, SegTabs } from "../components/ui/bits";
import { downloadTallyConnector, getDatasetReadiness, uploadErpExport, uploadTallyXml, uploadTrialBalance, uploadXlsxBaseline, uploadXlsxGl } from "../audit-api";
import { saveBlob } from "../lib/download";
import { buildImportRows, defaultPeriodRange, isValidPeriodRange, periodKey, summarizeIngestion } from "../lib/live/dataset";
import { canManageConnector, canWriteAudit } from "../permissions";
import { BASE_URL, requestErrorMessage, responseError } from "../utils";
import type { IngestionResult, TallySync } from "../types";
import { cn } from "@/lib/utils";
import EntityTallyBinding from "../components/EntityTallyBinding";
import TallyRollforwardReview from "../components/TallyRollforwardReview";
import TallySyncProgress from "../components/TallySyncProgress";
import TrialBalanceColumns from "../components/TrialBalanceColumns";
import ConnectorSettings from "../components/ConnectorSettings";
import { engagementForSync, parseSyncLink, setupSteps } from "../lib/live/connector";
import type { TrialBalanceMapping } from "../lib/live/trial-balance";
import { AlertTriangle, ArrowRight, CheckCircle2, Download, FileSpreadsheet, FileText, Landmark, Laptop, RefreshCw, UploadCloud, X } from "lucide-react";

const sources = [
  { key: "tally-connector", label: "Tally Connector", icon: Laptop, desc: "Sync from TallyPrime with the desktop app" },
  { key: "tally-xml", label: "Tally XML", icon: FileText, desc: "Day book / voucher export from Tally Prime" },
  { key: "gl-xlsx", label: "Fixed-format GL XLSX", icon: FileSpreadsheet, desc: "CAPEX GL template · 11 columns" },
  { key: "baseline", label: "Opening balance baseline", icon: FileSpreadsheet, desc: "Trial balance export or the 4-column template" },
  { key: "trial-balance", label: "Trial balance (other software)", icon: FileSpreadsheet, desc: "Busy, Marg, QuickBooks or any TB export · no vouchers needed" },
  { key: "erp", label: "Zoho / SAP export", icon: FileSpreadsheet, desc: "Validated CSV / XLSX export. No live API." },
  { key: "recon", label: "Bank statements & challans", icon: Landmark, desc: "Reconciliation inputs only, not journals" },
];

type Phase = "idle" | "uploading" | "done";

// Accepted file types and dropzone caption per file-based source.
const fileRules: Record<string, { accept: string; caption: string; ext: RegExp }> = {
  "tally-xml": { accept: ".xml", caption: ".xml up to 250 MB · processed as soon as you upload", ext: /\.xml$/i },
  "gl-xlsx": { accept: ".xlsx", caption: ".xlsx · headers: Document Number, G/L Account, Posting Date, Amount in local currency", ext: /\.xlsx$/i },
  baseline: { accept: ".xlsx", caption: ".xlsx · trial balance export (Tally, Busy, Zoho) or Account Code / Balance Date / Signed Balance / Currency", ext: /\.xlsx$/i },
  "trial-balance": { accept: ".csv,.xlsx", caption: ".csv or .xlsx · any column layout; you confirm the sheet and columns before importing", ext: /\.(csv|xlsx)$/i },
  erp: { accept: ".csv,.xlsx", caption: ".csv or .xlsx · validated file export, no live API", ext: /\.(csv|xlsx)$/i },
};

const fieldCls = "mt-1 w-full rounded-md border bg-background px-3 py-2 text-sm outline-none focus:ring-2 focus:ring-teal/50";

type UploadMeta = { key: number; file: string; by: string; at: string };

export default function ImportPage() {
  const { authFetch, user, entities, engagements, activeEntity, setActiveEngagementId, refresh, loading, periods, activePeriod, periodsError, periodsLoading, refreshPeriods, setActivePeriodId, lastIngestion, setLastIngestion } = useSession();
  const { toast } = useToast();
  const [, navigate] = useLocation();
  const search = useSearch();
  const [src, setSrc] = useState("tally-connector");
  const [phase, setPhase] = useState<Phase>("idle");
  const [pct, setPct] = useState(0);
  const [sel, setSel] = useState<number | null>(null);
  const [erpAdapter, setErpAdapter] = useState<"zoho" | "sap">("zoho");
  const [signedPdf, setSignedPdf] = useState<File | null>(null);
  const [balanceColumn, setBalanceColumn] = useState<"closing" | "opening">("closing");
  // A trial balance waits here while the user confirms its columns; a failed import keeps the choice.
  const [tb, setTb] = useState<{ file: File; mapping: TrialBalanceMapping | null; sheet: string | null } | null>(null);
  const [downloading, setDownloading] = useState(false);
  const [fileInfo, setFileInfo] = useState<{ name: string; meta: string } | null>(null);
  const [uploadMeta, setUploadMeta] = useState<UploadMeta | null>(null);
  const initialRange = activePeriod ? { start: activePeriod.period_start, end: activePeriod.period_end } : defaultPeriodRange(new Date());
  const [periodStart, setPeriodStart] = useState(initialRange.start);
  const [periodEnd, setPeriodEnd] = useState(initialRange.end);
  const inputRef = useRef<HTMLInputElement>(null);
  const pdfRef = useRef<HTMLInputElement>(null);
  const shownPeriodsError = useRef<string | null>(null);

  const entityId = activeEntity?.id ?? null;
  const entityRef = useRef(entityId);
  entityRef.current = entityId;

  // A different client must never inherit the previous client's upload state.
  useEffect(() => {
    setPhase("idle");
    setPct(0);
    setFileInfo(null);
    setUploadMeta(null);
    setSel(null);
    setSignedPdf(null);
    setTb(null);
  }, [entityId]);
  const canUpload = canWriteAudit(user?.role ?? null) && entityId !== null;

  // Opened by the connector: switch to the client it is syncing, then drop the link so the client picker works as usual.
  // A client without an engagement cannot be switched to, so the link stays and only its progress is shown.
  const syncLink = useMemo(() => parseSyncLink(search), [search]);
  const linkedEngagementId = syncLink ? engagementForSync(engagements, syncLink) : null;
  useEffect(() => {
    if (linkedEngagementId === null) return;
    setActiveEngagementId(linkedEngagementId);
    navigate("/app/import", { replace: true });
  }, [linkedEngagementId, setActiveEngagementId, navigate]);
  const syncEntityId = syncLink?.entityId ?? entityId;

  const onSyncEnded = async (sync: TallySync) => {
    if (sync.status === "failed") toast("Tally import failed", sync.message, "info");
    else toast("Import complete", sync.message);
    await refresh(); // the company binding, and the ledgers of a refused sync
    if (sync.status === "failed" || entityId === null || syncEntityId !== entityId) return;
    const key = periodKey(sync);
    setActivePeriodId(key);
    setSel(key);
    await refreshPeriods();
    // A year synced again keeps the same period, so ask for its new validation report outright.
    const res = await getDatasetReadiness(BASE_URL, authFetch, entityId, sync.period_start, sync.period_end);
    if (res.ok && entityRef.current === entityId) setLastIngestion((await res.json()) as IngestionResult);
  };

  const downloadConnector = async () => {
    setDownloading(true);
    try {
      saveBlob(await downloadTallyConnector(BASE_URL, authFetch), "TallyConnector.exe");
    } catch (err) {
      toast("Download failed", requestErrorMessage(err), "info");
    } finally {
      setDownloading(false);
    }
  };
  const rows = useMemo(
    () => buildImportRows(periods, lastIngestion).map((r) => (uploadMeta && r.key === uploadMeta.key ? { ...r, file: uploadMeta.file, uploadedBy: uploadMeta.by, at: uploadMeta.at } : r)),
    [periods, lastIngestion, uploadMeta],
  );
  const batch = rows.find((b) => b.key === sel) ?? rows[0];
  const rangeOk = isValidPeriodRange(periodStart, periodEnd);
  const summary = lastIngestion ? summarizeIngestion(lastIngestion) : null;
  const srcMeta = sources.find((s) => s.key === src);
  const rule = fileRules[src];

  // Follow the active period (it loads after first render) until the user types their own range.
  const activeKey = activePeriod ? periodKey(activePeriod) : null;
  useEffect(() => {
    if (!activePeriod) return;
    setPeriodStart(activePeriod.period_start);
    setPeriodEnd(activePeriod.period_end);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeKey]);

  useEffect(() => {
    if (periodsError && shownPeriodsError.current !== periodsError) {
      shownPeriodsError.current = periodsError;
      toast("Could not load periods", periodsError, "info");
    }
  }, [periodsError, toast]);

  const finish = async (result: IngestionResult, name: string, meta: string, forEntity: number) => {
    if (entityRef.current !== forEntity) return;
    const key = periodKey({ period_start: periodStart, period_end: periodEnd });
    setActivePeriodId(key);
    setLastIngestion(result);
    setSel(key);
    setUploadMeta({ key, file: name, by: user?.email ?? "—", at: new Date().toLocaleString("en-IN", { day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" }) });
    setFileInfo({ name, meta });
    setTb(null);
    setPct(100);
    setPhase("done");
    await refreshPeriods();
    toast("Import complete", `${result.message ?? "Ingestion successful"} · readiness ${result.readiness ?? "UNKNOWN"}`);
  };

  const run = async (name: string, meta: string, call: () => Promise<Response>, fallback: string) => {
    const forEntity = entityId;
    if (forEntity === null) return;
    setFileInfo({ name, meta });
    setPhase("uploading");
    setPct(40);
    try {
      const res = await call();
      if (!res.ok) throw await responseError(res, fallback);
      const body = (await res.json()) as IngestionResult;
      await finish(body, name, meta, forEntity);
    } catch (err: unknown) {
      if (entityRef.current !== forEntity) return;
      setPhase("idle");
      setPct(0);
      setFileInfo(null);
      toast("Import failed", requestErrorMessage(err), "info");
    }
  };

  const fileMeta = (file: File) => `${(file.size / 1048576).toFixed(1)} MB · ${srcMeta?.label}`;

  const importTrialBalance = (file: File, mapping: TrialBalanceMapping, sheet: string | null) => {
    if (entityId === null) return;
    if (!rangeOk) {
      toast("Check the period", "Period start must be on or before period end.", "info");
      return;
    }
    setTb({ file, mapping, sheet });
    void run(file.name, fileMeta(file), () => uploadTrialBalance(BASE_URL, authFetch, entityId, file, periodStart, periodEnd, mapping, sheet), "Upload failed");
  };

  const onPick = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file || entityId === null) return;
    if (!rule || !rule.ext.test(file.name)) {
      toast("Unsupported file", `Expected ${rule?.accept ?? "a supported file"} for ${srcMeta?.label}.`, "info");
      return;
    }
    if (src === "trial-balance") {
      setTb({ file, mapping: null, sheet: null });
      return;
    }
    if (!rangeOk) {
      toast("Check the period", "Period start must be on or before period end.", "info");
      return;
    }
    const meta = fileMeta(file);
    const call = () => {
      const onQueued = () => setPct(70); // the backend queued it; the worker is parsing
      if (src === "tally-xml") return uploadTallyXml(BASE_URL, authFetch, entityId, file, periodStart, periodEnd, onQueued);
      if (src === "gl-xlsx") return uploadXlsxGl(BASE_URL, authFetch, entityId, file, periodStart, periodEnd, onQueued);
      if (src === "baseline") return uploadXlsxBaseline(BASE_URL, authFetch, entityId, file, periodStart, periodEnd, signedPdf, balanceColumn);
      return uploadErpExport(BASE_URL, authFetch, entityId, erpAdapter, file, periodStart, periodEnd);
    };
    void run(file.name, meta, call, "Upload failed");
  };

  const selectSource = (key: string) => {
    setSrc(key);
    if (key !== src) setTb(null);
    if (phase !== "uploading") {
      setPhase("idle");
      setPct(0);
    }
  };

  return (
    <Shell>
      <LoadingScreen title={phase === "uploading" ? `Importing ${fileInfo?.name ?? "the file"}…` : downloading ? "Downloading the Tally connector…" : null} />
      <FlowRail active="import" />
      <PageHeader
        title="Import accounting data"
        desc="Every upload is checked, read and tidied into a standard format, so the same review checks work whichever software the data came from. Each import shows the period it covers and a validation report."
        actions={
          <Link to="/app/dataset" className="flex items-center gap-1.5 rounded-md bg-teal px-3 py-2 text-sm font-semibold text-ink-900 hover:bg-teal/90">
            Check dataset readiness <ArrowRight className="size-4" />
          </Link>
        }
      />

      {/* Above the sources: someone the connector sent here must see the bar without scrolling. */}
      <div className="mb-4 space-y-3 empty:hidden">
        {syncLink && !loading && linkedEngagementId === null && (
          <Msg tone="warn" text={`The connector is syncing ${entities.find((e) => e.id === syncLink.entityId)?.name ?? "a client"}, which has no engagement yet. Create one to work on the imported data.`} />
        )}
        {syncEntityId !== null && canWriteAudit(user?.role ?? null) && (
          <TallySyncProgress entityId={syncEntityId} onEnded={(sync) => void onSyncEnded(sync).catch((err: unknown) => toast("Could not refresh the page", requestErrorMessage(err), "info"))} />
        )}
      </div>

      <div className="grid gap-4 @5xl:grid-cols-[320px_1fr]">
        <div className="space-y-4">
          <Card title="Source" pad={false}>
            <ul className="p-2">
              {sources.map((s) => (
                <li key={s.key}>
                  <button onClick={() => selectSource(s.key)} className={cn("flex w-full items-start gap-3 rounded-md px-3 py-2.5 text-left", src === s.key ? "bg-teal/15" : "hover:bg-elevated")}>
                    <s.icon className={cn("mt-0.5 size-4", src === s.key ? "text-teal" : "text-muted-foreground")} />
                    <span className="flex-1">
                      <div className={cn("text-[13px] font-semibold", src === s.key && "text-teal")}>{s.label}</div>
                      <div className="text-[11px] text-muted-foreground">{s.desc}</div>
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          </Card>
          <div className="rounded-md border border-dashed p-3 text-[12px] text-muted-foreground">
            No live SAP, Zoho, GST, MCA or income-tax API integrations are claimed. All adapters are validated file-based imports.
          </div>
        </div>

        <div className="min-w-0 space-y-4">
          <Card title={`Upload · ${srcMeta?.label}`}>
            {phase === "idle" && src === "recon" && (
              <div className="rounded-lg border border-dashed p-6 text-center text-[13px] text-muted-foreground">
                Bank statements and challans are reconciliation inputs, not journals. Upload them from{" "}
                <Link to="/app/reconciliations" className="font-semibold text-teal hover:underline">
                  Reconciliations
                </Link>
                .
              </div>
            )}
            {src === "tally-connector" && (
              // The browser never talks to Tally and the server never pulls from it:
              // the desktop connector pushes with a revocable token, this page only shows the result.
              <div className="space-y-3 text-[13px]">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-muted-foreground">This client:</span>
                  {activeEntity ? <EntityTallyBinding entity={activeEntity} /> : <span className="text-muted-foreground">No client selected</span>}
                </div>
                <TallyRollforwardReview />
                {canWriteAudit(user?.role ?? null) && (
                  <button
                    type="button"
                    onClick={() => void downloadConnector()}
                    disabled={downloading}
                    className="flex items-center gap-1.5 rounded-md bg-teal px-3 py-2 text-sm font-semibold text-ink-900 hover:bg-teal/90 disabled:opacity-50"
                  >
                    <Download className="size-4" /> {downloading ? "Downloading…" : "Download TallyConnector.exe"}
                  </button>
                )}
                <ol className="list-decimal space-y-1 rounded-md border p-3 pl-8 text-[12px]">
                  {setupSteps.map((step) => <li key={step}>{step}</li>)}
                </ol>
                <div>
                  <div className="caps">Server URL for the connector</div>
                  <div className="mono mt-1 rounded-md border bg-background px-3 py-2 text-[12px] break-all">{BASE_URL}</div>
                </div>
                {canManageConnector(user?.role ?? null) && <ConnectorSettings baseUrl={BASE_URL} authFetch={authFetch} role={user?.role ?? null} embedded />}
                <p className="text-[12px] text-muted-foreground">
                  {!canManageConnector(user?.role ?? null) && "Ask an admin, partner or manager for a connector token. "}
                  Each sync appears below as an import batch.
                </p>
                <button
                  // refresh() also reloads the entity, so a binding made by the first sync shows up.
                  onClick={() => void Promise.all([refresh(), refreshPeriods()])}
                  disabled={entityId === null || periodsLoading}
                  className="flex items-center gap-1.5 rounded-md bg-teal px-3 py-2 text-sm font-semibold text-ink-900 hover:bg-teal/90 disabled:opacity-50"
                >
                  <RefreshCw className="size-4" /> Check for new syncs
                </button>
              </div>
            )}
            {phase === "idle" && src !== "recon" && src !== "tally-connector" && (
              <div className="space-y-3">
                {src === "erp" && <SegTabs cur={erpAdapter} set={setErpAdapter} tabs={[{ key: "zoho", label: "Zoho" }, { key: "sap", label: "SAP" }]} />}
                <div className="grid gap-3 @lg:grid-cols-2">
                  <div>
                    <div className="caps">Period start</div>
                    <input type="date" value={periodStart} onChange={(e) => setPeriodStart(e.target.value)} className={fieldCls} />
                  </div>
                  <div>
                    <div className="caps">Period end</div>
                    <input type="date" value={periodEnd} onChange={(e) => setPeriodEnd(e.target.value)} className={fieldCls} />
                  </div>
                </div>
                  <>
                    {src === "baseline" && (
                      <label className="block text-[12px]">
                        <span className="caps">Trial balance figures to use</span>
                        <select value={balanceColumn} onChange={(e) => setBalanceColumn(e.target.value as "closing" | "opening")} className={fieldCls}>
                          <option value="closing">Closing balance (last year's trial balance)</option>
                          <option value="opening">Opening balance (this year's trial balance)</option>
                        </select>
                      </label>
                    )}
                    {src === "baseline" && (
                      <div className="flex items-center gap-3 rounded-md border p-3 text-[12px]">
                        <FileText className="size-4 text-muted-foreground" />
                        <div className="flex-1">
                          <div className="font-semibold">Signed PDF evidence <span className="caps text-[9px]">optional</span></div>
                          <div className="text-muted-foreground">{signedPdf ? signedPdf.name : ".pdf · retained with the baseline batch"}</div>
                        </div>
                        <button onClick={() => (signedPdf ? setSignedPdf(null) : pdfRef.current?.click())} className="rounded-md border px-2.5 py-1 hover:bg-elevated">
                          {signedPdf ? "Remove" : "Attach"}
                        </button>
                        <input
                          ref={pdfRef}
                          type="file"
                          accept=".pdf,application/pdf"
                          className="hidden"
                          onChange={(e) => {
                            const f = e.target.files?.[0];
                            e.target.value = "";
                            if (f && /\.pdf$/i.test(f.name)) setSignedPdf(f);
                            else if (f) toast("Unsupported file", "Signed evidence must be a .pdf file.", "info");
                          }}
                        />
                      </div>
                    )}
                    {src === "trial-balance" && tb && entityId !== null ? (
                      <TrialBalanceColumns key={entityId} authFetch={authFetch} entityId={entityId} file={tb.file} initial={tb.mapping} initialSheet={tb.sheet} onImport={(mapping, sheet) => importTrialBalance(tb.file, mapping, sheet)} onCancel={() => setTb(null)} />
                    ) : (
                    <button
                      onClick={() => inputRef.current?.click()}
                      disabled={!canUpload}
                      className="grid w-full place-items-center gap-2 rounded-lg border-2 border-dashed border-teal/40 bg-teal/5 px-6 py-10 text-center hover:bg-teal/10 disabled:opacity-60"
                    >
                      <UploadCloud className="size-8 text-teal" />
                      <div className="text-sm font-semibold">Drop file here or click to browse</div>
                      <div className="text-[12px] text-muted-foreground">{canUpload ? rule?.caption : "Your role cannot import data, or no client is selected."}</div>
                    </button>
                    )}
                    <input ref={inputRef} type="file" accept={rule?.accept} className="hidden" onChange={onPick} />
                  </>
              </div>
            )}
            {phase !== "idle" && src !== "recon" && src !== "tally-connector" && (
              <div className="rounded-lg border p-4">
                <div className="flex items-center gap-3">
                  <FileText className="size-5 text-teal" />
                  <div className="flex-1">
                    <div className="mono text-[13px] font-semibold">{fileInfo?.name}</div>
                    <div className="text-[11px] text-muted-foreground">{fileInfo?.meta}</div>
                  </div>
                  {phase === "done" ? <Pill state={lastIngestion?.readiness === "INVALID" ? "INVALID" : "VALIDATED"} /> : <span className="mono text-[12px] text-muted-foreground">{pct}%</span>}
                  {phase === "done" && (
                    <button onClick={() => { setPhase("idle"); setPct(0); }} className="rounded p-1 hover:bg-elevated">
                      <X className="size-4" />
                    </button>
                  )}
                </div>
                <Progress value={pct} className="mt-3" tone={phase === "done" ? "success" : "teal"} />
                <ol className="mt-3 grid grid-cols-4 gap-2 text-[11px]">
                  {[
                    ["Upload", pct >= 40],
                    ["Read file", pct >= 70],
                    ["Organise", pct >= 90],
                    ["Validate", pct >= 100],
                  ].map(([l, ok]) => (
                    <li key={l as string} className={cn("flex items-center gap-1.5 rounded-md border px-2 py-1.5", ok ? "border-success/40 text-success" : "text-muted-foreground")}>
                      {ok ? <CheckCircle2 className="size-3.5" /> : <span className="size-3.5 rounded-full border" />} {l}
                    </li>
                  ))}
                </ol>
                {phase === "done" && (
                  <div className="mt-3 grid gap-2 text-[12px] @lg:grid-cols-3">
                    <div className="rounded-md bg-elevated p-2">
                      <div className="caps">Documents</div>
                      <div className="mono mt-0.5 font-semibold">{summary?.documents?.toLocaleString("en-IN") ?? "—"}</div>
                    </div>
                    <div className="rounded-md bg-elevated p-2">
                      <div className="caps">Lines</div>
                      <div className="mono mt-0.5 font-semibold">{summary?.lines?.toLocaleString("en-IN") ?? "—"}</div>
                    </div>
                    <div className="rounded-md bg-elevated p-2">
                      <div className="caps">Result</div>
                      <div className="mt-0.5 font-semibold text-high">{summary?.warnings ?? 0} warnings · {summary?.errors ?? 0} errors</div>
                    </div>
                  </div>
                )}
              </div>
            )}
          </Card>

          <Card title="Imported files" pad={false}>
            {rows.length === 0 && periodsLoading && <div className="p-4 text-[12px] text-muted-foreground">Loading dataset…</div>}
            {rows.length === 0 && !periodsLoading && <Empty text={entityId === null ? "No client selected. Create an engagement in setup first." : "No imports yet. Upload a file above to get started."} />}
            {rows.length > 0 && <div className="overflow-x-auto">
              <table className="w-full">
                <thead>
                  <tr className="border-b">
                    <Th>Import</Th>
                    <Th>Source</Th>
                    <Th>Coverage</Th>
                    <Th right>Docs</Th>
                    <Th>Status</Th>
                    <Th>Imported on</Th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((b) => (
                    <tr key={b.key} onClick={() => setSel(b.key)} className={cn("cursor-pointer border-b last:border-0 hover:bg-elevated/60", batch?.key === b.key && "bg-teal/10")}>
                      <Td mono>{b.id}</Td>
                      <Td>
                        <div className="font-medium">{b.source}</div>
                        <div className="mono truncate text-[11px] text-muted-foreground" style={{ maxWidth: 220 }}>
                          {b.file}
                        </div>
                      </Td>
                      <Td mono className="text-[12px]">{b.coverage}</Td>
                      <Td right mono>{b.entries?.toLocaleString("en-IN") ?? "—"}</Td>
                      <Td>
                        <Pill state={b.status} />
                      </Td>
                      <Td className="text-[12px] text-muted-foreground">{b.at}</Td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>}
          </Card>

          {batch && (
            <Card title={`Validation report · ${batch.id}`}>
              <div className="grid gap-4 @lg:grid-cols-[1fr_1fr]">
                <dl className="space-y-2 text-[12px]">
                  {[
                    ["File", batch.file],
                    ["Source type", batch.family],
                    ["Coverage", batch.coverage],
                    ["Documents / lines", `${batch.entries?.toLocaleString("en-IN") ?? "—"} / ${batch.lines?.toLocaleString("en-IN") ?? "—"}`],
                    ["Imported", batch.uploadedBy === "—" ? batch.at : `${batch.uploadedBy} · ${batch.at}`],
                  ].map(([k, v]) => (
                    <div key={k} className="grid grid-cols-[130px_1fr] gap-2 border-b pb-2">
                      <dt className="text-muted-foreground">{k}</dt>
                      <dd className="mono break-all">{v}</dd>
                    </div>
                  ))}
                </dl>
                <div className="space-y-2">
                  <div className="caps">Messages</div>
                  {batch.messages.map((m, i) => (
                    <Msg key={i} tone={m.tone} text={m.text} />
                  ))}
                </div>
              </div>
            </Card>
          )}
        </div>
      </div>
    </Shell>
  );
}

function Msg({ tone, text }: { tone: "ok" | "warn" | "err"; text: string }) {
  return (
    <div className={cn("flex items-start gap-2 rounded-md border p-2 text-[12px]", tone === "warn" && "border-high/30 bg-high/10", tone === "err" && "border-critical/30 bg-critical/10", tone === "ok" && "border-success/30 bg-success/10")}>
      {tone === "ok" ? <CheckCircle2 className="mt-0.5 size-3.5 shrink-0 text-success" /> : <AlertTriangle className={cn("mt-0.5 size-3.5 shrink-0", tone === "warn" ? "text-high" : "text-critical")} />}
      {text}
    </div>
  );
}
