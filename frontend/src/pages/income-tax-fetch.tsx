import { useState } from "react";
import { Card, Pill } from "../components/ui/bits";
import { ModuleShell, DataTable, Flag, Drawer, KV, Money, SummaryStat, Callout, ConsentModal, SegTabs, ExportButton, type Col } from "../components/module";
import { useRole } from "../components/role";
import { useToast } from "../components/toast";
import { assessee, tdsReceivableRecon, turnoverRecon, clauses3CD } from "../lib/mock-tax";
import { CheckCircle2, FileUp, Globe, Lock } from "lucide-react";

const steps = ["Input", "Results", "Exceptions", "Summary"];
type View = "tds" | "turnover" | "3cd";
type Src = { key: string; label: string; desc: string; portal: string; state: "none" | "loading" | "done"; via?: "portal" | "upload" };

export default function IncomeTaxFetchPage() {
  const { can, maskPAN, record } = useRole();
  const { toast } = useToast();
  const [consentFor, setConsentFor] = useState<string | null>(null);
  const [view, setView] = useState<View>("tds");
  const [sel, setSel] = useState<(typeof tdsReceivableRecon)[number] | null>(null);
  const [sources, setSources] = useState<Src[]>([
    { key: "26as", label: "Form 26AS", desc: "Annual tax statement · TDS/TCS credits, advance tax, refunds", portal: "TRACES (tdscpc.gov.in)", state: "none" },
    { key: "ais", label: "AIS / TIS", desc: "Annual information statement and taxpayer summary", portal: "e-filing portal (incometax.gov.in)", state: "none" },
    { key: "3cd", label: "Form 3CD (prior year)", desc: "Last year's tax audit report for opening positions", portal: "e-filing portal (incometax.gov.in)", state: "none" },
  ]);

  const set = (k: string, patch: Partial<Src>) => setSources((s) => s.map((x) => (x.key === k ? { ...x, ...patch } : x)));
  const fetchSrc = (k: string, via: "portal" | "upload") => {
    set(k, { state: "loading", via });
    setTimeout(() => {
      set(k, { state: "done" });
      const src = sources.find((s) => s.key === k)!;
      if (via === "portal") record("fetched", `${src.portal} · ${src.label} for ${maskPAN(assessee.pan)} (consent given)`);
      toast(via === "portal" ? `${src.label} fetched` : `${src.label} parsed`, via === "portal" ? "Stored encrypted in the client data room. Consent logged." : "PDF/JSON parsed and hashed.");
    }, 1200);
  };
  const allDone = sources.every((s) => s.state === "done");

  const exceptions = tdsReceivableRecon.filter((r) => r.flag !== "Matched");
  const netDiff = tdsReceivableRecon.reduce((a, r) => a + r.diff, 0);
  const turnoverEx = turnoverRecon.filter((r) => r.diff !== 0 && !/expected/i.test(r.note));

  const tdsCols: Col<(typeof tdsReceivableRecon)[number]>[] = [
    { key: "deductor", label: "Deductor", render: (r) => <div><div className="font-medium">{r.deductor}</div><div className="mono text-[11px] text-muted-foreground">TAN {r.tan} · {r.section}</div></div> },
    { key: "tds", label: "TDS · 26AS", right: true, render: (r) => <Money n={r.tds} /> },
    { key: "books", label: "TDS receivable · books", right: true, render: (r) => <Money n={r.books} /> },
    { key: "diff", label: "Difference", right: true, render: (r) => (r.diff === 0 ? <span className="text-muted-foreground">—</span> : <Money n={r.diff} tone={r.diff > 0 ? "high" : "critical"} />) },
    { key: "flag", label: "Status", render: (r) => <Flag f={r.flag} /> },
  ];
  const toCols: Col<(typeof turnoverRecon)[number]>[] = [
    { key: "item", label: "Item" },
    { key: "src", label: "Source", render: (r) => <Pill state="draft">{r.src}</Pill> },
    { key: "books", label: "Books", right: true, render: (r) => <Money n={r.books} /> },
    { key: "source", label: "Per source", right: true, render: (r) => <Money n={r.source} /> },
    { key: "diff", label: "Difference", right: true, render: (r) => (r.diff === 0 ? <span className="text-muted-foreground">—</span> : <Money n={r.diff} tone="high" />) },
    { key: "note", label: "Explanation", render: (r) => <span className="text-[12px] text-muted-foreground">{r.note}</span> },
  ];
  const cdCols: Col<(typeof clauses3CD)[number] & { id: string }>[] = [
    { key: "clause", label: "Clause", mono: true },
    { key: "title", label: "Particulars" },
    { key: "source", label: "Filled from", render: (r) => <Pill state="draft">{r.source}</Pill> },
    { key: "value", label: "Amount", right: true, render: (r) => (r.value ? <Money n={r.value} /> : <span className="text-muted-foreground">—</span>) },
    { key: "status", label: "Status", render: (r) => <Flag f={r.status === "Auto-filled" ? "OK · auto-filled" : "Review · needs input"} /> },
  ];

  return (
    <ModuleShell code="M7" title="Income tax data fetch & reconciliation" desc="Fetch 26AS, AIS/TIS and Form 3CD from TRACES / e-filing (with consent) or upload the PDFs, then reconcile TDS receivable and turnover against books." steps={steps} requires="view_income_tax" exportName="M7_IT_reconciliation.xlsx">
      {(nav) => (
        <>
          {nav.step === 0 && (
            <div className="grid gap-4 lg:grid-cols-[1fr_300px]">
              <Card title="Sources" pad={false}>
                <ul>
                  {sources.map((s) => (
                    <li key={s.key} className="flex flex-wrap items-center gap-4 border-b px-4 py-3.5 last:border-0">
                      <span className={`flex size-9 shrink-0 items-center justify-center rounded-md ${s.state === "done" ? "bg-success/15 text-success" : "bg-elevated text-muted-foreground"}`}>{s.state === "done" ? <CheckCircle2 className="size-4" /> : <FileUp className="size-4" />}</span>
                      <div className="min-w-0 flex-1">
                        <div className="text-[13px] font-semibold">{s.label}</div>
                        <div className="text-[12px] text-muted-foreground">{s.desc}</div>
                        <div className="mono mt-0.5 text-[11px] text-muted-foreground/80">{s.state === "done" ? `Loaded via ${s.via === "portal" ? s.portal : "upload"}` : s.portal}</div>
                      </div>
                      {s.state === "loading" ? (
                        <span className="text-[12px] text-muted-foreground">Fetching…</span>
                      ) : s.state === "done" ? (
                        <button onClick={() => set(s.key, { state: "none" })} className="text-[12px] text-muted-foreground hover:text-foreground">Replace</button>
                      ) : (
                        <div className="flex gap-1.5">
                          <button onClick={() => fetchSrc(s.key, "upload")} className="rounded-md border px-2.5 py-1 text-[12px] hover:bg-elevated">Upload PDF / JSON</button>
                          <button
                            disabled={!can("external_fetch")}
                            onClick={() => setConsentFor(s.key)}
                            title={can("external_fetch") ? "" : "Manager or Partner only"}
                            className="flex items-center gap-1 rounded-md bg-teal/15 px-2.5 py-1 text-[12px] font-semibold text-teal hover:bg-teal/25 disabled:opacity-40"
                          >
                            {can("external_fetch") ? <Globe className="size-3" /> : <Lock className="size-3" />} Fetch
                          </button>
                        </div>
                      )}
                    </li>
                  ))}
                </ul>
                <div className="flex items-center justify-between border-t p-4 text-[12px]">
                  <span className="text-muted-foreground">{allDone ? "All sources loaded." : "Load all three sources to run the reconciliation."}</span>
                  <button
                    disabled={!allDone}
                    onClick={() => {
                      record("viewed", "M7 · reconciliation run");
                      nav.go(1);
                    }}
                    className="rounded-md bg-teal px-3 py-1.5 font-semibold text-ink-900 hover:bg-teal/90 disabled:opacity-40"
                  >
                    Run reconciliation
                  </button>
                </div>
              </Card>
              <div className="space-y-4">
                <Card title="Assessee">
                  <KV rows={[["Name", assessee.name], ["PAN", <span className="mono">{maskPAN(assessee.pan)}</span>], ["AY", assessee.ay]]} />
                </Card>
                <div className="rounded-md border border-dashed p-3 text-[12px] text-muted-foreground">
                  <div className="mb-1 font-semibold text-foreground">Consent first</div>
                  Portal fetches use the client's e-filing credentials or DSC/OTP. CAPEX prompts for consent each time, lists the fields sent and logs the request with your name and role. Article/Staff cannot trigger fetches.
                </div>
              </div>
            </div>
          )}

          {nav.step === 1 && (
            <div className="space-y-4">
              <SegTabs cur={view} set={setView} tabs={[{ key: "tds", label: "TDS receivable vs 26AS", count: tdsReceivableRecon.length }, { key: "turnover", label: "Turnover vs AIS", count: turnoverRecon.length }, { key: "3cd", label: "Form 3CD clauses", count: clauses3CD.length }]} />
              {view === "tds" && (
                <Card pad={false}>
                  <DataTable cols={tdsCols} rows={tdsReceivableRecon} onRow={setSel} selectedId={sel?.id} />
                </Card>
              )}
              {view === "turnover" && (
                <Card pad={false}>
                  <DataTable cols={toCols} rows={turnoverRecon} />
                </Card>
              )}
              {view === "3cd" && (
                <Card pad={false}>
                  <DataTable cols={cdCols} rows={clauses3CD.map((c) => ({ ...c, id: c.clause }))} />
                </Card>
              )}
            </div>
          )}

          {nav.step === 2 && (
            <div className="space-y-4">
              <Card title={`TDS receivable exceptions · ${exceptions.length}`} pad={false} action={<ExportButton name="M7_26AS_exceptions.xlsx" small label="Export" />}>
                <DataTable cols={tdsCols} rows={exceptions} onRow={setSel} selectedId={sel?.id} />
              </Card>
              <Card title={`Turnover differences · ${turnoverEx.length}`} pad={false}>
                <DataTable cols={toCols} rows={turnoverEx} />
              </Card>
              <Callout tone="high" title="Endurance Technologies · ₹42,100 in 26AS, nothing in books">
                A 194Q credit with no matching receivable usually means sales to that customer are unbooked or booked under another name. Trace to the sales register before claiming the credit.
              </Callout>
            </div>
          )}

          {nav.step === 3 && (
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
              <SummaryStat label="26AS vs books" value={<Money n={netDiff} />} sub={`${exceptions.length} of ${tdsReceivableRecon.length} deductors differ`} tone={netDiff === 0 ? "success" : "high"} />
              <SummaryStat label="Turnover gap · GST" value={<Money n={1280000} />} sub="Credit note timing · explained" tone="high" />
              <SummaryStat label="Unbooked income" value={<Money n={16200} />} sub="Accrued FD interest per AIS" tone="critical" />
              <SummaryStat label="3CD clauses ready" value={`${clauses3CD.filter((c) => c.status === "Auto-filled").length} / ${clauses3CD.length}`} sub="Auto-filled from modules 3, 10, 12" tone="teal" />
              <div className="sm:col-span-2 lg:col-span-4">
                <Callout tone="teal" title="Feeds into">
                  Tax provision workpaper, Form 3CD draft (clauses 20(b), 21(b), 26, 34), and finding F-TAX-02 (TDS receivable not booked).
                </Callout>
              </div>
            </div>
          )}

          <ConsentModal
            open={!!consentFor}
            onClose={() => setConsentFor(null)}
            portal={sources.find((s) => s.key === consentFor)?.portal ?? ""}
            payload={[`PAN ${maskPAN(assessee.pan)}`, `Assessment year ${assessee.ay}`, "Client e-filing login (OTP to registered mobile)"]}
            onConsent={() => {
              const k = consentFor!;
              setConsentFor(null);
              fetchSrc(k, "portal");
            }}
          />

          <Drawer open={!!sel} onClose={() => setSel(null)} title={sel?.deductor} sub={sel ? `TAN ${sel.tan} · ${sel.section}` : ""}>
            {sel && (
              <div className="space-y-4">
                <Flag f={sel.flag} />
                <KV rows={[["Amount paid", <Money n={sel.amountPaid} />], ["TDS · 26AS", <Money n={sel.tds} />], ["Books", <Money n={sel.books} />], ["Difference", <Money n={sel.diff} tone={sel.diff === 0 ? undefined : sel.diff > 0 ? "high" : "critical"} />]]} />
                <div className="rounded-md border bg-elevated p-3 text-[12px]">
                  <div className="caps mb-1">Reason</div>
                  {sel.reason}
                </div>
              </div>
            )}
          </Drawer>
        </>
      )}
    </ModuleShell>
  );
}
