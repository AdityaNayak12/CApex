import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { SegTabs } from "../components/module";
import { Link } from "wouter";
import { Shell } from "../components/shell";
import { useSession } from "../components/session";
import { useToast } from "../components/toast";
import { Card, Chip, Empty, FlowRail, PageHeader, Pill, StateFlow, Stat } from "../components/ui/bits";
import { approveAuditPack, buildAuditPack, exportAuditPackFile, issueAuditPack, listAuditPacks, lockAuditPack, setAuditPackOpinion, type AuditPackExportKind } from "../audit-api";
import { canApproveFinalPack } from "../permissions";
import { BASE_URL, requestErrorMessage } from "../utils";
import { displayNameFromEmail } from "../lib/live/session";
import {
  OPINIONS,
  exportFilename,
  isValidUdin,
  latestPack,
  manifestSummary,
  opinionPayload,
  packActions,
  packState,
  packStats,
  readinessRows,
  sectionRows,
  type Opinion,
} from "../lib/live/audit-pack";
import type { AuditPack } from "../types";
import { cn } from "@/lib/utils";
import { AlertTriangle, Download, FileText, Lock, PenLine, ShieldCheck } from "lucide-react";

const UDIN_WARNING = "No UDIN is recorded on this pack. It cannot be added after approval, and exports of an issued or locked pack fail without a valid UDIN. Continue anyway?";
const when = (iso: string | null) => (iso ? iso.replace("T", " ").slice(0, 16) : null);
const asOpinion = (value: string | null): Opinion | null => OPINIONS.find((o) => o.toLowerCase() === (value ?? "").toLowerCase()) ?? null;

