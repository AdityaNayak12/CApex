import { useState } from "react";
import { Card } from "../components/ui/bits";
import { ModuleShell, UploadStep, DataTable, Flag, Drawer, KV, Money, SummaryStat, Callout, SegTabs, ExportButton, type Col } from "../components/module";
import { useRole } from "../components/role";
import { purchaseRecon, gstr3bVsBooks, gstr1VsBooks, suppliers, type PurchaseRecon, type ReconCat } from "../lib/mock-gst";

const steps = ["Input", "Results", "Exceptions", "Summary"];
const cats: ReconCat[] = ["Matched", "Mismatch · amount/tax", "In books, not in 2B", "In 2B, not in books", "Invoice no. / date mismatch"];

type View = "2b" | "3b" | "g1";

export default function GstReconPage() {
  const { maskGSTIN } = useRole();
  const [ran, setRan] = useState(false);
  const [view, setView] = useState<View>("2b");
  const [cat, setCat] = useState<"all" | ReconCat>("all");
  const [sel, setSel] = useState<PurchaseRecon | null>(null);

  const rows = cat === "all" ? purchaseRecon : purchaseRecon.filter((r) => r.cat === cat);
  const count = (c: ReconCat) => purchaseRecon.filter((r) => r.cat === c).length;
  const exceptions = purchaseRecon.filter((r) => r.cat !== "Matched");

  const riskySupplierGstins = new Set(suppliers.filter((s) => /cancel|suspend/i.test(s.status)).map((s) => s.gstin));
  const itcAtRisk = purchaseRecon.filter((r) => (r.cat === "In books, not in 2B" && riskySupplierGstins.has(r.gstin)) || r.cat === "Mismatch · amount/tax").reduce((a, r) => a + Math.max(0, r.taxBooks - r.tax2b), 0);
  const itcNotClaimed = purchaseRecon.filter((r) => r.cat === "In 2B, not in books").reduce((a, r) => a + r.tax2b, 0);
  const itcBooks = purchaseRecon.reduce((a, r) => a + r.taxBooks, 0);
  const itc2b = purchaseRecon.reduce((a, r) => a + r.tax2b, 0);
  const m3bDiff = gstr3bVsBooks.filter((m) => m.salesBooks !== m.sales3b || m.itcBooks !== m.itc3b);

  const cols: Col<PurchaseRecon>[] = [
    { key: "supplier", label: "Supplier", render: (r) => <div><div className="font-medium">{r.supplier}</div><div className="mono text-[11px] text-muted-foreground">{maskGSTIN(r.gstin)}</div></div> },
    { key: "inv", label: "Invoice (books / 2B)", render: (r) => <div className="mono text-[12px]"><div>{r.invBooks}</div><div className="text-muted-foreground">{r.inv2b}</div></div> },
    { key: "taxBooks", label: "Tax · books", right: true, render: (r) => <Money n={r.taxBooks} /> },
    { key: "tax2b", label: "Tax · 2B", right: true, render: (r) => <Money n={r.tax2b} /> },
    { key: "diff", label: "Difference", right: true, render: (r) => { const d = r.taxBooks - r.tax2b; return d === 0 ? <span className="text-muted-foreground">—</span> : <Money n={d} tone={d > 0 ? "critical" : "high"} />; } },
    { key: "cat", label: "Category", render: (r) => <Flag f={r.cat} /> },
  ];

  const cols3b: Col<(typeof gstr3bVsBooks)[number]>[] = [
    { key: "period", label: "Period", mono: true },
    { key: "salesBooks", label: "Sales · books", right: true, render: (r) => <Money n={r.salesBooks} /> },
    { key: "sales3b", label: "Sales · 3B", right: true, render: (r) => <Money n={r.sales3b} /> },
    { key: "itcBooks", label: "ITC · books", right: true, render: (r) => <Money n={r.itcBooks} /> },
    { key: "itc3b", label: "ITC · 3B", right: true, render: (r) => <Money n={r.itc3b} /> },
    { key: "flag", label: "Status", render: (r) => <Flag f={r.salesBooks !== r.sales3b ? "Mismatch · sales" : r.itcBooks !== r.itc3b ? "Mismatch · ITC" : "Matched"} /> },
  ];

  const colsG1: Col<(typeof gstr1VsBooks)[number]>[] = [
    { key: "item", label: "Line item" },
    { key: "books", label: "Books", right: true, render: (r) => <Money n={r.books} /> },
    { key: "gstr1", label: "GSTR-1", right: true, render: (r) => <Money n={r.gstr1} /> },
    { key: "diff", label: "Difference", right: true, render: (r) => (r.diff === 0 ? <span className="text-muted-foreground">—</span> : <Money n={r.diff} tone="high" />) },
    { key: "note", label: "Note", render: (r) => <span className="text-[12px] text-muted-foreground">{r.note}</span> },
  ];

  return (
    <ModuleShell code="M5" title="GST reconciliation" desc="Purchase register vs GSTR-2B, GSTR-3B vs books, and GSTR-1 vs sales register. Every unmatched line carries a reason and an ITC-at-risk figure." steps={steps} exportName="M5_GST_reconciliation.xlsx" initialStep={ran ? 1 : 0}>
      {(nav) => (
        <>
          {nav.step === 0 && (
            <UploadStep
              inputs={[
                { key: "pr", label: "Purchase register", desc: "Supplier GSTIN, invoice no., date, taxable value, IGST/CGST/SGST", formats: "Tally XML · Excel · CSV", sample: "Purchase_Register_FY26.xlsx", rows: 1426 },
                { key: "2b", label: "GSTR-2B (12 months)", desc: "Downloaded JSON or fetched in M4", formats: "JSON · Excel", sample: "GSTR2B_Apr25_Mar26.json", rows: 1426 },
                { key: "3b", label: "GSTR-3B filed returns", desc: "Table 3.1 and 4 for each month", formats: "PDF · JSON", sample: "GSTR3B_FY26.json", rows: 12 },
                { key: "sr", label: "Sales register + GSTR-1", desc: "For the outward-supply reconciliation tab", formats: "Excel · JSON", sample: "Sales_Register_GSTR1_FY26.xlsx", rows: 3918, optional: true },
              ]}
              runLabel="Run reconciliation"
              note="Matching is exact on GSTIN + invoice number + date, then fuzzy (leading zeros, separators, ±7 days) at ≥95% confidence. Tolerance ₹1 per tax head. No LLM."
              onRun={() => {
                setRan(true);
                nav.go(1);
              }}
            />
          )}

          {nav.step === 1 && (
            <div className="space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <SegTabs cur={view} set={setView} tabs={[{ key: "2b", label: "GSTR-2B vs purchases", count: purchaseRecon.length }, { key: "3b", label: "GSTR-3B vs books", count: 12 }, { key: "g1", label: "GSTR-1 vs sales", count: gstr1VsBooks.length }]} />
                {view === "2b" && (
                  <select value={cat} onChange={(e) => setCat(e.target.value as "all" | ReconCat)} className="rounded-md border bg-card px-2.5 py-1.5 text-[12px] outline-none focus:border-teal">
                    <option value="all">All categories ({purchaseRecon.length})</option>
                    {cats.map((c) => (
                      <option key={c} value={c}>
                        {c} ({count(c)})
                      </option>
                    ))}
                  </select>
                )}
              </div>

              {view === "2b" && (
                <>
                  <div className="grid gap-2 sm:grid-cols-5">
                    {cats.map((c) => (
                      <button key={c} onClick={() => setCat(cat === c ? "all" : c)} className={`card p-3 text-left transition-colors hover:bg-elevated/60 ${cat === c ? "ring-1 ring-teal" : ""}`}>
                        <div className="mono text-[20px] font-semibold leading-none">{count(c)}</div>
                        <div className="mt-1.5 text-[11px] leading-tight text-muted-foreground">{c}</div>
                      </button>
                    ))}
                  </div>
                  <Card pad={false}>
                    <DataTable cols={cols} rows={rows} onRow={setSel} selectedId={sel?.id} limit={8} />
                  </Card>
                </>
              )}
              {view === "3b" && (
                <Card pad={false}>
                  <DataTable cols={cols3b} rows={gstr3bVsBooks} limit={12} />
                </Card>
              )}
              {view === "g1" && (
                <Card pad={false}>
                  <DataTable cols={colsG1} rows={gstr1VsBooks} />
                </Card>
              )}
            </div>
          )}

          {nav.step === 2 && (
            <div className="space-y-4">
              <Card title={`2B exceptions · ${exceptions.length} invoices`} pad={false} action={<ExportButton name="M5_2B_exceptions.xlsx" small label="Export" />}>
                <DataTable cols={cols} rows={exceptions} onRow={setSel} selectedId={sel?.id} limit={10} />
              </Card>
              <Card title={`3B vs books · ${m3bDiff.length} months differ`} pad={false}>
                <DataTable cols={cols3b} rows={m3bDiff} empty="All months agree." />
              </Card>
              <Callout tone="critical" title="ITC at risk · Sec 16(2)(aa), 16(2)(c), Rule 36(4)">
                Invoices from suspended or cancelled suppliers not reflected in 2B, plus tax mismatches where books exceed 2B, total <Money n={itcAtRisk} tone="critical" />. Recommend reversal with interest u/s 50(3) unless the supplier files before the annual return.
              </Callout>
            </div>
          )}

          {nav.step === 3 && (
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
              <SummaryStat label="Match rate" value={`${Math.round((count("Matched") / purchaseRecon.length) * 100)}%`} sub={`${count("Matched")} of ${purchaseRecon.length} sample invoices`} tone="success" />
              <SummaryStat label="ITC at risk" value={<Money n={itcAtRisk} />} sub="Cancelled/suspended suppliers + tax mismatch" tone="critical" />
              <SummaryStat label="ITC not claimed" value={<Money n={itcNotClaimed} />} sub="In 2B, not in books · claim before Nov 2026" tone="high" />
              <SummaryStat label="ITC · books vs 2B" value={<Money n={itcBooks - itc2b} />} sub={`Books ₹${(itcBooks / 100000).toFixed(1)}L · 2B ₹${(itc2b / 100000).toFixed(1)}L`} />
              <div className="sm:col-span-2 lg:col-span-4 grid gap-3 lg:grid-cols-2">
                <Callout tone="high" title="GSTR-3B vs books · Mar 2026">
                  Sales reported in 3B exceed books by <Money n={1280000} /> — six credit notes dated 28–31 Mar booked in FY26 but reported in April's GSTR-1. Timing only; document in workpaper WP-GST-04.
                </Callout>
                <Callout tone="teal" title="Feeds into">
                  Findings F-GST-* (ITC reversal), Form 3CD clause 27(a) via M7, and Statutory dues head TB-07 in M11.
                </Callout>
              </div>
            </div>
          )}

          <Drawer open={!!sel} onClose={() => setSel(null)} title={sel?.supplier} sub={sel ? `${sel.id} · ${maskGSTIN(sel.gstin)}` : ""}>
            {sel && (
              <div className="space-y-4">
                <Flag f={sel.cat} />
                <KV
                  rows={[
                    ["Invoice · books", <span className="mono">{sel.invBooks} · {sel.dateBooks}</span>],
                    ["Invoice · 2B", <span className="mono">{sel.inv2b} · {sel.date2b}</span>],
                    ["Taxable · books", <Money n={sel.taxableBooks} />],
                    ["Taxable · 2B", <Money n={sel.taxable2b} />],
                    ["Tax · books", <Money n={sel.taxBooks} />],
                    ["Tax · 2B", <Money n={sel.tax2b} />],
                    ["Difference", <Money n={sel.taxBooks - sel.tax2b} tone={sel.taxBooks - sel.tax2b > 0 ? "critical" : "high"} />],
                  ]}
                />
                <div className="rounded-md border bg-elevated p-3 text-[12px]">
                  <div className="caps mb-1">Why it did not match</div>
                  {sel.note || "Exact match on GSTIN, invoice number, date and tax."}
                </div>
                <div className="rounded-md border p-3 text-[12px]">
                  <div className="caps mb-1">Suggested action</div>
                  {sel.cat === "Matched" && "None."}
                  {sel.cat === "Mismatch · amount/tax" && "Obtain supplier's copy of the invoice. Restrict ITC to the 2B figure until the supplier amends GSTR-1."}
                  {sel.cat === "In books, not in 2B" && "Confirm supplier's GSTR-1 filing. If the supplier is cancelled or suspended, reverse ITC with interest u/s 50(3)."}
                  {sel.cat === "In 2B, not in books" && "Trace the invoice to goods receipt. Book in the correct period and claim ITC before the Sec 16(4) deadline."}
                  {sel.cat === "Invoice no. / date mismatch" && "Accept the fuzzy match after eyeballing; ask accounts to key invoice numbers exactly as printed."}
                </div>
              </div>
            )}
          </Drawer>
        </>
      )}
    </ModuleShell>
  );
}
