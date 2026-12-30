import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { ChangeEvent, FormEvent } from "react";
import { Link } from "wouter";
import { Shell } from "../components/shell";
import { LoadingScreen } from "../components/LoadingScreen";
import { useSession } from "../components/session";
import { useToast } from "../components/toast";
import { Avatar, Card, Empty, FlowRail, PageHeader, Pill, StateFlow, Stat, Th, Td } from "../components/ui/bits";
import {
  canStartEvidenceReview,
  commentOnEvidenceFile,
  commentOnEvidenceRequest,
  createEvidenceFolder,
  createEvidenceRequest,
  downloadEvidence,
  downloadEvidenceChecklist,
  downloadEvidenceVersion,
  getEvidence,
  linkEvidence,
  nextEvidenceRequestActions,
  transitionEvidenceRequest,
  deleteEvidenceFolder,
  deleteEvidenceRequest,
  removeEvidenceRequestFile,
  sendEvidenceRequests,
  updateEvidenceRequest,
  uploadEvidence,
  uploadEvidenceRequest,
} from "../audit-api";
import { canWriteAudit, canWriteEvidence } from "../permissions";
import { saveBlob } from "../lib/download";
import { BASE_URL, requestErrorMessage } from "../utils";
import { assigneeOptions, buildEvidenceRows, downloadFilename, evidenceStats, filterEvidenceRows, findingLinkIds, formatBytes, linkedLabel, uploaderLabel } from "../lib/live/evidence";
import type { EvidenceTab } from "../lib/live/evidence";
import { initialsFromUser } from "../lib/live/session";
import type { EvidenceRoom, EvidenceTargetType } from "../types";
import { cn } from "@/lib/utils";
import { Check, Download, FileSpreadsheet, FileText, FolderPlus, History, Plus, Send, ShieldCheck, Upload, X } from "lucide-react";

const SECTIONS = ["Standard", "Ledger", "Finding", "Other"] as const;
const STATUS_LABEL: Record<string, string> = { not_applicable: "not to be received" };
// Only requests nobody has answered yet can be sent or ruled out in bulk.
const bulkable = (r: { requestId: number | null; status: string }) => r.requestId !== null && r.status === "requested";

const inputCls = "w-full rounded-md border bg-elevated px-2 py-1.5 text-[12px] outline-none placeholder:text-muted-foreground focus:ring-2 focus:ring-teal/50";
const btnCls = "flex items-center justify-center gap-1.5 rounded-md border px-3 py-1.5 text-[12px] hover:bg-elevated disabled:opacity-50";

// The due date is set automatically: one week out (local date, YYYY-MM-DD).
const defaultDue = () => new Date(Date.now() + 7 * 864e5).toLocaleDateString("en-CA");