export default function AuditPackPage() {
  const { authFetch, user, activeEngagement, loading: sessionLoading } = useSession();
  const { toast } = useToast();
  const engagementId = activeEngagement?.id ?? null;
  const role = user?.role ?? null;

  const [packs, setPacks] = useState<AuditPack[]>([]);
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [downloading, setDownloading] = useState<AuditPackExportKind | null>(null);
  const [opinion, setOpinion] = useState<Opinion | null>(null);
  const [note, setNote] = useState("");
  const [udin, setUdin] = useState("");
  const [tab, setTab] = useState<"gate" | "contents" | "manifest">("gate");
  const currentEngagement = useRef<number | null>(engagementId);
  currentEngagement.current = engagementId;

  const load = useCallback(async (id: number) => {
    setLoading(true);
    try {
      const rows = await listAuditPacks(BASE_URL, authFetch, id);
      if (currentEngagement.current !== id) return;
      setPacks(rows);
    } catch (err) {
      if (currentEngagement.current === id) toast("Could not load audit packs", requestErrorMessage(err), "info");
    } finally {
      if (currentEngagement.current === id) setLoading(false);
    }
  }, [authFetch, toast]);

  useEffect(() => {
    setPacks([]);
    if (engagementId !== null) void load(engagementId);
    else setLoading(false);
  }, [engagementId, load]);

  const pack = useMemo(() => latestPack(packs), [packs]);
  const packId = pack?.id ?? null;
  const packOpinion = pack?.opinion_type ?? null;
  const packUdin = typeof pack?.udin?.udin === "string" ? (pack.udin.udin as string) : "";
  const packNote = typeof pack?.opinion_metadata?.partner_note === "string" ? (pack.opinion_metadata.partner_note as string) : "";
  useEffect(() => {
    setOpinion(asOpinion(packOpinion));
    setNote(packNote);
    setUdin(packUdin);
  }, [packId, packOpinion, packNote, packUdin]);

  const state = packState(pack);
  const actions = packActions(pack, role);
  const stats = packStats(pack);
  const gate = readinessRows(pack);
  const sections = sectionRows(pack?.sections);
  const isPartner = canApproveFinalPack(role);
  const draft = pack?.status === "draft";

  const mutate = async (title: string, run: (engagement: number) => Promise<AuditPack>) => {
    if (engagementId === null || busy) return;
    const startedFor = engagementId;
    setBusy(true);
    try {
      const updated = await run(startedFor);
      if (currentEngagement.current !== startedFor) return;
      setPacks((cur) => [updated, ...cur.filter((p) => p.id !== updated.id)]);
      toast(title, `Version ${updated.version} · ${updated.status}`);
    } catch (err) {
      if (currentEngagement.current === startedFor) toast("Audit pack action failed", requestErrorMessage(err), "info");
    } finally {
      setBusy(false);
    }
  };

  const download = async (kind: AuditPackExportKind) => {
    if (engagementId === null || !pack || !actions.build || downloading) return;
    const startedFor = engagementId;
    setDownloading(kind);
    try {
      const { blob, contentDisposition } = await exportAuditPackFile(BASE_URL, authFetch, startedFor, pack.id, kind);
      if (currentEngagement.current !== startedFor) return;
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = exportFilename(contentDisposition, pack.id, kind);
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (err) {
      if (currentEngagement.current === startedFor) toast("Export failed", requestErrorMessage(err), "info");
    } finally {
      setDownloading(null);
    }
  };

  const saveOpinion = () => {
    const payload = opinionPayload(opinion, note, udin);
    if (!payload || !pack) return;
    if (udin.trim() && !isValidUdin(udin)) {
      toast("UDIN is malformed", "A UDIN is 18 letters or digits.", "info");
      return;
    }
    void mutate("Opinion saved", (id) => setAuditPackOpinion(BASE_URL, authFetch, id, pack.id, payload));
  };

  if (engagementId === null) {
    return (
      <Shell>
        <FlowRail active="pack" />
        <PageHeader eyebrow="Step 10 of the flow · partner only" title="Final audit pack" />
        {sessionLoading ? (
          <div className="text-sm text-muted-foreground">Loading engagement…</div>
        ) : (
          <>
            <Empty text="No engagement yet. Create one in Setup to build its audit pack." />
            <Link to="/setup" className="mt-3 inline-block text-[12px] text-teal hover:underline">
              Go to setup →
            </Link>
          </>
        )}
      </Shell>
    );
  }

  const approvedAt = when(pack?.partner_approved_at ?? null);
  const issuedAt = when(pack?.issued_at ?? null);
  const lockedAt = when(pack?.locked_at ?? null);

  return (
    <Shell>
      <FlowRail active="pack" />
      <PageHeader
        eyebrow="Step 10 of the flow · partner only"
        title="Final audit pack"
        desc="The partner owns the opinion. CAPEX assembles, blocks on unresolved items, and records a SHA-256 manifest. Approve → issue → lock; locking freezes every artefact in the engagement."
        actions={
          <>
            {actions.build && (
              <button disabled={busy} onClick={() => void mutate("Audit pack built", (id) => buildAuditPack(BASE_URL, authFetch, id))} className="flex items-center gap-1.5 rounded-md border px-3 py-1.5 text-[12px] hover:bg-elevated disabled:opacity-50">
                {busy ? "Working…" : "Build new version"}
              </button>
            )}
            <Pill state={state === "blocked" ? "fail" : state === "ready" ? "warn" : state} className="px-3 py-1 text-[12px]">
              pack · {state}
            </Pill>
          </>
        }
      />

      {loading ? (
        <div className="text-sm text-muted-foreground">Loading audit packs…</div>
      ) : !pack ? (
        <Empty text={actions.build ? "No audit pack has been built yet. Use Build new version to assemble one." : "No audit pack has been built yet."} />
      ) : (
        <>
          <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-4">
            <Stat label="Blocking items" value={stats.blocking} tone={stats.blocking ? "critical" : "success"} sub="Must be zero before the partner can approve" />
            <Stat label="Unresolved items" value={stats.unresolved} tone={stats.unresolved ? "high" : "success"} sub="Reported inside the pack" />
            <Stat label="Evidence index" value={stats.evidence} sub={`Version ${pack.version} · 3 formats`} />
            <Stat label="Dataset" value={stats.dataset} sub="Fingerprint frozen at build" />
          </div>

          <div className="mt-4 grid gap-4 xl:grid-cols-[1fr_420px]">
            <div className="space-y-4">
              <SegTabs
                tabs={[
                  { key: "gate", label: "Readiness gate", count: gate.length },
                  { key: "contents", label: "Pack contents", count: sections.length },
                  { key: "manifest", label: "Manifest" },
                ]}
                cur={tab}
                set={setTab}
              />
              {tab === "gate" && (
                <Card title="Readiness gate" action={<span className="text-[12px] text-muted-foreground">As recorded when this version was built</span>} pad={false}>
                  {gate.length === 0 ? (
                    <div className="px-4 py-3 text-[13px] text-muted-foreground">No blocking reasons recorded for this version.</div>
                  ) : (
                    <ul>
                      {gate.map((b) => (
                        <li key={b.key} className="flex items-center gap-3 border-b px-4 py-3 last:border-0">
                          <AlertTriangle className="size-4 text-critical" />
                          <span className="flex-1 text-[13px]">{b.label}</span>
                          <Pill state="fail">{`${b.n} blocking`}</Pill>
                          {b.to ? (
                            <Link to={b.to} className="text-[12px] text-teal hover:underline">
                              Open
                            </Link>
                          ) : (
                            <span className="text-[12px] text-muted-foreground">—</span>
                          )}
                        </li>
                      ))}
                    </ul>
                  )}
                </Card>
              )}
              {tab === "contents" && (
                <Card title="Pack contents" action={<Chip>Version {pack.version}</Chip>} pad={false}>
                  <ul>
                    {sections.map((c) => (
                      <li key={c.key} className="flex items-center gap-3 border-b px-4 py-2.5 text-[13px] last:border-0">
                        <FileText className="size-4 text-muted-foreground" />
                        <span className="flex-1 capitalize">{c.label}</span>
                        <span className="mono text-[11px] text-muted-foreground">{c.count} items</span>
                      </li>
                    ))}
                  </ul>
                  <div className="flex flex-wrap gap-2 border-t p-3">
                    {(
                      [
                        ["Full pack · ZIP", "zip"],
                        ["Report · PDF", "pdf"],
                        ["Registers · XLSX", "xlsx"],
                      ] as const
                    ).map(([label, kind]) => (
                      <button key={kind} disabled={!actions.build || downloading !== null} onClick={() => void download(kind)} className="flex items-center gap-1.5 rounded-md border px-3 py-1.5 text-[12px] hover:bg-elevated disabled:opacity-40">
                        <Download className="size-3.5" /> {downloading === kind ? "Preparing…" : label}
                      </button>
                    ))}
                    {!actions.build && <span className="self-center text-[11px] text-muted-foreground">Exports are not available for this role</span>}
                  </div>
                </Card>
              )}
              {tab === "manifest" && (
                <Card title="Manifest preview" action={<Chip>SHA-256</Chip>}>
                  <pre className="mono overflow-x-auto rounded-md bg-ink-900 p-3 text-[11px] leading-relaxed text-mist">{JSON.stringify(manifestSummary(pack), null, 2)}</pre>
                </Card>
              )}
            </div>

            <div className="space-y-4">
              <Card title="Partner sign-off" action={<Pill state={state === "blocked" || state === "ready" ? "partner_review" : state} />}>
                <StateFlow states={["partner_review", "approved", "issued", "locked"]} current={state === "blocked" || state === "ready" ? "partner_review" : state} />

                <div className="mt-4">
                  <div className="caps mb-1.5">Opinion</div>
                  <div className="grid grid-cols-2 gap-1.5">
                    {OPINIONS.map((o) => (
                      <button
                        key={o}
                        disabled={!actions.saveOpinion}
                        onClick={() => setOpinion(o)}
                        className={cn("rounded-md border px-3 py-2 text-left text-[12px] disabled:opacity-60", opinion === o ? "border-teal bg-teal/10 font-semibold text-teal" : "hover:bg-elevated")}
                      >
                        {o}
                      </button>
                    ))}
                  </div>
                  {!opinion && <div className="mt-2 text-[11px] text-muted-foreground">No opinion authored. The pack never infers one.</div>}
                </div>

                <div className="mt-4">
                  <div className="caps mb-1.5">Partner note</div>
                  <textarea
                    disabled={!actions.saveOpinion}
                    rows={3}
                    value={note}
                    onChange={(e) => setNote(e.target.value)}
                    placeholder="Partner-authored note, saved with the opinion"
                    className="w-full resize-none rounded-md border bg-elevated p-2 text-[12px] outline-none placeholder:text-muted-foreground disabled:opacity-70"
                  />
                </div>

                <div className="mt-4">
                  <div className="caps mb-1.5">UDIN</div>
                  <input
                    disabled={!actions.saveOpinion}
                    value={udin}
                    onChange={(e) => setUdin(e.target.value)}
                    placeholder="18-character UDIN (optional until issue)"
                    aria-label="UDIN"
                    className="w-full rounded-md border bg-elevated p-2 text-[12px] outline-none placeholder:text-muted-foreground disabled:opacity-70"
                  />
                  {udin.trim() && !isValidUdin(udin) && <div className="mt-1 text-[11px] text-critical">UDIN must be 18 letters or digits.</div>}
                  {!pack.udin?.udin && <div className="mt-1 text-[11px] text-muted-foreground">Saved with the opinion; it cannot be added once the pack is approved.</div>}
                </div>

                <div className="mt-4 rounded-md border p-3 text-[12px]">
                  <div className="flex items-center gap-2">
                    <span className="flex size-8 items-center justify-center rounded-full bg-teal/20 font-semibold text-teal">{displayNameFromEmail(user?.email).slice(0, 2).toUpperCase()}</span>
                    <div>
                      <div className="font-semibold">{displayNameFromEmail(user?.email)}</div>
                      <div className="text-muted-foreground">Signed in as {role ?? "—"}{isPartner ? "" : " · only a partner can approve, issue and lock"}</div>
                    </div>
                  </div>
                  {(approvedAt || issuedAt || lockedAt) && (
                    <div className="mt-2 space-y-0.5 text-muted-foreground">
                      {approvedAt && <div>Approved {approvedAt}</div>}
                      {issuedAt && <div>Issued {issuedAt}</div>}
                      {lockedAt && <div>Locked {lockedAt}</div>}
                    </div>
                  )}
                </div>

                <div className="mt-4 space-y-2">
                  {actions.saveOpinion && (
                    <button disabled={busy || !opinion || (udin.trim() !== "" && !isValidUdin(udin))} onClick={saveOpinion} className="flex w-full items-center justify-center gap-1.5 rounded-md border px-3 py-2 text-[13px] font-medium hover:bg-elevated disabled:cursor-not-allowed disabled:opacity-40">
                      <PenLine className="size-4" /> Save opinion
                    </button>
                  )}
                  {isPartner && draft && (
                    <button
                      disabled={busy || !actions.approve}
                      onClick={() => { if (!pack.udin?.udin && !window.confirm(UDIN_WARNING)) return; void mutate("Audit pack approved", (id) => approveAuditPack(BASE_URL, authFetch, id, pack.id)); }}
                      className="flex w-full items-center justify-center gap-1.5 rounded-md bg-teal px-3 py-2.5 text-[13px] font-semibold text-ink-900 hover:bg-teal/90 disabled:cursor-not-allowed disabled:opacity-40"
                    >
                      <PenLine className="size-4" /> Approve pack
                    </button>
                  )}
                  {isPartner && pack.status === "approved" && (
                    <button
                      disabled={busy}
                      onClick={() => { if (!pack.udin?.udin && !window.confirm(UDIN_WARNING)) return; void mutate("Audit pack issued", (id) => issueAuditPack(BASE_URL, authFetch, id, pack.id)); }}
                      className="flex w-full items-center justify-center gap-1.5 rounded-md bg-success px-3 py-2.5 text-[13px] font-semibold text-ink-900 disabled:cursor-not-allowed disabled:opacity-40"
                    >
                      <ShieldCheck className="size-4" /> Issue to client
                    </button>
                  )}
                  {isPartner && pack.status === "issued" && (
                    <button
                      disabled={busy}
                      onClick={() => void mutate("Audit pack locked", (id) => lockAuditPack(BASE_URL, authFetch, id, pack.id))}
                      className="flex w-full items-center justify-center gap-1.5 rounded-md bg-foreground px-3 py-2.5 text-[13px] font-semibold text-background disabled:cursor-not-allowed disabled:opacity-40"
                    >
                      <Lock className="size-4" /> Lock pack
                    </button>
                  )}
                  {pack.status === "locked" && (
                    <div className="flex items-center gap-2 rounded-md border border-foreground/30 px-3 py-2.5 text-[12px]">
                      <Lock className="size-4" /> Locked{lockedAt ? ` ${lockedAt}` : ""} · immutable
                    </div>
                  )}
                  {isPartner && draft && !actions.approve && <div className="text-center text-[11px] text-critical">Approve is disabled while blocking items remain.</div>}
                </div>
              </Card>

              <Link to="/app/confidentiality" className="card flex items-center justify-between gap-3 p-4 text-[13px] hover:border-teal/50">
                <span>
                  <span className="block font-semibold">Who can do what</span>
                  <span className="text-[12px] text-muted-foreground">Partner approves, issues and locks · Manager reviews · Preparer works findings</span>
                </span>
                <span className="text-[12px] text-teal">Roles →</span>
              </Link>
            </div>
          </div>
        </>
      )}
    </Shell>
  );
}
