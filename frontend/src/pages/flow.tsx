import { Link } from "wouter";
import { Shell } from "../components/shell";
import { Card, PageHeader, Pill, StateFlow } from "../components/ui/bits";
import { ArrowDown, ArrowRight } from "lucide-react";

const nodes = [
  { n: "01", title: "Accounting file", to: "/app/import", sub: "Tally XML · Tally HTTP · GL XLSX · OB baseline · Zoho/SAP CSV · Bank & challans", screen: "Import data" },
  { n: "02", title: "Parse & validate", to: "/app/import", sub: "ImportBatch: SHA-256, parser version, coverage, validation report", screen: "Import data → batch detail" },
  { n: "03", title: "Canonical journal records", to: "/app/dataset", sub: "JournalEntry · JournalLine · LedgerAccount · BalanceCheckpoint · TrialBalanceSnapshot", screen: "Dataset readiness → lineage" },
  { n: "04", title: "Dataset readiness & lineage", to: "/app/dataset", sub: "9 checks → INVALID / PARTIAL / READY / READY_WITH_WARNINGS", screen: "Dataset readiness" },
  { n: "05", title: "Deterministic scrutiny", to: "/app/scrutiny", sub: "Core · SA 550/570 · Manufacturing · Forensic. Rule versions recorded.", screen: "Pre-audit scrutiny → run" },
  { n: "06", title: "Findings & exceptions", to: "/app/findings", sub: "Rule id, severity, explanation, action, refs, fingerprint, notes", screen: "Findings queue → detail" },
  { n: "07", title: "Evidence & reviewer actions", to: "/app/evidence", sub: "requested → uploaded → under_review → accepted / rejected → resubmitted", screen: "Evidence room · Review" },
  { n: "08", title: "Analytics & reconciliations", to: "/app/analytics", sub: "Schedule III, ageing, trends · GST 2B/1/3B, TDS, PF, PT, ESI, bank", screen: "Analytics · Reconciliations" },
  { n: "09", title: "Workpapers", to: "/app/workpapers", sub: "32 typed categories · draft → … → approved → issued → locked", screen: "Workpapers" },
  { n: "10", title: "Partner-approved audit pack", to: "/app/audit-pack", sub: "Blocking items → opinion → approve → issue → lock · PDF / XLSX / ZIP + manifest hash", screen: "Final audit pack" },
];

const screens = [
  ["Login", "/login"],
  ["Org & entity setup (6 steps)", "/setup"],
  ["Engagement overview", "/app"],
  ["Planning", "/app/planning"],
  ["Import data", "/app/import"],
  ["Dataset readiness", "/app/dataset"],
  ["Pre-audit scrutiny (run)", "/app/scrutiny"],
  ["Findings queue", "/app/findings"],
  ["Finding detail", "/app/findings/F-0031"],
  ["Evidence room", "/app/evidence"],
  ["Reconciliations", "/app/reconciliations"],
  ["Reconciliation detail", "/app/reconciliations/RC-01"],
  ["Analytics", "/app/analytics"],
  ["Workpapers", "/app/workpapers"],
  ["Review & controls", "/app/review"],
  ["Final audit pack", "/app/audit-pack"],
];

export default function FlowPage() {
  return (
    <Shell>
      <PageHeader eyebrow="Prototype map" title="End-to-end product flow" desc="Every node below is a live screen in this prototype. Click a node to jump to it. This is the same pipeline the rail at the top of each workspace tracks." />

      <div className="grid gap-5 xl:grid-cols-[1fr_320px]">
        <div className="space-y-2">
          {nodes.map((node, i) => (
            <div key={node.n} className="rise" style={{ animationDelay: `${i * 40}ms` }}>
              <Link to={node.to} className="card group flex items-center gap-4 p-4 transition-colors hover:border-teal/50">
                <span className="mono text-2xl font-semibold text-teal/70">{node.n}</span>
                <div className="flex-1">
                  <div className="text-[15px] font-semibold group-hover:text-teal">{node.title}</div>
                  <div className="mt-0.5 text-[12px] text-muted-foreground">{node.sub}</div>
                </div>
                <div className="hidden text-right md:block">
                  <div className="caps">Screen</div>
                  <div className="text-[12px]">{node.screen}</div>
                </div>
                <ArrowRight className="size-4 text-muted-foreground group-hover:text-teal" />
              </Link>
              {i < nodes.length - 1 && (
                <div className="flex justify-center py-0.5">
                  <ArrowDown className="size-4 text-muted-foreground/40" />
                </div>
              )}
            </div>
          ))}
        </div>

        <div className="space-y-4">
          <Card title="All screens">
            <ol className="space-y-1">
              {screens.map(([label, to], i) => (
                <li key={to}>
                  <Link to={to} className="flex items-center gap-2 rounded-md px-2 py-1.5 text-[13px] hover:bg-elevated hover:text-teal">
                    <span className="mono w-5 text-[11px] text-muted-foreground">{String(i + 1).padStart(2, "0")}</span>
                    {label}
                  </Link>
                </li>
              ))}
            </ol>
          </Card>
          <Card title="State machines">
            <div className="space-y-4 text-[12px]">
              <div>
                <div className="caps mb-1">Dataset</div>
                <div className="flex flex-wrap gap-1">
                  {["INVALID", "PARTIAL", "READY", "READY_WITH_WARNINGS"].map((s) => (
                    <Pill key={s} state={s} />
                  ))}
                </div>
              </div>
              <div>
                <div className="caps mb-1">Finding</div>
                <StateFlow states={["open", "assigned", "investigating", "client_query", "resolved"]} current="" branches={["accepted_risk", "false_positive"]} />
              </div>
              <div>
                <div className="caps mb-1">Evidence</div>
                <StateFlow states={["requested", "uploaded", "under_review", "accepted"]} current="" branches={["rejected", "resubmitted"]} />
              </div>
              <div>
                <div className="caps mb-1">Reconciliation</div>
                <StateFlow states={["not_started", "imported", "matched"]} current="" branches={["exceptions", "reviewed", "approved"]} />
              </div>
              <div>
                <div className="caps mb-1">Workpaper</div>
                <StateFlow states={["draft", "prepared", "manager_review", "partner_review", "approved", "issued", "locked"]} current="" />
              </div>
              <div>
                <div className="caps mb-1">Planning</div>
                <StateFlow states={["draft", "prepared", "under_review", "approved", "locked"]} current="" />
              </div>
            </div>
          </Card>
        </div>
      </div>
    </Shell>
  );
}
