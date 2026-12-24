import { useEffect, useRef, useState } from "react";
import { Link } from "wouter";
import { Shell } from "../components/shell";
import { useSession } from "../components/session";
import { useToast } from "../components/toast";
import { GettingStarted } from "../components/GettingStarted";
import { Card, Chip, Empty, Notice, PageHeader, Pill, SeverityDot, Stat } from "../components/ui/bits";
import { getEvidence, listAuditPacks, listFindings, listReconciliations, listReviewPoints, listWorkpapers } from "../audit-api";
import { displayCount, engagementProgress, overviewDescription, settledValue, severityLabel, summarizeAuditPacks, summarizeEvidence, summarizeFindings, summarizeReconciliations, summarizeReviewPoints, summarizeWorkpapers } from "../lib/live/overview";
import { datasetPillState } from "../lib/live/dataset";
import { engagementCode } from "../lib/live/session";
import { truncationNotice } from "../lib/live/findings";
import { BASE_URL } from "../utils";
import type { AuditPack, EvidenceRoom, Finding, Reconciliation, ReviewPoint, Workpaper } from "../types";
import { ArrowRight, Play } from "lucide-react";

// null = that list endpoint failed (shown as the reference placeholder).
interface OverviewData {
  findings: Finding[] | null;
  findingsNotice: string | null;
  evidence: EvidenceRoom | null;
  recons: Reconciliation[] | null;
  workpapers: Workpaper[] | null;
  reviewPoints: ReviewPoint[] | null;
  auditPacks: AuditPack[] | null;
}

export default function OverviewPage() {
  const { authFetch, activeEngagement, activeEntity, activePeriod, lastIngestion, periodsLoading, periodsError, loading: sessionLoading } = useSession();
  const { toast } = useToast();
  const engagementId = activeEngagement?.id ?? null;
  const [data, setData] = useState<OverviewData | null>(null);
  const requestSeq = useRef(0);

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
      listAuditPacks(BASE_URL, authFetch, engagementId),
    ]).then(([f, e, r, w, rv, ap]) => {
      if (requestId !== requestSeq.current) return;
      const page = settledValue(f);
      const next = { findings: page?.rows ?? null, findingsNotice: page ? truncationNotice([page]) : null, evidence: settledValue(e), recons: settledValue(r), workpapers: settledValue(w), reviewPoints: settledValue(rv), auditPacks: settledValue(ap) };
      setData(next);
      if ([next.findings, next.evidence, next.recons, next.workpapers, next.reviewPoints, next.auditPacks].some((v) => v === null)) toast("Some counts could not load", "Unavailable figures are shown as —.", "info");
    });
  }, [engagementId, authFetch, toast]);

  if (!activeEngagement) {
    return (
      <Shell>
        <PageHeader eyebrow="Overview" title="No engagement selected" />
        {sessionLoading ? (
          <div className="text-sm text-muted-foreground">Loading engagement…</div>
        ) : (
          <>
            <GettingStarted findings={null} requests={null} loading={false} />
            <Empty text="No engagement yet. Create one in Setup to see its overview." />
          </>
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
  const pack = data?.auditPacks ? summarizeAuditPacks(data.auditPacks) : null;
  const open = fs?.open ?? [];
  const progress = data ? engagementProgress({ planningStatus: activeEngagement.status, evidence: ev, reconciliations: data.recons, workpapers: wp, auditPack: pack }) : null;
  const rv = data?.reviewPoints ? summarizeReviewPoints(data.reviewPoints) : null;
  const openPoints = rv?.rows ?? [];
  const dataset = datasetPillState(activePeriod, lastIngestion, { loading: periodsLoading, error: periodsError });

  return (
    <Shell>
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
      <GettingStarted key={activeEngagement.id} findings={data?.findings ?? null} requests={data?.evidence?.requests ?? null} loading={data === null} />
      <Notice text={data?.findingsNotice ?? null} />

      {data === null && <div className="mb-3 text-xs text-muted-foreground">Loading engagement figures…</div>}
      <div className="grid gap-4 @lg:grid-cols-2 @5xl:grid-cols-3">
        <Stat
          label="Engagement progress"
          value={progress?.pct != null ? `${progress.pct}%` : "—"}
          sub={progress ? (progress.pct != null ? `${progress.done} of ${progress.total} stages complete` : "Some figures could not load") : "Loading…"}
          tone="teal"
        />
        <Stat label="Open findings" value={displayCount(fs ? open.length : null)} sub={`${fs ? fs.critical : "—"} critical`} tone="critical" />
        <Stat label="Evidence pending" value={displayCount(ev ? ev.pending : null)} sub={`${ev ? ev.awaitingClient : "—"} awaiting client`} tone="high" />
      </div>

      <div className="mt-4">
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
                    <span className="flex-1 truncate font-medium">{f.message}</span>
                    <Pill state={f.status} />
                  </Link>
                </li>
              ))}
            </ul>
          )}
        </Card>
      </div>

      <div className="mt-4 grid gap-4 @5xl:grid-cols-[1.5fr_1fr]">
        <Card title="Workspace">
          <div className="grid grid-cols-2 gap-3 text-[13px] @lg:grid-cols-3">
            {[
              ["Planning", activeEngagement.status.replace(/_/g, " "), "/app/planning"],
              ["Dataset", dataset.replace(/_/g, " ").toLowerCase(), "/app/dataset"],
              ["Evidence", `${displayCount(ev ? ev.pending : null)} pending`, "/app/evidence"],
              ["Recons", `${displayCount(rc ? rc.withExceptions : null)} with exceptions`, "/app/reconciliations"],
              ["Workpapers", `${wp ? wp.approved : "—"}/${wp ? wp.total : "—"} approved`, "/app/workpapers"],
              ["Audit pack", pack ? (pack.version === null ? "not built" : `v${pack.version} ${pack.status}`) : "—", "/app/audit-pack"],
            ].map(([k, v, to]) => (
              <Link key={k} to={to} className="rounded-md border p-3 hover:border-teal/50">
                <div className="caps">{k}</div>
                <div className="mt-1 font-medium">{v}</div>
              </Link>
            ))}
          </div>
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
