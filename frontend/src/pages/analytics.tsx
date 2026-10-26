import { useState } from "react";
import { Link } from "wouter";
import { Shell } from "../components/shell";
import { Card, Chip, FlowRail, PageHeader, Pill, Progress, Stat, Th, Td } from "../components/ui/bits";
import { ageingReceivables, crore, inr, monthlyTrend, scheduleIII } from "../lib/mock";
import { cn } from "@/lib/utils";
import { ArrowRight, Download, Info } from "lucide-react";

const tabs = ["Schedule III", "Ageing", "Trends", "Ratios"] as const;

export default function AnalyticsPage() {
  const [tab, setTab] = useState<(typeof tabs)[number]>("Schedule III");
  const assets = scheduleIII.slice(0, 5);
  const liabs = scheduleIII.slice(5);
  const totalA = assets.reduce((a, x) => a + x.cy, 0);
  const totalL = liabs.reduce((a, x) => a + x.cy, 0);
  const totalAg = ageingReceivables.reduce((a, x) => a + x.amount, 0);

  return (
    <Shell>
      <FlowRail active="analytics" />
      <PageHeader
        eyebrow="Step 8 of the flow"
        title="Analytics"
        desc="Deterministic computations over the canonical journal: Schedule III mapping, ageing, monthly trends and ratios. Every number links back to ledger lines."
        actions={
          <>
            <button className="flex items-center gap-1.5 rounded-md border px-3 py-2 text-sm hover:bg-elevated">
              <Download className="size-4" /> Export workpaper
            </button>
            <Link to="/app/reconciliations" className="flex items-center gap-1.5 rounded-md bg-teal px-3 py-2 text-sm font-semibold text-ink-900 hover:bg-teal/90">
              Reconciliations <ArrowRight className="size-4" />
            </Link>
          </>
        }
      />

      <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-4">
        <Stat label="Total assets" value={crore(totalA)} sub="As at 31 Mar 2026" />
        <Stat label="Revenue FY26" value="₹56.28 Cr" tone="teal" sub="+9.4% vs FY25" />
        <Stat label="Receivables > 180 days" value={inr(3500000)} tone="high" sub="4.9% of trade receivables" />
        <Stat label="Schedule III mapped" value="98.2%" tone="success" sub="2 heads with unmapped ledgers" />
      </div>

      <div className="mt-4 flex gap-1 rounded-[10px] border bg-card p-1 w-fit">
        {tabs.map((t) => (
          <button key={t} onClick={() => setTab(t)} className={cn("rounded-md px-3 py-1.5 text-[13px]", tab === t ? "bg-teal/15 font-semibold text-teal" : "text-muted-foreground hover:bg-elevated")}>
            {t}
          </button>
        ))}
      </div>

      {tab === "Schedule III" && (
        <div className="mt-4 grid gap-4 xl:grid-cols-2">
          <ScheduleTable title="Assets" rows={assets} total={totalA} />
          <ScheduleTable title="Equity & liabilities" rows={liabs} total={totalL} />
          <Card className="xl:col-span-2" title="Mapping exceptions" action={<Pill state="warn">2 heads</Pill>}>
            <ul className="grid gap-2 text-[12px] md:grid-cols-2">
              <li className="flex items-start gap-2 rounded-md border p-3">
                <Info className="mt-0.5 size-4 text-high" />
                <div>
                  <div className="font-medium">Other current assets · 8% unmapped</div>
                  <div className="text-muted-foreground">3 ledgers (₹9.9L): "Misc Receivable", "Advance - Staff Old", "Deposit - Sundry". Map to a Schedule III note or split.</div>
                  <Link to="/app/workpapers" className="mt-1 inline-block text-teal hover:underline">
                    Open WP-05 →
                  </Link>
                </div>
              </li>
              <li className="flex items-start gap-2 rounded-md border p-3">
                <Info className="mt-0.5 size-4 text-high" />
                <div>
                  <div className="font-medium">Other current liabilities · 12% unmapped</div>
                  <div className="text-muted-foreground">"Suspense A/c" ₹58,300 and "Audit fee payable (old)". Suspense links to finding F-0021.</div>
                  <Link to="/app/findings/F-0021" className="mt-1 inline-block text-teal hover:underline">
                    Open F-0021 →
                  </Link>
                </div>
              </li>
            </ul>
          </Card>
        </div>
      )}

      {tab === "Ageing" && (
        <div className="mt-4 grid gap-4 xl:grid-cols-[1fr_380px]">
          <Card title="Trade receivables ageing · 31 Mar 2026" action={<span className="mono text-[12px] text-muted-foreground">Total {crore(totalAg)}</span>}>
            <div className="flex h-56 items-end gap-3 border-b px-2 pb-2">
              {ageingReceivables.map((b, i) => {
                const h = (b.amount / ageingReceivables[0].amount) * 100;
                const risky = i >= 3;
                return (
                  <div key={b.bucket} className="group flex flex-1 flex-col items-center justify-end gap-1">
                    <div className="mono text-[11px] text-muted-foreground opacity-0 transition-opacity group-hover:opacity-100">{crore(b.amount)}</div>
                    <div className={cn("w-full rounded-t-md transition-all", risky ? "bg-high" : "bg-teal")} style={{ height: `${h}%` }} />
                  </div>
                );
              })}
            </div>
            <div className="flex gap-3 px-2 pt-2">
              {ageingReceivables.map((b) => (
                <div key={b.bucket} className="mono flex-1 text-center text-[11px] text-muted-foreground">
                  {b.bucket}
                </div>
              ))}
            </div>
            <table className="mt-4 w-full">
              <thead>
                <tr className="border-b">
                  <Th>Bucket (days)</Th>
                  <Th right>Amount</Th>
                  <Th right>% of total</Th>
                  <Th>Share</Th>
                  <Th>Schedule III class</Th>
                </tr>
              </thead>
              <tbody>
                {ageingReceivables.map((b, i) => (
                  <tr key={b.bucket} className="border-b last:border-0">
                    <Td mono>{b.bucket}</Td>
                    <Td right mono>
                      {inr(b.amount)}
                    </Td>
                    <Td right mono>
                      {((b.amount / totalAg) * 100).toFixed(1)}%
                    </Td>
                    <Td>
                      <Progress value={(b.amount / totalAg) * 100} tone={i >= 3 ? "high" : "teal"} />
                    </Td>
                    <Td className="text-muted-foreground">{i < 2 ? "Undisputed · < 6 months" : i < 4 ? "Undisputed · 6m–1y" : i === 4 ? "Undisputed · 1–2 years" : "Doubtful · > 2 years"}</Td>
                  </tr>
                ))}
              </tbody>
            </table>
          </Card>
          <div className="space-y-4">
            <Card title="Top overdue parties">
              {[
                ["Tata AutoComp Systems", 2840000, 212],
                ["Bharat Forge Ltd", 1720000, 194],
                ["Endurance Technologies", 980000, 388],
                ["Minda Industries", 640000, 181],
              ].map(([n, a, d]) => (
                <div key={String(n)} className="flex items-center justify-between border-b py-2 text-[12px] last:border-0">
                  <div>
                    <div className="font-medium">{n}</div>
                    <div className="text-muted-foreground">{d} days</div>
                  </div>
                  <span className="mono">{inr(Number(a))}</span>
                </div>
              ))}
            </Card>
            <Card title="Payables ageing">
              <div className="text-[12px] text-muted-foreground">Trade payables {crore(84900000)} · MSME split 31% / 69%</div>
              <div className="mt-2 flex h-3 overflow-hidden rounded-full">
                <div className="bg-teal" style={{ width: "58%" }} />
                <div className="bg-teal/60" style={{ width: "24%" }} />
                <div className="bg-high" style={{ width: "13%" }} />
                <div className="bg-critical" style={{ width: "5%" }} />
              </div>
              <div className="mt-2 grid grid-cols-4 gap-1 text-[10px] text-muted-foreground">
                <span>&lt; 1y 58%</span>
                <span>1–2y 24%</span>
                <span>2–3y 13%</span>
                <span>&gt; 3y 5%</span>
              </div>
            </Card>
          </div>
        </div>
      )}

      {tab === "Trends" && (
        <div className="mt-4 grid gap-4 xl:grid-cols-[1fr_340px]">
          <Card title="Monthly revenue vs expenses · ₹ lakh" action={<div className="flex items-center gap-3 text-[11px] text-muted-foreground"><span className="flex items-center gap-1"><span className="size-2 rounded-sm bg-teal" /> Revenue</span><span className="flex items-center gap-1"><span className="size-2 rounded-sm bg-muted-foreground/50" /> Expenses</span></div>}>
            <TrendChart />
            <div className="mt-3 grid gap-2 text-[12px] md:grid-cols-3">
              <div className="rounded-md border border-high/40 bg-high/5 p-2">
                <div className="font-medium">Mar 2026 spike +32%</div>
                <div className="text-muted-foreground">Revenue ₹58.4L vs 12-month mean ₹46.9L. Year-end cut-off testing recommended.</div>
              </div>
              <div className="rounded-md border border-high/40 bg-high/5 p-2">
                <div className="font-medium">Nov 2025 margin dip</div>
                <div className="text-muted-foreground">Expenses at 97.6% of revenue. Coincides with F-0031 duplicate payment.</div>
              </div>
              <div className="rounded-md border p-2">
                <div className="font-medium">Oct–Dec yield drop</div>
                <div className="text-muted-foreground">
                  See{" "}
                  <Link to="/app/findings/F-0019" className="text-teal hover:underline">
                    F-0019
                  </Link>{" "}
                  yield variance.
                </div>
              </div>
            </div>
          </Card>
          <Card title="Movement vs prior year">
            {scheduleIII.slice(0, 6).map((s) => {
              const d = ((s.cy - s.py) / s.py) * 100;
              return (
                <div key={s.head} className="flex items-center justify-between border-b py-2 text-[12px] last:border-0">
                  <span className="truncate">{s.head}</span>
                  <span className={cn("mono", Math.abs(d) > 15 ? "text-high" : "text-muted-foreground")}>
                    {d > 0 ? "+" : ""}
                    {d.toFixed(1)}%
                  </span>
                </div>
              );
            })}
          </Card>
        </div>
      )}

      {tab === "Ratios" && (
        <div className="mt-4 grid gap-4 md:grid-cols-2 xl:grid-cols-3">
          {[
            ["Current ratio", "0.87", "1.12", "SA 570 indicator · F-0025", "high"],
            ["Debt-equity", "0.89", "1.07", "Improving", "success"],
            ["Debtor days", "46.6", "44.1", "Within sector band 40–55", "teal"],
            ["Creditor days", "71.2", "58.9", "Stretching · MSME 45-day check", "high"],
            ["Inventory days", "78.4", "74.0", "Q4 count pending (EV-0118)", "teal"],
            ["Gross margin", "27.8%", "26.9%", "Stable", "success"],
            ["Net margin", "8.1%", "7.4%", "Stable", "success"],
            ["Return on equity", "12.6%", "11.8%", "Stable", "success"],
            ["Interest coverage", "3.4×", "2.9×", "Improving", "success"],
          ].map(([k, cy, py, note, tone]) => (
            <div key={String(k)} className="card rise p-4">
              <div className="caps">{k}</div>
              <div className="mt-2 flex items-baseline gap-3">
                <span className="mono text-2xl font-semibold">{cy}</span>
                <span className="mono text-[12px] text-muted-foreground">PY {py}</span>
              </div>
              <div className="mt-2 flex items-center gap-2 text-[12px]">
                <Pill state={tone === "high" ? "High" : tone === "success" ? "pass" : "Medium"}>{tone === "high" ? "attention" : tone === "success" ? "ok" : "monitor"}</Pill>
                <span className="text-muted-foreground">{note}</span>
              </div>
            </div>
          ))}
        </div>
      )}
    </Shell>
  );
}

