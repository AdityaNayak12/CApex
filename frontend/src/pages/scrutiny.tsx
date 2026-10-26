import { useEffect, useState } from "react";
import { Link, useLocation } from "wouter";
import { Shell } from "../components/shell";
import { Card, Chip, FlowRail, PageHeader, Pill, Progress, Stat } from "../components/ui/bits";
import { entity, findings, inr } from "../lib/mock";
import { cn } from "@/lib/utils";
import { ArrowRight, Check, Play, RotateCcw } from "lucide-react";

const packs = [
  {
    name: "Core",
    version: "v2.4.1",
    rules: [
      "Normal balance violations",
      "Opening vs prior-period closing",
      "Trial-balance imbalance",
      "Negative cash balances",
      "Suspense-account balances",
      "Debtors with credit balances",
      "Creditors with debit balances",
      "Bank accounts with credit balances",
      "TDS-liability indicators",
      "Materiality filtering",
    ],
  },
  { name: "Compliance", version: "v1.2.0", rules: ["SA 550 related-party indicators", "SA 570 negative working capital", "SA 570 recurring losses", "SA 550 undisclosed director interest"] },
  { name: "Manufacturing", version: "v1.0.4", rules: ["Yield variance", "Scrap sale ratio", "Power & fuel per unit", "WIP movement", "Excise / GST on captive use", "Stores consumption trend"] },
  {
    name: "Forensic",
    version: "v1.3.0",
    rules: [
      "Exact duplicates",
      "Near duplicates",
      "Reversals",
      "Round-value entries",
      "Manual vouchers",
      "Period-end postings",
      "Backdated entries",
      "Weekend / holiday postings",
      "Unsupported voucher types",
      "Missing narration",
      "Suspense movements",
      "High-value transactions",
      "User concentration",
      "Account concentration",
      "Unusual account movement",
      "Abnormal balances",
    ],
  },
];

const history = [
  { run: 7, at: "28 Sep 2026, 09:58", by: "System (rerun after IB-0412)", findings: 12, retained: 9, ds: "ds:7fa2c19e…4b03" },
  { run: 6, at: "24 Sep 2026, 12:10", by: "Aditya Nayak", findings: 14, retained: 8, ds: "ds:51b0e8d7…c2a1" },
  { run: 5, at: "19 Sep 2026, 10:04", by: "Aditya Nayak", findings: 11, retained: 0, ds: "ds:0c9d4f1a…e77b" },
];

