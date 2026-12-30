import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link } from "wouter";
import { Shell } from "../components/shell";
import { LoadingScreen } from "../components/LoadingScreen";
import { useSession } from "../components/session";
import { useToast } from "../components/toast";
import { Alert, Card, Chip, Empty, FlowRail, PageHeader, Pill, StateFlow, Stat, Th, Td } from "../components/ui/bits";
import { addWorkpaperReviewNote, createWorkpaper, exportWorkpaper, getWorkpaperReadiness, listWorkpapers, previewWorkpaperSheets, updateWorkpaper, type WorkpaperExportKind } from "../audit-api";
import { saveBlob } from "../lib/download";
import { WorkpaperPreview } from "../components/WorkpaperPreview";
import { WorkpaperLinks } from "../components/WorkpaperLinks";
import { stateLabel } from "../lib/live/planning";
import { canWriteAudit } from "../permissions";
import { BASE_URL, requestErrorMessage } from "../utils";
import {
  DEFAULT_WORKPAPER_TYPE,
  WORKPAPER_FLOW,
  WORKPAPER_RETURN_STATE,
  WORKPAPER_TYPES,
  availability,
  canMoveWorkpaperTo,
  coveredTypes,
  defaultGenerateType,
  filterWorkpapers,
  missingInputHints,
  nextWorkpaperStates,
  readinessByType,
  workpaperContents,
  workpaperCounts,
  workpaperRow,
  type WorkpaperFilter,
  type WorkpaperReadiness,
} from "../lib/live/workpapers";
import type { Workpaper } from "../types";
import { cn } from "@/lib/utils";
import { ArrowRight, Copy, Download, Eye, FilePlus2, GitBranch, Lock, MessageSquare, Plus, Send } from "lucide-react";

const NA = "Not available from API";
const inputCls = "w-full rounded-md border bg-elevated px-2 py-1.5 text-[12px] outline-none placeholder:text-muted-foreground focus:ring-2 focus:ring-teal/50";

