import { useEffect, useRef, useState } from "react";
import { Link, useParams } from "wouter";
import { Shell } from "../components/shell";
import { LoadingScreen } from "../components/LoadingScreen";
import { useSession } from "../components/session";
import { useToast } from "../components/toast";
import { useFindingsData } from "../components/use-findings";
import { usePeople } from "../components/use-people";
import { Avatar, Card, Empty, FlowRail, PageHeader, Pill, SeverityDot, StateFlow, Th, Td, SegTabs } from "../components/ui/bits";
import { inr } from "../lib/format";
import { getFinding, getMateriality, updateException, updateFinding } from "../audit-api";
import type { MaterialityAssessment } from "../types";
import { canWriteAudit } from "../permissions";
import { BASE_URL, formatSeverity, requestErrorMessage, ruleLabel } from "../utils";
import { allowedTransitions, appendNote, parseNotes, toFindingView, type FindingView } from "../lib/live/findings";
import { materialityBand, personName, scrutinyMateriality } from "../lib/live/planning";
import { initialsFromUser } from "../lib/live/session";
import { cn } from "@/lib/utils";
import { ArrowLeft, Check, FileText, Link2, MessageSquare, Paperclip, Send, ShieldAlert, UserPlus } from "lucide-react";

const labels = { ruleLabel, formatSeverity };
type Status = string;
const mainFlow: Status[] = ["open", "assigned", "investigating", "client_query", "resolved"];
const branches: Status[] = ["accepted_risk", "false_positive"];

