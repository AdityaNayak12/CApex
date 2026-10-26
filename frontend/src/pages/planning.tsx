import { Link } from "wouter";
import { Shell } from "../components/shell";
import { Avatar, Card, Chip, PageHeader, Pill, Progress, Stat } from "../components/ui/bits";
import { entity, inr, users } from "../lib/mock";
import { ArrowRight, CalendarDays, Check } from "lucide-react";

const milestones = [
  { m: "Engagement acceptance & independence", d: "05 Sep 2026", s: "done" },
  { m: "Planning memo & materiality (WP A-1..A-3)", d: "14 Sep 2026", s: "done" },
  { m: "Data import & readiness", d: "24 Sep 2026", s: "done" },
  { m: "Scrutiny, findings, evidence", d: "05 Oct 2026", s: "current" },
  { m: "Analytics, recons, workpapers", d: "12 Oct 2026", s: "todo" },
  { m: "Partner review & pack", d: "20 Oct 2026", s: "todo" },
];

export default function PlanningPage() {
  return (
    <Shell>
      <PageHeader
        eyebrow={entity.engagementId}
        title="Engagement planning"
        desc="Scope, team, materiality and rule-pack selection. These parameters drive scrutiny thresholds and are recorded in the pack manifest."
        actions={
          <Link to="/app/import" className="flex items-center gap-1.5 rounded-md bg-teal px-3 py-2 text-sm font-semibold text-ink-900 hover:bg-teal/90">
            Go to import <ArrowRight className="size-4" />
          </Link>
        }
      />
      <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-4">
        <Stat label="Overall materiality" value={inr(entity.materiality)} sub="1% of revenue benchmark" />
        <Stat label="Performance materiality" value={inr(entity.performanceMateriality)} sub="75% of overall" />
        <Stat label="Clearly trivial" value={inr(entity.trivial)} sub="5% of overall" />
        <Stat label="Progress" value="52%" tone="teal" sub="Milestone 4 of 6" />
      </div>
      <div className="mt-4 grid gap-4 xl:grid-cols-3">
        <Card title="Timeline" pad={false}>
          <ul>
            {milestones.map((x) => (
              <li key={x.m} className="flex items-center gap-3 border-b px-4 py-3 text-[13px] last:border-0">
                <span className={x.s === "done" ? "flex size-5 items-center justify-center rounded-full bg-success/20 text-success" : x.s === "current" ? "size-5 rounded-full border-2 border-teal" : "size-5 rounded-full border border-dashed"}>{x.s === "done" && <Check className="size-3" />}</span>
                <span className="flex-1">{x.m}</span>
                <span className="mono flex items-center gap-1 text-[11px] text-muted-foreground">
                  <CalendarDays className="size-3" /> {x.d}
                </span>
              </li>
            ))}
          </ul>
        </Card>
        <Card title="Team & roles" pad={false}>
          <ul>
            {users.map((u) => (
              <li key={u.name} className="flex items-center gap-3 border-b px-4 py-3 text-[13px] last:border-0">
                <Avatar initials={u.initials} size={7} />
                <div className="flex-1">
                  <div className="font-medium">{u.name}</div>
                  <div className="text-[12px] text-muted-foreground">{u.email}</div>
                </div>
                <Pill state={u.role === "Partner" ? "ink" : u.role === "Client" ? "low" : "teal"}>{u.role}</Pill>
              </li>
            ))}
          </ul>
        </Card>
        <div className="space-y-4">
          <Card title="Rule packs in scope">
            <div className="flex flex-wrap gap-1.5">
              {entity.rulePacks.map((p) => (
                <Chip key={p} className="border-teal/40 text-teal">
                  {p}
                </Chip>
              ))}
            </div>
            <p className="mt-3 text-[12px] text-muted-foreground">Manufacturing pack enabled based on sector. Forensic pack always on for private limited companies above ₹50 Cr turnover per firm policy.</p>
          </Card>
          <Card title="Risk areas">
            {[
              ["Revenue cut-off", 80],
              ["Inventory valuation", 70],
              ["Related parties", 60],
              ["Going concern", 55],
              ["Payables completeness", 40],
            ].map(([k, v]) => (
              <div key={String(k)} className="mb-2">
                <div className="flex justify-between text-[12px]">
                  <span>{k}</span>
                  <span className="mono text-muted-foreground">{v}</span>
                </div>
                <Progress value={Number(v)} tone={Number(v) >= 70 ? "high" : "teal"} className="mt-1" />
              </div>
            ))}
          </Card>
        </div>
      </div>
    </Shell>
  );
}
