import { useState } from "react";
import { cn } from "@/lib/utils";
import { Card, Pill, Progress } from "../components/ui/bits";
import { ModuleShell, UploadStep, DataTable, Flag, Drawer, KV, Money, SummaryStat, Callout, SegTabs, ExportButton, type Col } from "../components/module";
import { useToast } from "../components/toast";
import { tbHeads, docTypesChecklist, type TbHead, type SupportDoc, type DocStatus } from "../lib/mock-docs";
import { CheckCircle2, Clock, AlertTriangle, FileText } from "lucide-react";

const steps = ["Input", "Results", "Exceptions", "Summary"];
type Group = "all" | TbHead["group"];

const statusTone: Record<DocStatus, "resolved" | "investigating" | "open"> = { Verified: "resolved", Pending: "investigating", Discrepancy: "open" };
const StatusIcon = ({ s }: { s: DocStatus }) => (s === "Verified" ? <CheckCircle2 className="size-3.5 text-success" /> : s === "Pending" ? <Clock className="size-3.5 text-high" /> : <AlertTriangle className="size-3.5 text-critical" />);

const docDiff = (d: SupportDoc, ledger: number) => (d.docBalance === undefined ? 0 : d.docBalance - (d.booksBalance ?? ledger));

type HeadRow = TbHead & { verified: number; pending: number; disc: number; pct: number; diff: number; flag: string };

const withStats = (h: TbHead): HeadRow => {
  const verified = h.docs.filter((d) => d.status === "Verified").length;
  const pending = h.docs.filter((d) => d.status === "Pending").length;
  const disc = h.docs.filter((d) => d.status === "Discrepancy").length;
  const pct = Math.round((verified / h.docs.length) * 100);
  const diff = h.docs.reduce((a, d) => a + docDiff(d, h.ledgerBalance), 0);
  const flag = disc ? "Discrepancy" : pending ? "Pending documents" : "Verified";
  return { ...h, verified, pending, disc, pct, diff, flag };
};

