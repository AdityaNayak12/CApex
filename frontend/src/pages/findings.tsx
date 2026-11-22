import { useEffect, useMemo, useState } from "react";
import { Link } from "wouter";
import { Shell } from "../components/shell";
import { useSession } from "../components/session";
import { useToast } from "../components/toast";
import { exportCorrectionRequest } from "../audit-api";
import { saveBlob } from "../lib/download";
import { BASE_URL, requestErrorMessage } from "../utils";
import { useFindingsPage } from "../components/use-findings-page";
import { Avatar, Card, Chip, Empty, FlowRail, PageHeader, Pill, SeverityDot, Stat, Th, Td } from "../components/ui/bits";
import { inr } from "../lib/format";
import { summaryFromCounts } from "../lib/live/findings";
import { cn } from "@/lib/utils";
import { ArrowRight, Download, Filter, Search } from "lucide-react";

const severities = ["All", "Critical", "High", "Medium", "Low"];
const statuses = ["All", "open", "assigned", "investigating", "client_query", "resolved", "accepted_risk", "false_positive"];
const packs = ["All", "Core", "Compliance", "Manufacturing", "Forensic"];
// Rows per page; the server filters, sorts and pages, so the browser only ever holds one page.
const PAGE_ROWS = 100;

export default function FindingsPage() {
  const { activeEngagement, authFetch, loading: sessionLoading } = useSession();
  const { toast } = useToast();
  const [sev, setSev] = useState("All");
  const [st, setSt] = useState("All");
  const [pack, setPack] = useState("All");
  const [qDraft, setQDraft] = useState("");
  const [q, setQ] = useState("");
  const [sel, setSel] = useState<string[]>([]);
  const [page, setPage] = useState(0);
  const { rows, total, summary: serverSummary, loading, loaded } = useFindingsPage({ sev, st, pack, q }, page, PAGE_ROWS);

  // Query the server only after typing pauses, so each keystroke does not fire a request.
  useEffect(() => {
    const t = setTimeout(() => setQ(qDraft), 200);
    return () => clearTimeout(t);
  }, [qDraft]);

  useEffect(() => setPage(0), [sev, st, pack, q]);

  const summary = useMemo(() => summaryFromCounts(serverSummary?.by_status ?? {}), [serverSummary]);
  const { open, closed } = summary;

  // Selected findings if any, otherwise every unresolved one.
  const exportCorrections = async () => {
    if (!activeEngagement) return;
    try {
      saveBlob(await exportCorrectionRequest(BASE_URL, authFetch, activeEngagement.id, sel.map(Number)), `corrections-engagement-${activeEngagement.id}.xlsx`);
    } catch (err) {
      toast("Could not export corrections", requestErrorMessage(err), "info");
    }
  };

  const toggle = (id: string) => setSel((s) => (s.includes(id) ? s.filter((x) => x !== id) : [...s, id]));

  if (!activeEngagement) {
    return (
      <Shell>
        <FlowRail active="findings" />
        <PageHeader title="Findings queue" />
        {sessionLoading ? (
          <div className="text-sm text-muted-foreground">Loading engagement…</div>
        ) : (
          <>
            <Empty text="No engagement yet. Create one in Setup to see findings." />
            <Link to="/setup" className="mt-3 inline-block text-[12px] text-teal hover:underline">
              Go to setup →
            </Link>
          </>
        )}
      </Shell>
    );
  }

  return (
    <Shell>
      <FlowRail active="findings" />
      <PageHeader
        title="Findings queue"
        desc="Every finding carries its rule ID, severity, explanation, suggested action and a place for notes. Reruns keep statuses and notes; nothing here is AI-generated."
        actions={
          <>
            <button onClick={exportCorrections} className="flex items-center gap-1.5 rounded-md border px-3 py-2 text-sm hover:bg-elevated" title={sel.length ? "Selected findings only" : "Every unresolved finding"}>
              <Download className="size-4" /> Client correction list
            </button>
            <Link to="/app/evidence" className="flex items-center gap-1.5 rounded-md bg-teal px-3 py-2 text-sm font-semibold text-ink-900 hover:bg-teal/90">
              Evidence room <ArrowRight className="size-4" />
            </Link>
          </>
        }
      />
      <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-4">
        <Stat label="Open findings" value={serverSummary ? open : "—"} tone="critical" sub={`${closed} closed (resolved / accepted / false positive)`} />
        <Stat label="Open exposure" value="—" sub="Sum of amounts on unresolved findings" />
        <Stat label="Awaiting client" value={serverSummary ? summary.awaitingClient : "—"} tone="high" sub="client_query state" />
        <Stat label="Unassigned" value={serverSummary ? summary.unassigned : "—"} sub="Assign to a preparer to start" />
      </div>

      <Card className="mt-4" pad={false}>
        <div className="flex flex-wrap items-center gap-2 border-b px-4 py-3">
          <div className="flex items-center gap-2 rounded-md border bg-elevated px-2 py-1.5 text-sm">
            <Search className="size-4 text-muted-foreground" />
            <input value={qDraft} onChange={(e) => setQDraft(e.target.value)} placeholder="Search id, rule, account…" className="w-48 bg-transparent text-[13px] outline-none placeholder:text-muted-foreground" />
          </div>
          <Filter className="ml-2 size-4 text-muted-foreground" />
          <Seg value={sev} set={setSev} opts={severities} />
          <Seg value={pack} set={setPack} opts={packs} />
          <select value={st} onChange={(e) => setSt(e.target.value)} className="rounded-md border bg-elevated px-2 py-1.5 text-[12px]">
            {statuses.map((s) => (
              <option key={s} value={s}>
                {s === "All" ? "All statuses" : s.replace(/_/g, " ")}
              </option>
            ))}
          </select>
          <span className="ml-auto text-[12px] text-muted-foreground">
            {total === 0 ? 0 : page * PAGE_ROWS + 1}–{page * PAGE_ROWS + rows.length} of {total}
          </span>
        </div>

        {sel.length > 0 && (
          <div className="flex items-center gap-3 border-b bg-teal/10 px-4 py-2 text-[12px]">
            <span className="font-semibold text-teal">{sel.length} selected</span>
            <select disabled title="Not available from API" className="rounded-md border bg-card px-2 py-1 disabled:opacity-50">
              <option>Assign to…</option>
            </select>
            <button disabled title="Not available from API" className="rounded-md border bg-card px-2 py-1 hover:bg-elevated disabled:opacity-50">
              Request evidence
            </button>
            <button disabled title="Not available from API" className="rounded-md border bg-card px-2 py-1 hover:bg-elevated disabled:opacity-50">
              Add to workpaper
            </button>
            <button onClick={() => setSel([])} className="ml-auto text-muted-foreground hover:text-foreground">
              Clear
            </button>
          </div>
        )}

        <div className="overflow-x-auto">
          <table className="w-full">
            <thead>
              <tr className="border-b">
                <Th className="w-8" />
                <Th>Finding</Th>
                <Th>Rule</Th>
                <Th>Severity</Th>
                <Th right>Amount</Th>
                <Th>Account / voucher</Th>
                <Th>Status</Th>
                <Th>Assignee</Th>
                <Th />
              </tr>
            </thead>
            <tbody>
              {rows.length === 0 && (
                <tr>
                  <td colSpan={9} className="p-4">
                    {loading || !loaded ? <div className="text-sm text-muted-foreground">Loading findings…</div> : <Empty text={serverSummary?.total === 0 ? "No findings for this engagement. Run scrutiny to generate them." : "No findings match these filters."} />}
                  </td>
                </tr>
              )}
              {rows.map((f) => (
                <tr key={f.id} className={cn("border-b transition-colors last:border-0 hover:bg-elevated/60", sel.includes(f.id) && "bg-teal/5")}>
                  <Td>
                    <input type="checkbox" checked={sel.includes(f.id)} onChange={() => toggle(f.id)} className="accent-teal" />
                  </Td>
                  <Td>
                    <Link to={`/app/findings/${f.id}`} className="block hover:text-teal">
                      <div className="font-medium">{f.title}</div>
                      <div className="mono text-[11px] text-muted-foreground">
                        {f.code} · {f.date}
                      </div>
                    </Link>
                  </Td>
                  <Td>
                    <Chip>{f.rule}</Chip>
                    <div className="mt-0.5 text-[11px] text-muted-foreground">{f.pack}</div>
                  </Td>
                  <Td>
                    <span className="flex items-center gap-1.5 text-[12px] font-semibold">
                      <SeverityDot s={f.severity} /> {f.severity}
                    </span>
                  </Td>
                  <Td right mono>
                    {f.amount === null ? "—" : inr(f.amount)}
                  </Td>
                  <Td>
                    <div className="max-w-[220px] truncate text-[12px]">{f.account}</div>
                    <div className="mono max-w-[220px] truncate text-[11px] text-muted-foreground">{f.voucher}</div>
                  </Td>
                  <Td>
                    <Pill state={f.status} />
                  </Td>
                  <Td>
                    {f.assignee ? (
                      <span className="flex items-center gap-1.5 text-[12px]">
                        <Avatar initials={f.assignee.split(" ").map((x) => x[0]).slice(-2).join("")} size={5} /> {f.assignee.split(" ")[0]}
                      </span>
                    ) : (
                      <span className="text-[12px] text-muted-foreground">—</span>
                    )}
                  </Td>
                  <Td>
                    <Link to={`/app/findings/${f.id}`} className="text-muted-foreground hover:text-teal">
                      <ArrowRight className="size-4" />
                    </Link>
                  </Td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {total > PAGE_ROWS && (
          <div className="flex items-center justify-center gap-3 border-t px-4 py-3 text-[12px]">
            <button disabled={page === 0 || loading} onClick={() => setPage((n) => n - 1)} className="rounded-md border px-3 py-1.5 hover:bg-elevated disabled:opacity-50">
              Previous
            </button>
            <span className="text-muted-foreground">
              Page {page + 1} of {Math.ceil(total / PAGE_ROWS)}
            </span>
            <button disabled={(page + 1) * PAGE_ROWS >= total || loading} onClick={() => setPage((n) => n + 1)} className="rounded-md border px-3 py-1.5 hover:bg-elevated disabled:opacity-50">
              Next
            </button>
          </div>
        )}
      </Card>
    </Shell>
  );
}

function Seg({ value, set, opts }: { value: string; set: (v: string) => void; opts: string[] }) {
  return (
    <div className="flex rounded-md border bg-elevated p-0.5">
      {opts.map((o) => (
        <button key={o} onClick={() => set(o)} className={cn("rounded px-2 py-1 text-[12px] transition-colors", value === o ? "bg-card font-semibold shadow-sm" : "text-muted-foreground hover:text-foreground")}>
          {o}
        </button>
      ))}
    </div>
  );
}
