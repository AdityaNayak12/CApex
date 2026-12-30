import { useCallback, useEffect, useMemo, useState } from "react";
import { Link } from "wouter";
import { Mail, MessageCircle, Plus, Send, Trash2, Upload, X } from "lucide-react";
import { useSession } from "./session";
import { useToast } from "./toast";
import { LoadingScreen } from "./LoadingScreen";
import { Card, Pill } from "./ui/bits";
import {
  createEvidenceRequest,
  getDocumentPool,
  getEvidence,
  getFirmSettings,
  sendEvidenceRequests,
  transitionEvidenceRequest,
  uploadEvidenceRequest,
  type DocumentPoolItem,
  type FirmSettings,
} from "../audit-api";
import { REMOVED_NOTE, gmailCompose, providedDocuments, requestEmail, requestWhatsapp, whatsappUrl } from "../lib/live/documents";
import { BASE_URL, requestErrorMessage } from "../utils";
import type { EvidenceRequest } from "../types";

const btn = "flex items-center gap-1.5 rounded-md border px-2.5 py-1.5 text-[12px] hover:bg-elevated disabled:opacity-50";
const field = "mt-1 w-full rounded-md border bg-background px-3 py-2 text-sm";

/** The generic audit documents still to be received, plus any added by hand: request one, remove it, or add one. */
export function DocumentsRequired({ engagementId, periodEnd }: { engagementId: number; periodEnd?: string | null }) {
  const { authFetch } = useSession();
  const { toast } = useToast();
  const [rows, setRows] = useState<EvidenceRequest[] | null>(null);
  const [picked, setPicked] = useState<Set<number>>(new Set());
  const [busy, setBusy] = useState(false);
  const [adding, setAdding] = useState(false);
  const [asking, setAsking] = useState<EvidenceRequest[] | null>(null);

  const load = useCallback(async () => {
    try {
      const room = await getEvidence(BASE_URL, authFetch, engagementId);
      // Still owed (never received, or received and rejected), and only the generic list and hand-added items:
      // requests raised from ledgers and findings stay in the evidence room.
      setRows(room.requests.filter((r) => (r.status === "requested" || r.status === "rejected") && (r.source === "Standard" || r.source === "Other")));
    } catch (err: unknown) {
      toast("Could not load the documents required", requestErrorMessage(err), "info");
      setRows([]);
    }
  }, [authFetch, engagementId, toast]);
  useEffect(() => {
    void load();
  }, [load]);

  const remove = async (row: EvidenceRequest) => {
    setBusy(true);
    try {
      // Marked "not to be received", not deleted: a deleted item would come back on the next scrutiny run.
      await transitionEvidenceRequest(BASE_URL, authFetch, engagementId, row.id, "not_applicable", REMOVED_NOTE);
      setPicked((p) => new Set([...p].filter((id) => id !== row.id)));
      toast("Removed", `${row.title}. Bring it back from the evidence room's "Not to be received" tab.`);
      await load();
    } catch (err: unknown) {
      toast("Could not remove it", requestErrorMessage(err), "info");
    } finally {
      setBusy(false);
    }
  };

  // A file the client sent by email or WhatsApp goes into the evidence room against this request.
  const upload = async (row: EvidenceRequest, file: File) => {
    setBusy(true);
    try {
      // A rejected request takes a new file only once it is marked resubmitted.
      if (row.status === "rejected") await transitionEvidenceRequest(BASE_URL, authFetch, engagementId, row.id, "resubmitted");
      await uploadEvidenceRequest(BASE_URL, authFetch, engagementId, row.id, file);
      toast("Received", `${file.name} is in the evidence room under ${row.title}, ready for review.`);
      await load();
    } catch (err: unknown) {
      toast("Could not upload the file", requestErrorMessage(err), "info");
      await load();
    } finally {
      setBusy(false);
    }
  };

  const toggle = (id: number) => setPicked((p) => (p.has(id) ? new Set([...p].filter((x) => x !== id)) : new Set([...p, id])));
  const pickedRows = (rows ?? []).filter((r) => picked.has(r.id));

  return (
    <Card
      title={`Documents required${rows ? ` · ${rows.length}` : ""}`}
      action={
        <div className="flex gap-2">
          {pickedRows.length > 0 && (
            <button onClick={() => setAsking(pickedRows)} disabled={busy} className={btn}>
              <Send className="size-3.5" /> Request {pickedRows.length} selected
            </button>
          )}
          <button onClick={() => setAdding(true)} disabled={busy} className={btn}>
            <Plus className="size-3.5" /> Add document
          </button>
        </div>
      }
      pad={false}
    >
      <LoadingScreen title={busy ? "Working…" : null} />
      {rows === null && <div className="px-4 py-4 text-[12px] text-muted-foreground">Loading documents…</div>}
      {rows?.length === 0 && <div className="px-4 py-4 text-[12px] text-muted-foreground">No documents to request. Add one if the client owes you something.</div>}
      <ul>
        {rows?.map((r) => {
          const docs = providedDocuments(r.description);
          return (
            <li key={r.id} className="flex items-start gap-3 border-b px-4 py-3 text-[13px] last:border-0">
              <input type="checkbox" aria-label={`Select ${r.title}`} checked={picked.has(r.id)} onChange={() => toggle(r.id)} className="mt-1" />
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-semibold">{r.title}</span>
                  {r.status === "rejected" ? <Pill state="rejected">Rejected</Pill> : r.published_at ? <Pill state="teal">Requested</Pill> : <Pill state="draft">Not requested yet</Pill>}
                  {r.source && <span className="text-[11px] text-muted-foreground">{r.source}</span>}
                </div>
                {docs.length > 0 && <div className="mt-0.5 text-[12px] text-muted-foreground">{docs.join(" · ")}</div>}
                {r.status === "rejected" && r.rejection_note && <div className="mt-0.5 text-[12px] text-high">Rejected: {r.rejection_note}</div>}
              </div>
              <div className="flex shrink-0 gap-2">
                <label className={`${btn} cursor-pointer ${busy ? "pointer-events-none opacity-50" : ""}`} aria-label={`Upload the file received for ${r.title}`}>
                  <Upload className="size-3.5" /> Upload
                  <input
                    type="file"
                    accept=".pdf,image/*,.csv,.xls,.xlsx,.xml"
                    className="sr-only"
                    disabled={busy}
                    onChange={(e) => {
                      const file = e.target.files?.[0];
                      e.target.value = "";
                      if (file) void upload(r, file);
                    }}
                  />
                </label>
                <button onClick={() => setAsking([r])} disabled={busy} className={btn}>
                  <Send className="size-3.5" /> {r.published_at ? "Remind" : "Request"}
                </button>
                {r.status === "requested" && (
                  <button onClick={() => void remove(r)} disabled={busy} className={btn} aria-label={`Remove ${r.title}`}>
                    <Trash2 className="size-3.5" /> Remove
                  </button>
                )}
              </div>
            </li>
          );
        })}
      </ul>
      {adding && <AddDocumentDialog engagementId={engagementId} onClose={() => setAdding(false)} onAdded={() => void load()} />}
      {asking && (
        <RequestDialog
          engagementId={engagementId}
          periodEnd={periodEnd}
          docs={asking}
          onClose={() => setAsking(null)}
          onSent={() => {
            setPicked(new Set());
            void load();
          }}
        />
      )}
    </Card>
  );
}

