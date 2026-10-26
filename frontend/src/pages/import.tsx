import { useState } from "react";
import { Link } from "wouter";
import { Shell } from "../components/shell";
import { Card, Chip, FlowRail, PageHeader, Pill, Progress, Td, Th } from "../components/ui/bits";
import { importBatches } from "../lib/mock";
import { cn } from "@/lib/utils";
import { AlertTriangle, ArrowRight, CheckCircle2, FileSpreadsheet, FileText, Landmark, Link2, UploadCloud, X } from "lucide-react";

const sources = [
  { key: "tally-xml", label: "Tally XML", icon: FileText, desc: "Day book / voucher export from Tally Prime", family: "TALLY" },
  { key: "tally-http", label: "Tally HTTP connector", icon: Link2, desc: "Pull from Tally on local network (port 9000)", family: "TALLY" },
  { key: "gl-xlsx", label: "Fixed-format GL XLSX", icon: FileSpreadsheet, desc: "CAPEX GL template · 11 columns", family: "GL_XLSX" },
  { key: "baseline", label: "Opening balance baseline", icon: FileSpreadsheet, desc: "Account-level balances as at period start", family: "BASELINE" },
  { key: "erp", label: "Zoho / SAP export", icon: FileSpreadsheet, desc: "Validated CSV / XLSX export. No live API.", family: "ERP_EXPORT" },
  { key: "recon", label: "Bank statements & challans", icon: Landmark, desc: "Reconciliation inputs only, not journals", family: "RECON_INPUT" },
];

type Phase = "idle" | "uploading" | "parsing" | "done";