export default function FindingDetailPage() {
  const params = useParams<{ id: string }>();
  const { authFetch, user, activeEngagement, activeEntity, loading: sessionLoading } = useSession();
  const { toast } = useToast();
  const { views: findings, loading, loaded, applyUpdate } = useFindingsData();
  const people = usePeople();
  const engagementRef = useRef<number | null>(activeEngagement?.id ?? null);
  engagementRef.current = activeEngagement?.id ?? null;
  const [note, setNote] = useState("");
  const [saving, setSaving] = useState(false);
  const [tab, setTab] = useState<"explain" | "journal" | "notes" | "evidence" | "provenance">("explain");
  const canWrite = canWriteAudit(user?.role ?? null);
  const row = findings.find((x) => x.id === params.id);
  const engagementId = activeEngagement?.id ?? null;
  // Load the finding by route id. It fills in what the list omits (explanation, action, journal refs) and, when the list
  // does not hold this finding (it is capped at the server's page size), supplies the finding itself.
  const [fetched, setFetched] = useState<{ id: string; view: FindingView | null } | null>(null);
  const wantFetch = engagementId !== null && (row ? row.source === "finding" : loaded);
  useEffect(() => {
    if (engagementId === null || !wantFetch) return;
    let live = true;
    getFinding(BASE_URL, authFetch, engagementId, Number(params.id))
      .then((res) => live && setFetched({ id: params.id, view: toFindingView(res, "finding", labels) }))
      .catch(() => live && setFetched({ id: params.id, view: null })); // the queue row's message is still shown
    return () => {
      live = false;
    };
  }, [authFetch, engagementId, wantFetch, params.id]);
  const [planned, setPlanned] = useState<{ engagementId: number; value: MaterialityAssessment | null } | null>(null);
  useEffect(() => {
    if (engagementId === null) return;
    let live = true;
    getMateriality(BASE_URL, authFetch, engagementId)
      .then((value) => live && setPlanned({ engagementId, value }))
      .catch(() => live && setPlanned({ engagementId, value: null })); // the client threshold stands in
    return () => {
      live = false;
    };
  }, [authFetch, engagementId]);
  const plannedMateriality = planned?.engagementId === engagementId ? planned.value : null;
  const got = fetched?.id === params.id ? fetched.view : null;
  const f = row ? (got ? { ...row, explanation: got.explanation, action: got.action, documents: got.documents, evidenceRequest: got.evidenceRequest, voucher: got.voucher } : row) : (got ?? undefined);
  const fetchPending = wantFetch && fetched?.id !== params.id;

  if (!activeEngagement || !f) {
    return (
      <Shell>
        <FlowRail active="findings" />
        <PageHeader eyebrow="Finding" title="Finding detail" />
        {sessionLoading || loading || (activeEngagement && !loaded) || fetchPending ? (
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
  const assignee = f.assigneeId ? personName(people, f.assigneeId) : null;
  const transitions = allowedTransitions(status, f.source);
  const notes = parseNotes(f.notes).map((text) => ({ who: "Auditor note", at: "", text }));
  // The API reports evidence links by file id only; no file metadata is attached to a finding.
  const ev = f.evidenceFileIds;
  const idx = findings.findIndex((x) => x.id === f.id);
  const prev = idx > 0 ? findings[idx - 1] : undefined;
  const nxt = idx >= 0 ? findings[idx + 1] : undefined; // a finding past the list's row cap has no neighbours here

  // Engagement findings go through PATCH /engagements/{id}/findings/{id}; rows outside that scope use the
  // legacy entity exception PATCH, exactly as the old ExceptionDrawer did.
  const save = async (apiStatus: string, notesText: string | null, done?: string) => {
    if (!canWrite || saving) return;
    setSaving(true);
    const engagementAtStart = activeEngagement.id;
    try {
      const id = Number(f.id);
      if (f.source === "finding") {
        const updated = await updateFinding(BASE_URL, authFetch, engagementAtStart, id, { status: apiStatus, auditor_notes: notesText });
        if (engagementRef.current === engagementAtStart) {
          applyUpdate(updated, "finding");
          setFetched({ id: String(id), view: toFindingView(updated, "finding", labels) }); // keeps a finding that is not in the list current
        }
      } else {
        if (!activeEntity) throw new Error("No entity selected.");
        const updated = await updateException(BASE_URL, authFetch, activeEntity.id, id, { status: apiStatus, auditor_notes: notesText });
        if (engagementRef.current === engagementAtStart) applyUpdate(updated, "exception");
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
      <LoadingScreen title={saving ? "Working…" : null} />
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
          {f.amount !== null && <div className="text-[11px] text-muted-foreground">{materialityBand(f.amount, plannedMateriality, activeEntity?.materiality_threshold)}</div>}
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
                <Check className="size-4" /> Closed · status is kept when checks are re-run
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

      <div className="grid gap-4 @5xl:grid-cols-[1fr_320px]">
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
              {f.documents.length > 0 && (
                <div className="mt-3">
                  <div className="flex items-center gap-2">
                    <div className="caps text-teal">Requested from the client</div>
                    {f.evidenceRequest && <Pill state={f.evidenceRequest.status} />}
                  </div>
                  <ul className="mt-1 list-disc pl-5 text-[13px]">
                    {f.documents.map((doc) => (
                      <li key={doc}>{doc}</li>
                    ))}
                  </ul>
                  {f.evidenceRequest && (
                    <Link to="/app/evidence" className="mt-2 inline-block text-[12px] text-teal hover:underline">
                      Open the request in the evidence room
                    </Link>
                  )}
                </div>
              )}
            </div>
            <div className="mt-3 grid gap-2 text-[12px] text-muted-foreground @sm:grid-cols-3">
              <div>
                <div className="caps">Rule logic</div>
                <div className="mt-0.5 text-foreground">—</div>
              </div>
              <div>
                <div className="caps">Thresholds applied</div>
                <div className="mt-0.5 text-foreground">{scrutinyMateriality(plannedMateriality, activeEntity?.materiality_threshold) ?? "—"}</div>
              </div>
              <div>
                <div className="caps">Pack version</div>
                <div className="mono mt-0.5 text-foreground">—</div>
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
                {(f.voucher === "—" ? [] : f.voucher.split(", ")).map((v) => (
                  <tr key={v} className="border-b last:border-0 hover:bg-elevated/60">
                    <Td mono>{v}</Td>
                    <Td>{f.date}</Td>
                    <Td>—</Td>
                    <Td right mono>
                      —
                    </Td>
                    <Td right mono>
                      —
                    </Td>
                    <Td>—</Td>
                  </tr>
                ))}
              </tbody>
            </table>
            <div className="border-t px-4 py-2 text-[11px] text-muted-foreground">
              Line detail not available from API. Only the linked journal entry references are shown.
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
              {ev.map((id) => (
                <li key={id} className="flex items-start gap-2 border-b px-4 py-3 last:border-0">
                  <FileText className="mt-0.5 size-4 shrink-0 text-muted-foreground" />
                  <div className="min-w-0 flex-1">
                    <div className="truncate text-[12px] font-medium">Evidence file #{id}</div>
                    <div className="mono text-[11px] text-muted-foreground">Details in the evidence room</div>
                  </div>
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
              <Row k="Dataset" v="—" />
              <Row k="First seen" v="—" />
              <Row k="Last seen" v="—" />
              <Row k="Status retained on rerun" v="—" />
              <Row k="Workpaper" v="—" />
              <Row k="Reconciliation" v="—" />
            </dl>
          </Card>
          )}

        </div>

        <div className="space-y-4">
          <Card title="Assignment">
            <div className="flex items-center gap-3">
              <Avatar initials={initialsFromUser(assignee ?? "—")} size={9} />
              <div>
                <div className="text-[13px] font-semibold">{assignee ?? "Unassigned"}</div>
                <div className="text-[12px] text-muted-foreground">{assignee ? "Assigned" : "Assign to start"}</div>
              </div>
            </div>
            <select disabled title="Findings cannot be reassigned here yet" className="mt-3 w-full rounded-md border bg-elevated px-2 py-1.5 text-[12px] disabled:opacity-60">
              <option value="">Reassign…</option>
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
