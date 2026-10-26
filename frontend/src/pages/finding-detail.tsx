import { useState } from "react";
import { Link, useParams } from "wouter";
import { Shell } from "../components/shell";
import { Avatar, Card, Chip, FlowRail, Pill, SeverityDot, StateFlow, Th, Td } from "../components/ui/bits";
import { evidence, findings, inr, journalLines, users } from "../lib/mock";
import { cn } from "@/lib/utils";
import { SegTabs } from "../components/module";
import { ArrowLeft, Check, ExternalLink, FileText, Fingerprint, Link2, MessageSquare, Paperclip, Send, ShieldAlert, UserPlus } from "lucide-react";

type Status = (typeof findings)[number]["status"];
const mainFlow: Status[] = ["open", "assigned", "investigating", "client_query", "resolved"];
const branches: Status[] = ["accepted_risk", "false_positive"];

const next: Record<Status, { to: Status; label: string; role?: string }[]> = {
  open: [{ to: "assigned", label: "Assign" }],
  assigned: [{ to: "investigating", label: "Start investigating" }],
  investigating: [
    { to: "client_query", label: "Raise client query" },
    { to: "resolved", label: "Mark resolved" },
    { to: "accepted_risk", label: "Accept risk", role: "Partner" },
    { to: "false_positive", label: "False positive", role: "Manager+" },
  ],
  client_query: [
    { to: "investigating", label: "Back to investigating" },
    { to: "resolved", label: "Mark resolved" },
  ],
  resolved: [],
  accepted_risk: [],
  false_positive: [],
};

export default function FindingDetailPage() {
  const params = useParams<{ id: string }>();
  const f = findings.find((x) => x.id === params.id) ?? findings[0];
  const [status, setStatus] = useState<Status>(f.status);
  const [note, setNote] = useState("");
  const [tab, setTab] = useState<"explain" | "journal" | "notes" | "evidence" | "provenance">("explain");
  const [notes, setNotes] = useState([
    { who: "Aditya Nayak", at: "25 Sep, 14:20", text: "Both UTRs visible in HDFC statement (IB-0410). Requested bank advices from client for each." },
    { who: "Priya Nair", at: "25 Sep, 17:02", text: "If confirmed duplicate, this goes to WP-12 as a reportable item and we assess recovery post year-end." },
    { who: "Sunil Arvind", at: "26 Sep, 18:41", text: "Uploaded advice for 1187. Second advice being sourced from the bank branch." },
  ]);
  const ev = evidence.filter((e) => e.linked === f.id);
  const idx = findings.findIndex((x) => x.id === f.id);
  const prev = findings[idx - 1];
  const nxt = findings[idx + 1];

  const addNote = () => {
    if (!note.trim()) return;
    setNotes((n) => [...n, { who: "Priya Nair", at: "28 Sep, now", text: note.trim() }]);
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
              ← {prev.id}
            </Link>
          )}
          {nxt && (
            <Link to={`/app/findings/${nxt.id}`} className="rounded-md border px-2 py-1 hover:bg-elevated">
              {nxt.id} →
            </Link>
          )}
        </div>
      </div>

      <div className="mb-5 flex flex-wrap items-start justify-between gap-4">
        <div>
          <div className="mb-1 flex items-center gap-2">
            <span className="mono text-[12px] text-muted-foreground">{f.id}</span>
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
          <div className="mono text-2xl font-semibold">{inr(f.amount)}</div>
          <div className="text-[11px] text-muted-foreground">{f.amount >= 1250000 ? "Above materiality" : f.amount >= 937500 ? "Above performance materiality" : "Above trivial threshold"}</div>
        </div>
      </div>

      <Card className="mb-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <div className="caps mb-1.5">Status workflow</div>
            <StateFlow states={mainFlow} current={status} branches={branches} />
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {next[status].length === 0 && (
              <span className="flex items-center gap-1.5 text-[12px] text-success">
                <Check className="size-4" /> Terminal state · fingerprint keeps it on rerun
              </span>
            )}
            {next[status].map((n) => (
              <button
                key={n.to}
                onClick={() => setStatus(n.to)}
                className={cn(
                  "flex items-center gap-1.5 rounded-md border px-3 py-1.5 text-[12px] font-medium hover:bg-elevated",
                  n.to === "resolved" && "border-success/40 text-success",
                  n.to === "accepted_risk" && "border-low/40",
                  n.to === "assigned" && "bg-teal text-ink-900 border-teal hover:bg-teal/90",
                )}
                title={n.role ? `Requires ${n.role}` : undefined}
              >
                {n.to === "assigned" && <UserPlus className="size-3.5" />}
                {n.to === "accepted_risk" && <ShieldAlert className="size-3.5" />}
                {n.label}
                {n.role && <span className="ml-1 rounded bg-elevated px-1 text-[10px] text-muted-foreground">{n.role}</span>}
              </button>
            ))}
            {status !== f.status && (
              <button onClick={() => setStatus(f.status)} className="text-[12px] text-muted-foreground underline-offset-2 hover:underline">
                reset demo
              </button>
            )}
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
                <div className="mt-0.5 text-foreground">Materiality {inr(1250000)} · trivial {inr(62500)}</div>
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
                {(f.id === "F-0031" ? ["PMT/2025-26/1187", "PMT/2025-26/1191"] : [f.voucher.split(",")[0]]).map((v, vi) =>
                  journalLines.map((l, li) => (
                    <tr key={`${v}-${li}`} className="border-b last:border-0 hover:bg-elevated/60">
                      <Td mono>{li === 0 ? v : ""}</Td>
                      <Td>{li === 0 ? (vi === 0 ? "14 Nov 2025" : "17 Nov 2025") : ""}</Td>
                      <Td>{l.ledger}</Td>
                      <Td right mono>
                        {l.dr ? inr(f.id === "F-0031" ? l.dr : f.amount) : ""}
                      </Td>
                      <Td right mono>
                        {l.cr ? inr(f.id === "F-0031" ? l.cr : f.amount) : ""}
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
              <textarea value={note} onChange={(e) => setNote(e.target.value)} rows={2} placeholder="Add a note. Notes are part of the audit trail and appear in the final pack." className="flex-1 resize-none bg-transparent py-1.5 text-[13px] outline-none placeholder:text-muted-foreground" />
              <button onClick={addNote} className="mt-1 flex items-center gap-1 rounded-md bg-teal px-2.5 py-1.5 text-[12px] font-semibold text-ink-900">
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
              <Row k="Reconciliation" v={f.id === "F-0031" ? "RC-01 · exception row" : "—"} link={f.id === "F-0031" ? "/app/reconciliations/RC-01" : undefined} />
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
                <div className="text-[12px] text-muted-foreground">{users.find((u) => u.name === f.assignee)?.role ?? "Assign to start"}</div>
              </div>
            </div>
            <select className="mt-3 w-full rounded-md border bg-elevated px-2 py-1.5 text-[12px]" defaultValue={f.assignee ?? ""}>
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