export default function TbDocumentsPage() {
  const [ran, setRan] = useState(false);
  const [heads, setHeads] = useState<TbHead[]>(tbHeads);
  const [group, setGroup] = useState<Group>("all");
  const [selId, setSelId] = useState<string | null>(null);
  const { toast } = useToast();

  const rows = heads.map(withStats);
  const visible = group === "all" ? rows : rows.filter((r) => r.group === group);
  const sel = rows.find((r) => r.id === selId) ?? null;
  const allDocs = rows.flatMap((r) => r.docs.map((d) => ({ ...d, head: r.head, headId: r.id, ledger: r.ledgerBalance })));
  const totalDocs = allDocs.length;
  const verifiedDocs = allDocs.filter((d) => d.status === "Verified").length;
  const pendingDocs = allDocs.filter((d) => d.status === "Pending");
  const discDocs = allDocs.filter((d) => d.status === "Discrepancy");
  const completion = Math.round((verifiedDocs / totalDocs) * 100);

  const setStatus = (headId: string, docId: string, status: DocStatus) => {
    setHeads((hs) => hs.map((h) => (h.id !== headId ? h : { ...h, docs: h.docs.map((d) => (d.id === docId ? { ...d, status } : d)) })));
    toast(`Marked ${status}`, `${docId} · change logged in the workpaper trail.`, "info");
  };

  const cols: Col<HeadRow>[] = [
    { key: "id", label: "TB head", render: (r) => <div><div className="font-semibold">{r.head}</div><div className="mono text-[11px] text-muted-foreground">{r.id} · {r.group}</div></div> },
    { key: "ledgerBalance", label: "Ledger balance", right: true, render: (r) => <Money n={r.ledgerBalance} /> },
    { key: "docs", label: "Documents", render: (r) => <span className="mono text-[12px]"><span className="text-success">{r.verified}</span> / <span className="text-high">{r.pending}</span> / <span className="text-critical">{r.disc}</span> <span className="text-muted-foreground">of {r.docs.length}</span></span> },
    { key: "pct", label: "Complete", render: (r) => <div className="flex items-center gap-2"><Progress value={r.pct} className="w-20" tone={r.pct === 100 ? "success" : r.disc ? "critical" : "high"} /><span className="mono text-[12px]">{r.pct}%</span></div> },
    { key: "diff", label: "Doc − books", right: true, render: (r) => (r.diff ? <Money n={r.diff} tone={Math.abs(r.diff) > 500000 ? "critical" : "high"} /> : <span className="text-muted-foreground">—</span>) },
    { key: "flag", label: "Status", render: (r) => <Flag f={r.flag} /> },
  ];

  type DocRow = (typeof allDocs)[number];
  const docCols: Col<DocRow>[] = [
    { key: "name", label: "Document", render: (d) => <div><div className="flex items-center gap-1.5 text-[13px]"><StatusIcon s={d.status} />{d.name}</div><div className="text-[11px] text-muted-foreground">{d.head} · {d.type}</div></div> },
    { key: "docBalance", label: "Per document", right: true, render: (d) => (d.docBalance !== undefined ? <Money n={d.docBalance} /> : <span className="text-muted-foreground">—</span>) },
    { key: "ledger", label: "Per books", right: true, render: (d) => <Money n={d.booksBalance ?? d.ledger} /> },
    { key: "diff", label: "Difference", right: true, render: (d) => (docDiff(d, d.ledger) ? <Money n={docDiff(d, d.ledger)} tone="critical" /> : <span className="text-muted-foreground">—</span>) },
    { key: "note", label: "Note", className: "max-w-[280px]", render: (d) => <span className="text-[12px] text-muted-foreground">{d.note ?? "—"}</span> },
  ];

  const groupTabs = (["all", "Assets", "Liabilities", "Income", "Expenses"] as Group[]).map((g) => ({ key: g, label: g === "all" ? "All heads" : g, count: g === "all" ? rows.length : rows.filter((r) => r.group === g).length }));

  return (
    <ModuleShell code="M11" title="Documents vs Trial Balance" desc="Every trial-balance head mapped to the supporting documents an auditor expects. Track what is verified, pending or in dispute, and see where document balances differ from the books." steps={steps} exportName="M11_TB_document_checklist.xlsx" initialStep={ran ? 1 : 0}>
      {(nav) => (
        <>
          {nav.step === 0 && (
            <UploadStep
              inputs={[
                { key: "tb", label: "Trial balance · 31 Mar 2026", desc: "Grouped TB with ledger codes", formats: "Tally XML · Excel", sample: "TB_310326.xlsx", rows: 412 },
                { key: "docs", label: "Supporting documents", desc: "Bank statements, confirmations, registers, returns — bulk upload or link evidence room", formats: "PDF · Excel · ZIP", sample: "Evidence room · 38 files linked", rows: 38 },
              ]}
              runLabel="Build checklist"
              note="Each TB group maps to a fixed document checklist (bank → statement + confirmation; debtors → ageing + confirmations; loans → statement + sanction letter, and so on). Balances are read from documents where a figure exists and compared to the ledger."
              onRun={() => {
                setRan(true);
                nav.go(1);
              }}
              extra={
                <div>
                  <div className="caps mb-2">Standard checklist</div>
                  <div className="flex flex-wrap gap-1.5">
                    {docTypesChecklist.map((d) => (
                      <span key={d} className="rounded-full border px-2 py-0.5 text-[11px] text-muted-foreground">
                        {d}
                      </span>
                    ))}
                  </div>
                </div>
              }
            />
          )}

          {nav.step === 1 && (
            <div className="space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <SegTabs cur={group} set={setGroup} tabs={groupTabs} />
                <div className="flex items-center gap-2 text-[12px] text-muted-foreground">
                  <span className="mono text-[13px] font-semibold text-foreground">{completion}%</span> documents verified
                  <Progress value={completion} className="w-28" tone={completion === 100 ? "success" : "teal"} />
                </div>
              </div>
              <Card pad={false}>
                <DataTable cols={cols} rows={visible} onRow={(r) => setSelId(r.id)} selectedId={selId ?? undefined} />
              </Card>
              <p className="text-[12px] text-muted-foreground">Legend: verified / pending / discrepancy. Click a head to open its checklist and update document status.</p>
            </div>
          )}

          {nav.step === 2 && (
            <div className="space-y-4">
              <Card title={`Balance discrepancies · ${discDocs.length}`} pad={false} action={<ExportButton name="M11_discrepancies.xlsx" small label="Export" />}>
                <DataTable cols={docCols} rows={discDocs} onRow={(d) => setSelId(d.headId)} />
              </Card>
              <Card title={`Pending from client · ${pendingDocs.length}`} pad={false}>
                <DataTable
                  cols={[
                    { key: "name", label: "Document", render: (d) => <div><div className="text-[13px]">{d.name}</div><div className="text-[11px] text-muted-foreground">{d.head} · {d.type}</div></div> },
                    { key: "note", label: "Follow-up", render: (d) => <span className="text-[12px] text-muted-foreground">{d.note ?? "Requested"}</span> },
                    { key: "act", label: "", right: true, render: (d) => <button onClick={(e) => { e.stopPropagation(); setStatus(d.headId, d.id, "Verified"); }} className="rounded-md border px-2 py-1 text-[12px] hover:bg-elevated">Mark received</button> },
                  ]}
                  rows={pendingDocs}
                  onRow={(d) => setSelId(d.headId)}
                />
              </Card>
              <Callout tone="high" title="Material differences">
                Stock statement to bank exceeds books by <Money n={2270000} /> (TB-03) and Tata Motors confirmation is short by <Money n={740000} /> (TB-02). Both need a reconciliation from the client before sign-off; the stock difference may indicate inflated drawing power.
              </Callout>
            </div>
          )}

          {nav.step === 3 && (
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
              <SummaryStat label="Checklist completion" value={`${completion}%`} sub={`${verifiedDocs} of ${totalDocs} documents verified`} tone="teal" />
              <SummaryStat label="Heads fully verified" value={`${rows.filter((r) => r.pct === 100).length} / ${rows.length}`} sub="TB heads with every document ticked" tone="success" />
              <SummaryStat label="Pending" value={pendingDocs.length} sub="Awaiting client / third party" tone="high" />
              <SummaryStat label="Discrepancies" value={discDocs.length} sub={`Largest ₹${Math.max(...discDocs.map((d) => Math.abs(docDiff(d, d.ledger)))).toLocaleString("en-IN")}`} tone="critical" />
              <div className="sm:col-span-2 lg:col-span-4">
                <Card title="Completion by group">
                  <div className="grid gap-3 sm:grid-cols-4">
                    {(["Assets", "Liabilities", "Income", "Expenses"] as TbHead["group"][]).map((g) => {
                      const gh = rows.filter((r) => r.group === g);
                      const gd = gh.flatMap((r) => r.docs);
                      const p = gd.length ? Math.round((gd.filter((d) => d.status === "Verified").length / gd.length) * 100) : 0;
                      return (
                        <div key={g}>
                          <div className="mb-1 flex justify-between text-[12px]"><span>{g}</span><span className="mono">{p}%</span></div>
                          <Progress value={p} tone={p === 100 ? "success" : "teal"} />
                          <div className="mt-1 text-[11px] text-muted-foreground">{gh.length} heads · {gd.length} docs</div>
                        </div>
                      );
                    })}
                  </div>
                </Card>
              </div>
              <div className="sm:col-span-2 lg:col-span-4">
                <Callout tone="teal" title="Feeds into">
                  Evidence room links, the workpaper index and the audit pack readiness gate (blocks sign-off while any head has a Discrepancy).
                </Callout>
              </div>
            </div>
          )}

          <Drawer open={!!sel} onClose={() => setSelId(null)} title={sel?.head ?? ""} sub={sel ? `${sel.id} · ${sel.group} · ledger ${new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 0 }).format(sel.ledgerBalance)}` : ""}>
            {sel && (
              <div className="space-y-4">
                <div className="flex items-center gap-3">
                  <Progress value={sel.pct} className="flex-1" tone={sel.pct === 100 ? "success" : sel.disc ? "critical" : "high"} />
                  <span className="mono text-[12px]">{sel.pct}%</span>
                </div>
                <ul className="space-y-2">
                  {sel.docs.map((d: SupportDoc) => (
                    <li key={d.id} className="rounded-md border p-3">
                      <div className="flex items-start justify-between gap-2">
                        <div className="min-w-0">
                          <div className="flex items-center gap-1.5 text-[13px] font-semibold"><FileText className="size-3.5 shrink-0 text-muted-foreground" /><span className="truncate">{d.name}</span></div>
                          <div className="mt-0.5 text-[11px] text-muted-foreground">{d.type}{d.file ? ` · ${d.file}` : ""}{d.received ? ` · received ${d.received}` : ""}</div>
                        </div>
                        <Pill state={statusTone[d.status]}>{d.status}</Pill>
                      </div>
                      {d.docBalance !== undefined && (
                        <div className="mt-2">
                          <KV rows={[["Per document", <Money n={d.docBalance} />], ["Per books", <Money n={d.booksBalance ?? sel.ledgerBalance} />], ["Difference", docDiff(d, sel.ledgerBalance) ? <Money n={docDiff(d, sel.ledgerBalance)} tone="critical" /> : <span className="text-success">Nil · agrees</span>]]} />
                        </div>
                      )}
                      {d.note && <div className="mt-2 rounded bg-elevated p-2 text-[12px] text-muted-foreground">{d.note}</div>}
                      <div className="mt-2 flex gap-1">
                        {(["Verified", "Pending", "Discrepancy"] as DocStatus[]).map((s) => (
                          <button key={s} onClick={() => setStatus(sel.id, d.id, s)} disabled={d.status === s} className={cn("rounded px-2 py-0.5 text-[11px]", d.status === s ? "bg-teal/15 font-semibold text-teal" : "border hover:bg-elevated")}>
                            {s}
                          </button>
                        ))}
                      </div>
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </Drawer>
        </>
      )}
    </ModuleShell>
  );
}
