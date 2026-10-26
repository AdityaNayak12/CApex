import { useState } from "react";
import { Card } from "../components/ui/bits";
import { ModuleShell, UploadStep, DataTable, Flag, Drawer, KV, Money, SummaryStat, Callout, SegTabs, ExportButton, YN, type Col } from "../components/module";
import { boes, evalBoe, licences, drawback } from "../lib/mock-gst";

const steps = ["Input", "Results", "Exceptions", "Summary"];
type View = "boe" | "lic" | "db";
type Row = ReturnType<typeof evalBoe>;
type Lic = (typeof licences)[number];
type Db = (typeof drawback)[number];

const isException = (r: Row) => r.flags.some((f) => /mismatch|not in 2B|wrong|missed/i.test(f));

export default function CustomsPage() {
  const [ran, setRan] = useState(false);
  const [view, setView] = useState<View>("boe");
  const [sel, setSel] = useState<Row | null>(null);

  const rows = boes.map(evalBoe);
  const exceptions = rows.filter(isException);
  const totAv = rows.reduce((a, r) => a + r.av, 0);
  const totDuty = rows.reduce((a, r) => a + r.bcd + r.sws, 0);
  const totIgst = rows.reduce((a, r) => a + r.igst, 0);
  const igstNotIn2b = rows.filter((r) => !r.in2b && r.igst > 0).reduce((a, r) => a + r.igst, 0);
  const dutySaved = licences.reduce((a, l) => a + l.dutySaved, 0);
  const dbPending = drawback.filter((d) => d.received === 0).reduce((a, d) => a + (d.claimed || Math.round((d.fob * d.rate) / 100)), 0);

  const cols: Col<Row>[] = [
    { key: "boe", label: "BoE · date", render: (r) => <div className="mono text-[12px]"><div>{r.boe}</div><div className="text-muted-foreground">{r.date}</div></div> },
    { key: "supplier", label: "Supplier · goods", render: (r) => <div className="text-[13px]"><div className="font-semibold">{r.supplier}</div><div className="text-[12px] text-muted-foreground">{r.desc} · {r.hs}</div></div> },
    { key: "av", label: "Assessable", right: true, render: (r) => <Money n={r.av} /> },
    { key: "bcd", label: "BCD + SWS", right: true, render: (r) => <Money n={r.bcd + r.sws} tone={r.dutyDiff ? "high" : undefined} /> },
    { key: "igst", label: "IGST", right: true, render: (r) => <Money n={r.igst} /> },
    { key: "in2b", label: "In 2B", render: (r) => (r.igst > 0 ? <YN v={r.in2b} /> : <span className="text-muted-foreground">n/a</span>) },
    { key: "flags", label: "Status", render: (r) => <div className="flex flex-wrap gap-1">{r.flags.map((f) => <Flag key={f} f={f} />)}</div> },
  ];
  const licCols: Col<Lic>[] = [
    { key: "type", label: "Scheme", render: (l) => <div><div className="font-semibold">{l.type}</div><div className="mono text-[12px] text-muted-foreground">{l.no} · {l.issued}</div></div> },
    { key: "dutySaved", label: "Duty saved", right: true, render: (l) => <Money n={l.dutySaved} /> },
    { key: "eo", label: "Export obligation", right: true, render: (l) => <span className="mono">{l.type === "EPCG" ? `₹${(l.eo / 1e5).toFixed(0)} L` : `${l.eo.toLocaleString("en-IN")} kg`}</span> },
    { key: "eoFulfilled", label: "Fulfilled", right: true, render: (l) => <span className="mono">{Math.round((l.eoFulfilled / l.eo) * 100)}%</span> },
    { key: "expiry", label: "Valid till", mono: true },
    { key: "status", label: "Status", render: (l) => <Flag f={l.status} /> },
  ];
  const dbCols: Col<Db>[] = [
    { key: "sb", label: "Shipping bill", mono: true },
    { key: "fob", label: "FOB", right: true, render: (d) => <Money n={d.fob} /> },
    { key: "rate", label: "Rate", right: true, render: (d) => <span className="mono">{d.rate}%</span> },
    { key: "claimed", label: "Claimed", right: true, render: (d) => (d.claimed ? <Money n={d.claimed} /> : <span className="text-muted-foreground">—</span>) },
    { key: "received", label: "Received", right: true, render: (d) => (d.received ? <Money n={d.received} tone="success" /> : <span className="text-muted-foreground">—</span>) },
    { key: "date", label: "Credited", mono: true },
    { key: "status", label: "Status", render: (d) => <Flag f={d.status === "Received" ? "OK · received" : d.status} /> },
  ];

  return (
    <ModuleShell code="M13" title="Customs duty" desc="Bills of Entry against duty booked and IGST credit. Recomputes BCD, SWS and IGST per HS code, checks IGST against GSTR-2B (ICEGATE feed) and reviews EPCG, advance authorisation and duty drawback." steps={steps} exportName="M13_Customs_duty.xlsx" initialStep={ran ? 1 : 0}>
      {(nav) => (
        <>
          {nav.step === 0 && (
            <UploadStep
              inputs={[
                { key: "boe", label: "Bills of Entry", desc: "ICEGATE BoE PDFs or CHA import register", formats: "PDF · Excel", sample: "BoE_FY26.zip", rows: 8 },
                { key: "imp", label: "Import purchase register", desc: "Supplier invoices, duty and IGST booked per ledger", formats: "Excel · Tally XML", sample: "Import_Register_FY26.xlsx", rows: 8 },
                { key: "2b", label: "GSTR-2B · import section", desc: "IGST on imports as auto-populated from ICEGATE", formats: "JSON · Excel", sample: "GSTR2B_Imports_FY26.json", rows: 6 },
                { key: "lic", label: "EPCG / AA licences & drawback scrolls", desc: "Licence copies, EO statements, drawback scroll", formats: "PDF · Excel", sample: "Licences_Drawback_FY26.zip", rows: 6, optional: true },
              ]}
              runLabel="Recompute duty"
              note="BCD at the tariff rate on assessable value (CIF + 1% landing). SWS at 10% of BCD. IGST on (AV + BCD + SWS). Duty forms part of inventory or PPE cost per Ind AS 2 / 16; IGST is creditable only when the BoE appears in GSTR-2B."
              onRun={() => {
                setRan(true);
                nav.go(1);
              }}
            />
          )}

          {nav.step === 1 && (
            <div className="space-y-4">
              <SegTabs cur={view} set={setView} tabs={[{ key: "boe", label: "Bills of Entry", count: rows.length }, { key: "lic", label: "EPCG / Advance authorisation", count: licences.length }, { key: "db", label: "Duty drawback", count: drawback.length }]} />
              {view === "boe" && (
                <Card pad={false}>
                  <DataTable cols={cols} rows={rows} onRow={setSel} selectedId={sel?.id} />
                </Card>
              )}
              {view === "lic" && (
                <div className="space-y-3">
                  <Card pad={false}>
                    <DataTable cols={licCols} rows={licences} />
                  </Card>
                  <Callout tone="teal" title="Contingent liability">
                    Duty saved <Money n={dutySaved} /> under EPCG and AA becomes payable with 15% interest if export obligation is not met. Disclose as contingent liability and verify bond / BG with customs.
                  </Callout>
                </div>
              )}
              {view === "db" && (
                <Card pad={false}>
                  <DataTable cols={dbCols} rows={drawback} />
                </Card>
              )}
            </div>
          )}

          {nav.step === 2 && (
            <div className="space-y-4">
              <Card title={`BoEs with exceptions · ${exceptions.length}`} pad={false} action={<ExportButton name="M13_exceptions.xlsx" small label="Export" />}>
                <DataTable cols={cols} rows={exceptions} onRow={setSel} selectedId={sel?.id} />
              </Card>
              <div className="grid gap-3 lg:grid-cols-2">
                <Callout tone="critical" title="IGST claimed but BoE not in 2B">
                  <Money n={igstNotIn2b} /> of import IGST (BoE 5633902) is in GSTR-3B but ICEGATE has not pushed it to 2B. Credit is at risk u/s 16(2)(aa) — verify BoE number and port code on the GST portal's "Search BoE" tool.
                </Callout>
                <Callout tone="high" title="Drawback not accrued">
                  <Money n={dbPending} /> of drawback on two shipping bills is claimable but not recognised. Accrue when the right to receive is established (Ind AS 20 / AS 12).
                </Callout>
              </div>
            </div>
          )}

          {nav.step === 3 && (
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
              <SummaryStat label="Assessable value" value={<Money n={totAv} />} sub={`${rows.length} BoEs · 4 ports`} />
              <SummaryStat label="BCD + SWS" value={<Money n={totDuty} />} sub="Capitalised / inventorised" />
              <SummaryStat label="Import IGST" value={<Money n={totIgst} />} sub={`₹${igstNotIn2b.toLocaleString("en-IN")} not in 2B`} tone="high" />
              <SummaryStat label="Exceptions" value={exceptions.length} sub="Duty short, wrong head, missed ITC" tone="critical" />
              <div className="sm:col-span-2 lg:col-span-4">
                <Callout tone="teal" title="Feeds into">
                  Inventory and PPE heads (TB-03, TB-05) in M11, GSTR-3B vs books in M5, and finding F-CUS-01 (IGST not in 2B).
                </Callout>
              </div>
            </div>
          )}

          <Drawer open={!!sel} onClose={() => setSel(null)} title={sel ? `BoE ${sel.boe}` : ""} sub={sel ? `${sel.port} · ${sel.date}` : ""}>
            {sel && (
              <div className="space-y-4">
                <div className="flex flex-wrap gap-1">{sel.flags.map((f) => <Flag key={f} f={f} />)}</div>
                <KV
                  rows={[
                    ["Supplier", `${sel.supplier} · ${sel.country}`],
                    ["Goods", `${sel.desc} · HS ${sel.hs}`],
                    ["Assessable value", <Money n={sel.av} />],
                    ["BCD", <span className="mono">{sel.bcdRate}% · ₹{sel.bcd.toLocaleString("en-IN")}</span>],
                    ["SWS", <span className="mono">10% of BCD · ₹{sel.sws.toLocaleString("en-IN")}</span>],
                    ["IGST", <span className="mono">{sel.igstRate}% · ₹{sel.igst.toLocaleString("en-IN")}</span>],
                    ["In GSTR-2B", sel.igst > 0 ? <YN v={sel.in2b} /> : "Not applicable"],
                    ["Treatment", sel.treatment],
                    ...(sel.scheme ? ([["Scheme", sel.scheme]] as [string, React.ReactNode][]) : []),
                  ]}
                />
                <div className="rounded-md border bg-elevated p-3 text-[12px]">
                  <div className="caps mb-1">Computed vs booked</div>
                  <div className="grid grid-cols-3 gap-2">
                    <div className="text-muted-foreground" />
                    <div className="caps text-right">Computed</div>
                    <div className="caps text-right">Booked</div>
                    <div className="text-muted-foreground">BCD + SWS</div>
                    <div className="mono text-right">₹{(sel.bcd + sel.sws).toLocaleString("en-IN")}</div>
                    <div className={`mono text-right ${sel.dutyDiff ? "text-high" : ""}`}>₹{sel.bookedBcd.toLocaleString("en-IN")}</div>
                    <div className="text-muted-foreground">IGST</div>
                    <div className="mono text-right">₹{sel.igst.toLocaleString("en-IN")}</div>
                    <div className={`mono text-right ${sel.igstDiff ? "text-high" : ""}`}>₹{sel.bookedIgst.toLocaleString("en-IN")}</div>
                  </div>
                </div>
                {sel.note && (
                  <div className="rounded-md border p-3 text-[12px]">
                    <div className="caps mb-1">Observation</div>
                    {sel.note}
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
