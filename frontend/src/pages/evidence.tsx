import { useState } from "react";
import { Link } from "wouter";
import { Shell } from "../components/shell";
import { Avatar, Card, Chip, FlowRail, PageHeader, Pill, StateFlow, Stat, Th, Td } from "../components/ui/bits";
import { evidence, findings } from "../lib/mock";
import { cn } from "@/lib/utils";
import { Check, Download, FileSpreadsheet, FileText, Hash, History, Send, ShieldCheck, Upload, X } from "lucide-react";

type EvStatus = (typeof evidence)[number]["status"];

export default function EvidencePage() {
  const [selId, setSelId] = useState(evidence[0].id);
  const [overrides, setOverrides] = useState<Record<string, EvStatus>>({});
  const [tab, setTab] = useState<"all" | "requested" | "review" | "accepted">("all");

  const rows = evidence.filter((e) => {
    const s = overrides[e.id] ?? e.status;
    if (tab === "requested") return s === "requested" || s === "rejected";
    if (tab === "review") return s === "uploaded" || s === "under_review" || s === "resubmitted";
    if (tab === "accepted") return s === "accepted";
    return true;
  });
  const sel = evidence.find((e) => e.id === selId) ?? evidence[0];
  const selStatus = overrides[sel.id] ?? sel.status;
  const finding = findings.find((f) => f.id === sel.linked);
  const set = (s: EvStatus) => setOverrides((o) => ({ ...o, [sel.id]: s }));

  const count = (s: EvStatus[]) => evidence.filter((e) => s.includes(overrides[e.id] ?? e.status)).length;

  return (
    <Shell>
      <FlowRail active="evidence" />
      <PageHeader
        eyebrow="Step 7 of the flow"
        title="Evidence room"
        desc="Client uploads land here through the portal. Every file is hashed (SHA-256), versioned and linked to a finding, reconciliation or workpaper. Only staff can accept or reject."
        actions={
          <>
            <button className="flex items-center gap-1.5 rounded-md border px-3 py-2 text-sm hover:bg-elevated">
              <Send className="size-4" /> Send request list
            </button>
            <button className="flex items-center gap-1.5 rounded-md bg-teal px-3 py-2 text-sm font-semibold text-ink-900 hover:bg-teal/90">
              <Upload className="size-4" /> Upload on behalf
            </button>
          </>
        }
      />

      <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-4">
        <Stat label="Requested from client" value={count(["requested"])} tone="high" sub="Visible on client portal" />
        <Stat label="Awaiting staff review" value={count(["uploaded", "under_review", "resubmitted"])} tone="teal" sub="Uploaded, not yet accepted" />
        <Stat label="Accepted" value={count(["accepted"])} tone="success" sub="Locked into evidence index (WP-15)" />
        <Stat label="Rejected" value={count(["rejected"])} tone="critical" sub="Client sees reason, can resubmit" />
      </div>

      <div className="mt-4 grid gap-4 xl:grid-cols-[1fr_400px]">
        <Card pad={false}>
          <div className="flex items-center gap-1 border-b px-3 py-2">
            {(
              [
                ["all", "All"],
                ["requested", "Requested / rejected"],
                ["review", "To review"],
                ["accepted", "Accepted"],
              ] as const
            ).map(([k, l]) => (
              <button key={k} onClick={() => setTab(k)} className={cn("rounded-md px-3 py-1.5 text-[12px]", tab === k ? "bg-teal/15 font-semibold text-teal" : "text-muted-foreground hover:bg-elevated")}>
                {l}
              </button>
            ))}
          </div>
          <table className="w-full">
            <thead>
              <tr className="border-b">
                <Th>Document</Th>
                <Th>Linked to</Th>
                <Th>Status</Th>
                <Th>Version</Th>
                <Th>By</Th>
                <Th>SHA-256</Th>
              </tr>
            </thead>
            <tbody>
              {rows.map((e) => {
                const s = overrides[e.id] ?? e.status;
                return (
                  <tr key={e.id} onClick={() => setSelId(e.id)} className={cn("cursor-pointer border-b last:border-0 hover:bg-elevated/60", selId === e.id && "bg-teal/5")}>
                    <Td>
                      <div className="flex items-center gap-2">
                        {e.type === "XLSX" ? <FileSpreadsheet className="size-4 text-success" /> : <FileText className="size-4 text-critical" />}
                        <div>
                          <div className="max-w-[260px] truncate font-medium">{e.title}</div>
                          <div className="mono text-[11px] text-muted-foreground">
                            {e.id} · {e.type} {e.size ? `· ${e.size}` : ""}
                          </div>
                        </div>
                      </div>
                    </Td>
                    <Td>
                      <Link to={`/app/findings/${e.linked}`} onClick={(ev) => ev.stopPropagation()} className="text-teal hover:underline">
                        {e.linked}
                      </Link>
                    </Td>
                    <Td>
                      <Pill state={s} />
                    </Td>
                    <Td mono>{e.version ? `v${e.version}` : "—"}</Td>
                    <Td>
                      <span className="flex items-center gap-1.5 text-[12px]">
                        <Avatar initials={e.by.split(" ").map((x) => x[0]).join("")} size={5} /> {e.by.split(" ")[0]}
                      </span>
                    </Td>
                    <Td mono className="text-muted-foreground">
                      {e.hash}
                    </Td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </Card>

        <div className="space-y-4">
          <Card title={sel.id} action={<Pill state={selStatus} />}>
            <div className="flex aspect-[4/3] items-center justify-center rounded-md border border-dashed bg-elevated">
              <div className="text-center text-muted-foreground">
                {sel.type === "XLSX" ? <FileSpreadsheet className="mx-auto size-10" /> : <FileText className="mx-auto size-10" />}
                <div className="mt-2 text-[12px]">{selStatus === "requested" ? "Nothing uploaded yet" : `Preview · ${sel.type} · ${sel.size ?? ""}`}</div>
              </div>
            </div>
            <div className="mt-3 text-[13px] font-semibold">{sel.title}</div>
            <dl className="mt-2 space-y-1.5 text-[12px]">
              <R k="Linked finding" v={finding ? `${finding.id} · ${finding.title}` : sel.linked} />
              <R k="Uploaded by" v={`${sel.by} · ${sel.at}`} />
              <R k="Version" v={sel.version ? `v${sel.version}` : "—"} />
              <R k="SHA-256" v={sel.hash} mono />
            </dl>

            <div className="mt-4">
              <div className="caps mb-1.5">Lifecycle</div>
              <StateFlow states={["requested", "uploaded", "under_review", "accepted"]} current={selStatus} branches={["rejected", "resubmitted"]} />
            </div>

            <div className="mt-4 grid grid-cols-2 gap-2">
              {(selStatus === "uploaded" || selStatus === "resubmitted") && (
                <button onClick={() => set("under_review")} className="col-span-2 rounded-md border px-3 py-1.5 text-[12px] font-medium hover:bg-elevated">
                  Start review
                </button>
              )}
              {(selStatus === "under_review" || selStatus === "uploaded" || selStatus === "resubmitted") && (
                <>
                  <button onClick={() => set("accepted")} className="flex items-center justify-center gap-1.5 rounded-md bg-success/15 px-3 py-1.5 text-[12px] font-semibold text-success hover:bg-success/25">
                    <Check className="size-3.5" /> Accept
                  </button>
                  <button onClick={() => set("rejected")} className="flex items-center justify-center gap-1.5 rounded-md bg-critical/15 px-3 py-1.5 text-[12px] font-semibold text-critical hover:bg-critical/25">
                    <X className="size-3.5" /> Reject
                  </button>
                </>
              )}
              {selStatus === "rejected" && (
                <button onClick={() => set("resubmitted")} className="col-span-2 rounded-md border px-3 py-1.5 text-[12px] hover:bg-elevated">
                  Simulate client resubmission (v{sel.version + 1})
                </button>
              )}
              {selStatus === "requested" && (
                <button onClick={() => set("uploaded")} className="col-span-2 rounded-md border px-3 py-1.5 text-[12px] hover:bg-elevated">
                  Simulate client upload
                </button>
              )}
              {selStatus === "accepted" && (
                <div className="col-span-2 flex items-center gap-1.5 rounded-md border border-success/40 px-3 py-1.5 text-[12px] text-success">
                  <ShieldCheck className="size-3.5" /> In evidence index · included in audit pack manifest
                </div>
              )}
              <button className="flex items-center justify-center gap-1.5 rounded-md border px-3 py-1.5 text-[12px] hover:bg-elevated">
                <Download className="size-3.5" /> Download
              </button>
              <button className="flex items-center justify-center gap-1.5 rounded-md border px-3 py-1.5 text-[12px] hover:bg-elevated">
                <History className="size-3.5" /> Versions
              </button>
            </div>
          </Card>

          <Card title="Integrity">
            <ul className="space-y-1.5 text-[12px] text-muted-foreground">
              <li className="flex items-center gap-2">
                <Hash className="size-3.5 text-teal" /> SHA-256 computed on upload; stored with version.
              </li>
              <li className="flex items-center gap-2">
                <Check className="size-3.5 text-teal" /> Client can upload and view only their own requests.
              </li>
              <li className="flex items-center gap-2">
                <Check className="size-3.5 text-teal" /> Accept / reject restricted to Preparer, Manager, Partner.
              </li>
              <li className="flex items-center gap-2">
                <Check className="size-3.5 text-teal" /> Every action logged in <Chip>WP-16 audit trail</Chip>
              </li>
            </ul>
          </Card>
        </div>
      </div>
    </Shell>
  );
}

function R({ k, v, mono }: { k: string; v: string; mono?: boolean }) {
  return (
    <div className="flex justify-between gap-3">
      <dt className="shrink-0 text-muted-foreground">{k}</dt>
      <dd className={cn("truncate text-right", mono && "mono")}>{v}</dd>
    </div>
  );
}
