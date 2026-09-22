import { useCallback, useEffect, useState, type ChangeEvent, type FormEvent } from "react";
import {
  canStartEvidenceReview,
  commentOnEvidenceFile,
  commentOnEvidenceRequest,
  createEvidenceFolder,
  createEvidenceRequest,
  downloadEvidence,
  getEvidence,
  linkEvidence,
  transitionEvidenceRequest,
  updateEvidenceRequest,
  uploadEvidence,
  uploadEvidenceRequest,
  type AuthFetch,
} from "../audit-api";
import type { EvidenceFile, EvidenceFolder, EvidenceRequest, EvidenceRoom, EvidenceTargetType, PlanningRole } from "../types";
import { canWriteAudit, canWriteEvidence } from "../permissions";
import { requestErrorMessage } from "../utils";

interface EvidenceWorkspaceProps {
  baseUrl: string;
  authFetch: AuthFetch;
  engagementId: number | null;
  role: PlanningRole | null;
}

const statusLabel = (status: string) => status.replaceAll("_", " ");
const fieldClass = "min-h-11 w-full rounded-md border border-slate-700 bg-slate-950 px-3 text-sm text-slate-100";
const buttonClass = "min-h-11 rounded-md px-3 py-2 text-xs font-bold";

export default function EvidenceWorkspace({ baseUrl, authFetch, engagementId, role }: EvidenceWorkspaceProps) {
  const [room, setRoom] = useState<EvidenceRoom | null>(null);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [folderName, setFolderName] = useState("");
  const [folderParent, setFolderParent] = useState("");
  const [requestTitle, setRequestTitle] = useState("");
  const [requestDescription, setRequestDescription] = useState("");
  const [requestAssignee, setRequestAssignee] = useState("");
  const [requestDueDate, setRequestDueDate] = useState("");
  const [fileTags, setFileTags] = useState("");
  const [fileDescription, setFileDescription] = useState("");
  const [selectedFolderId, setSelectedFolderId] = useState<number | null>(null);
  const [selectedFileId, setSelectedFileId] = useState<number | null>(null);
  const [selectedRequestId, setSelectedRequestId] = useState<number | null>(null);
  const [requestEditDescription, setRequestEditDescription] = useState("");
  const [requestEditAssignee, setRequestEditAssignee] = useState("");
  const [commentText, setCommentText] = useState("");
  const [reviewNote, setReviewNote] = useState("");
  const [targetType, setTargetType] = useState<EvidenceTargetType>("engagement");
  const [targetId, setTargetId] = useState("");
  const canManage = canWriteAudit(role);
  const canUpload = canWriteEvidence(role);

  const load = useCallback(async () => {
    if (engagementId === null) {
      setRoom(null);
      return;
    }
    setLoading(true);
    setError(null);
    try {
      setRoom(await getEvidence(baseUrl, authFetch, engagementId));
    } catch (err: unknown) {
      setError(requestErrorMessage(err));
    } finally {
      setLoading(false);
    }
  }, [authFetch, baseUrl, engagementId]);

  useEffect(() => { void load(); }, [load]);

  const run = async (action: () => Promise<unknown>) => {
    setSaving(true);
    setError(null);
    try {
      await action();
      await load();
    } catch (err: unknown) {
      setError(requestErrorMessage(err));
    } finally {
      setSaving(false);
    }
  };

  const submitFolder = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (engagementId === null || !canManage || !folderName.trim()) return;
    await run(async () => {
      await createEvidenceFolder(baseUrl, authFetch, engagementId, { name: folderName.trim(), parent_id: folderParent ? Number(folderParent) : null });
      setFolderName("");
      setFolderParent("");
    });
  };

  const submitRequest = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (engagementId === null || !canManage || !requestTitle.trim()) return;
    await run(async () => {
      await createEvidenceRequest(baseUrl, authFetch, engagementId, {
        title: requestTitle.trim(),
        description: requestDescription.trim() || null,
        assigned_to_user_id: requestAssignee ? Number(requestAssignee) : null,
        due_date: requestDueDate || null,
        folder_id: selectedFolderId,
      });
      setRequestTitle("");
      setRequestDescription("");
      setRequestAssignee("");
      setRequestDueDate("");
    });
  };

  const upload = async (event: ChangeEvent<HTMLInputElement>, requestId?: number) => {
    const file = event.target.files?.[0];
    if (!file || engagementId === null || !canUpload) return;
    await run(() => requestId
      ? uploadEvidenceRequest(baseUrl, authFetch, engagementId, requestId, file, fileTags, fileDescription)
      : uploadEvidence(baseUrl, authFetch, engagementId, file, selectedFolderId, fileTags, fileDescription));
    event.currentTarget.value = "";
  };

  const selectRequest = (request: EvidenceRequest) => {
    setSelectedRequestId(request.id);
    setRequestEditDescription(request.description || "");
    setRequestEditAssignee(request.assigned_to_user_id ? String(request.assigned_to_user_id) : "");
  };

  const transition = (request: EvidenceRequest, target: string) => {
    if (engagementId === null || !canManage) return;
    const note = target === "rejected" ? reviewNote.trim() : undefined;
    if (target === "rejected" && !note) {
      setSelectedRequestId(request.id);
      setError("Add a review note before rejecting evidence.");
      return;
    }
    void run(async () => {
      await transitionEvidenceRequest(baseUrl, authFetch, engagementId, request.id, target, note);
      setReviewNote("");
    });
  };

  const submitRequestUpdate = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (engagementId === null || !canManage || selectedRequestId === null) return;
    await run(() => updateEvidenceRequest(baseUrl, authFetch, engagementId, selectedRequestId, {
      description: requestEditDescription.trim() || null,
      assigned_to_user_id: requestEditAssignee ? Number(requestEditAssignee) : null,
    }));
  };

  const submitComment = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const body = commentText.trim();
    if (engagementId === null || !body) return;
    if (selectedRequestId !== null) {
      await run(() => commentOnEvidenceRequest(baseUrl, authFetch, engagementId, selectedRequestId, body));
    } else if (selectedFileId !== null) {
      await run(() => commentOnEvidenceFile(baseUrl, authFetch, engagementId, selectedFileId, body));
    }
    setCommentText("");
  };

  const submitLink = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (engagementId === null || !canManage || selectedFileId === null || !targetId) return;
    await run(() => linkEvidence(baseUrl, authFetch, engagementId, selectedFileId, { target_type: targetType, target_id: Number(targetId) }));
    setTargetId("");
  };

  const downloadFile = async (file: EvidenceFile) => {
    if (engagementId === null) return;
    setSaving(true);
    setError(null);
    try {
      const blob = await downloadEvidence(baseUrl, authFetch, engagementId, file.id);
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = file.name;
      anchor.click();
      URL.revokeObjectURL(url);
    } catch (err: unknown) {
      setError(requestErrorMessage(err));
    } finally {
      setSaving(false);
    }
  };

  if (engagementId === null) {
    return <div className="rounded-lg border border-dashed border-slate-700 p-6 text-sm text-slate-400">Select an engagement to open its evidence room.</div>;
  }

  const selectedRequest = room?.requests.find((request) => request.id === selectedRequestId);

  return (
    <section aria-labelledby="evidence-workspace-title" className="mx-auto max-w-[1600px] !p-0">
      <div className="mb-5 flex flex-wrap items-end justify-between gap-3">
        <div>
          <p className="m-0 text-xs font-bold uppercase tracking-wider text-indigo-300">Phase 2 · evidence</p>
          <h2 id="evidence-workspace-title" className="mt-1 mb-0 text-2xl font-bold text-slate-100">Evidence data room</h2>
          <p className="mt-2 mb-0 max-w-2xl text-sm text-slate-400">Keep requested support, immutable file versions, review decisions, and audit links together.</p>
        </div>
      </div>

      {error && <div role="alert" className="mb-4 rounded-lg border border-rose-800 bg-rose-950/40 p-3 text-sm text-rose-200">{error}</div>}
      {loading ? <div role="status" aria-live="polite" className="rounded-lg border border-slate-700 p-6 text-sm text-slate-400">Loading evidence room…</div> : !room ? null : (
        <div className="grid gap-4 xl:grid-cols-[18rem_minmax(0,1fr)]">
          <aside className="space-y-4 rounded-lg border border-slate-700 bg-slate-900/50 p-4" aria-label="Evidence folders">
            <h3 className="m-0 text-base font-bold text-slate-100">Folders</h3>
            {canManage && <form onSubmit={submitFolder} className="space-y-2">
              <label className="block text-xs font-semibold text-slate-300" htmlFor="evidence-folder-name">New folder</label>
              <input id="evidence-folder-name" value={folderName} onChange={(event) => setFolderName(event.target.value)} className={fieldClass} placeholder="Bank confirmations" />
              <label className="block text-xs font-semibold text-slate-300" htmlFor="evidence-folder-parent">Parent folder</label>
              <select id="evidence-folder-parent" value={folderParent} onChange={(event) => setFolderParent(event.target.value)} className={fieldClass}>
                <option value="">Root</option>
                {room.folders.map((folder) => <option key={folder.id} value={folder.id}>{folder.name}</option>)}
              </select>
              <button type="submit" disabled={saving || !folderName.trim()} className={`${buttonClass} w-full bg-indigo-600 text-white disabled:opacity-50`}>Create folder</button>
            </form>}
            {room.folders.length === 0 ? <p className="m-0 text-sm text-slate-500">No folders yet.</p> : <ul className="m-0 list-none space-y-1 p-0">{room.folders.map((folder: EvidenceFolder) => <li key={folder.id}><button type="button" onClick={() => setSelectedFolderId(folder.id)} aria-pressed={selectedFolderId === folder.id} className="min-h-11 w-full rounded-md px-3 text-left text-sm text-slate-300 hover:bg-slate-800">📁 {folder.name}</button></li>)}</ul>}
          </aside>

          <div className="min-w-0 space-y-4">
            <div className="grid gap-4 lg:grid-cols-2">
              <div className="rounded-lg border border-slate-700 bg-slate-900/50 p-4">
                <div className="flex items-center justify-between gap-3"><h3 className="m-0 text-base font-bold text-slate-100">Upload evidence</h3><span className="text-xs text-slate-500">{selectedFolderId ? `Folder #${selectedFolderId}` : "Root"}</span></div>
                <label className="mt-3 block text-sm text-slate-300" htmlFor="evidence-upload">PDF, image, CSV, XLS, XLSX, or XML (max 32 MiB)</label>
                <input id="evidence-upload" type="file" accept=".pdf,image/*,.csv,.xls,.xlsx,.xml" onChange={(event) => void upload(event)} disabled={saving || !canUpload} className="file-picker mt-2" />
                <label className="mt-3 block text-sm text-slate-300" htmlFor="evidence-tags">Tags (comma separated)</label>
                <input id="evidence-tags" value={fileTags} onChange={(event) => setFileTags(event.target.value)} className={fieldClass} placeholder="bank, confirmation, FY25" />
                <label className="mt-2 block text-sm text-slate-300" htmlFor="evidence-description">Description</label>
                <textarea id="evidence-description" value={fileDescription} onChange={(event) => setFileDescription(event.target.value)} className="min-h-20 w-full rounded-md border border-slate-700 bg-slate-950 p-3 text-sm text-slate-100" />
                <p className="mt-2 mb-0 text-xs text-slate-500">Each upload creates an immutable version.</p>
              </div>
              {canManage && <form onSubmit={submitRequest} className="rounded-lg border border-slate-700 bg-slate-900/50 p-4">
                <h3 className="m-0 text-base font-bold text-slate-100">Request evidence</h3>
                <label className="mt-3 block text-sm text-slate-300" htmlFor="evidence-request-title">Request title</label>
                <input id="evidence-request-title" required value={requestTitle} onChange={(event) => setRequestTitle(event.target.value)} className={fieldClass} placeholder="Signed bank confirmation" />
                <label className="mt-2 block text-sm text-slate-300" htmlFor="evidence-request-description">Description</label>
                <textarea id="evidence-request-description" value={requestDescription} onChange={(event) => setRequestDescription(event.target.value)} className="min-h-20 w-full rounded-md border border-slate-700 bg-slate-950 p-3 text-sm text-slate-100" />
                <label className="mt-2 block text-sm text-slate-300" htmlFor="evidence-request-assignee">Assignee user ID</label>
                <input id="evidence-request-assignee" inputMode="numeric" value={requestAssignee} onChange={(event) => setRequestAssignee(event.target.value)} className={fieldClass} placeholder="Optional" />
                <label className="mt-2 block text-sm text-slate-300" htmlFor="evidence-request-due">Due date</label>
                <input id="evidence-request-due" type="date" value={requestDueDate} onChange={(event) => setRequestDueDate(event.target.value)} className={fieldClass} />
                <button type="submit" disabled={saving || !requestTitle.trim()} className={`${buttonClass} mt-3 bg-indigo-600 text-white disabled:opacity-50`}>Create request</button>
              </form>}
            </div>

            <div className="rounded-lg border border-slate-700 bg-slate-900/50 p-4">
              <h3 className="m-0 text-base font-bold text-slate-100">Requests</h3>
              {room.requests.length === 0 ? <p className="mt-3 mb-0 text-sm text-slate-400">No evidence requests yet.</p> : <ul className="mt-3 m-0 grid list-none gap-2 p-0 md:grid-cols-2">{room.requests.map((request) => {
                const file = room.files.find((candidate) => candidate.id === request.evidence_file_id);
                const ready = canStartEvidenceReview(request, file);
                const comments = room.comments.filter((comment) => comment.evidence_request_id === request.id);
                return <li key={request.id} className="rounded-md border border-slate-700 p-3">
                  <div className="flex items-start justify-between gap-3"><div><p className="m-0 text-sm font-bold text-slate-100">{request.title}</p><p className="mt-1 mb-0 text-xs text-slate-400">{request.due_date || "No due date"}{request.assigned_to_user_id ? ` · assigned to #${request.assigned_to_user_id}` : ""}</p></div><span className="rounded-full border border-slate-600 px-2 py-1 text-xs font-bold uppercase tracking-wide text-slate-300">{statusLabel(request.status)}</span></div>
                  {request.description && <p className="mt-2 mb-0 text-sm text-slate-300">{request.description}</p>}
                  {request.rejection_note && <p className="mt-2 mb-0 text-sm text-rose-200">Review note: {request.rejection_note}</p>}
                  <div className="mt-3 flex flex-wrap gap-2">
                    {canUpload && ["requested", "resubmitted"].includes(request.status) && <label className={`${buttonClass} cursor-pointer border border-slate-600 text-slate-200`}>Upload file<input type="file" className="sr-only" onChange={(event) => void upload(event, request.id)} /></label>}
                    {request.status === "resubmitted" && !ready && <span className="self-center text-xs text-amber-300">Upload a newer version before review.</span>}
                    {canManage && ready && <button type="button" onClick={() => transition(request, "under_review")} disabled={saving} className={`${buttonClass} bg-indigo-600 text-white disabled:opacity-50`}>Start review</button>}
                    {canManage && request.status === "under_review" && <><button type="button" onClick={() => transition(request, "accepted")} disabled={saving} className={`${buttonClass} bg-emerald-700 text-white disabled:opacity-50`}>Accept</button><button type="button" onClick={() => selectRequest(request)} className={`${buttonClass} border border-rose-700 text-rose-200`}>Reject</button></>}
                    {canManage && request.status === "rejected" && <button type="button" onClick={() => transition(request, "resubmitted")} disabled={saving} className={`${buttonClass} bg-indigo-600 text-white disabled:opacity-50`}>Request resubmission</button>}
                    <button type="button" onClick={() => selectRequest(request)} className={`${buttonClass} border border-slate-600 text-slate-200`}>{canManage ? "Edit / comment" : "Comment"}</button>
                  </div>
                  {request.status === "under_review" && selectedRequestId === request.id && <textarea aria-label="Review note" value={reviewNote} onChange={(event) => setReviewNote(event.target.value)} className="mt-3 min-h-20 w-full rounded-md border border-slate-700 bg-slate-950 p-3 text-sm text-slate-100" placeholder="Review note required for rejection" />}
                  {comments.length > 0 && <ul className="mt-3 space-y-1 border-t border-slate-800 pt-2 text-xs text-slate-400">{comments.map((comment) => <li key={comment.id}>{comment.body}</li>)}</ul>}
                </li>;
              })}</ul>}
              {selectedRequest && <div className="mt-4 grid gap-2 rounded-md border border-slate-700 p-3">{canManage && <><h4 className="m-0 text-sm font-bold text-slate-100">Update request #{selectedRequest.id}</h4><form onSubmit={submitRequestUpdate} className="grid gap-2 sm:grid-cols-2"><label className="text-xs text-slate-300">Assignee user ID<input inputMode="numeric" value={requestEditAssignee} onChange={(event) => setRequestEditAssignee(event.target.value)} className={`${fieldClass} mt-1`} /></label><label className="text-xs text-slate-300">Description<textarea value={requestEditDescription} onChange={(event) => setRequestEditDescription(event.target.value)} className="mt-1 min-h-11 w-full rounded-md border border-slate-700 bg-slate-950 p-3 text-sm text-slate-100" /></label><button type="submit" disabled={saving} className={`${buttonClass} bg-indigo-600 text-white disabled:opacity-50 sm:col-span-2`}>Save request details</button></form></>}<form onSubmit={submitComment} className="flex gap-2"><label className="sr-only" htmlFor="evidence-request-comment">Request comment</label><input id="evidence-request-comment" required value={commentText} onChange={(event) => setCommentText(event.target.value)} className={fieldClass} placeholder="Add a review comment" /><button type="submit" disabled={saving || !commentText.trim()} className={`${buttonClass} bg-slate-700 text-white disabled:opacity-50`}>Comment</button></form></div>}
            </div>

            <div className="rounded-lg border border-slate-700 bg-slate-900/50 p-4">
              <h3 className="m-0 text-base font-bold text-slate-100">Files and links</h3>
              {room.files.length === 0 ? <p className="mt-3 mb-0 text-sm text-slate-400">No evidence uploaded yet.</p> : <ul className="mt-3 m-0 grid list-none gap-2 p-0 md:grid-cols-2">{room.files.map((file: EvidenceFile) => {
                const comments = room.comments.filter((comment) => comment.evidence_file_id === file.id);
                return <li key={file.id} className="rounded-md border border-slate-700 p-3"><div className="flex items-center justify-between gap-2"><span className="min-w-0 truncate text-sm font-bold text-slate-100">{file.name}</span><span className="text-xs text-slate-400">v{file.versions.length}</span></div><p className="mt-1 mb-0 text-xs text-slate-400">{file.tags.length ? file.tags.join(", ") : "No tags"}</p>{file.description && <p className="mt-1 mb-0 text-sm text-slate-300">{file.description}</p>}<div className="mt-2 flex flex-wrap gap-2"><button type="button" onClick={() => { setSelectedFileId(file.id); setSelectedRequestId(null); }} aria-pressed={selectedFileId === file.id} className={`${buttonClass} border border-slate-600 text-slate-200`}>Link / comment</button><button type="button" onClick={() => void downloadFile(file)} disabled={saving} aria-label={`Download ${file.name}`} className={`${buttonClass} text-indigo-300 hover:bg-slate-800 disabled:opacity-50`}>Download</button></div>{comments.length > 0 && <ul className="mt-3 space-y-1 border-t border-slate-800 pt-2 text-xs text-slate-400">{comments.map((comment) => <li key={comment.id}>{comment.body}</li>)}</ul>}</li>;
              })}</ul>}
              {selectedFileId !== null && <div className="mt-4 grid gap-2">{canManage && <form onSubmit={submitLink} className="grid gap-2 sm:grid-cols-[1fr_6rem_auto]"><label className="sr-only" htmlFor="evidence-link-type">Target type</label><select id="evidence-link-type" value={targetType} onChange={(event) => setTargetType(event.target.value as EvidenceTargetType)} className={fieldClass}><option value="engagement">Engagement</option><option value="evidence_request">Request</option><option value="audit_task">Task</option><option value="exception">Exception</option><option value="journal_entry">Journal entry</option></select><label className="sr-only" htmlFor="evidence-link-id">Target ID</label><input id="evidence-link-id" required inputMode="numeric" value={targetId} onChange={(event) => setTargetId(event.target.value)} className={fieldClass} placeholder="ID" /><button type="submit" disabled={saving || !targetId} className={`${buttonClass} bg-indigo-600 text-white disabled:opacity-50`}>Save link</button></form>}<form onSubmit={submitComment} className="flex gap-2"><label className="sr-only" htmlFor="evidence-file-comment">File comment</label><input id="evidence-file-comment" required value={commentText} onChange={(event) => setCommentText(event.target.value)} className={fieldClass} placeholder="Add a file comment" /><button type="submit" disabled={saving || !commentText.trim()} className={`${buttonClass} bg-slate-700 text-white disabled:opacity-50`}>Comment</button></form></div>}
            </div>
          </div>
        </div>
      )}
    </section>
  );
}