function Dialog({ title, onClose, children }: { title: string; onClose: () => void; children: React.ReactNode }) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [onClose]);
  return (
    <div className="fixed inset-0 z-50 overflow-y-auto bg-black/50 py-[6vh]" onMouseDown={onClose}>
      <div role="dialog" aria-modal="true" aria-label={title} className="card mx-auto w-[620px] max-w-[94vw] p-0 shadow-2xl" onMouseDown={(e) => e.stopPropagation()}>
        <div className="flex items-center justify-between border-b px-5 py-3">
          <h2 className="text-[14px] font-semibold">{title}</h2>
          <button type="button" onClick={onClose} aria-label="Close" className="rounded-md p-1.5 hover:bg-elevated">
            <X className="size-4" />
          </button>
        </div>
        <div className="p-5">{children}</div>
      </div>
    </div>
  );
}

function AddDocumentDialog({ engagementId, onClose, onAdded }: { engagementId: number; onClose: () => void; onAdded: () => void }) {
  const { authFetch } = useSession();
  const { toast } = useToast();
  const [pool, setPool] = useState<DocumentPoolItem[] | null>(null);
  const [code, setCode] = useState("");
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    getDocumentPool(BASE_URL, authFetch, engagementId)
      .then((items) => setPool(items.filter((i) => !i.on_list)))
      .catch(() => setPool([]));
  }, [authFetch, engagementId]);

  const add = async () => {
    const item = pool?.find((p) => p.code === code);
    if (!item && !title.trim()) return;
    setSaving(true);
    try {
      const listed = description.trim().split("\n").map((l) => l.trim()).filter(Boolean);
      await createEvidenceRequest(BASE_URL, authFetch, engagementId, item
        ? { title: item.title, pool_code: item.code, draft: true }
        : { title: title.trim(), description: listed.length ? `Please provide:\n${listed.map((l) => `- ${l}`).join("\n")}` : null, draft: true });
      toast("Document added", item?.title ?? title.trim());
      onAdded();
      onClose();
    } catch (err: unknown) {
      toast("Could not add the document", requestErrorMessage(err), "info");
    } finally {
      setSaving(false);
    }
  };

  return (
    <Dialog title="Add document" onClose={onClose}>
      <label htmlFor="doc-pool" className="caps">From the standard list</label>
      <select id="doc-pool" value={code} onChange={(e) => setCode(e.target.value)} className={field} disabled={!pool?.length}>
        <option value="">{pool === null ? "Loading…" : pool.length ? "Pick a document, or write your own below" : "Every standard document is already on the list"}</option>
        {pool?.map((p) => (
          <option key={p.code} value={p.code}>{p.title}</option>
        ))}
      </select>
      <div className="my-4 text-center text-[11px] text-muted-foreground">or</div>
      <label htmlFor="doc-title" className="caps">Your own document</label>
      <input id="doc-title" value={title} onChange={(e) => setTitle(e.target.value)} disabled={!!code} maxLength={255} placeholder="For example: Insurance policies in force" className={field} />
      <label htmlFor="doc-desc" className="caps mt-3 block">What to provide (one per line, optional)</label>
      <textarea id="doc-desc" value={description} onChange={(e) => setDescription(e.target.value)} disabled={!!code} rows={3} className={field} />
      <div className="mt-4 flex justify-end gap-2">
        <button onClick={onClose} className={btn}>Cancel</button>
        <button onClick={() => void add()} disabled={saving || (!code && !title.trim())} className="rounded-md bg-teal px-3 py-1.5 text-[12px] font-semibold text-ink-900 hover:bg-teal/90 disabled:opacity-50">
          Add to list
        </button>
      </div>
    </Dialog>
  );
}