function ScheduleTable({ title, rows, total }: { title: string; rows: typeof scheduleIII; total: number }) {
  return (
    <Card title={title} action={<Chip>Div II · Ind AS</Chip>} pad={false}>
      <table className="w-full">
        <thead>
          <tr className="border-b">
            <Th>Head</Th>
            <Th right>31 Mar 2026</Th>
            <Th right>31 Mar 2025</Th>
            <Th right>Δ%</Th>
            <Th>Mapped</Th>
          </tr>
        </thead>
        <tbody>
          {rows.map((s) => {
            const d = ((s.cy - s.py) / s.py) * 100;
            return (
              <tr key={s.head} className="border-b hover:bg-elevated/60">
                <Td>{s.head}</Td>
                <Td right mono>
                  {inr(s.cy)}
                </Td>
                <Td right mono className="text-muted-foreground">
                  {inr(s.py)}
                </Td>
                <Td right mono className={Math.abs(d) > 15 ? "text-high" : ""}>
                  {d > 0 ? "+" : ""}
                  {d.toFixed(1)}%
                </Td>
                <Td>
                  <div className="flex items-center gap-2">
                    <Progress value={s.mapped} tone={s.mapped === 100 ? "success" : "high"} className="w-16" />
                    <span className="mono text-[11px] text-muted-foreground">{s.mapped}%</span>
                  </div>
                </Td>
              </tr>
            );
          })}
          <tr className="bg-elevated/40 font-semibold">
            <Td>Total</Td>
            <Td right mono>
              {inr(total)}
            </Td>
            <Td right mono className="text-muted-foreground">
              {inr(rows.reduce((a, x) => a + x.py, 0))}
            </Td>
            <Td />
            <Td />
          </tr>
        </tbody>
      </table>
    </Card>
  );
}

