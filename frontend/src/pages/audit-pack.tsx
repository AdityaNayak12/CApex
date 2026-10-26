import { useState } from "react";
import { SegTabs } from "../components/module";
import { Link } from "wouter";
import { Shell } from "../components/shell";
import { Card, Chip, FlowRail, PageHeader, Pill, StateFlow, Stat } from "../components/ui/bits";
import { entity, evidence, findings, firm, recons, reviewPoints, users, workpapers } from "../lib/mock";
import { cn } from "@/lib/utils";
import { AlertTriangle, Check, Download, FileArchive, FileSpreadsheet, FileText, Hash, Lock, PenLine, ShieldCheck } from "lucide-react";

type PackState = "assembling" | "blocked" | "ready" | "approved" | "issued" | "locked";
const opinions = ["Unmodified", "Qualified", "Adverse", "Disclaimer"] as const;

export default function AuditPackPage() {
  const [overrideBlocks, setOverrideBlocks] = useState(false);
  const [opinion, setOpinion] = useState<(typeof opinions)[number]>("Unmodified");
  const [emphasis, setEmphasis] = useState(true);
  const [stage, setStage] = useState<"review" | "approved" | "issued" | "locked">("review");
  const [tab, setTab] = useState<"gate" | "contents" | "manifest">("gate");

  const openFindings = findings.filter((f) => ["open", "assigned", "investigating", "client_query"].includes(f.status) && f.severity !== "Low");
  const openRPs = reviewPoints.filter((r) => r.status === "open");
  const pendingWPs = workpapers.filter((w) => !["approved", "issued", "locked"].includes(w.status));
  const pendingEv = evidence.filter((e) => e.status !== "accepted");
  const pendingRecons = recons.filter((r) => !["approved", "reviewed"].includes(r.status));

  const blocks = [
    { k: "Unresolved Critical / High / Medium findings", n: openFindings.length, to: "/app/findings", hard: true },
    { k: "Open review points", n: openRPs.length, to: "/app/review", hard: true },
    { k: "Workpapers not approved", n: pendingWPs.length, to: "/app/workpapers", hard: true },
    { k: "Evidence not accepted", n: pendingEv.length, to: "/app/evidence", hard: false },
    { k: "Reconciliations not reviewed", n: pendingRecons.length, to: "/app/reconciliations", hard: false },
  ];
  const hardBlocks = blocks.filter((b) => b.hard && b.n > 0).length;
  const packState: PackState = stage === "review" ? (hardBlocks && !overrideBlocks ? "blocked" : "ready") : stage;
  const partner = users[0];

  const contents = [
    { name: "Audit report & opinion", type: "PDF", pages: 6, icon: FileText },
    { name: "Financial statements · Schedule III", type: "PDF", pages: 28, icon: FileText },
    { name: "Findings register (all packs)", type: "XLSX", pages: 12, icon: FileSpreadsheet },
    { name: "Workpapers A–F (16 papers)", type: "PDF", pages: 214, icon: FileText },
    { name: "Reconciliation workbooks", type: "XLSX", pages: 9, icon: FileSpreadsheet },
    { name: "Evidence index + files", type: "ZIP", pages: 8, icon: FileArchive },
    { name: "Audit activity trail", type: "PDF", pages: 41, icon: FileText },
    { name: "manifest.json · SHA-256 per file", type: "JSON", pages: 1, icon: Hash },
  ];

  return (
    <Shell>
      <FlowRail active="pack" />
      <PageHeader
        eyebrow="Step 10 of the flow · partner only"
        title="Final audit pack"
        desc="The partner owns the opinion. CAPEX assembles, blocks on unresolved items, and records a SHA-256 manifest. Approve → issue → lock; locking freezes every artefact in the engagement."
        actions={
          <>
            <Pill state={packState === "blocked" ? "fail" : packState === "ready" ? "warn" : packState} className="px-3 py-1 text-[12px]">
              pack · {packState}
            </Pill>
          </>
        }
      />

      <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-4">
        <Stat label="Blocking items" value={blocks.filter((b) => b.hard).reduce((a, b) => a + b.n, 0)} tone={hardBlocks ? "critical" : "success"} sub="Must be zero, or partner override with rationale" />
        <Stat label="Warnings" value={blocks.filter((b) => !b.hard).reduce((a, b) => a + b.n, 0)} tone="high" sub="Reported inside the pack" />
        <Stat label="Artefacts" value={contents.length} sub={`${contents.reduce((a, c) => a + c.pages, 0)} pages · 3 formats`} />
        <Stat label="Dataset" value="ds:7fa2…4b03" sub="Run #7 · frozen at approval" />
      </div>

      <div className="mt-4 grid gap-4 xl:grid-cols-[1fr_420px]">
        <div className="space-y-4">
          <SegTabs
            tabs={[
              { key: "gate", label: "Readiness gate", count: blocks.filter((b) => b.n > 0).length },
              { key: "contents", label: "Pack contents", count: contents.length },
              { key: "manifest", label: "Manifest" },
            ]}
            cur={tab}
            set={setTab}
          />
          {tab === "gate" && (
          <Card title="Readiness gate" action={<span className="text-[12px] text-muted-foreground">Evaluated live from workspaces</span>} pad={false}>
            <ul>
              {blocks.map((b) => (
                <li key={b.k} className="flex items-center gap-3 border-b px-4 py-3 last:border-0">
                  {b.n === 0 ? <Check className="size-4 text-success" /> : <AlertTriangle className={cn("size-4", b.hard ? "text-critical" : "text-high")} />}
                  <span className="flex-1 text-[13px]">{b.k}</span>
                  <Pill state={b.n === 0 ? "pass" : b.hard ? "fail" : "warn"}>{b.n === 0 ? "clear" : `${b.n} ${b.hard ? "blocking" : "warning"}`}</Pill>
                  <Link to={b.to} className="text-[12px] text-teal hover:underline">
                    Open
                  </Link>
                </li>
              ))}
            </ul>
            {stage === "review" && hardBlocks > 0 && (
              <div className="flex items-center justify-between gap-3 border-t bg-critical/5 px-4 py-3 text-[12px]">
                <span className="text-muted-foreground">Prototype only: simulate all blocking items resolved to walk the sign-off flow.</span>
                <label className="flex items-center gap-2 font-medium">
                  <input type="checkbox" checked={overrideBlocks} onChange={(e) => setOverrideBlocks(e.target.checked)} className="accent-teal" /> Simulate resolved
                </label>
              </div>
            )}
          </Card>
          )}
          {tab === "contents" && (
          <Card title="Pack contents" action={<Chip>{firm.frn}</Chip>} pad={false}>
            <ul>
              {contents.map((c) => (
                <li key={c.name} className="flex items-center gap-3 border-b px-4 py-2.5 text-[13px] last:border-0">
                  <c.icon className="size-4 text-muted-foreground" />
                  <span className="flex-1">{c.name}</span>
                  <span className="mono text-[11px] text-muted-foreground">{c.pages} pp</span>
                  <Chip>{c.type}</Chip>
                  <button disabled={stage === "review"} className="text-muted-foreground hover:text-teal disabled:opacity-30">
                    <Download className="size-4" />
                  </button>
                </li>
              ))}
            </ul>
            <div className="flex flex-wrap gap-2 border-t p-3">
              {["Full pack · ZIP", "Report · PDF", "Registers · XLSX", "Manifest · JSON"].map((x) => (
                <button key={x} disabled={stage === "review"} className="flex items-center gap-1.5 rounded-md border px-3 py-1.5 text-[12px] hover:bg-elevated disabled:opacity-40">
                  <Download className="size-3.5" /> {x}
                </button>
              ))}
              {stage === "review" && <span className="self-center text-[11px] text-muted-foreground">Exports unlock after approval</span>}
            </div>
          </Card>
          )}
          {tab === "manifest" && (
          <Card title="Manifest preview" action={<Chip>SHA-256</Chip>}>
            <pre className="mono overflow-x-auto rounded-md bg-ink-900 p-3 text-[11px] leading-relaxed text-mist">
{`{
  "engagement": "${entity.engagementId}",
  "entity": "${entity.name}",
  "period": "${entity.periodStart} – ${entity.periodEnd}",
  "dataset_fingerprint": "7fa2c19e3d8b4f01a6c5e2d9b7f4a3c8e1d0b9f6a5c4e3d2b1a0f9e8d7c6b4b03",
  "scrutiny_run": 7,
  "rule_packs": ["core@2.4.1","compliance@1.2.0","mfg@1.0.4","forensic@1.3.0"],
  "files": [
    { "path": "01_audit_report.pdf",   "sha256": "e3b0c442…7852b855" },
    { "path": "02_fin_statements.pdf", "sha256": "9f86d081…0015d3b8" },
    { "path": "03_findings.xlsx",      "sha256": "2c26b46b…6d0f2ed7" },
    …
  ],
  "approved_by": ${stage === "review" ? "null" : `"${partner.name} · ${partner.email}"`},
  "approved_at": ${stage === "review" ? "null" : `"2026-09-28T16:42:11+05:30"`},
  "locked": ${stage === "locked"}
}`}
            </pre>
          </Card>
          )}
        </div>

        <div className="space-y-4">
          <Card title="Partner sign-off" action={<Pill state={stage === "review" ? "partner_review" : stage} />}>
            <StateFlow states={["partner_review", "approved", "issued", "locked"]} current={stage === "review" ? "partner_review" : stage} />

            <div className="mt-4">
              <div className="caps mb-1.5">Opinion</div>
              <div className="grid grid-cols-2 gap-1.5">
                {opinions.map((o) => (
                  <button
                    key={o}
                    disabled={stage !== "review"}
                    onClick={() => setOpinion(o)}
                    className={cn("rounded-md border px-3 py-2 text-left text-[12px] disabled:opacity-60", opinion === o ? "border-teal bg-teal/10 font-semibold text-teal" : "hover:bg-elevated")}
                  >
                    {o}
                  </button>
                ))}
              </div>
              <label className="mt-3 flex items-center gap-2 text-[12px]">
                <input type="checkbox" checked={emphasis} disabled={stage !== "review"} onChange={(e) => setEmphasis(e.target.checked)} className="accent-teal" /> Emphasis of matter · going concern (F-0025)
              </label>
            </div>

            <div className="mt-4">
              <div className="caps mb-1.5">Partner note</div>
              <textarea
                disabled={stage !== "review"}
                rows={3}
                defaultValue="Findings F-0031 and F-0028 resolved with bank confirmations. Deficiency in dual authorisation reported to TCWG. Opinion unmodified with EoM on going concern."
                className="w-full resize-none rounded-md border bg-elevated p-2 text-[12px] outline-none disabled:opacity-70"
              />
            </div>

            <div className="mt-4 rounded-md border p-3 text-[12px]">
              <div className="flex items-center gap-2">
                <span className="flex size-8 items-center justify-center rounded-full bg-teal/20 font-semibold text-teal">{partner.initials}</span>
                <div>
                  <div className="font-semibold">{partner.name}</div>
                  <div className="text-muted-foreground">Engagement partner · M.No. 204817</div>
                </div>
              </div>
            </div>

            <div className="mt-4 space-y-2">
              {stage === "review" && (
                <button
                  disabled={packState === "blocked"}
                  onClick={() => setStage("approved")}
                  className="flex w-full items-center justify-center gap-1.5 rounded-md bg-teal px-3 py-2.5 text-[13px] font-semibold text-ink-900 hover:bg-teal/90 disabled:cursor-not-allowed disabled:opacity-40"
                >
                  <PenLine className="size-4" /> Approve pack
                </button>
              )}
              {stage === "approved" && (
                <button onClick={() => setStage("issued")} className="flex w-full items-center justify-center gap-1.5 rounded-md bg-success px-3 py-2.5 text-[13px] font-semibold text-ink-900">
                  <ShieldCheck className="size-4" /> Issue to client
                </button>
              )}
              {stage === "issued" && (
                <button onClick={() => setStage("locked")} className="flex w-full items-center justify-center gap-1.5 rounded-md bg-foreground px-3 py-2.5 text-[13px] font-semibold text-background">
                  <Lock className="size-4" /> Lock engagement
                </button>
              )}
              {stage === "locked" && (
                <div className="flex items-center gap-2 rounded-md border border-foreground/30 px-3 py-2.5 text-[12px]">
                  <Lock className="size-4" /> Locked 28 Sep 2026, 16:42 · immutable · 88 artefacts hashed
                </div>
              )}
              {packState === "blocked" && <div className="text-center text-[11px] text-critical">Approve is disabled while blocking items remain.</div>}
              {stage !== "review" && (
                <button onClick={() => setStage("review")} className="w-full text-center text-[11px] text-muted-foreground underline-offset-2 hover:underline">
                  reset demo
                </button>
              )}
            </div>
          </Card>

          <Link to="/app/confidentiality" className="card flex items-center justify-between gap-3 p-4 text-[13px] hover:border-teal/50">
            <span>
              <span className="block font-semibold">Who can do what</span>
              <span className="text-[12px] text-muted-foreground">Partner approves, issues and locks · Manager reviews · Preparer works findings</span>
            </span>
            <span className="text-[12px] text-teal">Roles →</span>
          </Link>
        </div>
      </div>
    </Shell>
  );
}