export default function WorkpapersPage() {
  const { authFetch, user, activeEngagement, loading: sessionLoading } = useSession();
  const { toast } = useToast();
  const engagementId = activeEngagement?.id ?? null;
  const canWrite = canWriteAudit(user?.role ?? null);

  const [list, setList] = useState<Workpaper[]>([]);
  const [loading, setLoading] = useState(false);
  const [selId, setSelId] = useState<number | null>(null);
  const [filter, setFilter] = useState<WorkpaperFilter>("all");
  const [showNew, setShowNew] = useState(false);
  const [newType, setNewType] = useState(DEFAULT_WORKPAPER_TYPE);
  const [saving, setSaving] = useState(false);
  const [missing, setMissing] = useState<string[]>([]);
  const [readiness, setReadiness] = useState<WorkpaperReadiness[]>([]);
  const [readinessLoading, setReadinessLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [downloading, setDownloading] = useState(false);
  const [returning, setReturning] = useState(false);
  const [note, setNote] = useState("");
  const [previewing, setPreviewing] = useState<{ engagementId: number; workpaper: Workpaper } | null>(null);
  const currentEngagement = useRef<number | null>(engagementId);
  currentEngagement.current = engagementId;
  // True once the user chose a type themselves; a late readiness answer must not overrule that choice.
  const userPicked = useRef(false);

  const load = useCallback(async (id: number) => {
    setLoading(true);
    try {
      const rows = await listWorkpapers(BASE_URL, authFetch, id);
      if (currentEngagement.current !== id) return;
      setList(rows);
    } catch (err) {
      if (currentEngagement.current === id) toast("Could not load workpapers", requestErrorMessage(err), "info");
    } finally {
      if (currentEngagement.current === id) setLoading(false);
    }
  }, [authFetch, toast]);

  // Which types could be generated now. A failure leaves the list empty, which never blocks generation: the server still decides.
  const loadReadiness = useCallback(async (id: number) => {
    setReadinessLoading(true);
    try {
      const rows = await getWorkpaperReadiness(BASE_URL, authFetch, id);
      if (currentEngagement.current === id) setReadiness(rows);
    } catch {
      if (currentEngagement.current === id) setReadiness([]);
    } finally {
      if (currentEngagement.current === id) setReadinessLoading(false);
    }
  }, [authFetch]);

  // The answer can arrive after the panel is open (seconds on a large ledger): move off a preselected type that cannot be generated.
  // A type the user picked is left alone; the disabled Generate button and the hint explain it.
  useEffect(() => {
    if (!userPicked.current && readiness.length > 0 && availability(readinessByType(readiness).get(newType)) !== "ready") setNewType(defaultGenerateType(readiness));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [readiness]);

  useEffect(() => {
    userPicked.current = false;
    setList([]);
    setSelId(null);
    setMissing([]);
    setReadiness([]);
    setReturning(false);
    setNote("");
    if (engagementId !== null) {
      void load(engagementId);
      void loadReadiness(engagementId);
    } else setLoading(false);
  }, [engagementId, load, loadReadiness]);

  const rows = useMemo(() => list.map(workpaperRow), [list]);
  const counts = workpaperCounts(rows);
  const covered = coveredTypes(rows);
  const shown = filterWorkpapers(rows, filter);
  const selRow = rows.find((r) => r.id === selId) ?? rows[0] ?? null;
  const sel = selRow ? list.find((w) => w.id === selRow.id) ?? null : null;
  // Only the moves this role may make; SA 220 (preparer reviewing own work) is left to the backend: the session has no user id.
  const nextStates = sel ? nextWorkpaperStates(sel.status).filter((target) => canMoveWorkpaperTo(target, user?.role ?? null)) : [];
  const canReturn = nextStates.includes(WORKPAPER_RETURN_STATE);

  const generate = async () => {
    if (engagementId === null || !canWrite || saving) return;
    const startedFor = engagementId;
    setSaving(true);
    try {
      const result = await createWorkpaper(BASE_URL, authFetch, startedFor, { workpaper_type: newType });
      if (currentEngagement.current !== startedFor) return;
      if ("missing_inputs" in result) {
        setMissing(result.missing_inputs);
        toast("Missing source inputs", "The workpaper was not generated.", "info");
      } else if ("id" in result) {
        setMissing([]);
        setList((cur) => [...cur, result]);
        setSelId(result.id);
        setShowNew(false);
        toast("Workpaper generated", result.name);
        // The summary schedule is the only type that depends on saved workpapers, so no need to repeat the slow readiness check.
        setReadiness((cur) => cur.map((r) => (r.workpaper_type === "workpaper_summary" ? { ...r, status: "ready", missing_inputs: [] } : r)));
      }
    } catch (err) {
      if (currentEngagement.current === startedFor) toast("Could not generate workpaper", requestErrorMessage(err), "info");
    } finally {
      setSaving(false);
    }
  };

  const replaceRow = (updated: Workpaper) => setList((cur) => cur.map((w) => (w.id === updated.id ? updated : w)));

  const transition = async (workpaper: Workpaper, target: string, reviewNote?: string) => {
    if (engagementId === null || !canWrite || busy) return;
    const startedFor = engagementId;
    setBusy(true);
    try {
      if (reviewNote) await addWorkpaperReviewNote(BASE_URL, authFetch, startedFor, workpaper.id, reviewNote, workpaper.versions?.at(-1)?.id);
      const updated = await updateWorkpaper(BASE_URL, authFetch, startedFor, workpaper.id, { status: target });
      if (currentEngagement.current !== startedFor) return;
      replaceRow(updated);
      setReturning(false);
      setNote("");
      toast(reviewNote ? "Returned with review point" : "Workpaper updated", `${workpaper.name} · ${stateLabel(updated.status)}`);
    } catch (err) {
      if (currentEngagement.current !== startedFor) return;
      toast("Could not update workpaper", requestErrorMessage(err), "info");
      // A note may have been saved before a failed transition; refresh to show it.
      if (reviewNote) void load(startedFor);
    } finally {
      setBusy(false);
    }
  };

  // `scope` pins the export to the engagement a preview was opened for, even if the active one changed since.
  const download = async (workpaper: Workpaper, kind: WorkpaperExportKind, scope?: number) => {
    const startedFor = scope ?? engagementId;
    if (startedFor === null) return;
    setDownloading(true);
    try {
      const blob = await exportWorkpaper(BASE_URL, authFetch, startedFor, workpaper.id, kind);
      if (scope === undefined && currentEngagement.current !== startedFor) return;
      saveBlob(blob, kind === "zip" ? `workpaper-${workpaper.id}-evidence.zip` : `workpaper-${workpaper.id}.${kind}`);
    } catch (err) {
      if (scope !== undefined || currentEngagement.current === startedFor) toast("Could not export workpaper", requestErrorMessage(err), "info");
    } finally {
      setDownloading(false);
    }
  };

  const openNew = (type?: string) => {
    userPicked.current = type !== undefined;
    setNewType(type ?? defaultGenerateType(readiness));
    setShowNew(true);
  };
  const byType = readinessByType(readiness);
  const newState = availability(byType.get(newType));
  const options = WORKPAPER_TYPES.map((t) => ({ ...t, state: availability(byType.get(t.key)) }));
  const noSource = options.filter((o) => o.state === "no_source");
  const firstUncovered = options.find((o) => !covered.has(o.key) && o.state === "ready")?.key;

  if (engagementId === null) {
    return (
      <Shell>
        <FlowRail active="workpapers" />
        <PageHeader title="Workpapers" />
        {sessionLoading ? (
          <div className="text-sm text-muted-foreground">Loading engagement…</div>
        ) : (
          <>
            <Empty text="No engagement yet. Create one in Setup to open its workpapers." />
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
      <LoadingScreen title={saving ? "Preparing the workpaper…" : downloading ? "Preparing the download…" : busy ? "Working…" : null} />
      <FlowRail active="workpapers" />
      <PageHeader
        title="Workpapers"
        desc={`Structured registry across ${WORKPAPER_TYPES.length} categories. Each workpaper moves draft → prepared → manager review → partner review → approved → issued → locked. Locked papers are immutable; changes create a successor version.`}
        actions={
          <>
            <button disabled title={NA} className="flex items-center gap-1.5 rounded-md border px-3 py-2 text-sm hover:bg-elevated disabled:opacity-50">
              <Download className="size-4" /> Export all
            </button>
            <button
              disabled={!canWrite}
              title={canWrite ? undefined : "Read-only for this role"}
              onClick={() => (showNew ? setShowNew(false) : openNew())}
              className="flex items-center gap-1.5 rounded-md bg-teal px-3 py-2 text-sm font-semibold text-ink-900 hover:bg-teal/90 disabled:opacity-50"
            >
              <Plus className="size-4" /> New workpaper
            </button>
          </>
        }
      />

      {showNew && canWrite && (
        <Card title="New workpaper" className="mb-4">
          <p className="mb-3 text-[12px] text-muted-foreground">Generated only when the selected engagement has the required source data; otherwise the missing inputs are listed.</p>
          <div className="flex flex-wrap items-end gap-2">
            <label className="min-w-[16rem] flex-1 text-[12px] font-medium">
              Type
              <select aria-label="Workpaper type" value={newType} onChange={(e) => {
                  userPicked.current = true;
                  setNewType(e.target.value);
                }} className={cn(inputCls, "mt-1")}>
                {readiness.length === 0 ? (
                  options.map((o) => (
                    <option key={o.key} value={o.key}>
                      {o.title}
                    </option>
                  ))
                ) : (
                  (
                    [
                      ["ready", "Ready to generate"],
                      ["needs_data", "Needs data first"],
                      ["no_source", "No data source yet"],
                    ] as const
                  ).map(([state, label]) => (
                    <optgroup key={state} label={label}>
                      {options.filter((o) => o.state === state).map((o) => (
                        <option key={o.key} value={o.key} disabled={state === "no_source"}>
                          {o.title}
                        </option>
                      ))}
                    </optgroup>
                  ))
                )}
              </select>
            </label>
            <button
              disabled={saving || newState !== "ready"}
              onClick={() => void generate()}
              className="flex items-center gap-1.5 rounded-md bg-teal px-3 py-1.5 text-[12px] font-semibold text-ink-900 hover:bg-teal/90 disabled:cursor-not-allowed disabled:opacity-50"
            >
              {saving ? "Generating…" : "Generate"}
            </button>
            <button onClick={() => setShowNew(false)} className="rounded-md border px-3 py-1.5 text-[12px] hover:bg-elevated">
              Cancel
            </button>
          </div>
          {readinessLoading && readiness.length === 0 && (
            <p role="status" className="mt-3 text-[12px] text-muted-foreground">
              Checking which workpapers have data… this can take a few seconds on a large ledger.
            </p>
          )}
          {newState === "needs_data" && (
            <Alert className="mt-3" title="Workpaper not generated" summary={`${missing.length} source${missing.length === 1 ? "" : "s"} missing`} detailsTitle="What is missing">
              <ul className="list-disc space-y-1 pl-5">
                {missingInputHints(missing).map((hint) => (
                  <li key={hint}>{hint}</li>
                ))}
              </ul>
            </Alert>
          )}
          {noSource.length > 0 && (
            <p className="mt-3 text-[12px] text-muted-foreground">
              No import supplies the data for {noSource.map((o) => o.title).join(", ")} yet, so they cannot be generated.
            </p>
          )}
          {missing.length > 0 && (
            <div role="status" className="mt-3 rounded-md border border-high/40 bg-high/5 p-3 text-[12px]">
              <div className="font-semibold">Missing source inputs</div>
              <ul className="mt-1 list-disc pl-5 text-muted-foreground">
                {missingInputHints(missing).map((hint) => (
                  <li key={hint}>{hint}</li>
                ))}
              </ul>
            </div>
          )}
        </Card>
      )}

      <div className="grid gap-4 @lg:grid-cols-2 @5xl:grid-cols-5">
        <Stat label="Registry" value={`${counts.total} / ${WORKPAPER_TYPES.length}`} sub={`${covered.size} categories covered`} />
        <Stat label="Draft / prepared" value={counts.draftPrepared} sub="With preparers" />
        <Stat label="In review" value={counts.inReview} tone="high" sub="Manager or partner queue" />
        <Stat label="Approved / issued" value={counts.approvedIssued} tone="success" sub="Ready for pack" />
        <Stat label="Locked" value={counts.locked} sub="Immutable · successor only" />
      </div>

      <div className="mt-4 grid gap-4 @5xl:grid-cols-[1fr_380px]">
        <Card pad={false}>
          <div className="flex items-center gap-1 border-b px-3 py-2">
            {(
              [
                ["all", "All"],
                ["draft", "Draft / prepared"],
                ["review", "In review"],
              ] as const
            ).map(([k, l]) => (
              <button key={k} onClick={() => setFilter(k)} className={cn("rounded-md px-3 py-1.5 text-[12px]", filter === k ? "bg-teal/15 font-semibold text-teal" : "text-muted-foreground hover:bg-elevated")}>
                {l}
              </button>
            ))}
          </div>
          {loading ? (
            <div className="p-4 text-sm text-muted-foreground">Loading workpapers…</div>
          ) : shown.length === 0 ? (
            <div className="p-4">
              <Empty text={rows.length === 0 ? "No workpapers are available yet. Generate one from a source-backed type." : "No workpapers match this filter."} />
            </div>
          ) : (
            <table className="w-full">
              <thead>
                <tr className="border-b">
                  <Th>Ref</Th>
                  <Th>Workpaper</Th>
                  <Th>Category</Th>
                  <Th>Owner</Th>
                  <Th>Version</Th>
                  <Th>Status</Th>
                  <Th>Updated</Th>
                </tr>
              </thead>
              <tbody>
                {shown.map((w) => (
                  <tr key={w.id} onClick={() => { setSelId(w.id); setReturning(false); setNote(""); }} className={cn("cursor-pointer border-b last:border-0 hover:bg-elevated/60", selRow?.id === w.id && "bg-teal/5")}>
                    <Td mono className="whitespace-nowrap">{w.ref}</Td>
                    <Td>
                      <div className="flex items-center gap-1.5 font-medium">
                        {w.status === "locked" && <Lock className="size-3 text-muted-foreground" />}
                        {w.title}
                      </div>
                      <div className="mono text-[11px] text-muted-foreground">{w.type}</div>
                    </Td>
                    <Td className="text-muted-foreground">{w.category}</Td>
                    <Td className="text-muted-foreground">—</Td>
                    <Td mono>v{w.version}</Td>
                    <Td>
                      <Pill state={w.status} />
                    </Td>
                    <Td className="whitespace-nowrap text-muted-foreground">—</Td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Card>

        <div className="space-y-4">
          {selRow && sel && (
            <Card title={`${selRow.ref} · ${selRow.title}`} action={<Pill state={selRow.status} />}>
              <div className="mb-3 text-[12px] text-muted-foreground">
                {selRow.category} · v{selRow.version}
              </div>
              <StateFlow states={[...WORKPAPER_FLOW]} current={selRow.status} />
              <div className="mt-4 rounded-md border bg-elevated p-3 text-[12px]">
                <div className="caps mb-1">Contents</div>
                <ul className="space-y-1 text-muted-foreground">
                  {workpaperContents(sel).map((line) => (
                    <li key={line}>• {line}</li>
                  ))}
                </ul>
              </div>
              {engagementId !== null && <WorkpaperLinks authFetch={authFetch} engagementId={engagementId} workpaper={sel} canWrite={canWrite} onLinked={() => void load(engagementId)} />}
              <div className="mt-4 grid grid-cols-2 gap-2">
                {nextStates
                  .filter((target) => target !== WORKPAPER_RETURN_STATE)
                  .map((target) => (
                    <button
                      key={target}
                      disabled={!canWrite || busy}
                      title={canWrite ? undefined : "Read-only for this role"}
                      onClick={() => void transition(sel, target)}
                      className="col-span-2 flex items-center justify-center gap-1.5 rounded-md bg-teal px-3 py-1.5 text-[12px] font-semibold text-ink-900 hover:bg-teal/90 disabled:opacity-50"
                    >
                      <ArrowRight className="size-3.5" /> Move to {stateLabel(target)}
                    </button>
                  ))}
                {selRow.status === "locked" && (
                  <button disabled title={NA} className="col-span-2 flex items-center justify-center gap-1.5 rounded-md border px-3 py-2 text-[12px] font-medium hover:bg-elevated disabled:opacity-50">
                    <GitBranch className="size-3.5" /> Create successor version (v{selRow.version + 1})
                  </button>
                )}
                {canReturn && !returning && (
                  <button
                    disabled={!canWrite || busy}
                    title={canWrite ? undefined : "Read-only for this role"}
                    onClick={() => setReturning(true)}
                    className="col-span-2 flex items-center justify-center gap-1.5 rounded-md border border-high/40 px-3 py-1.5 text-[12px] text-high hover:bg-elevated disabled:opacity-50"
                  >
                    <MessageSquare className="size-3.5" /> Return with review point
                  </button>
                )}
                {canReturn && returning && canWrite && (
                  <div className="col-span-2 space-y-2">
                    <textarea aria-label="Review point" value={note} onChange={(e) => setNote(e.target.value)} rows={3} placeholder="What must the preparer address?" className={inputCls} />
                    <div className="flex gap-2">
                      <button
                        disabled={busy || !note.trim()}
                        onClick={() => void transition(sel, WORKPAPER_RETURN_STATE, note.trim())}
                        className="flex flex-1 items-center justify-center gap-1.5 rounded-md border border-high/40 px-3 py-1.5 text-[12px] text-high hover:bg-elevated disabled:opacity-50"
                      >
                        <Send className="size-3.5" /> Return to {stateLabel(WORKPAPER_RETURN_STATE)}
                      </button>
                      <button onClick={() => { setReturning(false); setNote(""); }} className="rounded-md border px-3 py-1.5 text-[12px] hover:bg-elevated">
                        Cancel
                      </button>
                    </div>
                  </div>
                )}
                <button onClick={() => engagementId !== null && setPreviewing({ engagementId, workpaper: sel })} className="flex items-center justify-center gap-1.5 rounded-md border border-teal/40 px-3 py-1.5 text-[12px] text-teal hover:bg-elevated">
                  <Eye className="size-3.5" /> Preview
                </button>
                {(["pdf", "xlsx", "zip"] as const).map((kind) => (
                  <button key={kind} onClick={() => void download(sel, kind)} className="flex items-center justify-center gap-1.5 rounded-md border px-3 py-1.5 text-[12px] hover:bg-elevated">
                    <Download className="size-3.5" /> {kind === "zip" ? "Evidence ZIP" : kind.toUpperCase()}
                  </button>
                ))}
                <button disabled title={NA} className="flex items-center justify-center gap-1.5 rounded-md border px-3 py-1.5 text-[12px] hover:bg-elevated disabled:opacity-50">
                  <Copy className="size-3.5" /> Duplicate
                </button>
              </div>
              {selRow.status === "locked" && (
                <div className="mt-3 flex items-center gap-1.5 text-[11px] text-muted-foreground">
                  <Lock className="size-3" /> Locked · immutable
                </div>
              )}
            </Card>
          )}

          <Card title="Category coverage" action={<Chip>{covered.size} / {WORKPAPER_TYPES.length}</Chip>}>
            <div className="flex flex-wrap gap-1">
              {WORKPAPER_TYPES.map((c) => (
                <span key={c.key} className={cn("rounded border px-1.5 py-0.5 text-[10px]", covered.has(c.key) ? "border-teal/40 bg-teal/10 text-teal" : "border-dashed text-muted-foreground")}>
                  {c.title}
                </span>
              ))}
            </div>
            <button
              disabled={!canWrite || !firstUncovered}
              onClick={() => firstUncovered && openNew(firstUncovered)}
              className="mt-3 flex items-center gap-1.5 text-[12px] text-teal hover:underline disabled:opacity-50"
            >
              <FilePlus2 className="size-3.5" /> Create from template for uncovered category
            </button>
          </Card>

          <Link to="/app/audit-pack" className="card rise flex items-center justify-between p-4 text-[13px] hover:border-teal/50">
            <span>
              <div className="font-semibold">Assemble audit pack</div>
              <div className="text-[12px] text-muted-foreground">Requires all workpapers approved or issued</div>
            </span>
            <ArrowRight className="size-4 text-teal" />
          </Link>
        </div>
      </div>
      {previewing && (
        <WorkpaperPreview
          title={previewing.workpaper.name}
          loadPdf={() => exportWorkpaper(BASE_URL, authFetch, previewing.engagementId, previewing.workpaper.id, "pdf")}
          loadSheets={() => previewWorkpaperSheets(BASE_URL, authFetch, previewing.engagementId, previewing.workpaper.id)}
          onDownload={(kind) => void download(previewing.workpaper, kind, previewing.engagementId)}
          onClose={() => setPreviewing(null)}
        />
      )}
    </Shell>
  );
}
