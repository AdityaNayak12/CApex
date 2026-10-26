import { useState } from "react";
import { Card, Pill } from "../components/ui/bits";
import { ModuleShell, DataTable, Flag, Drawer, KV, Money, SummaryStat, Callout, ConsentModal, SegTabs, ExportButton, type Col } from "../components/module";
import { useRole } from "../components/role";
import { useToast } from "../components/toast";
import { gstRegistration, returnStatus, gstr2bSummary, suppliers, type Supplier, type ReturnRow } from "../lib/mock-gst";
import { CheckCircle2, Globe, Lock, Upload } from "lucide-react";

const steps = ["Input", "Results", "Exceptions", "Summary"];

export default function GstDetailsPage() {
  const { can, maskGSTIN, record } = useRole();
  const { toast } = useToast();
  const [gstin, setGstin] = useState(gstRegistration.gstin);
  const [consent, setConsent] = useState(false);
  const [fetched, setFetched] = useState<"none" | "loading" | "done">("none");
  const [source, setSource] = useState<"portal" | "upload" | null>(null);
  const [view, setView] = useState<"returns" | "2b" | "suppliers">("returns");
  const [sel, setSel] = useState<Supplier | null>(null);

  const valid = /^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]$/.test(gstin);
  const lateReturns = returnStatus.filter((r) => r.lateFee > 0 || r.gstr3bStatus !== "Filed" || r.gstr1Status !== "Filed");
  const riskySuppliers = suppliers.filter((s) => s.risk !== "OK");
  const totalItc = gstr2bSummary.reduce((a, b) => a + b.igst + b.cgst + b.sgst, 0);

  const doFetch = (how: "portal" | "upload") => {
    setSource(how);
    setFetched("loading");
    setTimeout(() => {
      setFetched("done");
      if (how === "portal") record("fetched", `GST portal · GSTR-1/3B status, GSTR-2B, supplier registration for ${gstin}`);
      toast(how === "portal" ? "Portal fetch complete" : "Files parsed", how === "portal" ? "12 return periods, 12 GSTR-2B months, 12 supplier registrations." : "GSTR-2B JSON and supplier list imported.");
    }, 1400);
  };

  const supCols: Col<Supplier>[] = [
    { key: "name", label: "Supplier", render: (s) => <div><div className="font-medium">{s.name}</div><div className="mono text-[11px] text-muted-foreground">{maskGSTIN(s.gstin)}</div></div> },
    { key: "status", label: "Registration", render: (s) => <Flag f={s.status} /> },
    { key: "type", label: "Type" },
    { key: "last3b", label: "Last GSTR-3B", mono: true },
    { key: "spend", label: "FY spend", right: true, render: (s) => <Money n={s.spend} /> },
    { key: "risk", label: "Risk", render: (s) => <Flag f={s.risk} /> },
  ];
  const retCols: Col<ReturnRow>[] = [
    { key: "period", label: "Period", mono: true },
    { key: "gstr1Filed", label: "GSTR-1 filed", mono: true, render: (r) => <span className="mono whitespace-nowrap">{r.gstr1Filed}</span> },
    { key: "gstr1Status", label: "Status", render: (r) => <Flag f={r.gstr1Status} /> },
    { key: "gstr3bFiled", label: "GSTR-3B filed", render: (r) => <span className="mono whitespace-nowrap">{r.gstr3bFiled}</span> },
    { key: "gstr3bStatus", label: "Status", render: (r) => <Flag f={r.gstr3bStatus} /> },
    { key: "lateFee", label: "Late fee", right: true, render: (r) => (r.lateFee ? <Money n={r.lateFee} tone="high" /> : <span className="text-muted-foreground">—</span>) },
  ];

  return (
    <ModuleShell code="M4" title="GST detail fetching" desc="Look up a GSTIN, pull return filing status, GSTR-2B data and registration status of the entity and its suppliers. Falls back to a JSON/Excel upload if the portal is unavailable." steps={steps} exportName="M4_GST_details.xlsx">
      {(nav) => (
        <>
          {nav.step === 0 && (
            <div className="grid gap-4 lg:grid-cols-[1fr_320px]">
              <Card title="Entity GSTIN">
                <label className="caps">GSTIN</label>
                <div className="mt-1 flex gap-2">
                  <input value={gstin} onChange={(e) => setGstin(e.target.value.toUpperCase())} maxLength={15} className="mono flex-1 rounded-md border bg-background px-3 py-2 text-[14px] tracking-wider outline-none focus:border-teal" />
                  <span className={`flex items-center gap-1 text-[12px] ${valid ? "text-success" : "text-critical"}`}>{valid ? <><CheckCircle2 className="size-3.5" /> Valid format</> : "Invalid"}</span>
                </div>
                <p className="mt-2 text-[12px] text-muted-foreground">State code 27 · Maharashtra · PAN-linked · checksum verified. Nothing is sent to the portal until you consent below.</p>

                <div className="mt-5 grid gap-3 sm:grid-cols-2">
                  <div className="rounded-md border p-4">
                    <div className="flex items-center gap-2 text-[13px] font-semibold"><Globe className="size-4 text-teal" /> Fetch from GST portal / GSP API</div>
                    <p className="mt-1 text-[12px] text-muted-foreground">Public search API for registration; authenticated GSP call (OTP) for returns and GSTR-2B.</p>
                    <button
                      disabled={!valid || fetched === "loading" || !can("external_fetch")}
                      onClick={() => setConsent(true)}
                      className="mt-3 flex w-full items-center justify-center gap-1.5 rounded-md bg-teal px-3 py-2 text-[13px] font-semibold text-ink-900 hover:bg-teal/90 disabled:opacity-40"
                    >
                      {can("external_fetch") ? <Globe className="size-3.5" /> : <Lock className="size-3.5" />} {can("external_fetch") ? "Fetch with consent" : "Fetch needs Manager+"}
                    </button>
                  </div>
                  <div className="rounded-md border p-4">
                    <div className="flex items-center gap-2 text-[13px] font-semibold"><Upload className="size-4 text-teal" /> Manual upload (fallback)</div>
                    <p className="mt-1 text-[12px] text-muted-foreground">GSTR-2B JSON downloaded from the portal, GSTR-1/3B filed PDFs, supplier GSTIN list in Excel.</p>
                    <div className="mt-3 flex gap-2">
                      <button onClick={() => doFetch("upload")} disabled={fetched === "loading"} className="flex-1 rounded-md border px-3 py-2 text-[13px] hover:bg-elevated disabled:opacity-40">Upload files</button>
                      <button onClick={() => doFetch("upload")} disabled={fetched === "loading"} className="rounded-md bg-teal/15 px-3 py-2 text-[13px] font-semibold text-teal hover:bg-teal/25 disabled:opacity-40">Sample</button>
                    </div>
                  </div>
                </div>

                {fetched !== "none" && (
                  <div className="mt-4 rounded-md border bg-elevated p-3 text-[12px]">
                    {fetched === "loading" ? (
                      <span className="text-muted-foreground">Fetching registration → return status → GSTR-2B → supplier registrations…</span>
                    ) : (
                      <div className="flex items-center justify-between">
                        <span className="flex items-center gap-1.5 text-success"><CheckCircle2 className="size-3.5" /> Data loaded via {source === "portal" ? "GST portal (consent logged)" : "manual upload"} · {gstRegistration.lastFetched}</span>
                        <button onClick={() => nav.go(1)} className="text-teal hover:underline">See results →</button>
                      </div>
                    )}
                  </div>
                )}
              </Card>
              <Card title="Registration (public search)">
                <KV
                  rows={[
                    ["Legal name", gstRegistration.legalName],
                    ["Trade name", gstRegistration.tradeName],
                    ["Status", <Pill state="active">Active</Pill>],
                    ["Type", gstRegistration.type],
                    ["Registered", gstRegistration.registeredOn],
                    ["Jurisdiction", gstRegistration.jurisdiction],
                    ["e-Invoice", gstRegistration.einvoice],
                    ["Principal place", gstRegistration.principalPlace],
                  ]}
                />
              </Card>
            </div>
          )}

          {nav.step === 1 && (
            <div className="space-y-4">
              <SegTabs cur={view} set={setView} tabs={[{ key: "returns", label: "Return filing status", count: 12 }, { key: "2b", label: "GSTR-2B summary", count: 12 }, { key: "suppliers", label: "Supplier registrations", count: suppliers.length }]} />
              {view === "returns" && (
                <Card pad={false}>
                  <DataTable cols={retCols} rows={returnStatus} limit={12} />
                </Card>
              )}
              {view === "2b" && (
                <Card pad={false}>
                  <DataTable
                    cols={[
                      { key: "period", label: "Period", mono: true },
                      { key: "invoices", label: "Invoices", right: true, mono: true },
                      { key: "taxable", label: "Taxable value", right: true, render: (r) => <Money n={r.taxable} /> },
                      { key: "igst", label: "IGST", right: true, render: (r) => <Money n={r.igst} /> },
                      { key: "cgst", label: "CGST", right: true, render: (r) => <Money n={r.cgst} /> },
                      { key: "sgst", label: "SGST", right: true, render: (r) => <Money n={r.sgst} /> },
                      { key: "total", label: "ITC available", right: true, render: (r) => <Money n={r.igst + r.cgst + r.sgst} /> },
                    ]}
                    rows={gstr2bSummary}
                    limit={12}
                  />
                </Card>
              )}
              {view === "suppliers" && (
                <Card pad={false}>
                  <DataTable cols={supCols} rows={suppliers} onRow={setSel} limit={12} selectedId={sel?.id} />
                </Card>
              )}
            </div>
          )}

          {nav.step === 2 && (
            <div className="space-y-4">
              <Card title={`Return filing exceptions · ${lateReturns.length}`} pad={false} action={<ExportButton name="M4_return_exceptions.xlsx" small label="Export" />}>
                <DataTable cols={retCols} rows={lateReturns} empty="All returns filed on time." />
              </Card>
              <Card title={`Supplier registration risks · ${riskySuppliers.length}`} pad={false} action={<ExportButton name="M4_supplier_risks.xlsx" small label="Export" />}>
                <DataTable cols={supCols} rows={riskySuppliers} onRow={setSel} selectedId={sel?.id} />
              </Card>
              <Callout tone="high" title="Why supplier status matters">
                ITC on invoices from a cancelled or suspended GSTIN, or from a non-filer, is at risk under Sec 16(2)(aa)/(c) and Rule 36(4). These suppliers feed the ITC-at-risk figure in M5.
              </Callout>
            </div>
          )}

          {nav.step === 3 && (
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
              <SummaryStat label="Entity status" value="Active" sub={`Regular · ${gstRegistration.state}`} tone="success" />
              <SummaryStat label="Returns filed" value="24 / 24" sub={`${lateReturns.length} filed late · late fee ₹${lateReturns.reduce((a, r) => a + r.lateFee, 0)}`} tone={lateReturns.length ? "high" : "success"} />
              <SummaryStat label="ITC per GSTR-2B" value={<Money n={totalItc} />} sub={`${gstr2bSummary.reduce((a, b) => a + b.invoices, 0)} invoices · 12 months`} />
              <SummaryStat label="Suppliers at risk" value={`${riskySuppliers.length} / ${suppliers.length}`} sub="Cancelled, suspended, composition, non-filer" tone="critical" />
              <div className="sm:col-span-2 lg:col-span-4">
                <Callout tone="teal" title="Feeds into">
                  M5 GST reconciliation (2B data), M9 booked vs not booked (supplier type), and the Evidence room (filed returns as evidence EV-GST-*).
                </Callout>
              </div>
            </div>
          )}

          <ConsentModal
            open={consent}
            onClose={() => setConsent(false)}
            portal="GST portal (gst.gov.in) via GSP API"
            payload={[`GSTIN ${gstin}`, "Return periods Apr 2025 – Mar 2026", "Supplier GSTINs from purchase register (12)"]}
            onConsent={() => {
              setConsent(false);
              doFetch("portal");
            }}
          />

          <Drawer open={!!sel} onClose={() => setSel(null)} title={sel?.name} sub={sel ? maskGSTIN(sel.gstin) : ""}>
            {sel && (
              <div className="space-y-4">
                <Flag f={sel.risk} />
                <KV rows={[["Registration", sel.status], ["Taxpayer type", sel.type], ["Filing frequency", sel.freq], ["Last GSTR-3B", sel.last3b], ["FY spend", <Money n={sel.spend} />]]} />
                <div className="rounded-md border bg-elevated p-3 text-[12px]">
                  <div className="caps mb-1">Auditor note</div>
                  {sel.risk === "OK" ? "Registration active and returns current. No action." : sel.type === "Composition" ? "Composition dealer cannot charge GST; confirm bills of supply and that no ITC is booked (M9)." : sel.risk.includes("Exempt") ? "Electricity supply is exempt; no ITC expected." : "Obtain supplier's GSTR-1 filing proof or reverse ITC with interest u/s 50. Consider withholding tax component of pending payments."}
                </div>
              </div>
            )}
          </Drawer>
        </>
      )}
    </ModuleShell>
  );
}
