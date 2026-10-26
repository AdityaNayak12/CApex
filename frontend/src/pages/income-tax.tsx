import { useState } from "react";
import { Card, Pill } from "../components/ui/bits";
import { ModuleShell, DataTable, Flag, KV, Money, SummaryStat, Callout, SegTabs, ExportButton, type Col } from "../components/module";
import { useRole } from "../components/role";
import { useToast } from "../components/toast";
import { assessee, form26AS, advanceTax, aisItems, demands } from "../lib/mock-tax";
import { CheckCircle2, Search } from "lucide-react";

const steps = ["Input", "Results", "Exceptions", "Summary"];
type View = "26as" | "adv" | "ais" | "prior";

export default function IncomeTaxPage() {
  const { maskPAN, record } = useRole();
  const { toast } = useToast();
  const [pan, setPan] = useState(assessee.pan);
  const [ay, setAy] = useState(assessee.ay);
  const [loaded, setLoaded] = useState<"none" | "loading" | "done">("none");
  const [view, setView] = useState<View>("26as");

  const valid = /^[A-Z]{5}[0-9]{4}[A-Z]$/.test(pan);
  const tds26 = form26AS.reduce((a, r) => a + r.tds, 0);
  const adv = advanceTax.reduce((a, r) => a + r.paid, 0);
  const openDemands = demands.filter((d) => d.amount > 0);

  const load = () => {
    setLoaded("loading");
    setTimeout(() => {
      setLoaded("done");
      record("viewed", `M6 · Income tax summary loaded for ${maskPAN(pan)} · ${ay}`);
      toast("Summary compiled", "Filing status, 26AS, AIS/TIS, advance tax and demands compiled from uploaded statements.");
    }, 1100);
  };

  const cols26: Col<(typeof form26AS)[number] & { id?: string }>[] = [
    { key: "deductor", label: "Deductor", render: (r) => <div><div className="font-medium">{r.deductor}</div><div className="mono text-[11px] text-muted-foreground">TAN {r.tan}</div></div> },
    { key: "section", label: "Section", mono: true },
    { key: "amountPaid", label: "Amount paid / credited", right: true, render: (r) => <Money n={r.amountPaid} /> },
    { key: "tds", label: "TDS", right: true, render: (r) => <Money n={r.tds} /> },
  ];

  return (
    <ModuleShell code="M6" title="Income tax details" desc="Filing status, Form 26AS, AIS/TIS, advance tax, refunds and outstanding demands for the assessee in one place." steps={steps} requires="view_income_tax" exportName="M6_Income_tax_summary.xlsx">
      {(nav) => (
        <>
          {nav.step === 0 && (
            <div className="grid gap-4 lg:grid-cols-[1fr_320px]">
              <Card title="Assessee">
                <div className="grid gap-3 sm:grid-cols-2">
                  <div>
                    <label className="caps">PAN</label>
                    <input value={pan} onChange={(e) => setPan(e.target.value.toUpperCase())} maxLength={10} className="mono mt-1 w-full rounded-md border bg-background px-3 py-2 text-[14px] tracking-wider outline-none focus:border-teal" />
                    <div className={`mt-1 text-[12px] ${valid ? "text-success" : "text-critical"}`}>{valid ? "Valid format · 4th char C = Company" : "Invalid PAN format"}</div>
                  </div>
                  <div>
                    <label className="caps">Assessment year</label>
                    <select value={ay} onChange={(e) => setAy(e.target.value)} className="mt-1 w-full rounded-md border bg-background px-3 py-2 text-[14px] outline-none focus:border-teal">
                      {["AY 2026-27", "AY 2025-26", "AY 2024-25"].map((a) => (
                        <option key={a}>{a}</option>
                      ))}
                    </select>
                    <div className="mt-1 text-[12px] text-muted-foreground">Previous year {ay === "AY 2026-27" ? "FY 2025-26" : ay === "AY 2025-26" ? "FY 2024-25" : "FY 2023-24"}</div>
                  </div>
                </div>
                <p className="mt-3 text-[12px] text-muted-foreground">Sources: Form 26AS and AIS/TIS PDFs uploaded by the client, ITR-V acknowledgements, and the e-filing portal fetch in M7 (with consent). PAN is shown masked to your role.</p>
                <div className="mt-4 flex gap-2">
                  <button onClick={load} disabled={!valid || loaded === "loading"} className="flex items-center gap-1.5 rounded-md bg-teal px-3 py-2 text-[13px] font-semibold text-ink-900 hover:bg-teal/90 disabled:opacity-40">
                    <Search className="size-3.5" /> Compile summary
                  </button>
                  <button onClick={load} disabled={loaded === "loading"} className="rounded-md border px-3 py-2 text-[13px] hover:bg-elevated disabled:opacity-40">
                    Upload 26AS / AIS PDFs
                  </button>
                </div>
                {loaded !== "none" && (
                  <div className="mt-4 rounded-md border bg-elevated p-3 text-[12px]">
                    {loaded === "loading" ? (
                      <span className="text-muted-foreground">Parsing 26AS → AIS → TIS → challan history…</span>
                    ) : (
                      <div className="flex items-center justify-between">
                        <span className="flex items-center gap-1.5 text-success"><CheckCircle2 className="size-3.5" /> Summary compiled for {maskPAN(pan)} · {ay}</span>
                        <button onClick={() => nav.go(1)} className="text-teal hover:underline">See results →</button>
                      </div>
                    )}
                  </div>
                )}
              </Card>
              <Card title="Profile">
                <KV
                  rows={[
                    ["Name", assessee.name],
                    ["PAN", <span className="mono">{maskPAN(assessee.pan)}</span>],
                    ["Status", assessee.status],
                    ["Regime", assessee.taxRegime],
                    ["ITR form", assessee.itrForm],
                    ["Jurisdiction", assessee.ao],
                  ]}
                />
              </Card>
            </div>
          )}

          {nav.step === 1 && (
            <div className="space-y-4">
              <div className="grid gap-3 sm:grid-cols-3">
                <div className="card p-4">
                  <div className="caps">Filing status · {assessee.ay}</div>
                  <div className="mt-2"><Pill state="investigating">Not yet filed</Pill></div>
                  <div className="mt-2 text-[12px] text-muted-foreground">Due {assessee.dueDate}</div>
                </div>
                <div className="card p-4">
                  <div className="caps">Tax credits available</div>
                  <div className="mono mt-2 text-[20px] font-semibold leading-none"><Money n={tds26 + adv} /></div>
                  <div className="mt-2 text-[12px] text-muted-foreground">TDS <Money n={tds26} /> + advance tax <Money n={adv} /></div>
                </div>
                <div className="card p-4">
                  <div className="caps">Refund received · AY 2025-26</div>
                  <div className="mono mt-2 text-[20px] font-semibold leading-none text-success"><Money n={330690} /></div>
                  <div className="mt-2 text-[12px] text-muted-foreground">Incl. 244A interest ₹18,240 · 22 Jan 2026</div>
                </div>
              </div>

              <SegTabs cur={view} set={setView} tabs={[{ key: "26as", label: "Form 26AS", count: form26AS.length }, { key: "adv", label: "Advance tax", count: 4 }, { key: "ais", label: "AIS / TIS", count: aisItems.length }, { key: "prior", label: "Prior years", count: 3 }]} />

              {view === "26as" && (
                <Card pad={false}>
                  <DataTable cols={cols26} rows={form26AS.map((r) => ({ ...r, id: r.tan }))} />
                </Card>
              )}
              {view === "adv" && (
                <Card pad={false}>
                  <DataTable
                    cols={[
                      { key: "inst", label: "Instalment" },
                      { key: "due", label: "Due (cumulative)", right: true, render: (r) => <Money n={r.due} /> },
                      { key: "paid", label: "Paid", right: true, render: (r) => <Money n={r.paid} /> },
                      { key: "date", label: "Paid on", mono: true },
                      { key: "cin", label: "CIN", mono: true },
                      { key: "st", label: "Status", render: () => <Flag f="Paid on time" /> },
                    ]}
                    rows={advanceTax.map((r) => ({ ...r, id: r.cin }))}
                  />
                </Card>
              )}
              {view === "ais" && (
                <Card pad={false}>
                  <DataTable
                    cols={[
                      { key: "code", label: "Code", mono: true },
                      { key: "desc", label: "Information" },
                      { key: "source", label: "Reported by" },
                      { key: "type", label: "Type", render: (r) => <Pill state="draft">{r.type}</Pill> },
                      { key: "amount", label: "Amount", right: true, render: (r) => <Money n={r.amount} /> },
                    ]}
                    rows={aisItems.map((r) => ({ ...r, id: r.code }))}
                  />
                </Card>
              )}
              {view === "prior" && (
                <Card pad={false}>
                  <DataTable
                    cols={[
                      { key: "ay", label: "AY", mono: true },
                      { key: "ack", label: "Acknowledgement", mono: true },
                      { key: "filed", label: "Filed on", mono: true },
                      { key: "status", label: "Status" },
                      { key: "refund", label: "Refund", right: true, render: (r) => (r.refund ? <Money n={r.refund} tone="success" /> : <span className="text-muted-foreground">—</span>) },
                    ]}
                    rows={assessee.prior.map((r) => ({ ...r, id: r.ay }))}
                  />
                </Card>
              )}
            </div>
          )}

          {nav.step === 2 && (
            <div className="space-y-4">
              <Card title={`Outstanding demands · ${openDemands.length}`} pad={false} action={<ExportButton name="M6_demands.xlsx" small label="Export" />}>
                <DataTable
                  cols={[
                    { key: "ay", label: "AY", mono: true },
                    { key: "section", label: "Section", mono: true },
                    { key: "amount", label: "Demand", right: true, render: (r) => (r.amount ? <Money n={r.amount} tone="critical" /> : <span className="text-muted-foreground">Nil</span>) },
                    { key: "status", label: "Status", render: (r) => <span className="text-[12px]">{r.status}</span> },
                    { key: "din", label: "DIN", mono: true },
                  ]}
                  rows={demands.map((d) => ({ ...d, id: d.din }))}
                />
              </Card>
              <div className="grid gap-3 lg:grid-cols-2">
                <Callout tone="high" title="AIS items to reconcile with books">
                  Interest on FDs per AIS <Money n={861200} /> vs books <Money n={845000} /> — accrued interest of ₹16,200 not booked. GST turnover in AIS exceeds books by ₹12.8L (credit-note timing). Both flow to M7.
                </Callout>
                <Callout tone="critical" title="Disputed demand AY 2022-23">
                  <Money n={124300} /> raised u/s 143(1)(a) for a 43B mismatch. Rectification filed 02 Feb 2026, pending. Disclose as contingent liability if not resolved before sign-off.
                </Callout>
              </div>
            </div>
          )}

          {nav.step === 3 && (
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
              <SummaryStat label="Filing" value="Pending" sub={`ITR-6 · due ${assessee.dueDate}`} tone="high" />
              <SummaryStat label="TDS credit · 26AS" value={<Money n={tds26} />} sub={`${form26AS.length} deductors`} />
              <SummaryStat label="Advance tax paid" value={<Money n={adv} />} sub="4 instalments · all on time" tone="success" />
              <SummaryStat label="Open demands" value={<Money n={openDemands.reduce((a, d) => a + d.amount, 0)} />} sub="AY 2022-23 · disputed" tone="critical" />
              <div className="sm:col-span-2 lg:col-span-4">
                <Callout tone="teal" title="Feeds into">
                  M7 reconciles 26AS/AIS with books (TDS receivable, turnover). Tax provision workpaper WP-TAX-01 picks up credits and the disputed demand.
                </Callout>
              </div>
            </div>
          )}
        </>
      )}
    </ModuleShell>
  );
}
