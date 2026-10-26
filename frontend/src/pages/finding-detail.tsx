import { useState } from "react";
import { Link, useParams } from "wouter";
import { Shell } from "../components/shell";
import { useSession } from "../components/session";
import { useToast } from "../components/toast";
import { useFindingsData } from "../components/use-findings";
import { Avatar, Card, Chip, Empty, FlowRail, PageHeader, Pill, SeverityDot, StateFlow, Th, Td } from "../components/ui/bits";
import { evidence, inr, journalLines, users } from "../lib/mock";
import { updateException, updateFinding } from "../audit-api";
import { canWriteAudit } from "../permissions";
import { BASE_URL, requestErrorMessage } from "../utils";
import { allowedTransitions, appendNote, parseNotes } from "../lib/live/findings";
import { cn } from "@/lib/utils";
import { SegTabs } from "../components/module";
import { ArrowLeft, Check, ExternalLink, FileText, Fingerprint, Link2, MessageSquare, Paperclip, Send, ShieldAlert, UserPlus } from "lucide-react";

type Status = string;
const mainFlow: Status[] = ["open", "assigned", "investigating", "client_query", "resolved"];
const branches: Status[] = ["accepted_risk", "false_positive"];

export default function FindingDetailPage() {
  const params = useParams<{ id: string }>();
  const { authFetch, user, activeEngagement, activeEntity, loading: sessionLoading } = useSession();
  const { toast } = useToast();
  const { views: findings, loading, loaded, applyUpdate } = useFindingsData();
  const [note, setNote] = useState("");
  const [saving, setSaving] = useState(false);
  const [tab, setTab] = useState<"explain" | "journal" | "notes" | "evidence" | "provenance">("explain");
  const canWrite = canWriteAudit(user?.role ?? null);
  const f = findings.find((x) => x.id === params.id);

  if (!activeEngagement || !f) {
    return (
      <Shell>
        <FlowRail active="findings" />
        <PageHeader eyebrow="Finding" title="Finding detail" />
        {sessionLoading || loading || (activeEngagement && !loaded) ? (
          <div className="text-sm text-muted-foreground">Loading finding…</div>
        ) : !activeEngagement ? (
          <>
            <Empty text="No engagement yet. Create one in Setup to see findings." />
            <Link to="/setup" className="mt-3 inline-block text-[12px] text-teal hover:underline">
              Go to setup →
            </Link>
          </>
        ) : (
          <>
            <Empty text="This finding is not part of the current engagement and period." />
            <Link to="/app/findings" className="mt-3 inline-block text-[12px] text-teal hover:underline">
              Back to findings queue →
            </Link>
          </>
        )}
      </Shell>
    );
  }

  const status = f.status;
  const transitions = allowedTransitions(status, f.source);
  const notes = parseNotes(f.notes).map((text) => ({ who: "Auditor note", at: "", text }));
  // Evidence rows without an API source stay mock; the API only reports how many links exist.
  const ev = evidence.filter((e) => e.linked === f.code);
  const idx = findings.findIndex((x) => x.id === f.id);
  const prev = findings[idx - 1];
  const nxt = findings[idx + 1];

  // Engagement findings go through PATCH /engagements/{id}/findings/{id}; rows outside that scope use the
  // legacy entity exception PATCH, exactly as the old ExceptionDrawer did.
  const save = async (apiStatus: string, notesText: string | null, done?: string) => {
    if (!canWrite || saving) return;
    setSaving(true);
    try {
      const id = Number(f.id);
      if (f.source === "finding") {
        applyUpdate(await updateFinding(BASE_URL, authFetch, activeEngagement.id, id, { status: apiStatus, auditor_notes: notesText }), "finding");
      } else {
        if (!activeEntity) throw new Error("No entity selected.");
        applyUpdate(await updateException(BASE_URL, authFetch, activeEntity.id, id, { status: apiStatus, auditor_notes: notesText }), "exception");
      }
      if (done) toast(done);
    } catch (err: unknown) {
      toast("Could not save finding", requestErrorMessage(err), "info");
    } finally {
      setSaving(false);
    }
  };

  const addNote = async () => {
    const next = appendNote(f.notes, note);
    if (!note.trim() || !canWrite) return;
    const keep = f.source === "exception" ? (status === "open" ? "PENDING" : status === "investigating" ? "REVIEWED" : "CLEARED") : status;
    await save(keep, next, "Note added");
    setNote("");
  };

  return (
    <Shell>
      <FlowRail active="findings" />
      <div className="mb-4 flex items-center justify-between text-[12px]">
        <Link to="/app/findings" className="flex items-center gap-1 text-muted-foreground hover:text-teal">
          <ArrowLeft className="size-3.5" /> Findings queue
        </Link>
        <div className="flex items-center gap-2">
          {prev && (
            <Link to={`/app/findings/${prev.id}`} className="rounded-md border px-2 py-1 hover:bg-elevated">
              ← {prev.code}
            </Link>
          )}
          {nxt && (
            <Link to={`/app/findings/${nxt.id}`} className="rounded-md border px-2 py-1 hover:bg-elevated">
              {nxt.code} →
            </Link>
          )}
        </div>
      </div>

      <div className="mb-5 flex flex-wrap items-start justify-between gap-4">
        <div>
          <div className="mb-1 flex items-center gap-2">
            <span className="mono text-[12px] text-muted-foreground">{f.code}</span>
            <Chip>{f.rule}</Chip>
            <Chip>{f.pack} pack</Chip>
            <span className="flex items-center gap-1.5 text-[12px] font-semibold">
              <SeverityDot s={f.severity} /> {f.severity}
            </span>
          </div>
          <h1 className="text-[22px] font-bold leading-tight">{f.title}</h1>
          <div className="mt-1 text-sm text-muted-foreground">
            {f.account} · {f.date}
          </div>
        </div>
        <div className="text-right">
          <div className="caps">Amount</div>
          <div className="mono text-2xl font-semibold">{f.amount === null ? "—" : inr(f.amount)}</div>
          {f.amount !== null && <div className="text-[11px] text-muted-foreground">{f.amount >= 1250000 ? "Above materiality" : f.amount >= 937500 ? "Above performance materiality" : "Above trivial threshold"}</div>}
        </div>
      </div>

      <Card className="mb-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <div className="caps mb-1.5">Status workflow</div>
            <StateFlow states={mainFlow} current={status} branches={branches} />
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {!canWrite && (
              <span className="flex items-center gap-1.5 text-[12px] text-muted-foreground">Read-only for your role</span>
            )}
            {canWrite && transitions.length === 0 && (
              <span className="flex items-center gap-1.5 text-[12px] text-success">
                <Check className="size-4" /> Terminal state · fingerprint keeps it on rerun
              </span>
            )}
            {canWrite && transitions.map((n) => (
              <button
                key={n.to}
                onClick={() => void save(n.apiStatus, f.notes, `Finding moved to ${n.to.replace(/_/g, " ")}`)}
                disabled={saving}
                className={cn(
                  "flex items-center gap-1.5 rounded-md border px-3 py-1.5 text-[12px] font-medium hover:bg-elevated disabled:opacity-60",
                  n.to === "resolved" && "border-success/40 text-success",
                  n.to === "accepted_risk" && "border-low/40",
                  n.to === "assigned" && "bg-teal text-ink-900 border-teal hover:bg-teal/90",
                )}
              >
                {n.to === "assigned" && <UserPlus className="size-3.5" />}
                {n.to === "accepted_risk" && <ShieldAlert className="size-3.5" />}
                {n.label}
              </button>
            ))}
          </div>
        </div>
      </Card>

      <div className="grid gap-4 xl:grid-cols-[1fr_320px]">
        <div className="space-y-4">
          <SegTabs
            tabs={[
              { key: "explain", label: "Explanation" },
              { key: "journal", label: "Journal records" },
              { key: "notes", label: "Notes", count: notes.length },
              { key: "evidence", label: "Evidence", count: ev.length },
              { key: "provenance", label: "Provenance" },
            ]}
            cur={tab}
            set={setTab}
          />
          {tab === "explain" && (
          <Card title="Rule explanation" action={<Pill state={status} />}>
            <p className="text-sm leading-relaxed">{f.explanation}</p>
            <div className="mt-3 rounded-md border border-teal/30 bg-teal/5 p-3">
              <div className="caps mb-1 text-teal">Suggested action</div>
              <p className="text-[13px]">{f.action}</p>
            </div>
            <div className="mt-3 grid gap-2 text-[12px] text-muted-foreground sm:grid-cols-3">
              <div>
                <div className="caps">Rule logic</div>
                <div className="mt-0.5 text-foreground">Same party + amount + narration, Δdate ≤ 3 days, no reversal</div>
              </div>
              <div>
                <div className="caps">Thresholds applied</div>
                <div className="mt-0.5 text-foreground">Materiality {inr(activeEntity?.materiality_threshold ?? 1250000)} · trivial {inr(62500)}</div>
              </div>
              <div>
                <div className="caps">Pack version</div>
                <div className="mono mt-0.5 text-foreground">{f.pack === "Forensic" ? "forensic v1.3.0" : f.pack === "Core" ? "core v2.4.1" : f.pack === "Compliance" ? "compliance v1.2.0" : "mfg v1.0.4"}</div>
              </div>
            </div>
          </Card>

          )}

          {tab === "journal" && (
          <Card title="Linked journal records" action={<span className="mono text-[11px] text-muted-foreground">{f.voucher}</span>} pad={false}>
            <table className="w-full">
              <thead>
                <tr className="border-b">
                  <Th>Voucher</Th>
                  <Th>Date</Th>
                  <Th>Ledger</Th>
                  <Th right>Debit</Th>
                  <Th right>Credit</Th>
                  <Th>Source</Th>
                </tr>
              </thead>
              <tbody>
                {(f.voucher === "—" ? [f.voucher] : f.voucher.split(", ")).map((v) =>
                  journalLines.map((l, li) => (
                    <tr key={`${v}-${li}`} className="border-b last:border-0 hover:bg-elevated/60">
                      <Td mono>{li === 0 ? v : ""}</Td>
                      <Td>{li === 0 ? f.date : ""}</Td>
                      <Td>{l.ledger}</Td>
                      <Td right mono>
                        {l.dr ? inr(l.dr) : ""}
                      </Td>
                      <Td right mono>
                        {l.cr ? inr(l.cr) : ""}
                      </Td>
                      <Td>
                        <Link to="/app/import" className="flex items-center gap-1 text-[12px] text-teal hover:underline">
                          IB-0412 <ExternalLink className="size-3" />
                        </Link>
                      </Td>
                    </tr>
                  )),
                )}
              </tbody>
            </table>
            <div className="border-t px-4 py-2 text-[11px] text-muted-foreground">
              Canonical records from dataset ds:7fa2c19e…4b03. Line-level source refs are retained for every voucher.
            </div>
          </Card>

          )}

          {tab === "notes" && (
          <Card title="Notes & resolution" action={<span className="text-[12px] text-muted-foreground">{notes.length} notes · retained across reruns</span>}>
            <ul className="space-y-3">
              {notes.map((n, i) => (
                <li key={i} className="flex gap-3">
                  <Avatar initials={n.who.split(" ").map((x) => x[0]).slice(-2).join("")} size={7} />
                  <div className="flex-1">
                    <div className="flex items-center gap-2 text-[12px]">
                      <span className="font-semibold">{n.who}</span>
                      <span className="text-muted-foreground">{n.at}</span>
                    </div>
                    <p className="mt-0.5 text-[13px]">{n.text}</p>
                  </div>
                </li>
              ))}
            </ul>
            <div className="mt-4 flex items-start gap-2 rounded-md border bg-elevated p-2">
              <MessageSquare className="mt-2 size-4 text-muted-foreground" />
              <textarea value={note} onChange={(e) => setNote(e.target.value)} disabled={!canWrite} rows={2} placeholder="Add a note. Notes are part of the audit trail and appear in the final pack." className="flex-1 resize-none bg-transparent py-1.5 text-[13px] outline-none placeholder:text-muted-foreground" />
              <button onClick={() => void addNote()} disabled={!canWrite || saving} className="mt-1 flex items-center gap-1 rounded-md bg-teal px-2.5 py-1.5 text-[12px] font-semibold text-ink-900 disabled:opacity-60">
                <Send className="size-3.5" /> Post
              </button>
            </div>
          </Card>
          )}

          {tab === "evidence" && (
          <Card
            title="Evidence"
            action={
              <Link to="/app/evidence" className="text-[12px] text-teal hover:underline">
                Evidence room
              </Link>
            }
            pad={false}
          >
            <ul>
              {ev.map((e) => (
                <li key={e.id} className="flex items-start gap-2 border-b px-4 py-3 last:border-0">
                  <FileText className="mt-0.5 size-4 shrink-0 text-muted-foreground" />
                  <div className="min-w-0 flex-1">
                    <div className="truncate text-[12px] font-medium">{e.title}</div>
                    <div className="mono text-[11px] text-muted-foreground">
                      {e.id} · v{e.version} · {e.hash}
                    </div>
                  </div>
                  <Pill state={e.status} />
                </li>
              ))}
              {ev.length === 0 && <li className="px-4 py-4 text-[12px] text-muted-foreground">No evidence linked yet.</li>}
            </ul>
            <div className="flex gap-2 border-t p-3">
              <button className="flex flex-1 items-center justify-center gap-1.5 rounded-md border px-2 py-1.5 text-[12px] hover:bg-elevated">
                <Paperclip className="size-3.5" /> Request from client
              </button>
              <button className="flex flex-1 items-center justify-center gap-1.5 rounded-md border px-2 py-1.5 text-[12px] hover:bg-elevated">
                <Link2 className="size-3.5" /> Link existing
              </button>
            </div>
          </Card>

          )}

          {tab === "provenance" && (
          <Card title="Provenance">
            <dl className="space-y-2 text-[12px]">
              <Row k="Stable fingerprint" v={f.fingerprint} icon={<Fingerprint className="size-3.5" />} />
              <Row k="Dataset" v="ds:7fa2c19e…4b03" />
              <Row k="First seen" v="Run #5 · 19 Sep 2026" />
              <Row k="Last seen" v="Run #7 · 28 Sep 2026" />
              <Row k="Status retained on rerun" v="Yes (2×)" />
              <Row k="Workpaper" v="WP-12 · Findings summary" link="/app/workpapers" />
              <Row k="Reconciliation" v="—" />
            </dl>
          </Card>
          )}

        </div>

        <div className="space-y-4">
          <Card title="Assignment">
            <div className="flex items-center gap-3">
              <Avatar initials={(f.assignee ?? "—").split(" ").map((x) => x[0]).slice(-2).join("")} size={9} />
              <div>
                <div className="text-[13px] font-semibold">{f.assignee ?? "Unassigned"}</div>
                <div className="text-[12px] text-muted-foreground">{f.assignee ? "Assigned" : "Assign to start"}</div>
              </div>
            </div>
            <select disabled title="No member directory is available to reassign" className="mt-3 w-full rounded-md border bg-elevated px-2 py-1.5 text-[12px] disabled:opacity-60" defaultValue={f.assignee ?? ""}>
              <option value="">Reassign…</option>
              {users.slice(0, 3).map((u) => (
                <option key={u.name}>{u.name}</option>
              ))}
            </select>
          </Card>

        </div>
      </div>
    </Shell>
  );
}

function Row({ k, v, icon, link }: { k: string; v: string; icon?: React.ReactNode; link?: string }) {
  const val = (
    <span className={cn("mono flex items-center gap-1 text-foreground", link && "text-teal hover:underline")}>
      {icon}
      {v}
    </span>
  );
  return (
    <div className="flex items-center justify-between gap-3">
      <dt className="text-muted-foreground">{k}</dt>
      <dd>{link ? <Link to={link}>{val}</Link> : val}</dd>
    </div>
  );
}