function RequestDialog({ engagementId, periodEnd, docs, onClose, onSent }: { engagementId: number; periodEnd?: string | null; docs: EvidenceRequest[]; onClose: () => void; onSent: () => void }) {
  const { authFetch, activeEntity, user } = useSession();
  const { toast } = useToast();
  const [firm, setFirm] = useState<FirmSettings | null>(null);
  const ctx = useMemo(() => ({
    firmName: firm?.name ?? user?.organization_name ?? "",
    entityName: activeEntity?.name ?? "",
    periodEnd,
    contactName: activeEntity?.contact_name,
    evidenceUrl: `${window.location.origin}/app/evidence`,
  }), [firm, user, activeEntity, periodEnd]);
  const [draft] = useState(() => requestEmail(docs, ctx)); // edits after opening are the user's own
  const [to, setTo] = useState(activeEntity?.contact_email ?? "");
  const [phone, setPhone] = useState(activeEntity?.contact_phone ?? "");
  const [subject, setSubject] = useState(draft.subject);
  const [body, setBody] = useState(draft.body);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    getFirmSettings(BASE_URL, authFetch).then(setFirm).catch(() => setFirm({ name: user?.organization_name ?? "", email: null }));
  }, [authFetch, user]);

  const markRequested = async (channel: "email" | "whatsapp") => {
    setBusy(true);
    try {
      const drafts = docs.filter((d) => !d.published_at).map((d) => d.id);
      if (drafts.length) await sendEvidenceRequests(BASE_URL, authFetch, engagementId, drafts, channel);
      toast(channel === "email" ? "Gmail draft opened" : "WhatsApp opened", "Check the message and press send there. The documents now show as requested.");
      onSent();
      onClose();
    } catch (err: unknown) {
      toast("Could not mark the documents as requested", requestErrorMessage(err), "info");
    } finally {
      setBusy(false);
    }
  };

  const openGmail = () => {
    if (!firm?.email) return;
    const { url, fits } = gmailCompose(firm.email, to.trim(), subject, body);
    window.open(url, "_blank", "noopener");
    if (!fits) void navigator.clipboard.writeText(body);
    void markRequested("email");
  };
  const openWhatsapp = () => {
    window.open(whatsappUrl(phone, requestWhatsapp(docs, ctx)), "_blank", "noopener");
    void markRequested("whatsapp");
  };

  return (
    <Dialog title={`Request ${docs.length === 1 ? docs[0].title : `${docs.length} documents`}`} onClose={onClose}>
      <div className="grid gap-3">
        <div className="text-[12px] text-muted-foreground">
          From{" "}
          {firm?.email ? (
            <span className="mono font-semibold text-foreground">{firm.email}</span>
          ) : (
            <>
              <span className="font-semibold text-high">no firm email set</span>. An admin can set it in <Link to="/app/settings" className="text-teal hover:underline">Settings</Link>.
            </>
          )}
        </div>
        <div>
          <label htmlFor="req-to" className="caps">To</label>
          <input id="req-to" type="email" value={to} onChange={(e) => setTo(e.target.value)} placeholder="Client's email" className={field} />
        </div>
        <div>
          <label htmlFor="req-subject" className="caps">Subject</label>
          <input id="req-subject" value={subject} onChange={(e) => setSubject(e.target.value)} className={field} />
        </div>
        <div>
          <label htmlFor="req-body" className="caps">Message</label>
          <textarea id="req-body" value={body} onChange={(e) => setBody(e.target.value)} rows={12} className={`${field} mono text-[12px]`} />
        </div>
        <div>
          <label htmlFor="req-phone" className="caps">Client's WhatsApp number</label>
          <input id="req-phone" value={phone} onChange={(e) => setPhone(e.target.value)} placeholder="+91 98200 12345, or leave blank to pick the chat" className={field} />
        </div>
      </div>
      <p className="mt-3 text-[11px] text-muted-foreground">
        Gmail opens in the firm's account, which must be signed in in this browser. WhatsApp opens your own WhatsApp with a short version of the list. Nothing is sent until you press send there.
      </p>
      <div className="mt-4 flex flex-wrap justify-end gap-2">
        <button onClick={onClose} className={btn}>Cancel</button>
        <button onClick={openWhatsapp} disabled={busy} className={btn}>
          <MessageCircle className="size-3.5" /> Open WhatsApp
        </button>
        <button onClick={openGmail} disabled={busy || !firm?.email} className="flex items-center gap-1.5 rounded-md bg-teal px-3 py-1.5 text-[12px] font-semibold text-ink-900 hover:bg-teal/90 disabled:opacity-50">
          <Mail className="size-3.5" /> Open Gmail draft
        </button>
      </div>
    </Dialog>
  );
}
