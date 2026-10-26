import { useState } from "react";
import { Link } from "wouter";
import { Shell } from "../components/shell";
import { Avatar, Card, Chip, FlowRail, PageHeader, Pill, StateFlow, Stat, Th, Td } from "../components/ui/bits";
import { workpapers, type Workpaper } from "../lib/mock";
import { cn } from "@/lib/utils";
import { ArrowRight, Check, Copy, Download, FilePlus2, GitBranch, Lock, MessageSquare, Plus } from "lucide-react";

type WStatus = Workpaper["status"];
const flow: WStatus[] = ["draft", "prepared", "manager_review", "partner_review", "approved", "issued", "locked"];
const nextLabel: Partial<Record<WStatus, { to: WStatus; label: string; role: string }>> = {
  draft: { to: "prepared", label: "Mark prepared", role: "Preparer" },
  prepared: { to: "manager_review", label: "Send to manager", role: "Preparer" },
  manager_review: { to: "partner_review", label: "Manager sign-off", role: "Manager" },
  partner_review: { to: "approved", label: "Partner approve", role: "Partner" },
  approved: { to: "issued", label: "Issue", role: "Partner" },
  issued: { to: "locked", label: "Lock", role: "Partner" },
};

const allCategories = [
  "Planning", "Risk assessment", "Materiality", "Sampling", "Schedule III", "Lead schedules", "Roll-forwards", "Ageing", "Bank reconciliation", "Related parties", "Loans and advances",
  "Findings summary", "Exception register", "GST / TDS", "Evidence index", "Audit trail", "Going concern", "Subsequent events", "Management representation", "Legal & litigation",
  "Contingent liabilities", "Inventory", "Fixed assets", "Revenue", "Purchases", "Payroll", "Borrowings", "Taxation", "Cash & bank", "Provisions", "Controls testing", "Opinion memo",
];