export default function ImportPage() {
  const [src, setSrc] = useState("tally-xml");
  const [phase, setPhase] = useState<Phase>("idle");
  const [pct, setPct] = useState(0);
  const [sel, setSel] = useState<string | null>("IB-0412");
  const batch = importBatches.find((b) => b.id === sel);

  const simulate = () => {
    setPhase("uploading");
    setPct(0);
    let p = 0;
    const t = setInterval(() => {
      p += 8;
      setPct(p);
      if (p >= 40 && p < 48) setPhase("parsing");
      if (p >= 100) {
        clearInterval(t);
        setPhase("done");
      }
    }, 120);
  };

  return (
    <Shell>
      <FlowRail active="import" />
      <PageHeader
        eyebrow="Steps 1 → 3 of the flow"
        title="Import accounting data"
        desc="Every upload becomes an ImportBatch with a SHA-256 hash, parser version, coverage window and validation report. Files are normalised into canonical journal records so rules never need to know the source."
        actions={
          <Link to="/app/dataset" className="flex items-center gap-1.5 rounded-md bg-teal px-3 py-2 text-sm font-semibold text-ink-900 hover:bg-teal/90">
            Check dataset readiness <ArrowRight className="size-4" />
          </Link>
        }
      />

      <div className="grid gap-4 xl:grid-cols-[320px_1fr]">
        <div className="space-y-4">
          <Card title="Source" pad={false}>
            <ul className="p-2">
              {sources.map((s) => (
                <li key={s.key}>
                  <button onClick={() => setSrc(s.key)} className={cn("flex w-full items-start gap-3 rounded-md px-3 py-2.5 text-left", src === s.key ? "bg-teal/15" : "hover:bg-elevated")}>
                    <s.icon className={cn("mt-0.5 size-4", src === s.key ? "text-teal" : "text-muted-foreground")} />
                    <span className="flex-1">
                      <div className={cn("text-[13px] font-semibold", src === s.key && "text-teal")}>{s.label}</div>
                      <div className="text-[11px] text-muted-foreground">{s.desc}</div>
                    </span>
                    <Chip>{s.family}</Chip>
                  </button>
                </li>
              ))}
            </ul>
          </Card>
          <div className="rounded-md border border-dashed p-3 text-[12px] text-muted-foreground">
            No live SAP, Zoho, GST, MCA or income-tax API integrations are claimed. All adapters are validated file-based imports.
          </div>
        </div>

        <div className="space-y-4">
          <Card title={`Upload · ${sources.find((s) => s.key === src)?.label}`}>
            {phase === "idle" && (
              <button onClick={simulate} className="grid w-full place-items-center gap-2 rounded-lg border-2 border-dashed border-teal/40 bg-teal/5 px-6 py-10 text-center hover:bg-teal/10">
                <UploadCloud className="size-8 text-teal" />
                <div className="text-sm font-semibold">Drop file here or click to browse</div>
                <div className="text-[12px] text-muted-foreground">.xml up to 250 MB · parsed synchronously · SHA-256 computed on receipt</div>
              </button>
            )}
            {phase !== "idle" && (
              <div className="rounded-lg border p-4">
                <div className="flex items-center gap-3">
                  <FileText className="size-5 text-teal" />
                  <div className="flex-1">
                    <div className="mono text-[13px] font-semibold">ArvindPrecision_DayBook_FY2526_v2.xml</div>
                    <div className="text-[11px] text-muted-foreground">62.4 MB · Tally Prime 4.1 export</div>
                  </div>
                  {phase === "done" ? <Pill state="VALIDATED" /> : <span className="mono text-[12px] text-muted-foreground">{pct}%</span>}
                  {phase === "done" && (
                    <button onClick={() => setPhase("idle")} className="rounded p-1 hover:bg-elevated">
                      <X className="size-4" />
                    </button>
                  )}
                </div>
                <Progress value={pct} className="mt-3" tone={phase === "done" ? "success" : "teal"} />
                <ol className="mt-3 grid grid-cols-4 gap-2 text-[11px]">
                  {[
                    ["Upload", pct >= 40],
                    ["Hash & parse", pct >= 70],
                    ["Normalise", pct >= 90],
                    ["Validate", pct >= 100],
                  ].map(([l, ok]) => (
                    <li key={l as string} className={cn("flex items-center gap-1.5 rounded-md border px-2 py-1.5", ok ? "border-success/40 text-success" : "text-muted-foreground")}>
                      {ok ? <CheckCircle2 className="size-3.5" /> : <span className="size-3.5 rounded-full border" />} {l}
                    </li>
                  ))}
                </ol>
                {phase === "done" && (
                  <div className="mt-3 grid gap-2 text-[12px] md:grid-cols-3">
                    <div className="rounded-md bg-elevated p-2">
                      <div className="caps">Documents</div>
                      <div className="mono mt-0.5 font-semibold">18,432</div>
                    </div>
                    <div className="rounded-md bg-elevated p-2">
                      <div className="caps">Lines</div>
                      <div className="mono mt-0.5 font-semibold">41,207</div>
                    </div>
                    <div className="rounded-md bg-elevated p-2">
                      <div className="caps">Result</div>
                      <div className="mt-0.5 font-semibold text-high">3 warnings · 0 errors</div>
                    </div>
                  </div>
                )}
              </div>
            )}
          </Card>

          <Card title="Import batches" pad={false}>
            <div className="overflow-x-auto">
              <table className="w-full">
                <thead>
                  <tr className="border-b">
                    <Th>Batch</Th>
                    <Th>Source</Th>
                    <Th>Coverage</Th>
                    <Th right>Docs</Th>
                    <Th>Hash</Th>
                    <Th>Parser</Th>
                    <Th>Status</Th>
                    <Th>Uploaded</Th>
                  </tr>
                </thead>
                <tbody>
                  {importBatches.map((b) => (
                    <tr key={b.id} onClick={() => setSel(b.id)} className={cn("cursor-pointer border-b last:border-0 hover:bg-elevated/60", sel === b.id && "bg-teal/10")}>
                      <Td mono>{b.id}</Td>
                      <Td>
                        <div className="font-medium">{b.source}</div>
                        <div className="mono truncate text-[11px] text-muted-foreground" style={{ maxWidth: 220 }}>
                          {b.file}
                        </div>
                      </Td>
                      <Td mono className="text-[12px]">{b.coverage}</Td>
                      <Td right mono>{b.entries.toLocaleString("en-IN")}</Td>
                      <Td mono className="text-[12px] text-muted-foreground">{b.hash}</Td>
                      <Td mono className="text-[12px]">{b.parser}</Td>
                      <Td>
                        <Pill state={b.status} />
                      </Td>
                      <Td className="text-[12px] text-muted-foreground">{b.at}</Td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Card>

          {batch && (
            <Card title={`Validation report · ${batch.id}`} action={<Chip>{batch.parser}</Chip>}>
              <div className="grid gap-4 md:grid-cols-[1fr_1fr]">
                <dl className="space-y-2 text-[12px]">
                  {[
                    ["File", batch.file],
                    ["Family", batch.family],
                    ["SHA-256", batch.fullHash],
                    ["Coverage", batch.coverage],
                    ["Documents / lines", `${batch.entries.toLocaleString("en-IN")} / ${batch.lines.toLocaleString("en-IN")}`],
                    ["Uploaded by", `${batch.uploadedBy} · ${batch.at}`],
                  ].map(([k, v]) => (
                    <div key={k} className="grid grid-cols-[130px_1fr] gap-2 border-b pb-2">
                      <dt className="text-muted-foreground">{k}</dt>
                      <dd className="mono break-all">{v}</dd>
                    </div>
                  ))}
                </dl>
                <div className="space-y-2">
                  <div className="caps">Messages</div>
                  {batch.id === "IB-0412" && (
                    <>
                      <Msg tone="warn" text="3 vouchers with voucher type 'Memorandum' skipped (unsupported for scrutiny; retained in lineage)." />
                      <Msg tone="warn" text="Narration empty on 23 journal vouchers above ₹1,00,000." />
                      <Msg tone="warn" text="Tally amount contract detected: '10000.00 Dr' style. Parsed with sign normalisation." />
                      <Msg tone="ok" text="All 18,432 documents balance. 412 ledger accounts resolved to LedgerAccount." />
                    </>
                  )}
                  {batch.id === "IB-0402" && (
                    <>
                      <Msg tone="err" text="Superseded: overlaps IB-0412 coverage (Apr–Jun 2025) from a different source family." />
                      <Msg tone="warn" text="2 rows had trailing spaces in account codes; trimmed." />
                    </>
                  )}
                  {batch.id === "IB-0410" && <Msg tone="warn" text="Statement has 3 rows with missing narration; matched by amount + date." />}
                  {["IB-0411", "IB-0409"].includes(batch.id) && <Msg tone="ok" text="No warnings. Batch fully validated." />}
                </div>
              </div>
            </Card>
          )}
        </div>
      </div>
    </Shell>
  );
}

function Msg({ tone, text }: { tone: "ok" | "warn" | "err"; text: string }) {
  return (
    <div className={cn("flex items-start gap-2 rounded-md border p-2 text-[12px]", tone === "warn" && "border-high/30 bg-high/10", tone === "err" && "border-critical/30 bg-critical/10", tone === "ok" && "border-success/30 bg-success/10")}>
      {tone === "ok" ? <CheckCircle2 className="mt-0.5 size-3.5 shrink-0 text-success" /> : <AlertTriangle className={cn("mt-0.5 size-3.5 shrink-0", tone === "warn" ? "text-high" : "text-critical")} />}
      {text}
    </div>
  );
}
