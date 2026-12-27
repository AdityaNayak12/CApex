// Pure helpers behind the Evidence room page. No React / browser imports so node --test can load this file.
import { formatDay } from "./findings.ts";
import { personName } from "./planning.ts";

export interface EvidenceVersionLike {
  id: number;
  version_number: number;
  content_sha256: string;
  original_filename: string;
  media_type: string;
  byte_size: number;
  uploader_id: number | null;
  created_at: string;
}
export interface EvidenceFileLike {
  id: number;
  folder_id: number | null;
  name: string;
  versions: EvidenceVersionLike[];
}
export interface EvidenceRequestLike {
  id: number;
  folder_id: number | null;
  evidence_file_id: number | null;
  title: string;
  status: string;
  due_date: string | null;
  assigned_to_user_id: number | null;
  // Standard | Ledger | Finding | Other; older servers send neither field.
  source?: string;
  published_at?: string | null;
}
export interface EvidenceLinkLike {
  evidence_file_id: number;
  target_type: string;
  target_id: number;
}
export interface EvidenceRoomLike {
  files: EvidenceFileLike[];
  requests: EvidenceRequestLike[];
  links: EvidenceLinkLike[];
}

export function formatBytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / (1024 * 1024)).toFixed(1)} MB`;
}

export function fileTypeLabel(mediaType: string, name: string): string {
  const ext = /\.([A-Za-z0-9]+)$/.exec(name)?.[1]?.toUpperCase();
  if (mediaType === "application/pdf") return "PDF";
  if (mediaType.includes("spreadsheetml")) return "XLSX";
  if (mediaType === "application/vnd.ms-excel") return ext === "CSV" ? "CSV" : "XLS";
  if (mediaType.startsWith("image/")) return ext ?? "IMG";
  return ext ?? "FILE";
}

export function shortHash(sha: string | null | undefined): string {
  if (!sha) return "—";
  return sha.length > 14 ? `${sha.slice(0, 8)}…${sha.slice(-4)}` : sha;
}

interface PersonLike {
  id: number;
  email: string;
  is_active: boolean;
}

/** Who a user id is, as this login may know them. The server sends a client no firm people, so anyone it cannot name is the audit team. */
export function uploaderLabel(id: number | null | undefined, people: ReadonlyArray<PersonLike>, isClient: boolean): string {
  if (!id) return "—";
  return isClient && !people.some((p) => p.id === id) ? "Audit team" : personName(people, id);
}

/** Who a request can be assigned to: active people, plus whoever holds it now, so saving the form never drops them. */
export function assigneeOptions(people: ReadonlyArray<PersonLike>, currentId: number | null = null): Array<{ id: number; label: string }> {
  const options = people.filter((p) => p.is_active || p.id === currentId).map((p) => ({ id: p.id, label: `${personName(people, p.id)} (${p.email})` }));
  return currentId === null || options.some((o) => o.id === currentId) ? options : [{ id: currentId, label: personName(people, currentId) }, ...options];
}

const TARGET_LABEL: Record<string, string> = {
  engagement: "Engagement",
  evidence_request: "Request",
  audit_task: "Task",
  exception: "Finding",
  journal_entry: "Journal entry",
};

export function linkedLabel(link: EvidenceLinkLike): string {
  return `${TARGET_LABEL[link.target_type] ?? link.target_type} #${link.target_id}`;
}

// Findings are exceptions; the Findings route is keyed by that numeric id.
export function findingLinkIds(links: ReadonlyArray<EvidenceLinkLike>, fileId: number | null): number[] {
  if (fileId === null) return [];
  return [...new Set(links.filter((l) => l.evidence_file_id === fileId && l.target_type === "exception").map((l) => l.target_id))];
}

