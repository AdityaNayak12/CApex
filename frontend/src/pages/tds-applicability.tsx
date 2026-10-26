import { useMemo, useState } from "react";
import { Card } from "../components/ui/bits";
import { ModuleShell, UploadStep, DataTable, Flag, YN, Drawer, KV, Money, SummaryStat, Callout, ExportButton, SegTabs, type Col } from "../components/module";
import { useRole } from "../components/role";
import { tdsExpenses, tdsSections, evaluateTds, type TdsResult } from "../lib/mock-tax";

const steps = ["Input", "Results", "Exceptions", "Summary"];

export default function TdsApplicabilityPage() {
  const { maskPAN } = useRole();
  const [ran, setRan] = useState(false);
  const [sel, setSel] = useState<TdsResult | null>(null);
  const [filter, setFilter] = useState<"all" | "not" | "short" | "pan" | "ldc">("all");

  const rows = useMemo(() => tdsExpenses.map(evaluateTds), []);
  const exceptions = rows.filter((r) => !r.flag.startsWith("OK"));
  const noPan = rows.filter((r) => r.pan === "—");
  const ldc = rows.filter((r) => r.ldcRate !== undefined);
  const totalShort = exceptions.reduce((a, r) => a + r.shortfall, 0);
  const totalDisallow = exceptions.reduce((a, r) => a + r.disallowance, 0);
  const excessRows = rows.filter((r) => r.flag.startsWith("Excess"));

  const filtered = filter === "all" ? exceptions : filter === "not" ? exceptions.filter((r) => r.flag === "Not deducted") : filter === "short" ? exceptions.filter((r) => r.flag.startsWith("Short")) : filter === "pan" ? noPan : ldc;

  const baseCols: Col<TdsResult>[] = [
    { key: "party", label: "Party", render: (r) => <div><div className="font-medium">{r.party}</div><div className="mono text-[11px] text-muted-foreground">{maskPAN(r.pan)} · {r.type}</div></div> },
    { key: "nature", label: "Expense", render: (r) => <div><div>{r.nature}</div><div className="text-[11px] text-muted-foreground">{r.ledger}</div></div> },
    { key: "section", label: "Section", mono: true },
    { key: "expense", label: "Amount", right: true, render: (r) => <Money n={r.expense} /> },
    { key: "applicable", label: "TDS applicable", render: (r) => <YN v={r.applicable} /> },
    { key: "deducted", label: "Deducted", render: (r) => <YN v={r.deducted > 0} /> },
    { key: "shortfall", label: "Shortfall", right: true, render: (r) => (r.shortfall ? <Money n={r.shortfall} tone="critical" /> : <span className="text-muted-foreground">—</span>) },
    { key: "flag", label: "Flag", render: (r) => <Flag f={r.flag} /> },
  ];

  return (
    <ModuleShell code="M3" title="TDS deducted or not" desc="Maps every expense party to a TDS section, tests single-bill and annual thresholds, and computes shortfall and the Sec 40(a)(ia) disallowance." steps={steps} exportName="M3_TDS_applicability.xlsx" initialStep={ran ? 1 : 0}>
      {(nav) => (
        <>
          {nav.step === 0 && (
            <UploadStep
              inputs={[
                { key: "exp", label: "Expense ledger", desc: "Party-wise expenses with PAN, nature and bill dates", formats: "Tally XML · Excel · CSV", sample: "Expense_Ledger_FY26.xlsx", rows: 4812 },
                { key: "tds", label: "TDS ledger / deduction register", desc: "TDS deducted per party and section", formats: "Excel · CSV · TRACES conso", sample: "TDS_Register_FY26.xlsx", rows: 1204 },
                { key: "ldc", label: "Lower deduction certificates (Sec 197)", desc: "Certificate number, rate, validity, threshold", formats: "PDF · Excel", sample: "LDC_Ashok_Paranjape.pdf", rows: 1, optional: true },
              ]}
              onRun={() => {
                setRan(true);
                nav.go(1);
              }}
              extra={
                <div>
                  <div className="caps mb-2">Sections & thresholds applied (FY 2025-26)</div>
                  <div className="grid gap-1.5 text-[12px] sm:grid-cols-2">
                    {tdsSections.map((s) => (
                      <div key={s.code} className="flex items-baseline gap-2 rounded border px-2.5 py-1.5">
                        <span className="mono w-14 shrink-0 font-semibold">{s.code}</span>
                        <span className="flex-1 text-muted-foreground">{s.name}</span>
                        <span className="mono shrink-0 text-[11px]">{s.single ? `₹${s.single / 1000}k / ` : ""}₹{(s.annual / 100000).toFixed(s.annual >= 1000000 ? 0 : 1)}L</span>
                      </div>
                    ))}
                  </div>
                </div>
              }
            />
          )}

          {nav.step === 1 && (
            <Card title={`All parties · ${rows.length}`} action={<span className="text-[12px] text-muted-foreground">Click a row for the rule trace</span>} pad={false}>
              <DataTable cols={baseCols} rows={rows} onRow={setSel} limit={16} selectedId={sel?.id} />
            </Card>
          )}

          {nav.step === 2 && (
            <div className="space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <SegTabs
                  cur={filter}
                  set={setFilter}
                  tabs={[
                    { key: "all", label: "All exceptions", count: exceptions.length },
                    { key: "not", label: "Not deducted", count: exceptions.filter((r) => r.flag === "Not deducted").length },
                    { key: "short", label: "Short deduction", count: exceptions.filter((r) => r.flag.startsWith("Short")).length },
                    { key: "pan", label: "No PAN · 206AA", count: noPan.length },
                    { key: "ldc", label: "LDC · Sec 197", count: ldc.length },
                  ]}
                />
                <ExportButton name="M3_TDS_exceptions.xlsx" label="Export exceptions" small />
              </div>
              <Card pad={false}>
                <DataTable
                  cols={[
                    ...baseCols.slice(0, 4),
                    { key: "rateApplied", label: "Rate", right: true, render: (r) => <span className="mono">{r.applicable ? `${r.rateApplied}%` : "—"}</span> },
                    { key: "required", label: "Required", right: true, render: (r) => <Money n={r.required} /> },
                    { key: "deductedAmt", label: "Deducted", right: true, render: (r) => <Money n={r.deducted} /> },
                    { key: "shortfall", label: "Shortfall", right: true, render: (r) => (r.shortfall ? <Money n={r.shortfall} tone="critical" /> : <span className="text-muted-foreground">—</span>) },
                    { key: "flag", label: "Flag", render: (r) => <Flag f={r.flag} /> },
                  ]}
                  rows={filtered}
                  onRow={setSel}
                  limit={16}
                  selectedId={sel?.id}
                />
              </Card>
              {filter === "pan" && (
                <Callout tone="critical" title="Sec 206AA · no PAN">
                  Where the payee has not furnished PAN, TDS must be at the higher of the section rate or 20% (5% for 194Q). Obtain PAN or Form 60 before releasing further payments.
                </Callout>
              )}
              {filter === "ldc" && (
                <Callout tone="teal" title="Sec 197 · lower deduction certificate">
                  Verify the certificate on TRACES: validity period, threshold amount and the deductor TAN named. Deduction above the certificate threshold reverts to the normal rate.
                </Callout>
              )}
            </div>
          )}

          {nav.step === 3 && (
            <div className="space-y-4">
              <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
                <SummaryStat label="Parties tested" value={rows.length} sub={`${rows.filter((r) => r.applicable).length} within TDS scope`} />
                <SummaryStat label="Exceptions" value={exceptions.length} sub={`${exceptions.filter((r) => r.flag === "Not deducted").length} not deducted · ${exceptions.filter((r) => r.flag.startsWith("Short")).length} short · ${excessRows.length} excess`} tone="high" />
                <SummaryStat label="Total TDS default" value={<Money n={totalShort} />} sub="Required less deducted" tone="critical" />
                <SummaryStat label="Disallowance · 40(a)(ia)" value={<Money n={totalDisallow} />} sub="30% of expense, pro-rated to shortfall" tone="critical" />
              </div>
              <div className="grid gap-4 lg:grid-cols-[1fr_340px]">
                <Card title="Default by section" pad={false}>
                  <DataTable
                    cols={[
                      { key: "section", label: "Section", mono: true },
                      { key: "name", label: "Nature" },
                      { key: "parties", label: "Parties", right: true },
                      { key: "short", label: "Shortfall", right: true, render: (r) => <Money n={r.short} tone={r.short ? "critical" : undefined} /> },
                      { key: "dis", label: "Disallowance", right: true, render: (r) => <Money n={r.dis} tone={r.dis ? "critical" : undefined} /> },
                    ]}
                    rows={tdsSections
                      .map((s) => {
                        const rs = rows.filter((r) => r.section === s.code);
                        return { id: s.code, section: s.code, name: s.name, parties: rs.length, short: rs.reduce((a, r) => a + r.shortfall, 0), dis: rs.reduce((a, r) => a + r.disallowance, 0) };
                      })
                      .filter((r) => r.parties > 0)}
                  />
                </Card>
                <div className="space-y-3">
                  <Callout tone="high" title="Goes to Form 3CD · clause 21(b)">
                    Disallowance of <Money n={totalDisallow} /> auto-fills clause 21(b). Payments made in Apr–Sep 2026 before the ITR due date can be re-allowed in the year of payment.
                  </Callout>
                  <Callout tone="teal" title="Recommended actions">
                    <ul className="list-disc space-y-1 pl-4">
                      <li>Obtain PAN from Sai Cranes & Hire; re-compute at 2% once furnished.</li>
                      <li>Deposit shortfall with interest u/s 201(1A) before 30 Sep 2026.</li>
                      <li>Collect 194C(6) declaration from Global Freight Forwarders.</li>
                      <li>Refund excess of ₹25,600 to Nexgen via correction statement.</li>
                    </ul>
                  </Callout>
                </div>
              </div>
            </div>
          )}

          <Drawer open={!!sel} onClose={() => setSel(null)} title={sel?.party} sub={sel ? `${sel.id} · ${sel.ledger}` : ""}>
            {sel && (
              <div className="space-y-4">
                <Flag f={sel.flag} />
                <KV
                  rows={[
                    ["PAN", <span className="mono">{maskPAN(sel.pan)}</span>],
                    ["Payee type", sel.type],
                    ["Nature", sel.nature],
                    ["Section", <span className="mono">{sel.section}</span>],
                    ["Bills", `${sel.bills} · max single ₹${sel.maxSingle.toLocaleString("en-IN")}`],
                    ["Annual expense", <Money n={sel.expense} />],
                    ["Rate applied", sel.applicable ? `${sel.rateApplied}%` : "Not applicable"],
                    ["TDS required", <Money n={sel.required} />],
                    ["TDS deducted", <Money n={sel.deducted} />],
                    ["Shortfall", <Money n={sel.shortfall} tone={sel.shortfall ? "critical" : undefined} />],
                    ["Disallowance", <Money n={sel.disallowance} tone={sel.disallowance ? "critical" : undefined} />],
                  ]}
                />
                <div className="rounded-md border bg-elevated p-3 text-[12px]">
                  <div className="caps mb-1">Rule trace</div>
                  {sel.reason}
                </div>
                <ExportButton name={`M3_${sel.id}_party_detail.xlsx`} label="Export party working" small />
              </div>
            )}
          </Drawer>
        </>
      )}
    </ModuleShell>
  );
}