function TrendChart() {
  const w = 720;
  const h = 220;
  const pad = 28;
  const max = 60;
  const x = (i: number) => pad + (i / (monthlyTrend.length - 1)) * (w - pad * 2);
  const y = (v: number) => h - pad - (v / max) * (h - pad * 2);
  const path = (k: "rev" | "exp") => monthlyTrend.map((m, i) => `${i === 0 ? "M" : "L"}${x(i)},${y(m[k])}`).join(" ");
  return (
    <svg viewBox={`0 0 ${w} ${h}`} className="w-full">
      {[0, 20, 40, 60].map((g) => (
        <g key={g}>
          <line x1={pad} x2={w - pad} y1={y(g)} y2={y(g)} className="stroke-border" strokeDasharray="3 3" />
          <text x={4} y={y(g) + 3} className="mono fill-muted-foreground" fontSize={9}>
            {g}
          </text>
        </g>
      ))}
      <path d={path("exp")} fill="none" className="stroke-muted-foreground/50" strokeWidth={2} />
      <path d={`${path("rev")} L${x(11)},${y(0)} L${x(0)},${y(0)} Z`} className="fill-teal/10" />
      <path d={path("rev")} fill="none" className="stroke-teal" strokeWidth={2.5} />
      {monthlyTrend.map((m, i) => (
        <g key={m.m}>
          <circle cx={x(i)} cy={y(m.rev)} r={i === 11 || i === 7 ? 5 : 3} className={i === 11 || i === 7 ? "fill-high" : "fill-teal"} />
          <text x={x(i)} y={h - 8} textAnchor="middle" className="mono fill-muted-foreground" fontSize={10}>
            {m.m}
          </text>
        </g>
      ))}
    </svg>
  );
}
