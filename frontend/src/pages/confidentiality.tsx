import { useState } from "react";
import { cn } from "@/lib/utils";
import { Shell } from "../components/shell";
import { Card, PageHeader, Pill, Avatar } from "../components/ui/bits";
import { SegTabs, Callout, KV, Toggle } from "../components/module";
import { useRole, permissionMatrix, actionLabels, roleUsers, type Role, type Action } from "../components/role";
import { useToast } from "../components/toast";
import { entity, firm } from "../lib/mock";
import { Check, X, Lock, ShieldCheck, KeyRound, Trash2, Eye, EyeOff, FolderLock, FileText, ScrollText } from "lucide-react";

type Tab = "roles" | "masking" | "log" | "rooms" | "privacy";
const roles: Role[] = ["Partner", "Manager", "Article"];
const actions = Object.keys(actionLabels) as Action[];

const rooms = [
  { id: "CL-014", client: entity.name, fy: "FY 2025-26", files: 212, size: "1.8 GB", team: ["RM", "PN", "AN"], region: "ap-south-1 (Mumbai)" },
  { id: "CL-009", client: "Nirvaan Textiles LLP", fy: "FY 2025-26", files: 96, size: "640 MB", team: ["RM", "PN"], region: "ap-south-1 (Mumbai)" },
  { id: "CL-021", client: "Shree Balaji Cold Storage Pvt Ltd", fy: "FY 2025-26", files: 41, size: "210 MB", team: ["RM"], region: "ap-south-1 (Mumbai)" },
];

const encryption = [
  ["At rest", "AES-256 per client data room · keys in a managed KMS, rotated every 90 days"],
  ["In transit", "TLS 1.3 only · HSTS · certificate pinning in the desktop client"],
  ["Uploads", "SHA-256 hashed on receipt · hash stored with the evidence record for tamper checks"],
  ["Backups", "Encrypted nightly · 35-day retention · restore tested quarterly"],
  ["External portals", "GST, TRACES, ICEGATE calls go through a firm-scoped proxy · nothing is sent without recorded consent"],
  ["Data residency", "All storage in India (Mumbai region) · no cross-border transfer"],
] as [string, string][];