export interface EvidenceRowView {
  key: string;
  code: string;
  title: string;
  status: string;
  requestId: number | null;
  fileId: number | null;
  folderId: number | null;
  type: string;
  size: string;
  version: number | null;
  uploaderId: number | null;
  at: string;
  hash: string;
  fullHash: string | null;
  due: string | null;
  source: string;
  // A generated request the client cannot see until the firm sends it.
  draft: boolean;
}

const pad = (prefix: string, id: number) => `${prefix}-${String(id).padStart(4, "0")}`;

export function buildEvidenceRows(room: EvidenceRoomLike): EvidenceRowView[] {
  const filesById = new Map(room.files.map((f) => [f.id, f]));
  const requested = new Set<number>();
  const rows: EvidenceRowView[] = [];
  const fileFields = (file: EvidenceFileLike | undefined) => {
    const latest = file?.versions.at(-1);
    return {
      fileId: file?.id ?? null,
      type: file && latest ? fileTypeLabel(latest.media_type, latest.original_filename || file.name) : "—",
      size: latest ? formatBytes(latest.byte_size) : "",
      version: latest ? latest.version_number : null,
      uploaderId: latest?.uploader_id ?? null,
      at: latest ? formatDay(latest.created_at) : "—",
      hash: shortHash(latest?.content_sha256),
      fullHash: latest?.content_sha256 ?? null,
    };
  };
  for (const r of room.requests) {
    const file = r.evidence_file_id === null ? undefined : filesById.get(r.evidence_file_id);
    if (file) requested.add(file.id);
    rows.push({
      key: `request-${r.id}`,
      code: pad("ER", r.id),
      title: r.title,
      status: r.status,
      requestId: r.id,
      folderId: file?.folder_id ?? r.folder_id,
      due: r.due_date,
      source: r.source ?? "Other",
      draft: r.published_at === null,
      ...fileFields(file),
    });
  }
  for (const f of room.files) {
    if (requested.has(f.id)) continue;
    rows.push({ key: `file-${f.id}`, code: pad("EF", f.id), title: f.name, status: "on_file", requestId: null, folderId: f.folder_id, due: null, source: "File", draft: false, ...fileFields(f) });
  }
  return rows;
}

export type EvidenceTab = "all" | "drafts" | "requested" | "review" | "accepted" | "not_applicable";
const REVIEW = ["uploaded", "under_review", "resubmitted"];
const YET_TO_RECEIVE = ["requested", "rejected"];

export function filterEvidenceRows(rows: EvidenceRowView[], tab: EvidenceTab, folderId: number | null, source: string | null = null): EvidenceRowView[] {
  return rows.filter((r) => {
    if (folderId !== null && r.folderId !== folderId) return false;
    if (source !== null && r.source !== source) return false;
    if (tab === "drafts") return r.draft && r.status !== "not_applicable";
    if (tab === "not_applicable") return r.status === "not_applicable";
    if (tab === "requested") return !r.draft && YET_TO_RECEIVE.includes(r.status);
    if (tab === "review") return REVIEW.includes(r.status);
    if (tab === "accepted") return r.status === "accepted";
    return true;
  });
}

export function evidenceStats(rows: ReadonlyArray<{ status: string; draft?: boolean }>) {
  const n = (f: (s: string) => boolean, draft = false) => rows.filter((r) => f(r.status) && !!r.draft === draft).length;
  return {
    requested: n((s) => s === "requested"),
    drafts: n((s) => s !== "not_applicable", true),
    notApplicable: rows.filter((r) => r.status === "not_applicable").length,
    review: n((s) => REVIEW.includes(s)),
    accepted: n((s) => s === "accepted"),
    rejected: n((s) => s === "rejected"),
  };
}

// Filename for a file download: the latest version's original filename, falling back to the display name.
export function downloadFilename(file: { name: string; versions: Array<{ version_number: number; original_filename: string }> }): string {
  let latest: { version_number: number; original_filename: string } | null = null;
  for (const v of file.versions) if (!latest || v.version_number > latest.version_number) latest = v;
  return latest?.original_filename || file.name;
}
