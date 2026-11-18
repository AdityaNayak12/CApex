import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useLocation } from "wouter";
import { Shell } from "../components/shell";
import { useSession } from "../components/session";
import { useToast } from "../components/toast";
import { useFindingsData } from "../components/use-findings";
import { Card, Chip, Empty, FlowRail, Notice, PageHeader, Pill, Progress, Stat } from "../components/ui/bits";
import { inr } from "../lib/format";
import { runScrutiny } from "../audit-api";
import { canWriteAudit } from "../permissions";
import EntityTallyBinding from "../components/EntityTallyBinding";
import { BASE_URL, requestErrorMessage, responseError } from "../utils";
import { datasetPillState, ingestionMatchesPeriod, periodKey } from "../lib/live/dataset";
import { nextProgress, scrutinyBlocked, stageFor } from "../lib/live/findings";
import type { ScrutinyRunSummary } from "../types";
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

// The backend exposes no run-history endpoint, so history lists only runs triggered from this browser session.
type RunRecord = { run: number; at: string; by: string; findings: number };

export default function ScrutinyPage() {
  const [, nav] = useLocation();
  const { authFetch, user, activeEngagement, activeEntity, activePeriod, lastIngestion, loading: sessionLoading } = useSession();
  const { toast } = useToast();
  const { views: findings, loading: findingsLoading, reload, notice } = useFindingsData();
  const [running, setRunning] = useState(false);
  const [queued, setQueued] = useState(false);
  const [pct, setPct] = useState(0);
  const [lastRun, setLastRun] = useState<{ summary: ScrutinyRunSummary; at: string } | null>(null);
  const [history, setHistory] = useState<RunRecord[]>([]);
  const total = packs.reduce((a, p) => a + p.rules.length, 0);
  const stage = stageFor(pct);
  const mounted = useRef(true);
  const navTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const runSeq = useRef(0);
  const canWrite = canWriteAudit(user?.role ?? null);
  const datasetState = datasetPillState(activePeriod, lastIngestion);
  const blocked = activePeriod ? ingestionMatchesPeriod(lastIngestion, activePeriod) && scrutinyBlocked(datasetState) : false;
  const entityId = activeEntity?.id ?? null;
  const activeKey = activePeriod ? periodKey(activePeriod) : null;

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      if (navTimer.current) clearTimeout(navTimer.current);
    };
  }, []);

  // A different entity / period invalidates any run still in flight and its recorded result.
  useEffect(() => {
    runSeq.current += 1;
    setRunning(false);
    setPct(0);
    setLastRun(null);
    setHistory([]);
  }, [entityId, activeKey]);

  // Animate while the request is in flight; the response handler completes the bar.
  useEffect(() => {
    if (!running) return;
    const t = setInterval(() => setPct((p) => (p >= 100 ? p : nextProgress(p))), 120);
    return () => clearInterval(t);
  }, [running]);

  const start = async () => {
    if (!activeEntity || !activePeriod || running) return;
    const mine = ++runSeq.current;
    setPct(0);
    setRunning(true);
    setQueued(false);
    try {
      const res = await runScrutiny(BASE_URL, authFetch, activeEntity.id, activePeriod.period_start, activePeriod.period_end, activeEngagement?.id, () => setQueued(true));
      if (!res.ok) throw await responseError(res, "Scrutiny run failed");
      const summary = (await res.json()) as ScrutinyRunSummary;
      if (mine !== runSeq.current) return;
      setPct(100);
      const at = new Date().toLocaleString("en-IN", { day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" });
      setLastRun({ summary, at });
      setHistory((h) => [{ run: summary.scrutiny_run_id ?? h.length + 1, at, by: user?.email ?? "—", findings: summary.exceptions_count }, ...h]);
      await reload();
      if (mine !== runSeq.current || !mounted.current) return;
      toast("Scrutiny complete", `${summary.exceptions_count} findings`);
      navTimer.current = setTimeout(() => {
        if (mounted.current) nav("/app/findings");
      }, 500);
    } catch (err: unknown) {
      if (mine !== runSeq.current) return;
      setRunning(false);
      setPct(0);
      toast("Scrutiny run failed", requestErrorMessage(err), "info");
    }
  };

  // Counted once per findings change; the run progress timer re-renders this page often.
  const sevCounts = useMemo(() => {
    const counts: Record<string, number> = {};
    for (const f of findings) counts[f.severity] = (counts[f.severity] ?? 0) + 1;
    return counts;
  }, [findings]);
  const bySev = (s: string) => sevCounts[s] ?? 0;
  const ruleHits = useMemo(() => {
    const hits = new Set<string>();
    for (const p of packs) {
      for (const r of p.rules) {
        const key = r.split(" ")[0].toLowerCase();
        if (findings.some((f) => f.pack === p.name && `${f.title} ${f.rule}`.toLowerCase().includes(key))) hits.add(`${p.name}|${r}`);
      }
    }
    return hits;
  }, [findings]);
  const runLabel = lastRun?.summary.scrutiny_run_id ?? null;

  if (!activeEngagement || !activePeriod) {
    return (
      <Shell>
        <FlowRail active="scrutiny" />
        <PageHeader eyebrow="Step 5 of the flow" title="Pre-audit scrutiny" />
        {sessionLoading ? (
          <div className="text-sm text-muted-foreground">Loading engagement…</div>
        ) : !activeEngagement ? (
          <>
            <Empty text="No engagement yet. Create one in Setup to run scrutiny." />
            <Link to="/setup" className="mt-3 inline-block text-[12px] text-teal hover:underline">
              Go to setup →
            </Link>
          </>
        ) : (
          <>
            <Empty text="No dataset period yet. Import a ledger before running scrutiny." />
            <Link to="/app/import" className="mt-3 inline-block text-[12px] text-teal hover:underline">
              Go to import →
            </Link>
          </>
        )}
      </Shell>
    );
  }

  return (
    <Shell>
      <FlowRail active="scrutiny" />
      <PageHeader
        eyebrow="Step 5 of the flow"
        title="Pre-audit scrutiny"
        desc="Deterministic rules only. No LLM or ML decision is used. The same dataset fingerprint and configuration always produce the same findings, and previously reviewed findings keep their status through stable fingerprints."
        actions={
          <>
            {activeEntity && <EntityTallyBinding entity={activeEntity} />}
            <Link to="/app/findings" className="flex items-center gap-1.5 rounded-md border px-3 py-2 text-sm hover:bg-elevated">
              Findings queue <ArrowRight className="size-4" />
            </Link>
            <button
              onClick={() => void start()}
              disabled={running || !canWrite || blocked}
              title={blocked ? "Dataset is not ready for scrutiny" : !canWrite ? "Your role cannot run scrutiny" : undefined}
              className="flex items-center gap-1.5 rounded-md bg-teal px-3 py-2 text-sm font-semibold text-ink-900 hover:bg-teal/90 disabled:opacity-60"
            >
              {running ? <RotateCcw className="size-4 animate-spin" /> : <Play className="size-4" />} {running ? (queued ? "Processing…" : "Running…") : "Run scrutiny"}
            </button>
          </>
        }
      />
      <Notice text={notice} />

      {running && (
        <div className="card rise mb-4 p-5">
          <div className="flex items-center justify-between text-[13px]">
            <div className="font-semibold">Run · {activePeriod.period_start} → {activePeriod.period_end}</div>
            <span className="mono text-muted-foreground">{Math.round(pct)}%</span>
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
        <Stat label="Rules in scope" value={total} sub={`${packs.length} packs`} />
        <Stat label="Last run" value={runLabel !== null ? `#${runLabel}` : "—"} sub={lastRun ? `${lastRun.at} · ${lastRun.summary.exceptions_count} findings` : findingsLoading ? "Loading findings…" : "Not run in this session"} tone="teal" />
        <Stat label="Critical" value={bySev("Critical")} tone="critical" sub="Error / critical severity" />
        <Stat label="High" value={bySev("High")} tone="high" sub="Warning severity" />
        <Stat label="Medium / Low" value={`${bySev("Medium")} / ${bySev("Low")}`} sub="Informational severity" />
      </div>

      <div className="mt-4 grid gap-4 xl:grid-cols-[1fr_360px]">
        <Card title="Rule packs" action={<span className="text-[12px] text-muted-foreground">Materiality {activeEntity ? inr(activeEntity.materiality_threshold) : "—"}</span>}>
          <div className="grid gap-4 md:grid-cols-2">
            {packs.map((p) => (
              <div key={p.name} className="rounded-lg border p-3">
                <div className="flex items-center justify-between">
                  <div className="text-[13px] font-semibold">{p.name}</div>
                  <Chip>—</Chip>
                </div>
                <ul className="mt-2 grid gap-1 text-[12px] text-muted-foreground">
                  {p.rules.map((r) => {
                    const hit = ruleHits.has(`${p.name}|${r}`);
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
            {history.length === 0 && <div className="px-4 py-4 text-[12px] text-muted-foreground">No runs in this session.</div>}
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
                  </div>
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
