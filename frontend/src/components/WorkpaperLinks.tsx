import { useEffect, useState } from "react";
import { addWorkpaperEvidenceLink, addWorkpaperFindingLink, getEvidence, listFindings, type AuthFetch } from "../audit-api";
import { useToast } from "./toast";
import { BASE_URL, requestErrorMessage } from "../utils";
import { evidenceLinkLabel, findingLinkLabel, findingOptionLabel, linkedFileId, unlinkedOptions } from "../lib/live/workpapers";
import type { EvidenceFile, Finding, Workpaper } from "../types";
import { Link2, Plus } from "lucide-react";

const selectCls = "min-w-0 flex-1 rounded-md border bg-elevated px-2 py-1.5 text-[12px] outline-none focus:ring-2 focus:ring-teal/50 disabled:opacity-50";
const addCls = "flex items-center gap-1 rounded-md border px-2 py-1.5 text-[12px] hover:bg-elevated disabled:opacity-50";

/** Evidence and findings linked to a workpaper, with pickers that link more to its current version. */
export function WorkpaperLinks({ authFetch, engagementId, workpaper, canWrite, onLinked }: {
  authFetch: AuthFetch;
  engagementId: number;
  workpaper: Workpaper;
  canWrite: boolean;
  onLinked: () => void;
}) {
  const { toast } = useToast();
  // null marks a list that failed to load, so it is not shown as an empty engagement.
  const [options, setOptions] = useState<{ engagementId: number; files: EvidenceFile[] | null; findings: Finding[] | null } | null>(null);
  const [fileId, setFileId] = useState("");
  const [findingId, setFindingId] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let live = true;
    // shortcut: the findings picker offers the first page only (server page cap); add search when engagements outgrow it.
    Promise.allSettled([getEvidence(BASE_URL, authFetch, engagementId), listFindings(BASE_URL, authFetch, engagementId)]).then(([evidence, findings]) => {
      if (!live) return;
      setOptions({
        engagementId,
        files: evidence.status === "fulfilled" ? evidence.value.files : null,
        findings: findings.status === "fulfilled" ? findings.value.rows : null,
      });
    });
    return () => {
      live = false;
    };
  }, [authFetch, engagementId]);

  const loaded = options?.engagementId === engagementId ? options : null;
  const filesFailed = loaded !== null && loaded.files === null;
  const findingsFailed = loaded !== null && loaded.findings === null;
  const files = loaded?.files ?? [];
  const findings = loaded?.findings ?? [];
  const evidenceLinks = workpaper.evidence_links ?? [];
  const findingLinks = workpaper.finding_links ?? [];
  const versionId = workpaper.versions?.at(-1)?.id ?? null;
  const locked = workpaper.status === "locked";
  const freeFiles = unlinkedOptions(files, evidenceLinks, versionId, (l) => linkedFileId(l, files));
  const freeFindings = unlinkedOptions(findings, findingLinks, versionId, (l) => l.exception_id);
  const editable = canWrite && !locked;

  const link = async (kind: "evidence" | "finding", id: string) => {
    if (!id || busy) return;
    setBusy(true);
    try {
      if (kind === "evidence") await addWorkpaperEvidenceLink(BASE_URL, authFetch, engagementId, workpaper.id, Number(id), versionId ?? undefined);
      else await addWorkpaperFindingLink(BASE_URL, authFetch, engagementId, workpaper.id, Number(id), versionId ?? undefined);
      if (kind === "evidence") setFileId("");
      else setFindingId("");
      onLinked();
    } catch (err) {
      toast(kind === "evidence" ? "Could not link evidence" : "Could not link finding", requestErrorMessage(err), "info");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="mt-4 space-y-3 rounded-md border bg-elevated p-3 text-[12px]">
      <div>
        <div className="caps mb-1">Linked evidence</div>
        {evidenceLinks.length === 0 ? (
          <div className="text-muted-foreground">None yet.</div>
        ) : (
          <ul className="space-y-1 text-muted-foreground">
            {evidenceLinks.map((l) => (
              <li key={l.id} className="flex items-center gap-1.5">
                <Link2 className="size-3 shrink-0" /> {evidenceLinkLabel(l, files)}
              </li>
            ))}
          </ul>
        )}
        {editable && (
          <div className="mt-2 flex gap-2">
            <select aria-label="Evidence to link" value={fileId} onChange={(e) => setFileId(e.target.value)} disabled={busy || freeFiles.length === 0} className={selectCls}>
              <option value="">{filesFailed ? "Could not load evidence files: reload to retry" : loaded && freeFiles.length === 0 ? "No unlinked evidence files" : "Choose an evidence file…"}</option>
              {freeFiles.map((f) => (
                <option key={f.id} value={f.id}>{f.name}</option>
              ))}
            </select>
            <button onClick={() => void link("evidence", fileId)} disabled={busy || !fileId} className={addCls}>
              <Plus className="size-3.5" /> Link
            </button>
          </div>
        )}
      </div>
      <div>
        <div className="caps mb-1">Linked findings</div>
        {findingLinks.length === 0 ? (
          <div className="text-muted-foreground">None yet.</div>
        ) : (
          <ul className="space-y-1 text-muted-foreground">
            {findingLinks.map((l) => (
              <li key={l.id} className="flex items-center gap-1.5">
                <Link2 className="size-3 shrink-0" /> {findingLinkLabel(l.exception_id, findings)}
              </li>
            ))}
          </ul>
        )}
        {editable && (
          <div className="mt-2 flex gap-2">
            <select aria-label="Finding to link" value={findingId} onChange={(e) => setFindingId(e.target.value)} disabled={busy || freeFindings.length === 0} className={selectCls}>
              <option value="">{findingsFailed ? "Could not load findings: reload to retry" : loaded && freeFindings.length === 0 ? "No unlinked findings" : "Choose a finding…"}</option>
              {freeFindings.map((f) => (
                <option key={f.id} value={f.id}>{findingOptionLabel(f)}</option>
              ))}
            </select>
            <button onClick={() => void link("finding", findingId)} disabled={busy || !findingId} className={addCls}>
              <Plus className="size-3.5" /> Link
            </button>
          </div>
        )}
      </div>
    </div>
  );
}
