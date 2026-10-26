import { useState } from "react";
import { Link } from "wouter";
import { Shell } from "../components/shell";
import { Avatar, Card, Chip, FlowRail, PageHeader, Pill, Stat, Th, Td } from "../components/ui/bits";
import { activity, controls, reviewPoints } from "../lib/mock";
import { cn } from "@/lib/utils";
import { ArrowRight, Check, CornerDownRight, Plus, ShieldCheck } from "lucide-react";

export default function ReviewPage() {
  const [cleared, setCleared] = useState<string[]>([]);
  const st = (rp: (typeof reviewPoints)[number]) => (cleared.includes(rp.id) ? "cleared" : rp.status);
  const openN = reviewPoints.filter((r) => st(r) === "open").length;

  return (
    <Shell>
      <FlowRail active="workpapers" />
      <PageHeader
        eyebrow="Manager & partner workspace"
        title="Review & controls"
        desc="Review points raised by managers and partners on findings, workpapers and recons. Controls testing summary feeds the opinion memo. Everything is logged to the audit trail."
        actions={
          <button className="flex items-center gap-1.5 rounded-md bg-teal px-3 py-2 text-sm font-semibold text-ink-900 hover:bg-teal/90">
            <Plus className="size-4" /> Raise review point
          </button>
        }
      />

      <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-4">
        <Stat label="Open review points" value={openN} tone={openN ? "high" : "success"} sub="Block pack assembly until cleared" />
        <Stat label="Raised by partner" value={reviewPoints.filter((r) => r.raised.startsWith("CA")).length} sub="Partner comments" />
        <Stat label="Controls tested" value={controls.length} sub={`${controls.reduce((a, c) => a + c.tested, 0)} samples`} />
        <Stat label="Deficiencies" value={controls.filter((c) => c.exceptions > 0).length} tone="high" sub="To be reported to TCWG" />
      </div>

      <div className="mt-4 grid gap-4 xl:grid-cols-[1fr_1fr]">
        <Card title="Review points" pad={false}>
          <ul>
            {reviewPoints.map((rp) => {
              const s = st(rp);
              return (
                <li key={rp.id} className={cn("border-b px-4 py-3 last:border-0", s === "cleared" && "opacity-60")}>
                  <div className="flex items-start gap-3">
                    <Avatar initials={rp.raised.split(" ").map((x) => x[0]).slice(-2).join("")} size={7} />
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-2 text-[12px]">
                        <span className="font-semibold">{rp.raised}</span>
                        <span className="text-muted-foreground">→ {rp.to}</span>
                        <span className="mono text-muted-foreground">{rp.id}</span>
                        <span className="ml-auto text-muted-foreground">{rp.at}</span>
                      </div>
                      <p className="mt-1 text-[13px]">{rp.text}</p>
                      <div className="mt-2 flex flex-wrap items-center gap-2">
                        <Link to={rp.on.startsWith("F-") ? `/app/findings/${rp.on}` : "/app/workpapers"} className="flex items-center gap-1 text-[12px] text-teal hover:underline">
                          <CornerDownRight className="size-3" /> {rp.on}
                        </Link>
                        <Pill state={s} />
                        {s === "open" && (
                          <button onClick={() => setCleared((c) => [...c, rp.id])} className="ml-auto flex items-center gap-1 rounded-md border px-2 py-0.5 text-[11px] hover:bg-elevated">
                            <Check className="size-3" /> Clear
                          </button>
                        )}
                      </div>
                    </div>
                  </div>
                </li>
              );
            })}
          </ul>
        </Card>

        <div className="space-y-4">
          <Card title="Controls testing summary" pad={false}>
            <table className="w-full">
              <thead>
                <tr className="border-b">
                  <Th>Area</Th>
                  <Th>Control</Th>
                  <Th right>Tested</Th>
                  <Th right>Exc.</Th>
                  <Th>Conclusion</Th>
                </tr>
              </thead>
              <tbody>
                {controls.map((c) => (
                  <tr key={c.area} className="border-b last:border-0">
                    <Td className="font-medium">{c.area}</Td>
                    <Td className="text-muted-foreground">{c.control}</Td>
                    <Td right mono>
                      {c.tested}
                    </Td>
                    <Td right mono className={c.exceptions ? "font-semibold text-high" : "text-success"}>
                      {c.exceptions}
                    </Td>
                    <Td>
                      <Pill state={c.exceptions ? "warn" : "pass"}>{c.conclusion}</Pill>
                    </Td>
                  </tr>
                ))}
              </tbody>
            </table>
          </Card>

          <Card title="Audit activity trail" action={<Chip>WP-16</Chip>} pad={false}>
            <ul>
              {activity.map((a, i) => (
                <li key={i} className="flex items-start gap-3 border-b px-4 py-2.5 text-[12px] last:border-0">
                  <span className="mono w-24 shrink-0 text-muted-foreground">{a.at}</span>
                  <span>
                    <span className="font-semibold">{a.who}</span> {a.what}
                  </span>
                </li>
              ))}
            </ul>
          </Card>

          <Link to="/app/audit-pack" className="card rise flex items-center justify-between p-4 text-[13px] hover:border-teal/50">
            <span className="flex items-center gap-2">
              <ShieldCheck className="size-5 text-teal" />
              <span>
                <div className="font-semibold">Partner sign-off</div>
                <div className="text-[12px] text-muted-foreground">Open review points appear as blocking items on the pack</div>
              </span>
            </span>
            <ArrowRight className="size-4 text-teal" />
          </Link>
        </div>
      </div>
    </Shell>
  );
}
