import { Link } from "wouter";
import { Shell } from "../components/shell";
import { Card, Chip, FlowRail, PageHeader, Pill, Td, Th } from "../components/ui/bits";
import { importBatches, readinessChecks } from "../lib/mock";
import { cn } from "@/lib/utils";
import { AlertTriangle, ArrowRight, CheckCircle2, Lock } from "lucide-react";

const canonical = [
  { model: "ImportBatch", count: 5, desc: "Source, SHA-256, parser version, coverage, status, validation report" },
  { model: "JournalEntry", count: 18432, desc: "One accounting document (voucher)" },
  { model: "JournalLine", count: 41207, desc: "Individual Dr / Cr line" },
  { model: "LedgerAccount", count: 412, desc: "Code, name, group, normal balance" },
  { model: "BalanceCheckpoint", count: 824, desc: "Account-level opening and closing balance" },
  { model: "TrialBalanceSnapshot", count: 13, desc: "Effective period balances used by scrutiny (12 monthly + 1 annual)" },
];

const months = ["Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec", "Jan", "Feb", "Mar"];

export default function DatasetPage() {
  const warn = readinessChecks.filter((c) => c.state === "warn").length;
  return (
    <Shell>
      <FlowRail active="readiness" />
      <PageHeader
        eyebrow="Steps 3 → 4 of the flow"
        title="Dataset readiness & lineage"
        desc="Scrutiny is blocked unless the dataset is READY or READY_WITH_WARNINGS. Every check is deterministic and re-evaluated on each import."
        actions={
          <Link to="/app/scrutiny" className="flex items-center gap-1.5 rounded-md bg-teal px-3 py-2 text-sm font-semibold text-ink-900 hover:bg-teal/90">
            Run scrutiny <ArrowRight className="size-4" />
          </Link>
        }
      />

      <div className="grid gap-4 xl:grid-cols-[1fr_360px]">
        <div className="space-y-4">
          <div className="card rise flex flex-wrap items-center gap-5 p-5">
            <div>
              <div className="caps">Dataset status</div>
              <div className="mt-1.5">
                <Pill state="READY_WITH_WARNINGS" className="px-3 py-1 text-[13px]" />
              </div>
            </div>
            <div className="h-10 w-px bg-border" />
            <div>
              <div className="caps">Checks</div>
              <div className="mono mt-1 text-lg font-semibold">
                <span className="text-success">{readinessChecks.length - warn} pass</span> · <span className="text-high">{warn} warn</span> · <span className="text-muted-foreground">0 fail</span>
              </div>
            </div>
            <div className="h-10 w-px bg-border" />
            <div>
              <div className="caps">Effective source family</div>
              <div className="mt-1 flex items-center gap-2">
                <Chip>TALLY</Chip>
                <span className="text-[12px] text-muted-foreground">+ BASELINE · RECON_INPUT</span>
              </div>
            </div>
            <div className="h-10 w-px bg-border" />
            <div>
              <div className="caps">Dataset fingerprint</div>
              <div className="mono mt-1 text-[12px]">ds:7fa2c19e…4b03 · v7</div>
            </div>
            <div className="ml-auto flex items-center gap-2 rounded-md border border-success/30 bg-success/10 px-3 py-2 text-[12px] text-success">
              <CheckCircle2 className="size-4" /> Scrutiny unblocked
            </div>
          </div>

          <Card title="Readiness checks" pad={false}>
            <ul>
              {readinessChecks.map((c) => (
                <li key={c.id} className="flex items-start gap-3 border-b px-4 py-3 last:border-0">
                  {c.state === "pass" ? <CheckCircle2 className="mt-0.5 size-4 shrink-0 text-success" /> : <AlertTriangle className="mt-0.5 size-4 shrink-0 text-high" />}
                  <div className="flex-1">
                    <div className="flex items-center gap-2 text-[13px] font-semibold">
                      {c.label} <Chip>{c.id}</Chip>
                    </div>
                    <div className="mt-0.5 text-[12px] text-muted-foreground">{c.detail}</div>
                  </div>
                  <Pill state={c.state} />
                </li>
              ))}
            </ul>
          </Card>

          <Card title="Coverage · FY 2025-26">
            <div className="grid grid-cols-12 gap-1">
              {months.map((m, i) => (
                <div key={m} className="text-center">
                  <div className={cn("h-8 rounded-md", i < 3 ? "bg-high/60" : "bg-success/60")} title={i < 3 ? "TALLY + superseded GL_XLSX" : "TALLY"} />
                  <div className="mono mt-1 text-[10px] text-muted-foreground">{m}</div>
                </div>
              ))}
            </div>
            <div className="mt-3 flex gap-4 text-[11px] text-muted-foreground">
              <span className="flex items-center gap-1.5">
                <span className="size-2.5 rounded-sm bg-success/60" /> Covered by TALLY
              </span>
              <span className="flex items-center gap-1.5">
                <span className="size-2.5 rounded-sm bg-high/60" /> Overlap with superseded GL_XLSX (IB-0402)
              </span>
              <span className="flex items-center gap-1.5">
                <span className="size-2.5 rounded-sm bg-muted" /> Gap
              </span>
            </div>
          </Card>

          <Card title="Canonical model" pad={false}>
            <table className="w-full">
              <thead>
                <tr className="border-b">
                  <Th>Model</Th>
                  <Th right>Records</Th>
                  <Th>Holds</Th>
                </tr>
              </thead>
              <tbody>
                {canonical.map((c) => (
                  <tr key={c.model} className="border-b last:border-0">
                    <Td mono className="font-semibold">{c.model}</Td>
                    <Td right mono>{c.count.toLocaleString("en-IN")}</Td>
                    <Td className="text-muted-foreground">{c.desc}</Td>
                  </tr>
                ))}
              </tbody>
            </table>
          </Card>
        </div>

        <div className="space-y-4">
          <Card title="Lineage">
            <ol className="relative space-y-4 border-l pl-4">
              {importBatches
                .filter((b) => b.status !== "SUPERSEDED")
                .map((b) => (
                  <li key={b.id} className="relative text-[12px]">
                    <span className="absolute -left-[21px] top-1 size-2.5 rounded-full border-2 border-teal bg-card" />
                    <div className="flex items-center gap-2">
                      <span className="mono font-semibold">{b.id}</span>
                      <Chip>{b.family}</Chip>
                    </div>
                    <div className="text-muted-foreground">{b.source} · {b.coverage}</div>
                    <div className="mono text-[11px] text-muted-foreground">sha256 {b.hash}</div>
                  </li>
                ))}
              <li className="relative text-[12px] opacity-60">
                <span className="absolute -left-[21px] top-1 size-2.5 rounded-full border-2 border-low bg-card" />
                <div className="flex items-center gap-2">
                  <span className="mono font-semibold line-through">IB-0402</span>
                  <Pill state="SUPERSEDED" />
                </div>
                <div className="text-muted-foreground">GL XLSX Q1 · excluded from scrutiny, retained for audit trail</div>
              </li>
            </ol>
          </Card>

          <Card title="Status meanings">
            <ul className="space-y-2 text-[12px]">
              <li className="flex items-start gap-2">
                <Pill state="INVALID" />
                <span className="text-muted-foreground">Structural failure. Unbalanced documents or bad signs.</span>
              </li>
              <li className="flex items-start gap-2">
                <Pill state="PARTIAL" />
                <span className="text-muted-foreground">Gaps in FY coverage or missing baseline.</span>
              </li>
              <li className="flex items-start gap-2">
                <Pill state="READY" />
                <span className="text-muted-foreground">All checks pass.</span>
              </li>
              <li className="flex items-start gap-2">
                <Pill state="READY_WITH_WARNINGS" />
                <span className="text-muted-foreground">Non-blocking warnings recorded in the run.</span>
              </li>
            </ul>
            <div className="mt-3 flex items-center gap-2 rounded-md bg-elevated p-2 text-[11px] text-muted-foreground">
              <Lock className="size-3.5" /> INVALID or PARTIAL blocks the Run scrutiny action.
            </div>
          </Card>
        </div>
      </div>
    </Shell>
  );
}