export default function WorkpapersPage() {
  const [selId, setSelId] = useState("WP-05");
  const [over, setOver] = useState<Record<string, WStatus>>({});
  const [versions, setVersions] = useState<Record<string, number>>({});
  const [filter, setFilter] = useState<"all" | "mine" | "review">("all");

  const st = (w: Workpaper) => over[w.id] ?? w.status;
  const ver = (w: Workpaper) => versions[w.id] ?? w.version;
  const sel = workpapers.find((w) => w.id === selId)!;
  const selSt = st(sel);
  const nx = nextLabel[selSt];

  const rows = workpapers.filter((w) => (filter === "all" ? true : filter === "mine" ? w.owner === "Priya Nair" : ["manager_review", "partner_review"].includes(st(w))));
  const counts = (s: WStatus[]) => workpapers.filter((w) => s.includes(st(w))).length;
  const covered = new Set(workpapers.map((w) => w.category));

  const supersede = () => {
    setVersions((v) => ({ ...v, [sel.id]: ver(sel) + 1 }));
    setOver((o) => ({ ...o, [sel.id]: "draft" }));
  };

  return (
    <Shell>
      <FlowRail active="workpapers" />
      <PageHeader
        eyebrow="Step 9 of the flow"
        title="Workpapers"
        desc="Structured registry across 32 categories. Each workpaper moves draft → prepared → manager review → partner review → approved → issued → locked. Locked papers are immutable; changes create a successor version."
        actions={
          <>
            <button className="flex items-center gap-1.5 rounded-md border px-3 py-2 text-sm hover:bg-elevated">
              <Download className="size-4" /> Export all
            </button>
            <button className="flex items-center gap-1.5 rounded-md bg-teal px-3 py-2 text-sm font-semibold text-ink-900 hover:bg-teal/90">
              <Plus className="size-4" /> New workpaper
            </button>
          </>
        }
      />

      <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-5">
        <Stat label="Registry" value={`${workpapers.length} / 32`} sub={`${covered.size} categories covered`} />
        <Stat label="Draft / prepared" value={counts(["draft", "prepared"])} sub="With preparers" />
        <Stat label="In review" value={counts(["manager_review", "partner_review"])} tone="high" sub="Manager or partner queue" />
        <Stat label="Approved / issued" value={counts(["approved", "issued"])} tone="success" sub="Ready for pack" />
        <Stat label="Locked" value={counts(["locked"])} sub="Immutable · successor only" />
      </div>

      <div className="mt-4 grid gap-4 xl:grid-cols-[1fr_380px]">
        <Card pad={false}>
          <div className="flex items-center gap-1 border-b px-3 py-2">
            {(
              [
                ["all", "All"],
                ["mine", "Owned by me"],
                ["review", "In review"],
              ] as const
            ).map(([k, l]) => (
              <button key={k} onClick={() => setFilter(k)} className={cn("rounded-md px-3 py-1.5 text-[12px]", filter === k ? "bg-teal/15 font-semibold text-teal" : "text-muted-foreground hover:bg-elevated")}>
                {l}
              </button>
            ))}
          </div>
          <table className="w-full">
            <thead>
              <tr className="border-b">
                <Th>Ref</Th>
                <Th>Workpaper</Th>
                <Th>Category</Th>
                <Th>Owner</Th>
                <Th>Version</Th>
                <Th>Status</Th>
                <Th>Updated</Th>
              </tr>
            </thead>
            <tbody>
              {rows.map((w) => (
                <tr key={w.id} onClick={() => setSelId(w.id)} className={cn("cursor-pointer border-b last:border-0 hover:bg-elevated/60", selId === w.id && "bg-teal/5")}>
                  <Td mono className="whitespace-nowrap">{w.code}</Td>
                  <Td>
                    <div className="flex items-center gap-1.5 font-medium">
                      {st(w) === "locked" && <Lock className="size-3 text-muted-foreground" />}
                      {w.title}
                    </div>
                    <div className="mono text-[11px] text-muted-foreground">{w.id}</div>
                  </Td>
                  <Td className="text-muted-foreground">{w.category}</Td>
                  <Td>
                    <span className="flex items-center gap-1.5 text-[12px]">
                      <Avatar initials={w.owner === "System" ? "SY" : w.owner.split(" ").map((x) => x[0]).join("")} size={5} /> {w.owner.split(" ")[0]}
                    </span>
                  </Td>
                  <Td mono>v{ver(w)}</Td>
                  <Td>
                    <Pill state={st(w)} />
                  </Td>
                  <Td className="whitespace-nowrap text-muted-foreground">{w.updated}</Td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>

        <div className="space-y-4">
          <Card title={`${sel.code} · ${sel.title}`} action={<Pill state={selSt} />}>
            <div className="mb-3 text-[12px] text-muted-foreground">
              {sel.category} · owner {sel.owner} · v{ver(sel)} · updated {sel.updated}
            </div>
            <StateFlow states={flow} current={selSt} />
            <div className="mt-4 rounded-md border bg-elevated p-3 text-[12px]">
              <div className="caps mb-1">Contents</div>
              <ul className="space-y-1 text-muted-foreground">
                {sel.id === "WP-05" ? (
                  <>
                    <li>• Balance-sheet mapping table (412 ledgers → 24 heads)</li>
                    <li>• 2 unmapped ledgers flagged (RP-11 cleared)</li>
                    <li>• Linked analytics: Schedule III tab</li>
                  </>
                ) : sel.id === "WP-12" ? (
                  <>
                    <li>• 12 findings · 2 Critical · 3 High</li>
                    <li>• Partner review point RP-14 open</li>
                    <li>• Links to F-0031, F-0028, F-0026, F-0025</li>
                  </>
                ) : (
                  <>
                    <li>• Auto-generated tables from canonical records</li>
                    <li>• Preparer conclusions and tickmarks</li>
                    <li>• Cross-references to findings and evidence</li>
                  </>
                )}
              </ul>
            </div>
            <div className="mt-4 grid grid-cols-2 gap-2">
              {nx && (
                <button
                  onClick={() => setOver((o) => ({ ...o, [sel.id]: nx.to }))}
                  className={cn("col-span-2 flex items-center justify-center gap-1.5 rounded-md px-3 py-2 text-[12px] font-semibold", nx.to === "locked" ? "bg-foreground text-background" : "bg-teal text-ink-900 hover:bg-teal/90")}
                >
                  {nx.to === "locked" ? <Lock className="size-3.5" /> : <Check className="size-3.5" />} {nx.label}
                  <span className="rounded bg-black/10 px-1 text-[10px]">{nx.role}</span>
                </button>
              )}
              {selSt === "locked" && (
                <button onClick={supersede} className="col-span-2 flex items-center justify-center gap-1.5 rounded-md border px-3 py-2 text-[12px] font-medium hover:bg-elevated">
                  <GitBranch className="size-3.5" /> Create successor version (v{ver(sel) + 1})
                </button>
              )}
              {["manager_review", "partner_review"].includes(selSt) && (
                <button onClick={() => setOver((o) => ({ ...o, [sel.id]: "draft" }))} className="col-span-2 flex items-center justify-center gap-1.5 rounded-md border border-high/40 px-3 py-1.5 text-[12px] text-high hover:bg-elevated">
                  <MessageSquare className="size-3.5" /> Return with review point
                </button>
              )}
              <button className="flex items-center justify-center gap-1.5 rounded-md border px-3 py-1.5 text-[12px] hover:bg-elevated">
                <Download className="size-3.5" /> PDF
              </button>
              <button className="flex items-center justify-center gap-1.5 rounded-md border px-3 py-1.5 text-[12px] hover:bg-elevated">
                <Copy className="size-3.5" /> Duplicate
              </button>
            </div>
            {selSt === "locked" && (
              <div className="mt-3 flex items-center gap-1.5 text-[11px] text-muted-foreground">
                <Lock className="size-3" /> Locked by CA Rohit Mehta · sha256 recorded in pack manifest
              </div>
            )}
          </Card>

          <Card title="Category coverage" action={<Chip>{covered.size} / 32</Chip>}>
            <div className="flex flex-wrap gap-1">
              {allCategories.map((c) => (
                <span key={c} className={cn("rounded border px-1.5 py-0.5 text-[10px]", covered.has(c) ? "border-teal/40 bg-teal/10 text-teal" : "border-dashed text-muted-foreground")}>
                  {c}
                </span>
              ))}
            </div>
            <button className="mt-3 flex items-center gap-1.5 text-[12px] text-teal hover:underline">
              <FilePlus2 className="size-3.5" /> Create from template for uncovered category
            </button>
          </Card>

          <Link to="/app/audit-pack" className="card rise flex items-center justify-between p-4 text-[13px] hover:border-teal/50">
            <span>
              <div className="font-semibold">Assemble audit pack</div>
              <div className="text-[12px] text-muted-foreground">Requires all workpapers approved or issued</div>
            </span>
            <ArrowRight className="size-4 text-teal" />
          </Link>
        </div>
      </div>
    </Shell>
  );
}
