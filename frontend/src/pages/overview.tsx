import { useEffect, useRef, useState } from "react";
import { Link } from "wouter";
import { Shell, moduleLinks } from "../components/shell";
import { useSession } from "../components/session";
import { useToast } from "../components/toast";
import { Avatar, Card, Chip, Empty, FlowRail, PageHeader, Pill, SeverityDot, Stat } from "../components/ui/bits";
import { SegTabs } from "../components/module";
import { activity, users } from "../lib/mock";
import { getEvidence, listFindings, listReconciliations, listReviewPoints, listWorkpapers } from "../audit-api";
import { displayCount, overviewDescription, settledValue, severityLabel, summarizeEvidence, summarizeFindings, summarizeReconciliations, summarizeReviewPoints, summarizeWorkpapers } from "../lib/live/overview";
import { engagementCode } from "../lib/live/session";
import { BASE_URL } from "../utils";
import type { EvidenceRoom, Finding, Reconciliation, ReviewPoint, Workpaper } from "../types";
import { ArrowRight, Grid2X2, Play } from "lucide-react";

const moduleFlags: Record<string, number> = { M3: 9, M10: 4, M6: 2, M7: 4, M4: 5, M5: 9, M9: 6, M12: 4, M13: 5, M11: 7, M8: 0 };

// null = that list endpoint failed (shown as the reference placeholder).
interface OverviewData {
  findings: Finding[] | null;
  evidence: EvidenceRoom | null;
  recons: Reconciliation[] | null;
  workpapers: Workpaper[] | null;
  reviewPoints: ReviewPoint[] | null;
}