export default function ConfidentialityPage() {
  const { role, setRole, user, can, maskPAN, maskGSTIN, maskBank, log, record, clearLog } = useRole();
  const { toast } = useToast();
  const [tab, setTab] = useState<Tab>("roles");
  const [confirm, setConfirm] = useState<string | null>(null);
  const [typed, setTyped] = useState("");
  const [preview, setPreview] = useState<Role>(role);
  const [showRaw, setShowRaw] = useState(false);

  const bank = "50200012345678";
  const previewCan = (a: Action) => permissionMatrix[preview].includes(a);
  const mask = { pan: previewCan("unmask_pan") ? entity.pan : `XXXXX${entity.pan.slice(5)}`, gstin: previewCan("unmask_gstin") ? entity.gstin : `${entity.gstin.slice(0, 2)}XXXXXXXXXX${entity.gstin.slice(12)}`, bank: previewCan("unmask_bank") ? bank : `XXXXXXXX${bank.slice(-4)}` };

  const doDelete = () => {
    record("deleted", `Client data room ${confirm} · deletion scheduled (7-day hold)`);
    toast("Deletion scheduled", `${confirm} will be purged after a 7-day hold. Partner and client notified by email.`, "info");
    setConfirm(null);
    setTyped("");
  };

  return (
    <Shell>
      <div className="mx-auto max-w-[1180px]">
        <PageHeader
          eyebrow="Module 8 · Confidentiality"
          title="Confidentiality & access"
          desc="Who can see what, how client data is separated and encrypted, and every access recorded. Switch role from the top bar to see the workspace change."
          actions={
            <div className="flex items-center gap-2 rounded-md border px-3 py-1.5 text-[12px]">
              <Avatar initials={user.initials} size={6} />
              <div>
                <div className="font-semibold">{user.name}</div>
                <div className="text-muted-foreground">{role} · {user.title}</div>
              </div>
            </div>
          }
        />

        <SegTabs
          cur={tab}
          set={setTab}
          tabs={[
            { key: "roles", label: "Roles & permissions" },
            { key: "masking", label: "Data masking" },
            { key: "log", label: "Audit log", count: log.length },
            { key: "rooms", label: "Client data rooms", count: rooms.length },
            { key: "privacy", label: "Privacy & consent" },
          ]}
        />

        <div key={tab} className="rise mt-4 space-y-4">
          {tab === "roles" && (
            <>
              <Card title="Permission matrix" pad={false} action={<span className="text-[12px] text-muted-foreground">Your role is highlighted</span>}>
                <table className="w-full text-[13px]">
                  <thead>
                    <tr className="border-b">
                      <th className="caps px-4 py-2.5 text-left">Action</th>
                      {roles.map((r) => (
                        <th key={r} className={cn("caps px-4 py-2.5 text-center", r === role && "text-teal")}>
                          {r}
                          <div className="mt-0.5 text-[10px] font-normal normal-case tracking-normal text-muted-foreground">{roleUsers[r].name}</div>
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {actions.map((a) => (
                      <tr key={a} className="border-b last:border-0">
                        <td className="px-4 py-2.5">
                          {actionLabels[a]}
                          <span className="mono ml-2 text-[10px] text-muted-foreground">{a}</span>
                        </td>
                        {roles.map((r) => {
                          const ok = permissionMatrix[r].includes(a);
                          return (
                            <td key={r} className={cn("px-4 py-2.5 text-center", r === role && "bg-teal/5")}>
                              {ok ? <Check className="mx-auto size-4 text-success" /> : <X className="mx-auto size-4 text-muted-foreground/50" />}
                            </td>
                          );
                        })}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </Card>
              <div className="grid gap-3 lg:grid-cols-3">
                {roles.map((r) => (
                  <div key={r} className={cn("card p-4", r === role && "ring-1 ring-teal")}>
                    <div className="flex items-center justify-between">
                      <div className="flex items-center gap-2">
                        <Avatar initials={roleUsers[r].initials} size={7} />
                        <div>
                          <div className="text-[13px] font-semibold">{r}</div>
                          <div className="text-[11px] text-muted-foreground">{roleUsers[r].title}</div>
                        </div>
                      </div>
                      {r === role ? (
                        <Pill state="resolved">Active</Pill>
                      ) : (
                        <button onClick={() => setRole(r)} className="rounded-md border px-2 py-1 text-[12px] hover:bg-elevated">
                          Switch
                        </button>
                      )}
                    </div>
                    <p className="mt-3 text-[12px] text-muted-foreground">
                      {r === "Partner" && "Full access. Sees unmasked identifiers, approves findings, signs the audit pack, manages team access and can delete client data."}
                      {r === "Manager" && "Runs every module and exports. Sees GSTIN in clear; PAN and bank numbers stay masked. Cannot approve, delete or manage access."}
                      {r === "Article" && "Prepares workpapers with masked data. Cannot export, fetch from portals, or open income-tax modules. Every view is logged."}
                    </p>
                  </div>
                ))}
              </div>
              <Callout tone="teal" title="Least privilege by default">
                New team members join as Article. Only the engagement partner can promote a user, and a promotion appears in the audit log. Access to a client data room is per engagement — a Manager on Nirvaan Textiles sees nothing of {entity.name}.
              </Callout>
            </>
          )}

          {tab === "masking" && (
            <div className="grid gap-4 lg:grid-cols-[1fr_340px]">
              <Card title="How identifiers appear" action={<SegTabs cur={preview} set={setPreview} tabs={roles.map((r) => ({ key: r, label: r }))} />}>
                <p className="mb-4 text-[12px] text-muted-foreground">Preview what {roleUsers[preview].name} ({preview}) sees for {entity.name}. Masking is applied at render and in every export — the underlying record is never altered.</p>
                <div className="grid gap-3 sm:grid-cols-3">
                  {[
                    { label: "PAN", value: mask.pan, ok: previewCan("unmask_pan"), rule: "First five characters masked · last five visible" },
                    { label: "GSTIN", value: mask.gstin, ok: previewCan("unmask_gstin"), rule: "State code and check digits visible" },
                    { label: "Bank account", value: mask.bank, ok: previewCan("unmask_bank"), rule: "Last four digits visible" },
                  ].map((m) => (
                    <div key={m.label} className="rounded-md border p-3">
                      <div className="caps flex items-center justify-between">
                        {m.label}
                        {m.ok ? <Eye className="size-3.5 text-success" /> : <EyeOff className="size-3.5 text-muted-foreground" />}
                      </div>
                      <div className="mono mt-2 text-[15px]">{m.value}</div>
                      <div className="mt-1 text-[11px] text-muted-foreground">{m.ok ? "Unmasked for this role" : m.rule}</div>
                    </div>
                  ))}
                </div>
                <div className="mt-4 rounded-md border bg-elevated p-3 text-[12px]">
                  <div className="caps mb-1">What you see right now as {role}</div>
                  <div className="mono">PAN {maskPAN(entity.pan)} · GSTIN {maskGSTIN(entity.gstin)} · Bank {maskBank(bank)}</div>
                </div>
              </Card>
              <div className="space-y-3">
                <Card title="Rules">
                  <ul className="space-y-2 text-[12px] text-muted-foreground">
                    <li>• Masking is role-based, not screen-based — the same PAN is masked in tables, drawers, exports and PDFs.</li>
                    <li>• Aadhaar numbers are never stored; only the last four digits if present in a source file.</li>
                    <li>• Director DINs, employee UANs and IFSC codes are visible to all roles (not sensitive personal data).</li>
                    <li>• Searching by a full identifier works for all roles; results still render masked.</li>
                  </ul>
                </Card>
                <Card title="Reveal (demo)">
                  <Toggle on={showRaw} set={(v) => { setShowRaw(v); if (v) record("viewed", `Confidentiality · reveal toggled for PAN (${can("unmask_pan") ? "permitted" : "denied"})`); }} label="Try to reveal PAN in clear" />
                  <div className="mono mt-2 text-[13px]">{showRaw ? (can("unmask_pan") ? entity.pan : <span className="text-critical">Denied · your role cannot unmask PAN</span>) : "••••••••••"}</div>
                  <p className="mt-2 text-[11px] text-muted-foreground">The attempt is written to the audit log either way.</p>
                </Card>
              </div>
            </div>
          )}

          {tab === "log" && (
            <>
              <Card
                title="Access & activity log"
                pad={false}
                action={
                  can("view_audit_log") ? (
                    <button onClick={() => { clearLog(); toast("Demo log reset", "Seed entries restored.", "info"); }} className="text-[12px] text-muted-foreground hover:text-foreground">
                      Reset demo log
                    </button>
                  ) : (
                    <span className="flex items-center gap-1 text-[12px] text-muted-foreground"><Lock className="size-3" /> Read-only for {role}</span>
                  )
                }
              >
                {can("view_audit_log") ? (
                  <table className="w-full text-[13px]">
                    <thead>
                      <tr className="border-b">
                        <th className="caps px-4 py-2.5 text-left">When</th>
                        <th className="caps px-4 py-2.5 text-left">Who</th>
                        <th className="caps px-4 py-2.5 text-left">Action</th>
                        <th className="caps px-4 py-2.5 text-left">What</th>
                      </tr>
                    </thead>
                    <tbody>
                      {log.slice(0, 25).map((e, i) => (
                        <tr key={i} className="border-b last:border-0">
                          <td className="mono whitespace-nowrap px-4 py-2.5 text-[12px] text-muted-foreground">{e.at}</td>
                          <td className="whitespace-nowrap px-4 py-2.5">{e.who} <span className="text-[11px] text-muted-foreground">· {e.role}</span></td>
                          <td className="px-4 py-2.5"><Pill state={e.action === "deleted" ? "open" : e.action === "exported" || e.action === "fetched" || e.action === "consent" ? "investigating" : e.action === "role_changed" ? "draft" : "resolved"}>{e.action.replace("_", " ")}</Pill></td>
                          <td className="px-4 py-2.5 text-[12px]">{e.what}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                ) : (
                  <div className="flex flex-col items-center gap-2 p-10 text-center">
                    <Lock className="size-5 text-muted-foreground" />
                    <div className="text-[13px] font-semibold">Audit log is visible to Managers and Partners</div>
                    <p className="max-w-sm text-[12px] text-muted-foreground">Your actions are still being recorded. Switch role from the top bar to view the log in this demo.</p>
                  </div>
                )}
              </Card>
              <div className="grid gap-3 sm:grid-cols-3">
                <div className="card p-4 text-[12px]"><div className="caps mb-1">Retention</div>Logs are immutable and kept for 8 years, matching the SQC 1 / SA 230 workpaper retention period.</div>
                <div className="card p-4 text-[12px]"><div className="caps mb-1">What is logged</div>Every view of masked data, export, download, portal fetch, consent, role change and deletion — with user, role, time and IP.</div>
                <div className="card p-4 text-[12px]"><div className="caps mb-1">Alerts</div>Partner is emailed on: bulk export, access outside 07:00–22:00 IST, or 3+ denied actions in a session.</div>
              </div>
            </>
          )}

          {tab === "rooms" && (
            <>
              <div className="grid gap-3 lg:grid-cols-3">
                {rooms.map((r) => (
                  <div key={r.id} className={cn("card p-4", r.id === "CL-014" && "ring-1 ring-teal")}>
                    <div className="flex items-start justify-between gap-2">
                      <div className="flex items-center gap-2">
                        <span className="flex size-8 items-center justify-center rounded-md bg-teal/15 text-teal"><FolderLock className="size-4" /></span>
                        <div>
                          <div className="text-[13px] font-semibold leading-tight">{r.client}</div>
                          <div className="mono text-[11px] text-muted-foreground">{r.id} · {r.fy}</div>
                        </div>
                      </div>
                      {r.id === "CL-014" && <Pill state="resolved">Open</Pill>}
                    </div>
                    <KV rows={[["Files", `${r.files} · ${r.size}`], ["Region", r.region], ["Team", <div className="flex -space-x-1">{r.team.map((t) => <Avatar key={t} initials={t} size={6} />)}</div>]]} />
                    <div className="mt-3 flex justify-end">
                      {can("delete_data") ? (
                        <button onClick={() => setConfirm(r.id)} className="flex items-center gap-1 rounded-md border border-critical/40 px-2 py-1 text-[12px] text-critical hover:bg-critical/10">
                          <Trash2 className="size-3" /> Delete client data
                        </button>
                      ) : (
                        <span className="flex items-center gap-1 text-[11px] text-muted-foreground"><Lock className="size-3" /> Partner can delete</span>
                      )}
                    </div>
                  </div>
                ))}
              </div>
              <Card title="Encryption & separation">
                <KV rows={encryption} />
              </Card>
              <Callout tone="teal" title="Separation model">
                One encrypted data room per client per financial year. Row-level access checks run on every query; a user without a room assignment cannot list, search or export from it. Cross-client analytics (benchmarks) use aggregated figures only.
              </Callout>
            </>
          )}

          {tab === "privacy" && (
            <div className="grid gap-4 lg:grid-cols-2">
              <Card title="Privacy notice (client-facing)">
                <div className="space-y-2 text-[13px] text-foreground/90">
                  <p><span className="font-semibold">{firm.name}</span> uses CAPEX to process the financial records you share for the statutory audit of {entity.name}. We are the data fiduciary under the DPDP Act, 2023; CAPEX is our processor.</p>
                  <p><span className="font-semibold">What we process:</span> ledgers, vouchers, bank statements, GST and income-tax returns, payroll registers and PF/ESIC challans, including PAN, GSTIN and bank account numbers of the entity, its vendors and employees.</p>
                  <p><span className="font-semibold">Why:</span> to perform the audit under the Companies Act, 2013 and the Standards on Auditing. This is a legal obligation; consent is not the basis for processing, but we do take your written authorisation before pulling data from any government portal.</p>
                  <p><span className="font-semibold">Retention:</span> 8 years from the audit report date (SQC 1 / SA 230), then secure deletion. You may request a copy or ask questions at <span className="mono">privacy@mkassociates.in</span>.</p>
                </div>
              </Card>
              <div className="space-y-4">
                <Card title="Consent before external fetch">
                  <ul className="space-y-2 text-[13px] text-foreground/90">
                    <li className="flex gap-2"><ShieldCheck className="mt-0.5 size-4 shrink-0 text-teal" /> Modules 4, 6, 7 and 13 can pull data from GSTN, TRACES/AIS and ICEGATE. Each pull opens a consent dialog listing the exact fields sent (GSTIN, PAN, period).</li>
                    <li className="flex gap-2"><KeyRound className="mt-0.5 size-4 shrink-0 text-teal" /> Client OTP or DSC is entered by the client or under a signed authorisation letter kept in the evidence room. CAPEX never stores portal passwords.</li>
                    <li className="flex gap-2"><ScrollText className="mt-0.5 size-4 shrink-0 text-teal" /> Every fetch is logged with user, role, time and payload. Article role cannot fetch.</li>
                    <li className="flex gap-2"><FileText className="mt-0.5 size-4 shrink-0 text-teal" /> Fallback: upload the JSON/Excel/PDF the client downloaded themselves — nothing leaves the workspace.</li>
                  </ul>
                </Card>
                <Card title="Data subject requests">
                  <p className="text-[13px] text-muted-foreground">Vendor or employee asks what we hold? Search by PAN/UAN, export their records (Partner only), and log the response. Deletion requests are honoured after the retention period or when the record is not needed for the audit file.</p>
                </Card>
              </div>
            </div>
          )}
        </div>
      </div>

      {confirm && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-ink-900/50 p-4">
          <div className="card w-[480px] max-w-full p-6 shadow-2xl">
            <div className="flex items-center gap-2 text-[16px] font-semibold text-critical">
              <Trash2 className="size-5" /> Delete client data room {confirm}
            </div>
            <p className="mt-2 text-[13px] text-muted-foreground">All files, findings and workpapers for this engagement will be purged after a 7-day hold. The audit log entry is retained. This cannot be undone after the hold period.</p>
            <label className="mt-4 block text-[12px] text-muted-foreground">
              Type <span className="mono font-semibold text-foreground">{confirm}</span> to confirm
              <input value={typed} onChange={(e) => setTyped(e.target.value)} className="mono mt-1 w-full rounded-md border bg-background px-3 py-2 text-[13px] text-foreground outline-none focus:ring-1 focus:ring-critical" />
            </label>
            <div className="mt-5 flex justify-end gap-2">
              <button onClick={() => { setConfirm(null); setTyped(""); }} className="rounded-md border px-3 py-2 text-[13px] hover:bg-elevated">Cancel</button>
              <button disabled={typed !== confirm} onClick={doDelete} className="rounded-md bg-critical px-3 py-2 text-[13px] font-semibold text-white hover:bg-critical/90 disabled:opacity-40">Schedule deletion</button>
            </div>
          </div>
        </div>
      )}
    </Shell>
  );
}
