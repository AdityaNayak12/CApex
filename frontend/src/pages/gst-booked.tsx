import { useState } from "react";
import { Card } from "../components/ui/bits";
import { ModuleShell, UploadStep, DataTable, Flag, Drawer, KV, Money, SummaryStat, Callout, SegTabs, ExportButton, type Col } from "../components/module";
import { useRole } from "../components/role";
import { purchaseLines, type PurchaseLine, type NoGstReason } from "../lib/mock-gst";

const steps = ["Input", "Results", "Exceptions", "Summary"];
const reasons: NoGstReason[] = ["Exempt supply", "RCM · self-invoice", "Composition vendor", "Unregistered vendor", "Blocked credit · Sec 17(5)", "Missed ITC"];

const actionFor: Record<NoGstReason, string> = {
  "Exempt supply": "No action. Confirm the supply is exempt under Notification 12/2017 and keep the invoice as evidence.",
  "RCM · self-invoice": "Raise self-invoice u/s 31(3)(f), pay tax in GSTR-3B Table 3.1(d) with interest u/s 50, then claim ITC.",
  "Composition vendor": "Composition dealers issue a bill of supply without GST. No ITC. Verify the vendor is still under composition.",
  "Unregistered vendor": "No ITC. Check whether the supply falls under notified RCM categories (Sec 9(3)) — security services and GTA do.",
  "Blocked credit · Sec 17(5)": "If ITC was booked, reverse it in GSTR-3B Table 4(B)(1) with interest. Capitalise or expense the tax.",
  "Missed ITC": "Re-book the invoice splitting GST to the ITC ledger and claim in the next GSTR-3B before the Sec 16(4) cut-off (30 Nov 2026).",
};