export default function OverviewPage() {
  const { authFetch, activeEngagement, activeEntity, loading: sessionLoading } = useSession();
  const { toast } = useToast();
  const engagementId = activeEngagement?.id ?? null;
  const [data, setData] = useState<OverviewData | null>(null);
  const requestSeq = useRef(0);
  const [tab, setTab] = useState<"status" | "activity" | "team">("status");

  useEffect(() => {
    const requestId = ++requestSeq.current;
    setData(null);
    if (engagementId === null) return;
    void Promise.allSettled([
      listFindings(BASE_URL, authFetch, engagementId),
      getEvidence(BASE_URL, authFetch, engagementId),
      listReconciliations(BASE_URL, authFetch, engagementId),
      listWorkpapers(BASE_URL, authFetch, engagementId),
      listReviewPoints(BASE_URL, authFetch, engagementId),
    ]).then(([f, e, r, w, rv]) => {
      if (requestId !== requestSeq.current) return;
      const next = { findings: settledValue(f), evidence: settledValue(e), recons: settledValue(r), workpapers: settledValue(w), reviewPoints: settledValue(rv) };
      setData(next);
      if (Object.values(next).some((v) => v === null)) toast("Some counts could not load", "Unavailable figures are shown as —.", "info");
    });
  }, [engagementId, authFetch, toast]);

  if (!activeEngagement) {
    return (
      <Shell>
        <PageHeader eyebrow="Overview" title="No engagement selected" />
        {sessionLoading ? (
          <div className="text-sm text-muted-foreground">Loading engagement…</div>
        ) : (
          <Empty text="No engagement yet. Create one in Setup to see its overview." />
        )}
        <Link to="/setup" className="mt-3 inline-block text-[12px] text-teal hover:underline">
          Go to setup →
        </Link>
      </Shell>
    );
  }

  const fs = data?.findings ? summarizeFindings(data.findings) : null;
  const ev = data?.evidence ? summarizeEvidence(data.evidence) : null;
  const rc = data?.recons ? summarizeReconciliations(data.recons) : null;
  const wp = data?.workpapers ? summarizeWorkpapers(data.workpapers) : null;
  const open = fs?.open ?? [];
  const totalModuleFlags = Object.values(moduleFlags).reduce((a, b) => a + b, 0);
  const rv = data?.reviewPoints ? summarizeReviewPoints(data.reviewPoints) : null;
  const openPoints = rv?.rows ?? [];

  return (
    <Shell>
      <FlowRail active="findings" />
      <PageHeader
        eyebrow={`${engagementCode(activeEngagement.id)} · Statutory audit`}
        title={activeEngagement.name}
        desc={overviewDescription({
          sector: activeEntity?.sector,
          periodStart: activeEngagement.period_start,
          periodEnd: activeEngagement.period_end,
          materiality: activeEntity?.materiality_threshold,
        })}
        actions={
          <>
            <Link to="/app/scrutiny" className="flex items-center gap-1.5 rounded-md border px-3 py-2 text-sm hover:bg-elevated">
              <Play className="size-3.5" /> Rerun scrutiny
            </Link>
            <Link to="/app/audit-pack" className="flex items-center gap-1.5 rounded-md bg-teal px-3 py-2 text-sm font-semibold text-ink-900 hover:bg-teal/90">
              Open audit pack <ArrowRight className="size-4" />
            </Link>
          </>
        }
      />

      {data === null && <div className="mb-3 text-xs text-muted-foreground">Loading engagement figures…</div>}
      <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-4">
        <Stat label="Engagement progress" value="—" sub="Not available from API" tone="teal" />
        <Stat label="Open findings" value={displayCount(fs ? open.length : null)} sub={`${fs ? fs.critical : "—"} critical`} tone="critical" />
        <Stat label="Evidence pending" value={displayCount(ev ? ev.pending : null)} sub={`${ev ? ev.awaitingClient : "—"} awaiting client`} tone="high" />
        <Stat label="Compliance flags" value={totalModuleFlags} sub={`across ${moduleLinks.length} modules · M3–M13`} tone="high" />
      </div>

      <div className="mt-4 grid gap-4 xl:grid-cols-[1.5fr_1fr]">
        <Card
          title="Findings needing attention"
          action={
            <Link to="/app/findings" className="text-[12px] text-teal hover:underline">
              View all {fs ? fs.total : "—"} →
            </Link>
          }
          pad={false}
        >
          {open.length === 0 ? (
            <div className="p-4">
              <Empty text={fs ? "No open findings." : data === null ? "Loading findings…" : "Findings could not be loaded."} />
            </div>
          ) : (
            <ul>
              {open.slice(0, 5).map((f) => (
                <li key={f.id}>
                  <Link to={`/app/findings/${f.id}`} className="flex items-center gap-3 border-b px-4 py-3 text-[13px] last:border-0 hover:bg-elevated/60">
                    <SeverityDot s={severityLabel(f.severity)} />
                    <Chip>{f.rule_id ?? f.rule_name}</Chip>
                    <span className="flex-1 truncate font-medium">{f.message}</span>
                    <Pill state={f.status} />
                  </Link>
                </li>
              ))}
            </ul>
          )}
        </Card>

        <Card
          title="Compliance modules"
          action={
            <Link to="/app/modules" className="flex items-center gap-1 text-[12px] text-teal hover:underline">
              <Grid2X2 className="size-3" /> All modules →
            </Link>
          }
          pad={false}
        >
          <ul>
            {moduleLinks
              .filter((m) => moduleFlags[m.code] > 0)
              .sort((a, b) => moduleFlags[b.code] - moduleFlags[a.code])
              .slice(0, 6)
              .map((m) => (
                <li key={m.code}>
                  <Link to={m.to} className="flex items-center gap-3 border-b px-4 py-2.5 text-[13px] last:border-0 hover:bg-elevated/60">
                    <span className="mono w-8 text-[11px] text-muted-foreground">{m.code}</span>
                    <span className="flex-1 truncate">{m.label}</span>
                    <Pill state={moduleFlags[m.code] > 5 ? "open" : "investigating"}>{moduleFlags[m.code]} flags</Pill>
                  </Link>
                </li>
              ))}
          </ul>
          <div className="border-t px-4 py-2.5 text-[12px] text-muted-foreground">Each module: Input → Results → Exceptions → Summary · Export to Excel</div>
        </Card>
      </div>

      <div className="mt-4 grid gap-4 xl:grid-cols-[1.5fr_1fr]">
        <Card
          title="Workspace"
          action={
            <SegTabs
              tabs={[
                { key: "status", label: "Status" },
                { key: "activity", label: "Activity" },
                { key: "team", label: "Team" },
              ]}
              cur={tab}
              set={setTab}
            />
          }
        >
          {tab === "status" && (
            <div className="grid grid-cols-2 gap-3 text-[13px] md:grid-cols-3">
              {[
                ["Planning", activeEngagement.status.replace(/_/g, " "), "/app/planning"],
                ["Dataset", "—", "/app/dataset"],
                ["Evidence", `${displayCount(ev ? ev.pending : null)} pending`, "/app/evidence"],
                ["Recons", `${displayCount(rc ? rc.withExceptions : null)} with exceptions`, "/app/reconciliations"],
                ["Workpapers", `${wp ? wp.approved : "—"}/${wp ? wp.total : "—"} approved`, "/app/workpapers"],
                ["Audit pack", "—", "/app/audit-pack"],
              ].map(([k, v, to]) => (
                <Link key={k} to={to} className="rounded-md border p-3 hover:border-teal/50">
                  <div className="caps">{k}</div>
                  <div className="mt-1 font-medium">{v.includes("_") ? <Pill state={v} /> : v}</div>
                </Link>
              ))}
            </div>
          )}
          {tab === "activity" && (
            <>
              <Chip>Sample data</Chip>
              <ul className="mt-2.5 space-y-2.5">
              {activity.slice(0, 6).map((a, i) => (
                <li key={i} className="flex gap-3 text-[12px]">
                  <span className="mono w-24 shrink-0 text-muted-foreground">{a.at}</span>
                  <span>
                    <span className="font-semibold">{a.who}</span> {a.what}
                  </span>
                </li>
              ))}
              </ul>
            </>
          )}
          {tab === "team" && (
            <>
              <Chip>Sample data</Chip>
              <ul className="mt-2.5 grid gap-2 md:grid-cols-2">
              {users.map((u) => (
                <li key={u.email} className="flex items-center gap-2.5 text-[13px]">
                  <Avatar initials={u.initials} size={6} />
                  <span className="flex-1">{u.name}</span>
                  <span className="text-[11px] text-muted-foreground">{u.role}</span>
                </li>
              ))}
              </ul>
            </>
          )}
        </Card>

        <Card title="Open review points" action={<Link to="/app/review" className="text-[12px] text-teal hover:underline">Review →</Link>}>
          {openPoints.length === 0 ? (
            <Empty text={rv ? "No open review points." : data === null ? "Loading review points…" : "Review points could not be loaded."} />
          ) : (
            <ul className="space-y-3">
              {openPoints.slice(0, 3).map((r) => (
                <li key={r.id} className="text-[12px]">
                  <div className="flex items-center gap-2">
                    <Chip>{r.ref}</Chip>
                    <span className="text-muted-foreground">{r.on}</span>
                    <span className="ml-auto text-muted-foreground">{r.at}</span>
                  </div>
                  <p className="mt-1 line-clamp-2">{r.text}</p>
                </li>
              ))}
              {openPoints.length > 3 && <li className="text-[12px] text-muted-foreground">+{openPoints.length - 3} more in Review & controls</li>}
            </ul>
          )}
        </Card>
      </div>
    </Shell>
  );
}