export default function ScrutinyPage() {
  const [, nav] = useLocation();
  const [running, setRunning] = useState(false);
  const [pct, setPct] = useState(0);
  const [stage, setStage] = useState(0);
  const total = packs.reduce((a, p) => a + p.rules.length, 0);

  useEffect(() => {
    if (!running) return;
    const t = setInterval(() => {
      setPct((p) => {
        const n = p + 3;
        setStage(Math.min(3, Math.floor(n / 25)));
        if (n >= 100) {
          clearInterval(t);
          setTimeout(() => nav("/app/findings"), 500);
        }
        return Math.min(100, n);
      });
    }, 70);
    return () => clearInterval(t);
  }, [running, nav]);

  const bySev = (s: string) => findings.filter((f) => f.severity === s).length;

  return (
    <Shell>
      <FlowRail active="scrutiny" />
      <PageHeader
        eyebrow="Step 5 of the flow"
        title="Pre-audit scrutiny"
        desc="Deterministic rules only. No LLM or ML decision is used. The same dataset fingerprint and configuration always produce the same findings, and previously reviewed findings keep their status through stable fingerprints."
        actions={
          <>
            <Link to="/app/findings" className="flex items-center gap-1.5 rounded-md border px-3 py-2 text-sm hover:bg-elevated">
              Findings queue <ArrowRight className="size-4" />
            </Link>
            <button
              onClick={() => {
                setPct(0);
                setStage(0);
                setRunning(true);
              }}
              disabled={running}
              className="flex items-center gap-1.5 rounded-md bg-teal px-3 py-2 text-sm font-semibold text-ink-900 hover:bg-teal/90 disabled:opacity-60"
            >
              {running ? <RotateCcw className="size-4 animate-spin" /> : <Play className="size-4" />} {running ? "Running…" : "Run scrutiny #8"}
            </button>
          </>
        }
      />

      {running && (
        <div className="card rise mb-4 p-5">
          <div className="flex items-center justify-between text-[13px]">
            <div className="font-semibold">Run #8 · {entity.fy} · ds:7fa2c19e…4b03</div>
            <span className="mono text-muted-foreground">{pct}%</span>
          </div>
          <Progress value={pct} className="mt-3" />
          <ol className="mt-3 grid grid-cols-4 gap-2 text-[12px]">
            {["Load TrialBalanceSnapshot", "Core + Compliance rules", "Manufacturing + Forensic", "Fingerprint & merge status"].map((s, i) => (
              <li key={s} className={cn("flex items-center gap-1.5 rounded-md border px-2 py-1.5", i < stage ? "border-success/40 text-success" : i === stage ? "border-teal/50 text-teal" : "text-muted-foreground")}>
                {i < stage ? <Check className="size-3.5" /> : <span className={cn("size-2 rounded-full", i === stage ? "animate-pulse bg-teal" : "bg-muted")} />} {s}
              </li>
            ))}
          </ol>
        </div>
      )}

      <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-5">
        <Stat label="Rules in scope" value={total} sub={`${packs.length} packs · versions recorded`} />
        <Stat label="Last run" value="#7" sub="28 Sep 2026, 09:58 · 4.2 s" tone="teal" />
        <Stat label="Critical" value={bySev("Critical")} tone="critical" sub={`${inr(findings.filter((f) => f.severity === "Critical").reduce((a, f) => a + f.amount, 0))} exposed`} />
        <Stat label="High" value={bySev("High")} tone="high" sub="Above performance materiality" />
        <Stat label="Medium / Low" value={`${bySev("Medium")} / ${bySev("Low")}`} sub="Above trivial threshold" />
      </div>

      <div className="mt-4 grid gap-4 xl:grid-cols-[1fr_360px]">
        <Card title="Rule packs" action={<span className="text-[12px] text-muted-foreground">Materiality {inr(entity.materiality)} · trivial {inr(entity.trivial)}</span>}>
          <div className="grid gap-4 md:grid-cols-2">
            {packs.map((p) => (
              <div key={p.name} className="rounded-lg border p-3">
                <div className="flex items-center justify-between">
                  <div className="text-[13px] font-semibold">{p.name}</div>
                  <Chip>{p.version}</Chip>
                </div>
                <ul className="mt-2 grid gap-1 text-[12px] text-muted-foreground">
                  {p.rules.map((r) => {
                    const hit = findings.some((f) => f.title.toLowerCase().includes(r.split(" ")[0].toLowerCase()) && f.pack === p.name);
                    return (
                      <li key={r} className="flex items-center gap-2">
                        <span className={cn("size-1.5 rounded-full", hit ? "bg-high" : "bg-success/60")} />
                        {r}
                      </li>
                    );
                  })}
                </ul>
              </div>
            ))}
          </div>
        </Card>

        <div className="space-y-4">
          <Card title="Run history" pad={false}>
            <ul>
              {history.map((h) => (
                <li key={h.run} className="border-b px-4 py-3 text-[12px] last:border-0">
                  <div className="flex items-center justify-between">
                    <span className="font-semibold">Run #{h.run}</span>
                    <span className="mono text-muted-foreground">{h.at}</span>
                  </div>
                  <div className="text-muted-foreground">{h.by}</div>
                  <div className="mt-1 flex items-center gap-2">
                    <Pill state="teal">{h.findings} findings</Pill>
                    <Pill state="success">{h.retained} status retained</Pill>
                  </div>
                  <div className="mono mt-1 text-[11px] text-muted-foreground">{h.ds}</div>
                </li>
              ))}
            </ul>
          </Card>
          <Card title="What a finding stores">
            <ul className="grid grid-cols-2 gap-1 text-[12px] text-muted-foreground">
              {["Rule ID", "Severity", "Explanation", "Suggested action", "Source doc refs", "Account refs", "Journal refs", "Dataset fingerprint", "Stable fingerprint", "Notes & resolution"].map((x) => (
                <li key={x} className="flex items-center gap-1.5">
                  <Check className="size-3 text-teal" /> {x}
                </li>
              ))}
            </ul>
          </Card>
        </div>
      </div>
    </Shell>
  );
}
