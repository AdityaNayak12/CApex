import { useState } from "react";
import { Link } from "wouter";
import { Shell, moduleLinks } from "../components/shell";
import { Avatar, Card, Chip, FlowRail, PageHeader, Pill, Progress, SeverityDot, Stat } from "../components/ui/bits";
import { SegTabs } from "../components/module";
import { activity, entity, evidence, findings, inr, recons, reviewPoints, users, workpapers } from "../lib/mock";
import { ArrowRight, Grid2X2, Play } from "lucide-react";

const moduleFlags: Record<string, number> = { M3: 9, M10: 4, M6: 2, M7: 4, M4: 5, M5: 9, M9: 6, M12: 4, M13: 5, M11: 7, M8: 0 };

export default function OverviewPage() {
  const open = findings.filter((f) => !["resolved", "accepted_risk", "false_positive"].includes(f.status));
  const crit = findings.filter((f) => f.severity === "Critical").length;
  const evPending = evidence.filter((e) => e.status !== "accepted").length;
  const wpDone = workpapers.filter((w) => ["approved", "issued", "locked"].includes(w.status)).length;
  const pct = 62;
  const totalModuleFlags = Object.values(moduleFlags).reduce((a, b) => a + b, 0);
  const [tab, setTab] = useState<"status" | "activity" | "team">("status");
  const openPoints = reviewPoints.filter((r) => r.status === "open");

  return (
    <Shell>
      <FlowRail active="findings" />
      <PageHeader
        eyebrow={`${entity.engagementId} · Statutory audit`}
        title={entity.name}
        desc={`${entity.sector} · ${entity.fy} · Materiality ${inr(entity.materiality)}`}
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

      <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-4">
        <Stat label="Engagement progress" value={`${pct}%`} sub={<Progress value={pct} />} tone="teal" />
        <Stat label="Open findings" value={open.length} sub={`${crit} critical · from scrutiny run #7`} tone="critical" />
        <Stat label="Evidence pending" value={evPending} sub={`${evidence.filter((e) => e.status === "requested").length} awaiting client`} tone="high" />
        <Stat label="Compliance flags" value={totalModuleFlags} sub={`across ${moduleLinks.length} modules · M3–M13`} tone="high" />
      </div>

      <div className="mt-4 grid gap-4 xl:grid-cols-[1.5fr_1fr]">
        <Card
          title="Findings needing attention"
          action={
            <Link to="/app/findings" className="text-[12px] text-teal hover:underline">
              View all {findings.length} →
            </Link>
          }
          pad={false}
        >
          <ul>
            {open.slice(0, 5).map((f) => (
              <li key={f.id}>
                <Link to={`/app/findings/${f.id}`} className="flex items-center gap-3 border-b px-4 py-3 text-[13px] last:border-0 hover:bg-elevated/60">
                  <SeverityDot s={f.severity} />
                  <Chip>{f.rule}</Chip>
                  <span className="flex-1 truncate font-medium">{f.title}</span>
                  <span className="mono text-muted-foreground">{inr(f.amount)}</span>
                  <Pill state={f.status} />
                </Link>
              </li>
            ))}
          </ul>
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
                { key: "team", label: "Team", count: users.length },
              ]}
              cur={tab}
              set={setTab}
            />
          }
        >
          {tab === "status" && (
            <div className="grid grid-cols-2 gap-3 text-[13px] md:grid-cols-3">
              {[
                ["Planning", "approved", "/app/planning"],
                ["Dataset", "READY_WITH_WARNINGS", "/app/dataset"],
                ["Evidence", `${evPending} pending`, "/app/evidence"],
                ["Recons", `${recons.filter((r) => r.status === "exceptions").length} with exceptions`, "/app/reconciliations"],
                ["Workpapers", `${wpDone}/${workpapers.length} approved`, "/app/workpapers"],
                ["Audit pack", "blocked · 4 items", "/app/audit-pack"],
              ].map(([k, v, to]) => (
                <Link key={k} to={to} className="rounded-md border p-3 hover:border-teal/50">
                  <div className="caps">{k}</div>
                  <div className="mt-1 font-medium">{v.includes("_") ? <Pill state={v} /> : v}</div>
                </Link>
              ))}
            </div>
          )}
          {tab === "activity" && (
            <ul className="space-y-2.5">
              {activity.slice(0, 6).map((a, i) => (
                <li key={i} className="flex gap-3 text-[12px]">
                  <span className="mono w-24 shrink-0 text-muted-foreground">{a.at}</span>
                  <span>
                    <span className="font-semibold">{a.who}</span> {a.what}
                  </span>
                </li>
              ))}
            </ul>
          )}
          {tab === "team" && (
            <ul className="grid gap-2 md:grid-cols-2">
              {users.map((u) => (
                <li key={u.email} className="flex items-center gap-2.5 text-[13px]">
                  <Avatar initials={u.initials} size={6} />
                  <span className="flex-1">{u.name}</span>
                  <span className="text-[11px] text-muted-foreground">{u.role}</span>
                </li>
              ))}
            </ul>
          )}
        </Card>

        <Card title="Open review points" action={<Link to="/app/review" className="text-[12px] text-teal hover:underline">Review →</Link>}>
          <ul className="space-y-3">
            {openPoints.slice(0, 3).map((r) => (
              <li key={r.id} className="text-[12px]">
                <div className="flex items-center gap-2">
                  <Chip>{r.id}</Chip>
                  <span className="text-muted-foreground">
                    {r.raised} → {r.to}
                  </span>
                  <span className="ml-auto text-muted-foreground">{r.at}</span>
                </div>
                <p className="mt-1 line-clamp-2">{r.text}</p>
              </li>
            ))}
            {openPoints.length > 3 && <li className="text-[12px] text-muted-foreground">+{openPoints.length - 3} more in Review & controls</li>}
          </ul>
        </Card>
      </div>
    </Shell>
  );
}