export default function GstBookedPage() {
  const { maskGSTIN } = useRole();
  const [ran, setRan] = useState(false);
  const [view, setView] = useState<"with" | "without">("without");
  const [reason, setReason] = useState<"all" | NoGstReason>("all");
  const [sel, setSel] = useState<PurchaseLine | null>(null);

  const withGst = purchaseLines.filter((l) => l.gst > 0 && !l.reason);
  const withoutGst = purchaseLines.filter((l) => l.gst === 0 || l.reason);
  const shown = view === "with" ? withGst : reason === "all" ? withoutGst : withoutGst.filter((l) => l.reason === reason);
  const countR = (r: NoGstReason) => withoutGst.filter((l) => l.reason === r).length;

  const totWith = withGst.reduce((a, l) => a + l.taxable, 0);
  const totWithout = withoutGst.reduce((a, l) => a + l.taxable, 0);
  const gstWith = withGst.reduce((a, l) => a + l.gst, 0);
  const actionable = withoutGst.filter((l) => l.reason && ["RCM · self-invoice", "Unregistered vendor", "Blocked credit · Sec 17(5)", "Missed ITC"].includes(l.reason) && !/correctly/i.test(l.note ?? "") && !/no RCM/i.test(l.note ?? ""));
  const blockedBooked = purchaseLines.filter((l) => l.reason === "Blocked credit · Sec 17(5)" && l.gst > 0).reduce((a, l) => a + l.gst, 0);
  const missedItc = 71640 + 19800;
  const rcmUnpaid = Math.round(42000 * 0.05 + 76000 * 0.18 + 210000 * 0.18);

  const cols: Col<PurchaseLine>[] = [
    { key: "date", label: "Date", mono: true, render: (l) => <span className="mono whitespace-nowrap">{l.date}</span> },
    { key: "vendor", label: "Vendor", render: (l) => <div><div className="font-medium">{l.vendor}</div><div className="mono text-[11px] text-muted-foreground">{l.gstin === "—" ? "No GSTIN" : maskGSTIN(l.gstin)}</div></div> },
    { key: "desc", label: "Particulars", render: (l) => <div><div>{l.desc}</div><div className="text-[11px] text-muted-foreground">{l.ledger}</div></div> },
    { key: "taxable", label: "Taxable", right: true, render: (l) => <Money n={l.taxable} /> },
    { key: "gst", label: "GST booked", right: true, render: (l) => (l.gst ? <Money n={l.gst} /> : <span className="text-muted-foreground">—</span>) },
    { key: "reason", label: view === "with" ? "Status" : "Likely reason", render: (l) => <Flag f={l.reason ?? "Booked · ITC eligible"} /> },
  ];

  return (
    <ModuleShell code="M9" title="GST booked vs not booked" desc="Splits purchase lines into those with input GST and those without, then explains why each no-GST line exists — exempt, reverse charge, composition, unregistered, blocked credit or simply missed." steps={steps} exportName="M9_GST_booked_vs_not.xlsx" initialStep={ran ? 1 : 0}>
      {(nav) => (
        <>
          {nav.step === 0 && (
            <UploadStep
              inputs={[
                { key: "pr", label: "Purchase / expense register", desc: "All purchase and expense lines with vendor GSTIN, invoice, taxable value and GST columns", formats: "Tally XML · Excel · CSV", sample: "Purchase_Expense_Lines_FY26.xlsx", rows: 6210 },
                { key: "vm", label: "Vendor master", desc: "GSTIN, registration type (regular / composition / unregistered)", formats: "Excel · CSV", sample: "Vendor_Master.xlsx", rows: 214 },
                { key: "2b", label: "GSTR-2B (from M4)", desc: "Used to confirm ITC availability for lines with GST", formats: "JSON", sample: "GSTR2B_Apr25_Mar26.json", rows: 1426, optional: true },
              ]}
              runLabel="Classify lines"
              note="A line is 'not booked' when the GST column is zero or the tax was expensed with the base. Reason is assigned in order: exempt HSN/SAC → composition or unregistered GSTIN → notified RCM service → Sec 17(5) ledger → otherwise 'Missed ITC'."
              onRun={() => {
                setRan(true);
                nav.go(1);
              }}
            />
          )}

          {nav.step === 1 && (
            <div className="space-y-4">
              <div className="grid gap-3 sm:grid-cols-2">
                <button onClick={() => setView("with")} className={`card p-4 text-left hover:bg-elevated/60 ${view === "with" ? "ring-1 ring-teal" : ""}`}>
                  <div className="caps">With input GST</div>
                  <div className="mono mt-2 text-[22px] font-semibold leading-none"><Money n={totWith} /></div>
                  <div className="mt-1.5 text-[12px] text-muted-foreground">{withGst.length} lines · GST <Money n={gstWith} /></div>
                </button>
                <button onClick={() => setView("without")} className={`card p-4 text-left hover:bg-elevated/60 ${view === "without" ? "ring-1 ring-teal" : ""}`}>
                  <div className="caps">Without input GST / needs review</div>
                  <div className="mono mt-2 text-[22px] font-semibold leading-none text-high"><Money n={totWithout} /></div>
                  <div className="mt-1.5 text-[12px] text-muted-foreground">{withoutGst.length} lines · {actionable.length} need action</div>
                </button>
              </div>

              {view === "without" && (
                <SegTabs
                  cur={reason}
                  set={setReason}
                  tabs={[{ key: "all" as const, label: "All", count: withoutGst.length }, ...reasons.map((r) => ({ key: r, label: r.replace(" · self-invoice", "").replace(" · Sec 17(5)", ""), count: countR(r) }))]}
                />
              )}

              <Card pad={false}>
                <DataTable cols={cols} rows={shown} onRow={setSel} selectedId={sel?.id} limit={8} />
              </Card>
            </div>
          )}

          {nav.step === 2 && (
            <div className="space-y-4">
              <Card title={`Lines needing action · ${actionable.length}`} pad={false} action={<ExportButton name="M9_exceptions.xlsx" small label="Export" />}>
                <DataTable cols={cols} rows={actionable} onRow={setSel} selectedId={sel?.id} />
              </Card>
              <div className="grid gap-3 lg:grid-cols-3">
                <Callout tone="critical" title="Blocked credit booked as ITC">
                  <Money n={blockedBooked} /> booked to the ITC ledger on a passenger vehicle and group health insurance. Reverse u/s 17(5)(a) and (b) with interest.
                </Callout>
                <Callout tone="high" title="RCM not discharged">
                  About <Money n={rcmUnpaid} /> of reverse-charge tax on GTA, security and legal services was never paid. Pay in cash, then claim as ITC.
                </Callout>
                <Callout tone="teal" title="ITC missed">
                  <Money n={missedItc} /> of GST expensed with the base on job work and a loan processing fee. Recoverable if claimed before 30 Nov 2026.
                </Callout>
              </div>
            </div>
          )}

          {nav.step === 3 && (
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
              <SummaryStat label="Lines with GST" value={`${withGst.length} / ${purchaseLines.length}`} sub={<>Taxable <Money n={totWith} /></>} tone="success" />
              <SummaryStat label="Lines without GST" value={`${withoutGst.length}`} sub={<>Taxable <Money n={totWithout} /> · {reasons.length} reasons</>} tone="high" />
              <SummaryStat label="ITC to reverse" value={<Money n={blockedBooked} />} sub="Sec 17(5) blocked credit booked" tone="critical" />
              <SummaryStat label="Recoverable ITC" value={<Money n={missedItc} />} sub="Missed on 2 invoices" tone="teal" />
              <div className="sm:col-span-2 lg:col-span-4">
                <Card title="Reason breakdown" pad={false}>
                  <DataTable
                    cols={[
                      { key: "r", label: "Reason", render: (x) => <Flag f={x.r} /> },
                      { key: "n", label: "Lines", right: true, mono: true },
                      { key: "amt", label: "Taxable", right: true, render: (x) => <Money n={x.amt} /> },
                      { key: "act", label: "Standard action", render: (x) => <span className="text-[12px] text-muted-foreground">{actionFor[x.r]}</span> },
                    ]}
                    rows={reasons.map((r) => ({ id: r, r, n: countR(r), amt: withoutGst.filter((l) => l.reason === r).reduce((a, l) => a + l.taxable, 0) }))}
                  />
                </Card>
              </div>
            </div>
          )}

          <Drawer open={!!sel} onClose={() => setSel(null)} title={sel?.vendor} sub={sel ? `${sel.id} · ${sel.invoice} · ${sel.date}` : ""}>
            {sel && (
              <div className="space-y-4">
                <Flag f={sel.reason ?? "Booked · ITC eligible"} />
                <KV
                  rows={[
                    ["GSTIN", <span className="mono">{sel.gstin === "—" ? "None on record" : maskGSTIN(sel.gstin)}</span>],
                    ["Particulars", sel.desc],
                    ["Ledger", sel.ledger],
                    ["Taxable value", <Money n={sel.taxable} />],
                    ["GST booked", sel.gst ? <Money n={sel.gst} /> : "Nil"],
                  ]}
                />
                {sel.note && (
                  <div className="rounded-md border bg-elevated p-3 text-[12px]">
                    <div className="caps mb-1">Observation</div>
                    {sel.note}
                  </div>
                )}
                <div className="rounded-md border p-3 text-[12px]">
                  <div className="caps mb-1">Standard action</div>
                  {sel.reason ? actionFor[sel.reason] : "ITC eligible. Confirm the invoice appears in GSTR-2B (M5)."}
                </div>
              </div>
            )}
          </Drawer>
        </>
      )}
    </ModuleShell>
  );
}
