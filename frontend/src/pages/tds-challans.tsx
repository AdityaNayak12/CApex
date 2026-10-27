import { useState } from "react";
import { Card } from "../components/ui/bits";
import { ModuleShell, UploadStep, DataTable, Flag, Drawer, KV, Money, SummaryStat, Callout, SegTabs, ExportButton, type Col } from "../components/module";
import { tdsMonths, challans, interest201, type TdsMonth, type Challan } from "../lib/mock-tax";

const steps = ["Input", "Results", "Exceptions", "Summary"];
type View = "months" | "challans";

type MonthRow = TdsMonth & { id: string; unpaid: number; retDiff: number; interest: number; flag: string };

const evalMonth = (m: TdsMonth): MonthRow => {
  const unpaid = m.books - m.challan;
  const retDiff = m.challan - m.ret;
  const interest = interest201(m);
  let flag = "OK · paid on time";
  if (unpaid > 0 && m.lateDays > 0) flag = "Unpaid + late";
  else if (unpaid > 0) flag = "Unpaid · short deposit";
  else if (m.lateDays > 0) flag = `Late · ${m.lateDays}d`;
  else if (retDiff !== 0) flag = "Return ≠ challan";
  return { ...m, id: m.month, unpaid, retDiff, interest, flag };
};

export default function TdsChallansPage() {
  const [ran, setRan] = useState(false);
  const [view, setView] = useState<View>("months");
  const [sel, setSel] = useState<MonthRow | null>(null);
  const [selC, setSelC] = useState<Challan | null>(null);

  const months = tdsMonths.map(evalMonth);
  const exceptions = months.filter((m) => !m.flag.startsWith("OK"));
  const unmapped = challans.filter((c) => !c.mapped);
  const totBooks = months.reduce((a, m) => a + m.books, 0);
  const totChallan = months.reduce((a, m) => a + m.challan, 0);
  const totInterest = months.reduce((a, m) => a + m.interest, 0);
  const totUnpaid = months.reduce((a, m) => a + Math.max(0, m.unpaid), 0);

  const mCols: Col<MonthRow>[] = [
    { key: "month", label: "Month", mono: true },
    { key: "books", label: "TDS · books", right: true, render: (m) => <Money n={m.books} /> },
    { key: "challan", label: "Challan paid", right: true, render: (m) => <Money n={m.challan} /> },
    { key: "ret", label: "Per 26Q/24Q", right: true, render: (m) => <Money n={m.ret} /> },
    { key: "paid", label: "Due → paid", render: (m) => <span className={`mono whitespace-nowrap text-[12px] ${m.lateDays ? "text-high" : ""}`}>{m.due.slice(0, 6)} → {m.paid}</span> },
    { key: "interest", label: "201(1A) interest", right: true, render: (m) => (m.interest ? <Money n={m.interest} tone="high" /> : <span className="text-muted-foreground">—</span>) },
    { key: "flag", label: "Status", render: (m) => <Flag f={m.flag} /> },
  ];
  const cCols: Col<Challan>[] = [
    { key: "date", label: "Date", mono: true, render: (c) => <span className="mono whitespace-nowrap">{c.date}</span> },
    { key: "cin", label: "CIN / BSR", render: (c) => <div className="mono text-[12px]"><div>{c.cin}</div><div className="text-muted-foreground">BSR {c.bsr}</div></div> },
    { key: "section", label: "Section", mono: true },
    { key: "amount", label: "Amount", right: true, render: (c) => <Money n={c.amount} /> },
    { key: "month", label: "Mapped to", mono: true },
    { key: "mapped", label: "Status", render: (c) => <Flag f={c.mapped ? (c.note ? "OK · see note" : "Matched") : "Unmapped challan"} /> },
  ];

  return (
    <ModuleShell code="M10" title="TDS challan vs booked" desc="Month-wise TDS per books against challans deposited (CIN/BSR) and the amounts reported in 26Q/24Q. Computes late-deposit interest u/s 201(1A) and flags unpaid or unmapped challans." steps={steps} exportName="M10_TDS_challan_recon.xlsx" initialStep={ran ? 1 : 0}>
      {(nav) => (
        <>
          {nav.step === 0 && (
            <UploadStep
              inputs={[
                { key: "tds", label: "TDS payable ledger", desc: "Month-wise TDS deducted per books, section-wise", formats: "Tally XML · Excel", sample: "TDS_Payable_FY26.xlsx", rows: 1204 },
                { key: "ch", label: "Challans (OLTAS / CSI file)", desc: "CIN, BSR code, tender date, section, amount", formats: "CSI · Excel · PDF counterfoils", sample: "OLTAS_Challans_FY26.csi", rows: 14 },
                { key: "ret", label: "26Q / 24Q filed returns", desc: "Quarterly statements or TRACES conso file", formats: "TXT · Conso · PDF", sample: "26Q_24Q_Q1-Q4_FY26.zip", rows: 8 },
              ]}
              runLabel="Match challans"
              note="Challans map to months by tender date and section. Due date is the 7th of the following month (30 April for March). Interest u/s 201(1A)(ii): 1.5% per month or part thereof from the date of deduction to the date of deposit."
              onRun={() => {
                setRan(true);
                nav.go(1);
              }}
            />
          )}

          {nav.step === 1 && (
            <div className="space-y-4">
              <SegTabs cur={view} set={setView} tabs={[{ key: "months", label: "Month-wise · books vs challan vs return", count: 12 }, { key: "challans", label: "Challan register", count: challans.length }]} />
              {view === "months" && (
                <Card pad={false}>
                  <DataTable cols={mCols} rows={months} onRow={setSel} selectedId={sel?.id} limit={12} />
                </Card>
              )}
              {view === "challans" && (
                <Card pad={false}>
                  <DataTable cols={cCols} rows={challans} onRow={setSelC} selectedId={selC?.id} limit={14} />
                </Card>
              )}
            </div>
          )}

          {nav.step === 2 && (
            <div className="space-y-4">
              <Card title={`Months with exceptions · ${exceptions.length}`} pad={false} action={<ExportButton name="M10_exceptions.xlsx" small label="Export" />}>
                <DataTable cols={mCols} rows={exceptions} onRow={setSel} selectedId={sel?.id} />
              </Card>
              <Card title={`Unmapped challans · ${unmapped.length}`} pad={false}>
                <DataTable cols={cCols} rows={unmapped} onRow={setSelC} selectedId={selC?.id} empty="Every challan maps to a month." />
              </Card>
              <div className="grid gap-3 lg:grid-cols-2">
                <Callout tone="critical" title="Unpaid TDS · Sec 40(a)(ia) exposure">
                  <Money n={totUnpaid} /> deducted in Aug 2025 and Mar 2026 is not deposited. If not paid before the ITR due date, 30% of the underlying expense is disallowed. Also feeds 3CD clause 34(a).
                </Callout>
                <Callout tone="high" title="Section mismatch">
                  Challan C-14 (₹18,600, 194C) has no 194C deduction in books; the books show 194J for the same party. Correct the return via TRACES challan correction rather than paying again.
                </Callout>
              </div>
            </div>
          )}

          {nav.step === 3 && (
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
              <SummaryStat label="TDS per books" value={<Money n={totBooks} />} sub="12 months · 26Q + 24Q" />
              <SummaryStat label="Deposited" value={<Money n={totChallan} />} sub={`${challans.filter((c) => c.mapped).length} challans mapped`} tone="success" />
              <SummaryStat label="Unpaid" value={<Money n={totUnpaid} />} sub="Aug 2025 ₹40,000 · Mar 2026 ₹30,000" tone="critical" />
              <SummaryStat label="Interest u/s 201(1A)" value={<Money n={totInterest} />} sub={`${months.filter((m) => m.lateDays).length} late deposits · 1.5% p.m.`} tone="high" />
              <div className="sm:col-span-2 lg:col-span-4">
                <Callout tone="teal" title="Feeds into">
                  Form 3CD clause 34(c) (interest payable), clause 26 (43B), Statutory dues head TB-07 in M11, and finding F-TDS-03.
                </Callout>
              </div>
            </div>
          )}

          <Drawer open={!!sel} onClose={() => setSel(null)} title={sel ? `TDS · ${sel.month}` : ""} sub={sel?.form}>
            {sel && (
              <div className="space-y-4">
                <Flag f={sel.flag} />
                <KV
                  rows={[
                    ["Per books", <Money n={sel.books} />],
                    ["Challan", <Money n={sel.challan} />],
                    ["Per return", <Money n={sel.ret} />],
                    ["Unpaid", sel.unpaid > 0 ? <Money n={sel.unpaid} tone="critical" /> : "Nil"],
                    ["Due date", sel.due],
                    ["Paid on", <span className={sel.lateDays ? "text-high" : ""}>{sel.paid}{sel.lateDays ? ` · ${sel.lateDays} day(s) late` : ""}</span>],
                    ["Interest 201(1A)", sel.interest ? <Money n={sel.interest} tone="high" /> : "Nil"],
                  ]}
                />
                {sel.interest > 0 && (
                  <div className="rounded-md border bg-elevated p-3 text-[12px]">
                    <div className="caps mb-1">Interest working</div>
                    <span className="mono">₹{sel.challan.toLocaleString("en-IN")} × 1.5% × {sel.interestMonths} month(s) = ₹{sel.interest.toLocaleString("en-IN")}</span>
                    <div className="mt-1 text-muted-foreground">Part of a month counts as a full month, counted from the month of deduction to the month of deposit.</div>
                  </div>
                )}
                {sel.retDiff !== 0 && (
                  <div className="rounded-md border p-3 text-[12px]">
                    <div className="caps mb-1">Return vs challan</div>
                    Return reports <Money n={sel.ret} /> against challan <Money n={sel.challan} />. Check for a challan not consumed in 26Q — likely the ₹4,000 unconsumed balance visible in TRACES.
                  </div>
                )}
              </div>
            )}
          </Drawer>

          <Drawer open={!!selC} onClose={() => setSelC(null)} title={selC ? `Challan ${selC.id}` : ""} sub={selC?.cin}>
            {selC && (
              <div className="space-y-4">
                <Flag f={selC.mapped ? "Matched" : "Unmapped challan"} />
                <KV rows={[["BSR code", <span className="mono">{selC.bsr}</span>], ["Tender date", selC.date], ["Section", selC.section], ["Amount", <Money n={selC.amount} />], ["Mapped month", selC.month]]} />
                {selC.note && (
                  <div className="rounded-md border bg-elevated p-3 text-[12px]">
                    <div className="caps mb-1">Note</div>
                    {selC.note}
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
