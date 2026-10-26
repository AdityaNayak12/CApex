import { useState } from "react";
import { Card } from "../components/ui/bits";
import { ModuleShell, UploadStep, DataTable, Flag, Drawer, KV, Money, SummaryStat, Callout, SegTabs, ExportButton, type Col } from "../components/module";
import { payroll, evalPayroll, pfRules } from "../lib/mock-tax";

const steps = ["Input", "Results", "Exceptions", "Summary"];
type View = "pf" | "esic";
type Row = ReturnType<typeof evalPayroll>;

export default function PfEsicPage() {
  const [ran, setRan] = useState(false);
  const [view, setView] = useState<View>("pf");
  const [sel, setSel] = useState<Row | null>(null);

  const rows = payroll.map(evalPayroll);
  const exceptions = rows.filter((r) => !r.flags[0].startsWith("OK"));
  const totDisallow = rows.reduce((a, r) => a + r.disallow, 0);
  const tot7Q = rows.reduce((a, r) => a + r.int7Q, 0);
  const tot14B = rows.reduce((a, r) => a + r.dmg14B, 0);
  const totEsicInt = rows.reduce((a, r) => a + r.esicInt, 0);
  const totPf = rows.reduce((a, r) => a + r.ecrEE + r.ecrER, 0);
  const totEsic = rows.reduce((a, r) => a + r.esicChallan, 0);

  const pfCols: Col<Row>[] = [
    { key: "month", label: "Month", mono: true },
    { key: "headcount", label: "Staff", right: true, mono: true },
    { key: "pfWages", label: "PF wages", right: true, render: (r) => <Money n={r.pfWages} /> },
    { key: "pfEE", label: "Payroll · EE+ER", right: true, render: (r) => <Money n={r.pfEE + r.pfER} /> },
    { key: "ecrEE", label: "ECR · EE+ER", right: true, render: (r) => <Money n={r.ecrEE + r.ecrER} tone={r.mismatch ? "high" : undefined} /> },
    { key: "pfPaid", label: "Due → paid", render: (r) => <span className={`mono whitespace-nowrap text-[12px] ${r.pfLate ? "text-high" : ""}`}>{r.due.slice(0, 6)} → {r.pfPaid ?? "Unpaid"}</span> },
    { key: "flags", label: "Status", render: (r) => { const fs = r.flags.filter((f) => !f.startsWith("ESIC")); return <div className="flex flex-wrap gap-1">{(fs.length ? fs : ["OK · paid on time"]).map((f) => <Flag key={f} f={f} />)}</div>; } },
  ];
  const esicCols: Col<Row>[] = [
    { key: "month", label: "Month", mono: true },
    { key: "esicCovered", label: "Covered", right: true, mono: true },
    { key: "esicWages", label: "ESIC wages", right: true, render: (r) => <Money n={r.esicWages} /> },
    { key: "esicEE", label: "EE 0.75%", right: true, render: (r) => <Money n={r.esicEE} /> },
    { key: "esicER", label: "ER 3.25%", right: true, render: (r) => <Money n={r.esicER} /> },
    { key: "esicChallan", label: "Challan", right: true, render: (r) => <Money n={r.esicChallan} /> },
    { key: "esicPaid", label: "Due → paid", render: (r) => <span className={`mono whitespace-nowrap text-[12px] ${r.esicLate ? "text-high" : ""}`}>{r.due.slice(0, 6)} → {r.esicPaid ?? "Unpaid"}</span> },
    { key: "flags", label: "Status", render: (r) => <Flag f={r.esicLate ? `ESIC late · ${r.esicLate}d` : "OK · paid on time"} /> },
  ];

  return (
    <ModuleShell code="M12" title="ESIC & PF compliance" desc="Payroll register against EPFO ECR and ESIC challans, month by month. Flags late deposits, computes 7Q interest and 14B damages, and quantifies the Sec 36(1)(va) / 43B disallowance." steps={steps} exportName="M12_PF_ESIC_compliance.xlsx" initialStep={ran ? 1 : 0}>
      {(nav) => (
        <>
          {nav.step === 0 && (
            <UploadStep
              inputs={[
                { key: "pay", label: "Payroll register", desc: "Month-wise wages, PF and ESIC wages, employee & employer shares", formats: "Excel · CSV (GreytHR / Keka export)", sample: "Payroll_Register_FY26.xlsx", rows: 2268 },
                { key: "ecr", label: "EPFO ECR files + challans", desc: "Monthly ECR text files and TRRN payment receipts", formats: "TXT · PDF", sample: "ECR_FY26.zip", rows: 12 },
                { key: "esic", label: "ESIC contribution challans", desc: "Monthly ESIC challans with payment date", formats: "PDF · Excel", sample: "ESIC_Challans_FY26.pdf", rows: 12 },
                { key: "led", label: "PF / ESIC payable ledgers", desc: "From books, to tie challans to ledger", formats: "Tally XML · Excel", sample: "Statutory_Dues_FY26.xlsx", rows: 96, optional: true },
              ]}
              runLabel="Check contributions"
              note="Due date is the 15th of the following month. PF interest u/s 7Q at 12% p.a. for days of delay; damages u/s 14B at 5% p.a. for delays under two months. Employee share paid late is disallowed u/s 36(1)(va) (Checkmate Services, SC 2022); employer share follows 43B."
              onRun={() => {
                setRan(true);
                nav.go(1);
              }}
              extra={
                <div className="grid gap-2 text-[12px] sm:grid-cols-2">
                  {pfRules.slice(0, 4).map((r) => (
                    <div key={r.k}>
                      <span className="text-muted-foreground">{r.k} · </span>
                      {r.v}
                    </div>
                  ))}
                </div>
              }
            />
          )}

          {nav.step === 1 && (
            <div className="space-y-4">
              <SegTabs cur={view} set={setView} tabs={[{ key: "pf", label: "Provident fund · payroll vs ECR", count: 12 }, { key: "esic", label: "ESIC · payroll vs challan", count: 12 }]} />
              <Card pad={false}>
                <DataTable cols={view === "pf" ? pfCols : esicCols} rows={rows} onRow={setSel} selectedId={sel?.id} limit={12} />
              </Card>
            </div>
          )}

          {nav.step === 2 && (
            <div className="space-y-4">
              <Card title={`Months with exceptions · ${exceptions.length}`} pad={false} action={<ExportButton name="M12_exceptions.xlsx" small label="Export" />}>
                <DataTable
                  cols={[
                    { key: "month", label: "Month", mono: true },
                    { key: "flags", label: "Flags", render: (r) => <div className="flex flex-wrap gap-1">{r.flags.map((f) => <Flag key={f} f={f} />)}</div> },
                    { key: "int7Q", label: "7Q interest", right: true, render: (r) => (r.int7Q ? <Money n={r.int7Q} tone="high" /> : <span className="text-muted-foreground">—</span>) },
                    { key: "dmg14B", label: "14B damages", right: true, render: (r) => (r.dmg14B ? <Money n={r.dmg14B} tone="high" /> : <span className="text-muted-foreground">—</span>) },
                    { key: "esicInt", label: "ESIC interest", right: true, render: (r) => (r.esicInt ? <Money n={r.esicInt} tone="high" /> : <span className="text-muted-foreground">—</span>) },
                    { key: "disallow", label: "36(1)(va) disallowance", right: true, render: (r) => (r.disallow ? <Money n={r.disallow} tone="critical" /> : <span className="text-muted-foreground">—</span>) },
                  ]}
                  rows={exceptions}
                  onRow={setSel}
                  selectedId={sel?.id}
                />
              </Card>
              <div className="grid gap-3 lg:grid-cols-2">
                <Callout tone="critical" title="Employee share deposited late">
                  <Money n={totDisallow} /> of employee PF/ESIC contribution was deposited after the statutory due date. Disallowed u/s 36(1)(va) even if paid before the ITR due date. Report in 3CD clause 20(b).
                </Callout>
                <Callout tone="high" title="Payroll ≠ ECR · Aug 2025">
                  Payroll shows PF wages for 187 employees; the ECR covers 186 (one new joiner, UAN generated in Sep). ₹2,400 short-remitted — pay via supplementary ECR with 7Q interest.
                </Callout>
              </div>
            </div>
          )}

          {nav.step === 3 && (
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
              <SummaryStat label="PF remitted (ECR)" value={<Money n={totPf} />} sub="12 ECRs · 190 employees in Mar 2026" />
              <SummaryStat label="ESIC remitted" value={<Money n={totEsic} />} sub="64 covered employees · ≤ ₹21,000" />
              <SummaryStat label="36(1)(va) disallowance" value={<Money n={totDisallow} />} sub={`${exceptions.filter((r) => r.pfLate || r.esicLate).length} late months`} tone="critical" />
              <SummaryStat label="Interest & damages" value={<Money n={tot7Q + tot14B + totEsicInt} />} sub={`7Q ₹${tot7Q.toLocaleString("en-IN")} · 14B ₹${tot14B.toLocaleString("en-IN")} · ESIC ₹${totEsicInt.toLocaleString("en-IN")}`} tone="high" />
              <div className="sm:col-span-2 lg:col-span-4">
                <Card title="Rules applied">
                  <dl className="grid gap-x-6 gap-y-2 text-[12px] sm:grid-cols-2">
                    {pfRules.map((r) => (
                      <div key={r.k} className="flex gap-2">
                        <dt className="w-28 shrink-0 text-muted-foreground">{r.k}</dt>
                        <dd>{r.v}</dd>
                      </div>
                    ))}
                  </dl>
                </Card>
              </div>
              <div className="sm:col-span-2 lg:col-span-4">
                <Callout tone="teal" title="Feeds into">
                  Form 3CD clause 20(b) (employee contributions), clause 26 (43B), Statutory dues head TB-07 in M11, and the audit pack's tax-disallowance schedule.
                </Callout>
              </div>
            </div>
          )}

          <Drawer open={!!sel} onClose={() => setSel(null)} title={sel ? `PF & ESIC · ${sel.month}` : ""} sub={sel ? `${sel.headcount} employees · ${sel.esicCovered} ESIC-covered` : ""}>
            {sel && (
              <div className="space-y-4">
                <div className="flex flex-wrap gap-1">{sel.flags.map((f) => <Flag key={f} f={f} />)}</div>
                <KV
                  rows={[
                    ["PF wages", <Money n={sel.pfWages} />],
                    ["PF · payroll", <Money n={sel.pfEE + sel.pfER} />],
                    ["PF · ECR", <Money n={sel.ecrEE + sel.ecrER} tone={sel.mismatch ? "high" : undefined} />],
                    ["PF paid", <span className={sel.pfLate ? "text-high" : ""}>{sel.pfPaid ?? "Unpaid"}{sel.pfLate ? ` · ${sel.pfLate} day(s) late` : ""}</span>],
                    ["ESIC wages", <Money n={sel.esicWages} />],
                    ["ESIC challan", <Money n={sel.esicChallan} />],
                    ["ESIC paid", <span className={sel.esicLate ? "text-high" : ""}>{sel.esicPaid ?? "Unpaid"}{sel.esicLate ? ` · ${sel.esicLate} day(s) late` : ""}</span>],
                    ["Due date", sel.due],
                  ]}
                />
                {(sel.int7Q > 0 || sel.esicInt > 0) && (
                  <div className="rounded-md border bg-elevated p-3 text-[12px]">
                    <div className="caps mb-1">Interest working</div>
                    {sel.int7Q > 0 && (
                      <div className="mono">
                        7Q · ₹{(sel.ecrEE + sel.ecrER).toLocaleString("en-IN")} × 12% × {sel.pfLate}/365 = ₹{sel.int7Q.toLocaleString("en-IN")}
                      </div>
                    )}
                    {sel.dmg14B > 0 && (
                      <div className="mono">
                        14B · ₹{(sel.ecrEE + sel.ecrER).toLocaleString("en-IN")} × 5% × {sel.pfLate}/365 = ₹{sel.dmg14B.toLocaleString("en-IN")}
                      </div>
                    )}
                    {sel.esicInt > 0 && (
                      <div className="mono">
                        ESIC 39(5) · ₹{sel.esicChallan.toLocaleString("en-IN")} × 12% × {sel.esicLate}/365 = ₹{sel.esicInt.toLocaleString("en-IN")}
                      </div>
                    )}
                  </div>
                )}
                {sel.disallow > 0 && (
                  <div className="rounded-md border border-critical/40 bg-critical/10 p-3 text-[12px]">
                    <div className="caps mb-1 text-critical">Disallowance u/s 36(1)(va)</div>
                    Employee share <Money n={sel.disallow} tone="critical" /> deposited after the due date. Employer share is allowed u/s 43B if paid before the ITR due date.
                  </div>
                )}
                {sel.mismatch !== 0 && (
                  <div className="rounded-md border p-3 text-[12px]">
                    <div className="caps mb-1">Payroll vs ECR</div>
                    Payroll deducted ₹{sel.pfEE.toLocaleString("en-IN")} (employee) but the ECR remits ₹{sel.ecrEE.toLocaleString("en-IN")}. Difference ₹{sel.mismatch.toLocaleString("en-IN")} × 2 = ₹{(sel.mismatch * 2).toLocaleString("en-IN")} short-remitted.
                  </div>
                )}
              </div>
            )}
          </Drawer>
        </>
      )}
    </ModuleShell>
  );
}