export default function EvidencePage() {
  const { authFetch, user, activeEngagement, loading: sessionLoading } = useSession();
  const { toast } = useToast();
  const engagementId = activeEngagement?.id ?? null;
  const engagementRef = useRef(engagementId);
  engagementRef.current = engagementId;
  const role = user?.role ?? null;
  const canManage = canWriteAudit(role);
  const canUpload = canWriteEvidence(role);
  const isClient = role === "client";

  const [room, setRoom] = useState<EvidenceRoom | null>(null);
  const [loading, setLoading] = useState(false);
  const [dragOver, setDragOver] = useState(false);
  const [working, setWorking] = useState<string | null>(null); // what is running, for the loading screen
  const saving = working !== null;
  const requestSequence = useRef(0);
  const [selKey, setSelKey] = useState<string | null>(null);
  const [tab, setTab] = useState<EvidenceTab>("all");
  const [folderId, setFolderId] = useState<number | null>(null);
  const [section, setSection] = useState<string | null>(null);
  const [picked, setPicked] = useState<Set<number>>(new Set());
  // "Ask client" elsewhere links here with ?ask=<title>, which opens a new request with that title.
  const [askTitle] = useState(() => new URLSearchParams(window.location.search).get("ask")?.slice(0, 255) ?? "");
  const [panel, setPanel] = useState<"request" | "upload" | null>(askTitle ? "request" : null);
  const [showVersions, setShowVersions] = useState(false);

  const [folderName, setFolderName] = useState("");
  const [folderParent, setFolderParent] = useState("");
  const [reqTitle, setReqTitle] = useState(askTitle);
  const [reqDescription, setReqDescription] = useState("");
  const [reqAssignee, setReqAssignee] = useState("");
  const [fileTags, setFileTags] = useState("");
  const [fileDescription, setFileDescription] = useState("");
  const [editDescription, setEditDescription] = useState("");
  const [editAssignee, setEditAssignee] = useState("");
  const [editFolder, setEditFolder] = useState("");
  const [commentText, setCommentText] = useState("");
  const [reviewNote, setReviewNote] = useState("");
  const [targetType, setTargetType] = useState<EvidenceTargetType>("exception");
  const [targetId, setTargetId] = useState("");

  const load = useCallback(async () => {
    const requestId = ++requestSequence.current;
    if (engagementId === null) {
      setRoom(null);
      setLoading(false);
      return;
    }
    setLoading(true);
    try {
      const data = await getEvidence(BASE_URL, authFetch, engagementId);
      if (requestId === requestSequence.current) setRoom(data);
    } catch (err: unknown) {
      if (requestId === requestSequence.current) {
        setRoom(null);
        toast("Could not load evidence", requestErrorMessage(err), "info");
      }
    } finally {
      if (requestId === requestSequence.current) setLoading(false);
    }
  }, [authFetch, engagementId, toast]);

  useEffect(() => {
    setSelKey(null);
    setFolderId(null);
    setPicked(new Set());
    setPanel((p) => (p === "request" && askTitle ? p : null));
    void load();
  }, [load, askTitle]);

  const allRows = useMemo(() => (room ? buildEvidenceRows(room) : []), [room]);
  const rows = useMemo(() => filterEvidenceRows(allRows, tab, folderId, section), [allRows, tab, folderId, section]);
  const stats = useMemo(() => evidenceStats(allRows), [allRows]);
  const sel = allRows.find((r) => r.key === selKey) ?? rows[0] ?? null;

  const selRequest = room && sel?.requestId != null ? room.requests.find((r) => r.id === sel.requestId) ?? null : null;
  const selFile = room && sel?.fileId != null ? room.files.find((f) => f.id === sel.fileId) ?? null : null;

  // Seed the edit form whenever a different request is selected.
  const selRequestId = selRequest?.id ?? null;
  useEffect(() => {
    setEditDescription(selRequest?.description ?? "");
    setEditAssignee(selRequest?.assigned_to_user_id ? String(selRequest.assigned_to_user_id) : "");
    setEditFolder(selRequest?.folder_id ? String(selRequest.folder_id) : "");
    setReviewNote("");
    setShowVersions(false);
    setCommentText("");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selRequestId, selFile?.id]);

  // Shared write wrapper: saving flag, error toast, then reload.
  const run = async (action: () => Promise<unknown>, done?: string, title = "Working…"): Promise<boolean> => {
    if (engagementId === null) return false;
    const engagementAtStart = engagementId;
    setWorking(title);
    try {
      await action();
      if (done) toast(done);
      if (engagementRef.current === engagementAtStart) await load();
      return true;
    } catch (err: unknown) {
      toast("Evidence update failed", requestErrorMessage(err), "info");
      return false;
    } finally {
      setWorking(null);
    }
  };

  const submitFolder = async (e: FormEvent) => {
    e.preventDefault();
    if (engagementId === null || !canManage || !folderName.trim()) return;
    const ok = await run(() => createEvidenceFolder(BASE_URL, authFetch, engagementId, { name: folderName.trim(), parent_id: folderParent ? Number(folderParent) : null }), "Folder created");
    if (ok) {
      setFolderName("");
      setFolderParent("");
    }
  };

  const removeRequest = async () => {
    if (engagementId === null || !canManage || !selRequest) return;
    if (!window.confirm(`Delete request "${selRequest.title}"? This cannot be undone.`)) return;
    if (await run(() => deleteEvidenceRequest(BASE_URL, authFetch, engagementId, selRequest.id), "Request deleted")) setSelKey(null);
  };

  const removeFile = async () => {
    if (engagementId === null || !canUpload || !selRequest || !selFile) return;
    if (!window.confirm(`Remove "${selFile.name}"? The request goes back to "requested" so a new file can be uploaded.`)) return;
    await run(() => removeEvidenceRequestFile(BASE_URL, authFetch, engagementId, selRequest.id), "File removed");
  };

  const removeFolder = async () => {
    if (engagementId === null || !canManage || !selFolder) return;
    if (!window.confirm(`Delete folder "${selFolder.name}" and its subfolders? Files and requests inside move to Root; nothing else is deleted.`)) return;
    if (await run(() => deleteEvidenceFolder(BASE_URL, authFetch, engagementId, selFolder.id), "Folder deleted")) setFolderId(null);
  };

  const submitRequest = async (e: FormEvent) => {
    e.preventDefault();
    if (engagementId === null || !canManage || !reqTitle.trim()) return;
    const ok = await run(
      () =>
        createEvidenceRequest(BASE_URL, authFetch, engagementId, {
          title: reqTitle.trim(),
          description: reqDescription.trim() || null,
          assigned_to_user_id: reqAssignee ? Number(reqAssignee) : null,
          due_date: defaultDue(),
          folder_id: folderId,
        }),
      "Evidence requested",
    );
    if (ok) {
      setReqTitle("");
      setReqDescription("");
      setReqAssignee("");
      setPanel(null);
    }
  };

  const uploadFile = async (file: File | undefined, requestId?: number) => {
    if (!file || engagementId === null || !canUpload) return;
    const ok = await run(
      () => (requestId ? uploadEvidenceRequest(BASE_URL, authFetch, engagementId, requestId, file, fileTags, fileDescription) : uploadEvidence(BASE_URL, authFetch, engagementId, file, folderId, fileTags, fileDescription)),
      "Evidence uploaded",
      `Uploading ${file.name}…`,
    );
    if (ok && !requestId) {
      setPanel(null);
      setFileTags("");
      setFileDescription("");
    }
  };

  const upload = async (e: ChangeEvent<HTMLInputElement>, requestId?: number) => {
    const input = e.currentTarget;
    await uploadFile(input.files?.[0], requestId);
    input.value = "";
  };

  const transition = (target: string) => {
    if (engagementId === null || !canManage || !selRequest) return;
    const needsNote = target === "rejected" || target === "not_applicable";
    const note = needsNote ? reviewNote.trim() : undefined;
    if (needsNote && !note) {
      toast(target === "rejected" ? "Review note required" : "Reason required", target === "rejected" ? "Add a review note before rejecting evidence." : "Say why the client need not send this.", "info");
      return;
    }
    void run(async () => {
      await transitionEvidenceRequest(BASE_URL, authFetch, engagementId, selRequest.id, target, note);
      setReviewNote("");
    }, "Request updated");
  };

  // Send drafts to the client: the picked ones, or every draft still to be received.
  const sendDrafts = async (ids?: number[]) => {
    if (engagementId === null || !canManage) return;
    const ok = await run(async () => {
      const sent = await sendEvidenceRequests(BASE_URL, authFetch, engagementId, ids);
      toast(sent.length ? `Sent ${sent.length} request${sent.length === 1 ? "" : "s"} to the client` : "Nothing to send");
    });
    if (ok) setPicked(new Set());
  };

  const markNotApplicable = async (ids: number[]) => {
    if (engagementId === null || !canManage || ids.length === 0) return;
    const reason = window.prompt(`Why need the client not send ${ids.length === 1 ? "this document" : `these ${ids.length} documents`}?`)?.trim();
    if (!reason) return;
    const ok = await run(async () => {
      for (const id of ids) await transitionEvidenceRequest(BASE_URL, authFetch, engagementId, id, "not_applicable", reason);
    }, `Marked ${ids.length} not to be received`);
    if (ok) setPicked(new Set());
  };

  const exportChecklist = () => {
    if (engagementId === null) return;
    void downloadBlob(() => downloadEvidenceChecklist(BASE_URL, authFetch, engagementId), `documents-engagement-${engagementId}.xlsx`);
  };

  const togglePick = (id: number) =>
    setPicked((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  const submitRequestUpdate = async (e: FormEvent) => {
    e.preventDefault();
    if (engagementId === null || !canManage || !selRequest) return;
    await run(
      () => updateEvidenceRequest(BASE_URL, authFetch, engagementId, selRequest.id, { description: editDescription.trim() || null, assigned_to_user_id: editAssignee ? Number(editAssignee) : null, folder_id: editFolder ? Number(editFolder) : null }),
      "Request saved",
    );
  };

  const submitComment = async (e: FormEvent) => {
    e.preventDefault();
    const body = commentText.trim();
    if (engagementId === null || !body) return;
    let action: (() => Promise<unknown>) | null = null;
    if (selRequest) action = () => commentOnEvidenceRequest(BASE_URL, authFetch, engagementId, selRequest.id, body);
    else if (selFile) action = () => commentOnEvidenceFile(BASE_URL, authFetch, engagementId, selFile.id, body);
    if (!action) return;
    if (await run(action, "Comment added")) setCommentText("");
  };

  const submitLink = async (e: FormEvent) => {
    e.preventDefault();
    if (engagementId === null || !canManage || !selFile || !targetId) return;
    if (await run(() => linkEvidence(BASE_URL, authFetch, engagementId, selFile.id, { target_type: targetType, target_id: Number(targetId) }), "Link saved")) setTargetId("");
  };

  const downloadBlob = async (fetchBlob: () => Promise<Blob>, name: string) => {
    if (engagementId === null) return;
    setWorking("Preparing the download…");
    try {
      saveBlob(await fetchBlob(), name);
    } catch (err: unknown) {
      toast("Download failed", requestErrorMessage(err), "info");
    } finally {
      setWorking(null);
    }
  };

  if (!activeEngagement) {
    return (
      <Shell>
        {!isClient && <FlowRail active="evidence" />}
        <PageHeader title="Evidence room" />
        {sessionLoading ? (
          <div className="text-sm text-muted-foreground">Loading engagement…</div>
        ) : isClient ? (
          <Empty text="Your audit firm has not added you to an audit yet. Ask them to add you to the engagement team." />
        ) : (
          <>
            <Empty text="No engagement yet. Create one in Setup to open its evidence room." />
            <Link to="/setup" className="mt-3 inline-block text-[12px] text-teal hover:underline">
              Go to setup →
            </Link>
          </>
        )}
      </Shell>
    );
  }

  const people = room?.people ?? [];
  const nameOf = (id: number | null | undefined) => uploaderLabel(id, people, isClient);
  const selStatus = sel?.status ?? "requested";
  const actions = selRequest ? nextEvidenceRequestActions(selRequest.status) : [];
  const ready = selRequest ? canStartEvidenceReview(selRequest, selFile ?? undefined) : false;
  const canUploadToRequest = canUpload && !!selRequest && (selRequest.status === "requested" || selRequest.status === "resubmitted");
  const findingIds = room && selFile ? findingLinkIds(room.links, selFile.id) : [];
  const otherLinks = room && selFile ? room.links.filter((l) => l.evidence_file_id === selFile.id && l.target_type !== "exception") : [];
  const selComments = room && sel ? room.comments.filter((c) => (selRequest && c.evidence_request_id === selRequest.id) || (selFile && c.evidence_file_id === selFile.id)) : [];
  const selFolder = room?.folders.find((f) => f.id === folderId);
  const pickable = rows.filter(bulkable);
  const pickedRows = allRows.filter((r) => r.requestId !== null && picked.has(r.requestId) && bulkable(r));
  const pickedDrafts = pickedRows.filter((r) => r.draft).map((r) => r.requestId as number);

  return (
    <Shell>
      <LoadingScreen title={working} />
      {!isClient && <FlowRail active="evidence" />}
      <PageHeader
        title="Evidence room"
        desc={
          isClient
            ? "Upload what your auditor has asked for, and see what has been accepted."
            : "Client uploads land here through the portal. Every file is versioned and linked to a finding, reconciliation or workpaper. Only staff can accept or reject."
        }
        actions={
          <>
            {canManage && (
              <button onClick={exportChecklist} disabled={saving || !room} className="flex items-center gap-1.5 rounded-md border px-3 py-2 text-sm hover:bg-elevated disabled:opacity-50">
                <FileSpreadsheet className="size-4" /> Export checklist
              </button>
            )}
            {canManage && (
              <button onClick={() => setPanel((p) => (p === "request" ? null : "request"))} className="flex items-center gap-1.5 rounded-md border px-3 py-2 text-sm hover:bg-elevated">
                <Plus className="size-4" /> New request
              </button>
            )}
            {canManage && stats.drafts > 0 && (
              <button onClick={() => void sendDrafts()} disabled={saving} className="flex items-center gap-1.5 rounded-md border border-teal px-3 py-2 text-sm font-semibold text-teal hover:bg-teal/10 disabled:opacity-50">
                <Send className="size-4" /> Send {stats.drafts} draft{stats.drafts === 1 ? "" : "s"} to client
              </button>
            )}
            {canUpload && (
              <button onClick={() => setPanel((p) => (p === "upload" ? null : "upload"))} className="flex items-center gap-1.5 rounded-md bg-teal px-3 py-2 text-sm font-semibold text-ink-900 hover:bg-teal/90">
                <Upload className="size-4" /> {isClient ? "Upload another file" : "Upload on behalf"}
              </button>
            )}
          </>
        }
      />

      <div className={cn("grid gap-4 @lg:grid-cols-2", isClient ? "@5xl:grid-cols-3" : "@5xl:grid-cols-4")}>
        <Stat label="Yet to be received" value={loading && !room ? "—" : stats.requested + stats.rejected} tone="high" sub={canManage && stats.drafts ? `+${stats.drafts} drafts not sent · ${stats.rejected} rejected` : `Sent to client · ${stats.rejected} rejected`} />
        <Stat label="Awaiting staff review" value={loading && !room ? "—" : stats.review} tone="teal" sub="Uploaded, not yet accepted" />
        <Stat label="Accepted" value={loading && !room ? "—" : stats.accepted} tone="success" sub="Accepted by reviewer" />
        {!isClient && <Stat label="Not to be received" value={loading && !room ? "—" : stats.notApplicable} tone="neutral" sub="Ruled out by the firm, with a reason" />}
      </div>

      {loading && !room ? (
        <div className="mt-4 text-sm text-muted-foreground">Loading evidence room…</div>
      ) : !room ? (
        <div className="mt-4">
          <Empty text="Evidence room could not be loaded." />
        </div>
      ) : (
        <div className="mt-4 grid gap-4 @5xl:grid-cols-[1fr_400px]">
          <div className="space-y-4">
            {panel === "request" && canManage && (
              <Card title="Request evidence" action={<span className="text-[12px] text-muted-foreground">{selFolder ? `Folder · ${selFolder.name}` : "Root"}</span>}>
                <form onSubmit={submitRequest} className="grid gap-2 @sm:grid-cols-2">
                  <input required value={reqTitle} onChange={(e) => setReqTitle(e.target.value)} placeholder="Request title, e.g. Signed bank confirmation" aria-label="Request title" className={cn(inputCls, "@sm:col-span-2")} />
                  <textarea value={reqDescription} onChange={(e) => setReqDescription(e.target.value)} placeholder="Description" aria-label="Request description" className={cn(inputCls, "min-h-16 @sm:col-span-2")} />
                  <select value={reqAssignee} onChange={(e) => setReqAssignee(e.target.value)} aria-label="Assign to" className={cn(inputCls, "sm:col-span-2")}>
                    <option value="">Unassigned</option>
                    {assigneeOptions(people).map((o) => (
                      <option key={o.id} value={o.id}>
                        {o.label}
                      </option>
                    ))}
                  </select>
                  <button type="submit" disabled={saving || !reqTitle.trim()} className="col-span-full flex items-center justify-center gap-1.5 rounded-md bg-teal px-3 py-1.5 text-[12px] font-semibold text-ink-900 hover:bg-teal/90 disabled:opacity-50">
                    <Send className="size-3.5" /> Create request
                  </button>
                </form>
              </Card>
            )}
            {panel === "upload" && canUpload && (
              <Card title="Upload evidence" action={<span className="text-[12px] text-muted-foreground">{selFolder ? `Folder · ${selFolder.name}` : "Root"}</span>}>
                <div className="grid gap-2">
                  <input value={fileTags} onChange={(e) => setFileTags(e.target.value)} placeholder="Tags (comma separated)" aria-label="Tags" className={inputCls} />
                  <textarea value={fileDescription} onChange={(e) => setFileDescription(e.target.value)} placeholder="Description" aria-label="File description" className={cn(inputCls, "min-h-16")} />
                  <label className={cn(btnCls, "cursor-pointer", saving && "opacity-50")}>
                    <Upload className="size-3.5" /> Choose file
                    <input type="file" accept=".pdf,image/*,.csv,.xls,.xlsx,.xml" className="sr-only" disabled={saving} onChange={(e) => void upload(e)} />
                  </label>
                  <div className="text-[11px] text-muted-foreground">PDF, image, CSV, XLS, XLSX or XML, max 32 MiB. Each upload creates an immutable version.</div>
                </div>
              </Card>
            )}
            <Card pad={false}>
              <div className="flex flex-wrap items-center gap-1 border-b px-3 py-2">
                {(
                  [
                    ["all", "All"],
                    ...(canManage ? ([["drafts", `Drafts${stats.drafts ? ` · ${stats.drafts}` : ""}`]] as const) : []),
                    ["requested", "Yet to be received"],
                    ["review", "To review"],
                    ["accepted", "Accepted"],
                    ["not_applicable", "Not to be received"],
                  ] as const
                ).map(([k, l]) => (
                  <button key={k} onClick={() => setTab(k)} className={cn("rounded-md px-3 py-1.5 text-[12px]", tab === k ? "bg-teal/15 font-semibold text-teal" : "text-muted-foreground hover:bg-elevated")}>
                    {l}
                  </button>
                ))}
                <select value={section ?? ""} onChange={(e) => setSection(e.target.value || null)} aria-label="Section" className="ml-auto rounded-md border bg-elevated px-2 py-1 text-[12px]">
                  <option value="">All sections</option>
                  {SECTIONS.map((name) => (
                    <option key={name} value={name}>
                      {name}
                    </option>
                  ))}
                </select>
              </div>
              {canManage && pickedRows.length > 0 && (
                <div className="flex flex-wrap items-center gap-2 border-b bg-teal/5 px-3 py-2 text-[12px]">
                  <span className="font-semibold">{pickedRows.length} selected</span>
                  {pickedDrafts.length > 0 && (
                    <button onClick={() => void sendDrafts(pickedDrafts)} disabled={saving} className={btnCls}>
                      <Send className="size-3.5" /> Send {pickedDrafts.length} to client
                    </button>
                  )}
                  <button onClick={() => void markNotApplicable(pickedRows.map((r) => r.requestId as number))} disabled={saving} className={btnCls}>
                    Not to be received…
                  </button>
                  <button onClick={() => setPicked(new Set())} className="ml-auto text-muted-foreground hover:underline">
                    Clear
                  </button>
                </div>
              )}
              {rows.length === 0 ? (
                <div className="p-4">
                  <Empty text={allRows.length === 0 ? "No evidence requests or files yet." : "Nothing matches this view."} />
                </div>
              ) : (
                <table className="w-full">
                  <thead>
                    <tr className="border-b">
                      {canManage && (
                        <Th>
                          <input
                            type="checkbox"
                            aria-label="Select every open request shown"
                            disabled={pickable.length === 0}
                            checked={pickable.length > 0 && pickable.every((r) => picked.has(r.requestId as number))}
                            onChange={(e) => setPicked(e.target.checked ? new Set(pickable.map((r) => r.requestId as number)) : new Set())}
                          />
                        </Th>
                      )}
                      <Th>Document</Th>
                      {!isClient && <Th>Linked to</Th>}
                      <Th>Status</Th>
                      <Th>Version</Th>
                      <Th>By</Th>
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map((e) => {
                      const ids = findingLinkIds(room.links, e.fileId);
                      return (
                        <tr key={e.key} onClick={() => setSelKey(e.key)} className={cn("cursor-pointer border-b last:border-0 hover:bg-elevated/60", sel?.key === e.key && "bg-teal/5")}>
                          {canManage && (
                            <Td>
                              {bulkable(e) && (
                                <input type="checkbox" aria-label={`Select ${e.title}`} checked={picked.has(e.requestId as number)} onClick={(ev) => ev.stopPropagation()} onChange={() => togglePick(e.requestId as number)} />
                              )}
                            </Td>
                          )}
                          <Td>
                            <div className="flex items-center gap-2">
                              {e.type === "XLSX" ? <FileSpreadsheet className="size-4 text-success" /> : <FileText className="size-4 text-critical" />}
                              <div>
                                <div className="max-w-[260px] truncate font-medium">{e.title}</div>
                                <div className="mono text-[11px] text-muted-foreground">
                                  {e.code}
                                  {e.requestId !== null && ` · ${e.source}`}
                                  {e.fileId !== null && ` · ${e.type}${e.size ? ` · ${e.size}` : ""}`}
                                  {e.draft && <span className="ml-1.5 rounded border px-1 font-sans font-semibold text-high">Draft</span>}
                                </div>
                              </div>
                            </div>
                          </Td>
                          {!isClient && (
                            <Td>
                              {ids.length === 0 ? (
                                <span className="text-muted-foreground">—</span>
                              ) : (
                                ids.map((id, i) => (
                                  <span key={id}>
                                    {i > 0 && ", "}
                                    <Link to={`/app/findings/${id}`} onClick={(ev) => ev.stopPropagation()} className="text-teal hover:underline">
                                      Finding #{id}
                                    </Link>
                                  </span>
                                ))
                              )}
                            </Td>
                          )}
                          <Td>
                            <Pill state={e.status}>{STATUS_LABEL[e.status]}</Pill>
                          </Td>
                          <Td mono>{e.version ? `v${e.version}` : "—"}</Td>
                          <Td>
                            {e.uploaderId ? (
                              <span className="flex items-center gap-1.5 text-[12px]">
                                <Avatar initials={initialsFromUser(nameOf(e.uploaderId))} size={5} /> {nameOf(e.uploaderId)}
                              </span>
                            ) : (
                              <span className="text-muted-foreground">—</span>
                            )}
                          </Td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              )}
            </Card>
          </div>

          <div className="space-y-4">
            {!sel ? (
              <Card title="Evidence">
                <Empty text="Select a request or file to see its details." />
              </Card>
            ) : (
              <Card title={sel.code} action={<Pill state={selStatus}>{STATUS_LABEL[selStatus]}</Pill>}>
                <div
                  onDragOver={canUploadToRequest ? (e) => { e.preventDefault(); setDragOver(true); } : undefined}
                  onDragLeave={canUploadToRequest ? () => setDragOver(false) : undefined}
                  onDrop={
                    canUploadToRequest && selRequest
                      ? (e) => {
                          e.preventDefault();
                          setDragOver(false);
                          if (!saving) void uploadFile(e.dataTransfer.files[0], selRequest.id);
                        }
                      : undefined
                  }
                  className={cn("flex aspect-[4/3] items-center justify-center rounded-md border border-dashed bg-elevated", dragOver && "border-teal bg-teal/10")}
                >
                  <div className="text-center text-muted-foreground">
                    {sel.type === "XLSX" ? <FileSpreadsheet className="mx-auto size-10" /> : <FileText className="mx-auto size-10" />}
                    <div className="mt-2 text-[12px]">{dragOver ? "Drop to upload" : !selFile ? (canUploadToRequest ? "Nothing uploaded yet · drag a file here" : "Nothing uploaded yet") : `Preview · ${sel.type} · ${sel.size}`}</div>
                  </div>
                </div>
                <div className="mt-3 text-[13px] font-semibold">{sel.title}</div>
                {selRequest?.description && <div className="mt-1 whitespace-pre-line text-[12px] text-muted-foreground">{selRequest.description}</div>}
                {selRequest?.rejection_note && <div className="mt-1 text-[12px] text-critical">Review note: {selRequest.rejection_note}</div>}
                {selRequest?.status === "not_applicable" && <div className="mt-1 text-[12px] text-muted-foreground">Not to be received: {selRequest.na_reason}</div>}
                {canManage && selRequest && sel.draft && (
                  <div className="mt-2 flex items-center justify-between gap-2 rounded-md border border-high/40 px-2 py-1.5 text-[12px] text-high">
                    Draft: the client cannot see this yet.
                    {selRequest.status === "requested" && (
                      <button onClick={() => void sendDrafts([selRequest.id])} disabled={saving} className="shrink-0 font-semibold hover:underline disabled:opacity-50">
                        Send to client
                      </button>
                    )}
                  </div>
                )}
                <dl className="mt-2 space-y-1.5 text-[12px]">
                  {!isClient && (
                    <div className="flex justify-between gap-3">
                      <dt className="shrink-0 text-muted-foreground">Linked finding</dt>
                      <dd className="text-right">
                        {findingIds.length === 0 ? (
                          "—"
                        ) : (
                          findingIds.map((id, i) => (
                            <span key={id}>
                              {i > 0 && ", "}
                              <Link to={`/app/findings/${id}`} className="text-teal hover:underline">
                                Finding #{id}
                              </Link>
                            </span>
                          ))
                        )}
                      </dd>
                    </div>
                  )}
                  <R k="Uploaded by" v={selFile ? `${nameOf(sel.uploaderId)} · ${sel.at}` : "—"} />
                  <R k="Version" v={sel.version ? `v${sel.version}` : "—"} />
                  {selRequest && <R k="Due" v={selRequest.due_date ?? "—"} />}
                  {selRequest && <R k="Assigned to" v={nameOf(selRequest.assigned_to_user_id)} />}
                </dl>

                {selRequest && selRequest.status !== "not_applicable" && (
                  <div className="mt-4">
                    <div className="caps mb-1.5">Lifecycle</div>
                    <StateFlow states={["requested", "uploaded", "under_review", "accepted"]} current={selStatus} branches={["rejected", "resubmitted"]} />
                  </div>
                )}

                {canManage && selRequest && actions.includes("rejected") && (
                  <textarea value={reviewNote} onChange={(e) => setReviewNote(e.target.value)} aria-label="Review note" placeholder="Review note (required to reject)" className={cn(inputCls, "mt-4 min-h-16")} />
                )}
                {canManage && selRequest && actions.includes("not_applicable") && (
                  <textarea value={reviewNote} onChange={(e) => setReviewNote(e.target.value)} aria-label="Reason not to be received" placeholder="Reason, if the client need not send this" className={cn(inputCls, "mt-4 min-h-12")} />
                )}

                <div className="mt-4 grid grid-cols-2 gap-2">
                  {canManage && selRequest && ready && (
                    <button onClick={() => transition("under_review")} disabled={saving} className="col-span-2 rounded-md border px-3 py-1.5 text-[12px] font-medium hover:bg-elevated disabled:opacity-50">
                      Start review
                    </button>
                  )}
                  {selRequest?.status === "resubmitted" && !ready && <div className="col-span-2 text-[12px] text-high">Upload a newer version before review.</div>}
                  {canManage && selRequest && (actions.includes("accepted") || actions.includes("rejected")) && (
                    <>
                      {actions.includes("accepted") && (
                        <button onClick={() => transition("accepted")} disabled={saving} className="flex items-center justify-center gap-1.5 rounded-md bg-success/15 px-3 py-1.5 text-[12px] font-semibold text-success hover:bg-success/25 disabled:opacity-50">
                          <Check className="size-3.5" /> Accept
                        </button>
                      )}
                      {actions.includes("rejected") && (
                        <button onClick={() => transition("rejected")} disabled={saving} className="flex items-center justify-center gap-1.5 rounded-md bg-critical/15 px-3 py-1.5 text-[12px] font-semibold text-critical hover:bg-critical/25 disabled:opacity-50">
                          <X className="size-3.5" /> Reject
                        </button>
                      )}
                    </>
                  )}
                  {canManage && selRequest && actions.includes("not_applicable") && (
                    <button onClick={() => transition("not_applicable")} disabled={saving || !reviewNote.trim()} className="col-span-2 rounded-md border px-3 py-1.5 text-[12px] hover:bg-elevated disabled:opacity-50">
                      Not to be received
                    </button>
                  )}
                  {canManage && selRequest && selRequest.status === "not_applicable" && (
                    <button onClick={() => transition("requested")} disabled={saving} className="col-span-2 rounded-md border px-3 py-1.5 text-[12px] hover:bg-elevated disabled:opacity-50">
                      Ask for it again
                    </button>
                  )}
                  {canManage && selRequest && selRequest.status === "rejected" && (
                    <button onClick={() => transition("resubmitted")} disabled={saving} className="col-span-2 rounded-md border px-3 py-1.5 text-[12px] hover:bg-elevated disabled:opacity-50">
                      Request resubmission
                    </button>
                  )}
                  {canUploadToRequest && selRequest && (
                    <label className={cn("col-span-2 cursor-pointer rounded-md border px-3 py-1.5 text-center text-[12px] hover:bg-elevated", saving && "opacity-50")}>
                      {selRequest.status === "requested" ? "Upload file" : `Upload resubmission (v${(sel.version ?? 0) + 1})`}
                      <input type="file" className="sr-only" disabled={saving} onChange={(e) => void upload(e, selRequest.id)} />
                    </label>
                  )}
                  {canUpload && selRequest?.status === "uploaded" && selFile && (
                    <button onClick={() => void removeFile()} disabled={saving} className="col-span-2 rounded-md border px-3 py-1.5 text-[12px] text-critical hover:bg-elevated disabled:opacity-50">
                      Remove uploaded file
                    </button>
                  )}
                  {selStatus === "accepted" && (
                    <div className="col-span-2 flex items-center gap-1.5 rounded-md border border-success/40 px-3 py-1.5 text-[12px] text-success">
                      <ShieldCheck className="size-3.5" /> Accepted after staff review
                    </div>
                  )}
                  <button onClick={() => selFile && void downloadBlob(() => downloadEvidence(BASE_URL, authFetch, activeEngagement.id, selFile.id), downloadFilename(selFile))} disabled={saving || !selFile} aria-label={selFile ? `Download ${selFile.name}` : "Download"} className={btnCls}>
                    <Download className="size-3.5" /> Download
                  </button>
                  <button onClick={() => setShowVersions((v) => !v)} disabled={!selFile} aria-pressed={showVersions} className={btnCls}>
                    <History className="size-3.5" /> Versions
                  </button>
                </div>

                {showVersions && selFile && (
                  <div className="mt-4">
                    <div className="caps mb-1.5">Versions</div>
                    <ul className="space-y-1.5 text-[12px]">
                      {[...selFile.versions].reverse().map((v) => (
                        <li key={v.id} className="flex items-center justify-between gap-2 rounded-md border px-2 py-1.5">
                          <div className="min-w-0">
                            <div className="mono">
                              v{v.version_number} · {formatBytes(v.byte_size)}
                            </div>
                            <div className="truncate text-[11px] text-muted-foreground">{nameOf(v.uploader_id)}</div>
                          </div>
                          <button onClick={() => void downloadBlob(() => downloadEvidenceVersion(BASE_URL, authFetch, activeEngagement.id, v.id), v.original_filename)} disabled={saving} aria-label={`Download version ${v.version_number}`} className="rounded-md border p-1.5 hover:bg-elevated disabled:opacity-50">
                            <Download className="size-3.5" />
                          </button>
                        </li>
                      ))}
                    </ul>
                  </div>
                )}

                {selFile && !isClient && (
                  <div className="mt-4">
                    <div className="caps mb-1.5">Links</div>
                    {findingIds.length === 0 && otherLinks.length === 0 ? (
                      <div className="text-[12px] text-muted-foreground">No links yet.</div>
                    ) : (
                      <ul className="space-y-1 text-[12px]">
                        {findingIds.map((id) => (
                          <li key={`f${id}`}>
                            <Link to={`/app/findings/${id}`} className="text-teal hover:underline">
                              Finding #{id}
                            </Link>
                          </li>
                        ))}
                        {otherLinks.map((l) => (
                          <li key={l.id} className="text-muted-foreground">
                            {linkedLabel(l)}
                          </li>
                        ))}
                      </ul>
                    )}
                    {canManage && (
                      <form onSubmit={submitLink} className="mt-2 grid grid-cols-[1fr_5rem_auto] gap-2">
                        <select value={targetType} onChange={(e) => setTargetType(e.target.value as EvidenceTargetType)} aria-label="Link target type" className={inputCls}>
                          <option value="exception">Finding</option>
                          <option value="engagement">Engagement</option>
                          <option value="evidence_request">Request</option>
                          <option value="audit_task">Task</option>
                          <option value="journal_entry">Journal entry</option>
                        </select>
                        <input required inputMode="numeric" value={targetId} onChange={(e) => setTargetId(e.target.value)} placeholder="ID" aria-label="Link target ID" className={inputCls} />
                        <button type="submit" disabled={saving || !targetId} className={btnCls}>
                          Save link
                        </button>
                      </form>
                    )}
                  </div>
                )}

                {canManage && selRequest && (
                  <form onSubmit={submitRequestUpdate} className="mt-4 grid gap-2">
                    <div className="caps">Edit request</div>
                    <select value={editAssignee} onChange={(e) => setEditAssignee(e.target.value)} aria-label="Assign request to" className={inputCls}>
                      <option value="">Unassigned</option>
                      {assigneeOptions(people, selRequest.assigned_to_user_id).map((o) => (
                        <option key={o.id} value={o.id}>
                          {o.label}
                        </option>
                      ))}
                    </select>
                    <select value={editFolder} onChange={(e) => setEditFolder(e.target.value)} aria-label="Move request to folder" className={inputCls}>
                      <option value="">Root</option>
                      {room.folders.map((f) => (
                        <option key={f.id} value={f.id}>
                          {f.name}
                        </option>
                      ))}
                    </select>
                    <textarea value={editDescription} onChange={(e) => setEditDescription(e.target.value)} placeholder="Description" aria-label="Edit request description" className={cn(inputCls, "min-h-14")} />
                    <button type="submit" disabled={saving} className={btnCls}>
                      Save request details
                    </button>
                    {!selRequest.evidence_file_id && (
                      <button type="button" onClick={() => void removeRequest()} disabled={saving} className={cn(btnCls, "text-critical")}>
                        Delete request
                      </button>
                    )}
                  </form>
                )}

                {(selRequest || selFile) && (
                  <div className="mt-4">
                    <div className="caps mb-1.5">Comments</div>
                    {selComments.length === 0 ? (
                      <div className="text-[12px] text-muted-foreground">No comments yet.</div>
                    ) : (
                      <ul className="space-y-1 text-[12px]">
                        {selComments.map((c) => (
                          <li key={c.id} className="rounded-md border px-2 py-1.5">
                            <div className="text-[11px] text-muted-foreground">{nameOf(c.author_id)}</div>
                            {c.body}
                          </li>
                        ))}
                      </ul>
                    )}
                    {!isClient && <p className="mt-2 text-[11px] text-muted-foreground">The client can read comments on requests you have sent and on files they uploaded.</p>}
                    <form onSubmit={submitComment} className="mt-2 flex gap-2">
                      <input required value={commentText} onChange={(e) => setCommentText(e.target.value)} placeholder="Add a comment" aria-label="Comment" className={inputCls} />
                      <button type="submit" disabled={saving || !commentText.trim()} className={btnCls}>
                        Comment
                      </button>
                    </form>
                  </div>
                )}
              </Card>
            )}

            <Card title="Folders">
              <div className="space-y-1 text-[12px]">
                <button onClick={() => setFolderId(null)} aria-pressed={folderId === null} className={cn("w-full rounded-md px-3 py-1.5 text-left", folderId === null ? "bg-teal/15 font-semibold text-teal" : "text-muted-foreground hover:bg-elevated")}>
                  All folders
                </button>
                {room.folders.map((f) => (
                  <button key={f.id} onClick={() => setFolderId(f.id)} aria-pressed={folderId === f.id} className={cn("w-full rounded-md px-3 py-1.5 text-left", folderId === f.id ? "bg-teal/15 font-semibold text-teal" : "text-muted-foreground hover:bg-elevated")}>
                    {f.name}
                  </button>
                ))}
                {room.folders.length === 0 && <div className="px-3 py-1.5 text-muted-foreground">No folders yet.</div>}
              </div>
              {canManage && selFolder && (
                <button type="button" onClick={() => void removeFolder()} disabled={saving} className={cn(btnCls, "mt-3 w-full")}>
                  Delete folder “{selFolder.name}”
                </button>
              )}
              {canManage && (
                <form onSubmit={submitFolder} className="mt-3 grid gap-2">
                  <input value={folderName} onChange={(e) => setFolderName(e.target.value)} placeholder="New folder, e.g. Bank confirmations" aria-label="New folder name" className={inputCls} />
                  <select value={folderParent} onChange={(e) => setFolderParent(e.target.value)} aria-label="Parent folder" className={inputCls}>
                    <option value="">Root</option>
                    {room.folders.map((f) => (
                      <option key={f.id} value={f.id}>
                        {f.name}
                      </option>
                    ))}
                  </select>
                  <button type="submit" disabled={saving || !folderName.trim()} className={btnCls}>
                    <FolderPlus className="size-3.5" /> Create folder
                  </button>
                </form>
              )}
            </Card>
          </div>
        </div>
      )}
    </Shell>
  );
}

function R({ k, v, mono }: { k: string; v: string; mono?: boolean }) {
  return (
    <div className="flex justify-between gap-3">
      <dt className="shrink-0 text-muted-foreground">{k}</dt>
      <dd className={cn("truncate text-right", mono && "mono")}>{v}</dd>
    </div>
  );
}
