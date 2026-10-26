import { useState } from "react";
import { SegTabs } from "../components/module";
import { Link, useParams } from "wouter";
import { Shell } from "../components/shell";
import { Card, Chip, FlowRail, PageHeader, Pill, Progress, StateFlow, Stat, Th, Td } from "../components/ui/bits";
import { inr, reconExceptions, recons } from "../lib/mock";
import { cn } from "@/lib/utils";
import { ArrowLeft, ArrowRight, Check, Download, FileUp, GitCompareArrows, Settings2, Upload } from "lucide-react";

const groups = [
  { label: "GST", ids: ["RC-01", "RC-02", "RC-03"] },
  { label: "TDS & statutory", ids: ["RC-04", "RC-05", "RC-06", "RC-07"] },
  { label: "Bank", ids: ["RC-08", "RC-09"] },
];

export default function ReconciliationsPage() {
  const totalEx = recons.reduce((a, r) => a + r.exceptions, 0);
  const approved = recons.filter((r) => r.status === "approved").length;
  return (
    <Shell>
      <FlowRail active="analytics" />
      <PageHeader
        eyebrow="Step 8 of the flow"
        title="Reconciliations"
        desc="File-based only. Upload GSTR-2B / 2A / 1 / 3B exports, Form 26Q, challans and bank statements; CAPEX matches them against canonical journal records with configurable tolerances. No live GST or bank connection."
        actions={
          <button className="flex items-center gap-1.5 rounded-md bg-teal px-3 py-2 text-sm font-semibold text-ink-900 hover:bg-teal/90">
            <Upload className="size-4" /> Upload recon input
          </button>
        }
      />
      <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-4">
        <Stat label="Reconciliations" value={recons.length} sub={`${approved} approved by partner`} />
        <Stat label="Open exceptions" value={totalEx} tone="high" sub="Across all recons" />
        <Stat label="Match rate" value="97.8%" tone="success" sub="Weighted by line count" />
        <Stat label="Tolerance" value="±₹10" sub="Tax value · configurable per recon" />
      </div>

      <div className="mt-4 space-y-4">
        {groups.map((g) => (
          <Card key={g.label} title={g.label} pad={false}>
            <table className="w-full">
              <thead>
                <tr className="border-b">
                  <Th>Reconciliation</Th>
                  <Th right>Books</Th>
                  <Th right>Source</Th>
                  <Th right>Matched</Th>
                  <Th right>Exceptions</Th>
                  <Th className="w-40">Progress</Th>
                  <Th>Status</Th>
                  <Th>Input</Th>
                  <Th />
                </tr>
              </thead>
              <tbody>
                {g.ids.map((id) => {
                  const r = recons.find((x) => x.id === id)!;
                  const pct = r.books ? Math.round((r.matched / Math.max(r.books, r.source)) * 100) : 0;
                  return (
                    <tr key={r.id} className="border-b last:border-0 hover:bg-elevated/60">
                      <Td>
                        <Link to={`/app/reconciliations/${r.id}`} className="font-medium hover:text-teal">
                          {r.name}
                        </Link>
                        <div className="mono text-[11px] text-muted-foreground">{r.id}</div>
                      </Td>
                      <Td right mono>
                        {r.books || "—"}
                      </Td>
                      <Td right mono>
                        {r.source || "—"}
                      </Td>
                      <Td right mono>
                        {r.matched || "—"}
                      </Td>
                      <Td right mono className={r.exceptions ? "text-high font-semibold" : ""}>
                        {r.exceptions}
                      </Td>
                      <Td>
                        <Progress value={pct} tone={pct === 100 ? "success" : pct > 0 ? "teal" : "teal"} />
                      </Td>
                      <Td>
                        <Pill state={r.status} />
                      </Td>
                      <Td>
                        {r.input === "—" ? (
                          <button className="flex items-center gap-1 text-[12px] text-teal hover:underline">
                            <FileUp className="size-3.5" /> Upload
                          </button>
                        ) : (
                          <Chip>{r.input}</Chip>
                        )}
                      </Td>
                      <Td>
                        <Link to={`/app/reconciliations/${r.id}`} className="text-muted-foreground hover:text-teal">
                          <ArrowRight className="size-4" />
                        </Link>
                      </Td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </Card>
        ))}
      </div>
    </Shell>
  );
}

export function ReconDetailPage() {
  const params = useParams<{ id: string }>();
  const r = recons.find((x) => x.id === params.id) ?? recons[0];
  const [status, setStatus] = useState(r.status);
  const [resolved, setResolved] = useState<number[]>([]);
  const [tol, setTol] = useState(10);
  const [side, setSide] = useState<"reasons" | "inputs">("reasons");

  const nextState = status === "exceptions" ? "reviewed" : status === "matched" ? "reviewed" : status === "reviewed" ? "approved" : null;

  return (
    <Shell>
      <FlowRail active="analytics" />
      <Link to="/app/reconciliations" className="mb-3 flex items-center gap-1 text-[12px] text-muted-foreground hover:text-teal">
        <ArrowLeft className="size-3.5" /> Reconciliations
      </Link>
      <PageHeader
        eyebrow={`${r.id} · input ${r.input}`}
        title={r.name}
        desc="Books side comes from canonical journal records; source side from the uploaded statutory file. Matching keys: GSTIN + invoice number, then amount within tolerance."
        actions={
          <>
            <button className="flex items-center gap-1.5 rounded-md border px-3 py-2 text-sm hover:bg-elevated">
              <Download className="size-4" /> Export XLSX
            </button>
            {nextState && (
              <button
                onClick={() => setStatus(nextState)}
                className={cn("flex items-center gap-1.5 rounded-md px-3 py-2 text-sm font-semibold", nextState === "approved" ? "bg-success text-ink-900" : "bg-teal text-ink-900 hover:bg-teal/90")}
              >
                <Check className="size-4" /> {nextState === "approved" ? "Partner approve" : "Mark reviewed"}
              </button>
            )}
          </>
        }
      />

      <Card className="mb-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <StateFlow states={["not_started", "imported", "matched", "exceptions", "reviewed", "approved"]} current={status} />
          <div className="flex items-center gap-2 text-[12px]">
            <Settings2 className="size-4 text-muted-foreground" />
            <span className="text-muted-foreground">Tolerance</span>
            <input type="range" min={0} max={100} step={10} value={tol} onChange={(e) => setTol(+e.target.value)} className="accent-teal" />
            <Chip>±₹{tol}</Chip>
            <button className="rounded-md border px-2 py-1 hover:bg-elevated">Re-match</button>
          </div>
        </div>
      </Card>

      <div className="grid gap-4 md:grid-cols-4">
        <Stat label="Books lines" value={r.books} sub="Canonical purchase register" />
        <Stat label="Source lines" value={r.source} sub={`From ${r.input}`} />
        <Stat label="Matched" value={r.matched} tone="success" sub={`${Math.round((r.matched / Math.max(r.books, r.source, 1)) * 100)}% of lines`} />
        <Stat label="Exceptions" value={r.exceptions - resolved.length} tone="high" sub={`${resolved.length} explained this session`} />
      </div>

      <div className="mt-4 grid gap-4 xl:grid-cols-[1fr_320px]">
        <Card title="Exceptions" action={<span className="text-[12px] text-muted-foreground">Showing {reconExceptions.length} of {r.exceptions}</span>} pad={false}>
          <table className="w-full">
            <thead>
              <tr className="border-b">
                <Th>Reference</Th>
                <Th>Month</Th>
                <Th right>Books</Th>
                <Th right>Source</Th>
                <Th right>Δ</Th>
                <Th>Reason</Th>
                <Th>Action</Th>
              </tr>
            </thead>
            <tbody>
              {reconExceptions.map((e, i) => {
                const done = resolved.includes(i);
                const d = e.books - e.source;
                return (
                  <tr key={i} className={cn("border-b last:border-0 hover:bg-elevated/60", done && "opacity-50")}>
                    <Td mono>{e.ref}</Td>
                    <Td className="whitespace-nowrap">{e.month}</Td>
                    <Td right mono>
                      {e.books ? inr(e.books) : "—"}
                    </Td>
                    <Td right mono>
                      {e.source ? inr(e.source) : "—"}
                    </Td>
                    <Td right mono className={d ? (Math.abs(d) <= tol ? "text-success" : "text-high") : "text-muted-foreground"}>
                      {d ? inr(d) : "0"}
                    </Td>
                    <Td>
                      {e.reason.includes("F-0031") ? (
                        <Link to="/app/findings/F-0031" className="text-teal hover:underline">
                          {e.reason}
                        </Link>
                      ) : (
                        e.reason
                      )}
                    </Td>
                    <Td>
                      {done ? (
                        <Pill state="resolved">explained</Pill>
                      ) : (
                        <div className="flex gap-1">
                          <button onClick={() => setResolved((s) => [...s, i])} className="rounded-md border px-2 py-0.5 text-[11px] hover:bg-elevated">
                            Explain
                          </button>
                          <button className="whitespace-nowrap rounded-md border px-2 py-0.5 text-[11px] hover:bg-elevated">Ask client</button>
                        </div>
                      )}
                    </Td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </Card>

        <Card
          title={side === "reasons" ? "Exception reasons" : "Inputs"}
          action={<SegTabs tabs={[{ key: "reasons", label: "Reasons" }, { key: "inputs", label: "Inputs" }]} cur={side} set={setSide} />}
        >
          {side === "reasons" && (
            <div>
            {[
              ["In books, not in 2B", 38],
              ["In 2B, not in books", 17],
              ["GSTIN mismatch", 9],
              ["Tax value difference", 5],
              ["Period / date", 2],
            ].map(([k, v]) => (
              <div key={k} className="mb-2">
                <div className="flex justify-between text-[12px]">
                  <span>{k}</span>
                  <span className="mono text-muted-foreground">{v}</span>
                </div>
                <Progress value={(Number(v) / 71) * 100} tone="high" className="mt-1" />
              </div>
            ))}
            </div>
          )}
          {side === "inputs" && (
            <div>
            <ul className="space-y-2 text-[12px]">
              <li className="flex items-center justify-between">
                <span>Books · canonical</span>
                <Chip>ds:7fa2c19e…4b03</Chip>
              </li>
              <li className="flex items-center justify-between">
                <span>Source · {r.name.split(" ")[0]}</span>
                <Chip>{r.input}</Chip>
              </li>
              <li className="flex items-center justify-between">
                <span>Workpaper</span>
                <Link to="/app/workpapers" className="text-teal hover:underline">
                  WP-14
                </Link>
              </li>
            </ul>
            <div className="mt-3 flex items-center gap-2 rounded-md border border-dashed p-2 text-[11px] text-muted-foreground">
              <GitCompareArrows className="size-4" /> Re-uploading a source file creates a new input batch; the recon reruns and keeps explanations by reference key.
            </div>
            </div>
          )}
        </Card>
      </div>
    </Shell>
  );
}
