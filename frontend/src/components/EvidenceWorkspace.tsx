import { useCallback, useEffect, useState } from "react";
import {
  createEvidenceFolder,
  createEvidenceRequest,
  getEvidence,
  linkEvidence,
  transitionEvidenceRequest,
  uploadEvidence,
  uploadEvidenceRequest,
  type AuthFetch,
} from "../audit-api";
import type { EvidenceFile, EvidenceFolder, EvidenceRequest, EvidenceRoom } from "../types";
import { requestErrorMessage } from "../utils";

interface EvidenceWorkspaceProps {
  baseUrl: string;
  authFetch: AuthFetch;
  engagementId: number | null;
}

const statusLabel = (status: string) => status.replaceAll("_", " ");

export default function EvidenceWorkspace({ baseUrl, authFetch, engagementId }: EvidenceWorkspaceProps) {
  const [room, setRoom] = useState<EvidenceRoom | null>(null);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [folderName, setFolderName] = useState("");
  const [folderParent, setFolderParent] = useState("");
  const [requestTitle, setRequestTitle] = useState("");
  const [requestDueDate, setRequestDueDate] = useState("");
  const [selectedFolderId, setSelectedFolderId] = useState<number | null>(null);
  const [selectedFileId, setSelectedFileId] = useState<number | null>(null);
  const [targetType, setTargetType] = useState("engagement");
  const [targetId, setTargetId] = useState("");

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

  const submitFolder = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (engagementId === null || !folderName.trim()) return;
    await run(async () => {
      await createEvidenceFolder(baseUrl, authFetch, engagementId, { name: folderName.trim(), parent_id: folderParent ? Number(folderParent) : null });
      setFolderName("");
      setFolderParent("");
    });
  };

  const submitRequest = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (engagementId === null || !requestTitle.trim()) return;
    await run(async () => {
      await createEvidenceRequest(baseUrl, authFetch, engagementId, {
        title: requestTitle.trim(),
        due_date: requestDueDate || undefined,
        folder_id: selectedFolderId,
      });
      setRequestTitle("");
      setRequestDueDate("");
    });
  };

  const upload = async (event: React.ChangeEvent<HTMLInputElement>, requestId?: number) => {
    const file = event.target.files?.[0];
    if (!file || engagementId === null) return;
    await run(() => requestId ? uploadEvidenceRequest(baseUrl, authFetch, engagementId, requestId, file) : uploadEvidence(baseUrl, authFetch, engagementId, file, selectedFolderId));
    event.currentTarget.value = "";
  };

  const transition = (request: EvidenceRequest, target: string) => {
    if (engagementId === null) return;
    void run(() => transitionEvidenceRequest(baseUrl, authFetch, engagementId, request.id, target, target === "rejected" ? "Evidence needs revision" : undefined));
  };

  const submitLink = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (engagementId === null || selectedFileId === null || !targetId) return;
    await run(() => linkEvidence(baseUrl, authFetch, engagementId, selectedFileId, { target_type: targetType, target_id: Number(targetId) }));
    setTargetId("");
  };

  if (engagementId === null) {
    return <div className="rounded-lg border border-dashed border-slate-700 p-6 text-sm text-slate-400">Select an engagement to open its evidence room.</div>;
  }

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
            <form onSubmit={submitFolder} className="space-y-2">
              <label className="block text-xs font-semibold text-slate-300" htmlFor="evidence-folder-name">New folder</label>
              <input id="evidence-folder-name" value={folderName} onChange={(event) => setFolderName(event.target.value)} className="min-h-11 w-full rounded-md border border-slate-700 bg-slate-950 px-3 text-sm text-slate-100" placeholder="Bank confirmations" />
              <label className="block text-xs font-semibold text-slate-300" htmlFor="evidence-folder-parent">Parent folder</label>
              <select id="evidence-folder-parent" value={folderParent} onChange={(event) => setFolderParent(event.target.value)} className="min-h-11 w-full rounded-md border border-slate-700 bg-slate-950 px-3 text-sm text-slate-100">
                <option value="">Root</option>
                {room.folders.map((folder) => <option key={folder.id} value={folder.id}>{folder.name}</option>)}
              </select>
              <button type="submit" disabled={saving || !folderName.trim()} className="min-h-11 w-full rounded-md bg-indigo-600 px-3 text-sm font-bold text-white disabled:opacity-50">Create folder</button>
            </form>
            {room.folders.length === 0 ? <p className="m-0 text-sm text-slate-500">No folders yet.</p> : <ul className="m-0 list-none space-y-1 p-0">{room.folders.map((folder: EvidenceFolder) => <li key={folder.id}><button type="button" onClick={() => setSelectedFolderId(folder.id)} aria-pressed={selectedFolderId === folder.id} className="min-h-11 w-full rounded-md px-3 text-left text-sm text-slate-300 hover:bg-slate-800">📁 {folder.name}</button></li>)}</ul>}
          </aside>

          <div className="min-w-0 space-y-4">
            <div className="grid gap-4 lg:grid-cols-2">
              <div className="rounded-lg border border-slate-700 bg-slate-900/50 p-4">
                <div className="flex items-center justify-between gap-3"><h3 className="m-0 text-base font-bold text-slate-100">Upload evidence</h3><span className="text-xs text-slate-500">{selectedFolderId ? `Folder #${selectedFolderId}` : "Root"}</span></div>
                <label className="mt-3 block text-sm text-slate-300" htmlFor="evidence-upload">PDF, image, CSV, XLSX, or XML</label>
                <input id="evidence-upload" type="file" accept=".pdf,image/*,.csv,.xlsx,.xml" onChange={(event) => void upload(event)} disabled={saving} className="file-picker mt-2" />
                <p className="mt-2 mb-0 text-xs text-slate-500">Each upload creates an immutable version.</p>
              </div>
              <form onSubmit={submitRequest} className="rounded-lg border border-slate-700 bg-slate-900/50 p-4">
                <h3 className="m-0 text-base font-bold text-slate-100">Request evidence</h3>
                <label className="mt-3 block text-sm text-slate-300" htmlFor="evidence-request-title">Request title</label>
                <input id="evidence-request-title" required value={requestTitle} onChange={(event) => setRequestTitle(event.target.value)} className="min-h-11 w-full rounded-md border border-slate-700 bg-slate-950 px-3 text-sm text-slate-100" placeholder="Signed bank confirmation" />
                <label className="mt-2 block text-sm text-slate-300" htmlFor="evidence-request-due">Due date</label>
                <input id="evidence-request-due" type="date" value={requestDueDate} onChange={(event) => setRequestDueDate(event.target.value)} className="min-h-11 w-full rounded-md border border-slate-700 bg-slate-950 px-3 text-sm text-slate-100" />
                <button type="submit" disabled={saving || !requestTitle.trim()} className="mt-3 min-h-11 rounded-md bg-indigo-600 px-3 text-sm font-bold text-white disabled:opacity-50">Create request</button>
              </form>
            </div>

            <div className="rounded-lg border border-slate-700 bg-slate-900/50 p-4">
              <h3 className="m-0 text-base font-bold text-slate-100">Requests</h3>
              {room.requests.length === 0 ? <p className="mt-3 mb-0 text-sm text-slate-400">No evidence requests yet.</p> : <ul className="mt-3 m-0 grid list-none gap-2 p-0 md:grid-cols-2">{room.requests.map((request) => <li key={request.id} className="rounded-md border border-slate-700 p-3"><div className="flex items-start justify-between gap-3"><div><p className="m-0 text-sm font-bold text-slate-100">{request.title}</p><p className="mt-1 mb-0 text-xs text-slate-400">{request.due_date || "No due date"}</p></div><span className="rounded-full border border-slate-600 px-2 py-1 text-xs font-bold uppercase tracking-wide text-slate-300">{statusLabel(request.status)}</span></div><div className="mt-3 flex flex-wrap gap-2">{["requested", "resubmitted"].includes(request.status) && !request.evidence_file_id && <label className="min-h-11 cursor-pointer rounded-md border border-slate-600 px-3 py-2 text-xs font-bold text-slate-200">Upload file<input type="file" className="sr-only" onChange={(event) => void upload(event, request.id)} /></label>}{(request.status === "uploaded" || (request.status === "resubmitted" && Boolean(request.evidence_file_id))) && <button type="button" onClick={() => transition(request, "under_review")} disabled={saving} className="min-h-11 rounded-md bg-indigo-600 px-3 py-2 text-xs font-bold text-white disabled:opacity-50">Start review</button>}{request.status === "under_review" && <><button type="button" onClick={() => transition(request, "accepted")} disabled={saving} className="min-h-11 rounded-md bg-emerald-700 px-3 py-2 text-xs font-bold text-white disabled:opacity-50">Accept</button><button type="button" onClick={() => transition(request, "rejected")} disabled={saving} className="min-h-11 rounded-md border border-rose-700 px-3 py-2 text-xs font-bold text-rose-200 disabled:opacity-50">Reject</button></>}{request.status === "rejected" && <button type="button" onClick={() => transition(request, "resubmitted")} disabled={saving} className="min-h-11 rounded-md bg-indigo-600 px-3 py-2 text-xs font-bold text-white disabled:opacity-50">Request resubmission</button>}</div></li>)}</ul>}
            </div>

            <div className="rounded-lg border border-slate-700 bg-slate-900/50 p-4">
              <h3 className="m-0 text-base font-bold text-slate-100">Files and links</h3>
              {room.files.length === 0 ? <p className="mt-3 mb-0 text-sm text-slate-400">No evidence uploaded yet.</p> : <ul className="mt-3 m-0 grid list-none gap-2 p-0 md:grid-cols-2">{room.files.map((file: EvidenceFile) => <li key={file.id} className="rounded-md border border-slate-700 p-3"><div className="flex items-center justify-between gap-2"><span className="min-w-0 truncate text-sm font-bold text-slate-100">{file.name}</span><span className="text-xs text-slate-400">v{file.versions.length}</span></div><div className="mt-2 flex flex-wrap gap-2"><button type="button" onClick={() => setSelectedFileId(file.id)} aria-pressed={selectedFileId === file.id} className="min-h-11 rounded-md border border-slate-600 px-3 py-2 text-xs font-bold text-slate-200">Link</button>{file.download_url && <a href={`${baseUrl}${file.download_url}`} className="min-h-11 rounded-md px-3 py-2 text-xs font-bold text-indigo-300 hover:bg-slate-800">Download</a>}</div></li>)}</ul>}
              {selectedFileId !== null && <form onSubmit={submitLink} className="mt-4 grid gap-2 sm:grid-cols-[1fr_6rem_auto]"><label className="sr-only" htmlFor="evidence-link-type">Target type</label><select id="evidence-link-type" value={targetType} onChange={(event) => setTargetType(event.target.value)} className="min-h-11 rounded-md border border-slate-700 bg-slate-950 px-3 text-sm text-slate-100"><option value="engagement">Engagement</option><option value="evidence_request">Request</option><option value="audit_task">Task</option><option value="exception">Exception</option><option value="journal_entry">Journal entry</option></select><label className="sr-only" htmlFor="evidence-link-id">Target ID</label><input id="evidence-link-id" required inputMode="numeric" value={targetId} onChange={(event) => setTargetId(event.target.value)} className="min-h-11 rounded-md border border-slate-700 bg-slate-950 px-3 text-sm text-slate-100" placeholder="ID" /><button type="submit" disabled={saving || !targetId} className="min-h-11 rounded-md bg-indigo-600 px-3 text-sm font-bold text-white disabled:opacity-50">Save link</button></form>}
            </div>
          </div>
        </div>
      )}
    </section>
  );
}
