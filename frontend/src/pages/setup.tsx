import { useState } from "react";
import { Link, useLocation } from "wouter";
import { Shell } from "../components/shell";
import { Avatar, Card, PageHeader, Pill } from "../components/ui/bits";
import { entity, firm, inr, users } from "../lib/mock";
import { cn } from "@/lib/utils";
import { ArrowLeft, ArrowRight, Check, Plus, ShieldCheck } from "lucide-react";

const steps = ["Organisation", "Users & roles", "Client entity", "Financial period", "Materiality & rules", "Review"];

const roleDesc: Record<string, string> = {
  Admin: "Manages org, users, entities and rule packs",
  Partner: "Approves plans, authors opinion, issues and locks packs",
  Manager: "Reviews workpapers, raises review points, assigns findings",
  Preparer: "Imports data, runs scrutiny, prepares workpapers",
  Client: "Uploads requested evidence for own entity only",
};

function Field({ label, value, mono, hint }: { label: string; value: string; mono?: boolean; hint?: string }) {
  return (
    <div>
      <label className="caps">{label}</label>
      <input defaultValue={value} className={cn("mt-1 w-full rounded-md border bg-background px-3 py-2 text-sm outline-none focus:ring-2 focus:ring-teal/50", mono && "mono")} />
      {hint && <div className="mt-1 text-[11px] text-muted-foreground">{hint}</div>}
    </div>
  );
}

export default function SetupPage() {
  const [step, setStep] = useState(0);
  const [, nav] = useLocation();
  const [packs, setPacks] = useState<Record<string, boolean>>({ Core: true, "SA 550 / SA 570": true, Manufacturing: true, Forensic: true, "Trading / Services": false, "NBFC (beta)": false });

  return (
    <Shell>
      <PageHeader eyebrow="Step 1 of the flow" title="Organisation & client entity setup" desc="Everything below is organisation-scoped. Records created here are invisible to any other firm on the platform." />

      <div className="grid gap-5 lg:grid-cols-[220px_1fr]">
        <ol className="card rise self-start p-2">
          {steps.map((s, i) => (
            <li key={s}>
              <button
                onClick={() => setStep(i)}
                className={cn("flex w-full items-center gap-3 rounded-md px-3 py-2 text-left text-[13px]", i === step ? "bg-teal/15 font-semibold text-teal" : "hover:bg-elevated")}
              >
                <span className={cn("mono flex size-5 items-center justify-center rounded-full text-[10px]", i < step ? "bg-success/20 text-success" : i === step ? "bg-teal text-ink-900" : "bg-muted text-muted-foreground")}>
                  {i < step ? <Check className="size-3" /> : i + 1}
                </span>
                {s}
              </button>
            </li>
          ))}
        </ol>

        <div className="space-y-4">
          {step === 0 && (
            <Card title="Organisation">
              <div className="grid gap-4 md:grid-cols-2">
                <Field label="Firm name" value={firm.name} />
                <Field label="Registration no." value={firm.frn} mono />
                <Field label="City" value={firm.city} />
                <Field label="Primary contact" value="rohit@mkassociates.in" />
              </div>
              <div className="mt-4 flex items-start gap-2 rounded-md border bg-elevated p-3 text-[12px] text-muted-foreground">
                <ShieldCheck className="mt-0.5 size-4 text-teal" />
                Organisation id is generated on save. Every entity, engagement, evidence file and audit pack is stamped with it and every query is filtered by it.
              </div>
            </Card>
          )}

          {step === 1 && (
            <Card
              title="Users & roles"
              action={
                <button className="flex items-center gap-1 rounded-md border px-2.5 py-1 text-[12px] hover:bg-elevated">
                  <Plus className="size-3.5" /> Invite
                </button>
              }
              pad={false}
            >
              <table className="w-full">
                <tbody>
                  {users.map((u) => (
                    <tr key={u.email} className="border-b last:border-0 hover:bg-elevated/60">
                      <td className="px-4 py-3">
                        <div className="flex items-center gap-3">
                          <Avatar initials={u.initials} />
                          <div>
                            <div className="text-[13px] font-semibold">{u.name}</div>
                            <div className="text-[11px] text-muted-foreground">{u.email}</div>
                          </div>
                        </div>
                      </td>
                      <td className="px-4 py-3">
                        <select defaultValue={u.role} className="rounded-md border bg-background px-2 py-1 text-[12px]">
                          {Object.keys(roleDesc).map((r) => (
                            <option key={r}>{r}</option>
                          ))}
                        </select>
                      </td>
                      <td className="px-4 py-3 text-[12px] text-muted-foreground">{roleDesc[u.role]}</td>
                      <td className="px-4 py-3 text-right">
                        <Pill state={u.role === "Client" ? "low" : "success"}>{u.role === "Client" ? "entity-scoped" : "active"}</Pill>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </Card>
          )}

          {step === 2 && (
            <Card title="Client entity">
              <div className="grid gap-4 md:grid-cols-2">
                <div className="md:col-span-2">
                  <Field label="Legal name" value={entity.name} />
                </div>
                <Field label="CIN" value={entity.cin} mono />
                <Field label="PAN" value={entity.pan} mono />
                <Field label="GSTIN (principal)" value={entity.gstin} mono />
                <div>
                  <label className="caps">Sector</label>
                  <select defaultValue="Manufacturing" className="mt-1 w-full rounded-md border bg-background px-3 py-2 text-sm">
                    <option>Manufacturing</option>
                    <option>Trading</option>
                    <option>Services</option>
                    <option>NBFC</option>
                    <option>Real estate</option>
                  </select>
                  <div className="mt-1 text-[11px] text-muted-foreground">Sector unlocks sector-specific rule packs.</div>
                </div>
                <Field label="Sub-sector" value="Auto components" />
                <Field label="Accounting source" value="Tally Prime 4.x" hint="Used to pick the parser contract. Not a live connection." />
              </div>
            </Card>
          )}

          {step === 3 && (
            <Card title="Financial period & engagement">
              <div className="grid gap-4 md:grid-cols-3">
                <Field label="Financial year" value="FY 2025-26" />
                <Field label="Period start" value="01 Apr 2025" mono />
                <Field label="Period end" value="31 Mar 2026" mono />
                <Field label="Engagement id" value={entity.engagementId} mono hint="Auto-generated" />
                <Field label="Engagement type" value="Statutory audit · Companies Act 2013" />
                <Field label="Prior period" value="FY 2024-25 (baseline required)" />
              </div>
              <div className="mt-4 rounded-md border border-high/30 bg-high/10 p-3 text-[12px]">
                Opening balances for 01 Apr 2025 must be supplied as an account-level baseline before the dataset can reach READY. Scrutiny is blocked until then.
              </div>
            </Card>
          )}

          {step === 4 && (
            <>
              <Card title="Materiality thresholds">
                <div className="grid gap-4 md:grid-cols-3">
                  <Field label="Overall materiality" value={inr(entity.materiality)} mono hint="0.5% of revenue (₹25.0 Cr)" />
                  <Field label="Performance materiality" value={inr(entity.performanceMateriality)} mono hint="75% of overall" />
                  <Field label="Clearly trivial" value={inr(entity.trivial)} mono hint="5% of overall" />
                </div>
                <p className="mt-3 text-[12px] text-muted-foreground">Thresholds are explicit and versioned. Findings below trivial are suppressed; between trivial and performance materiality they are tagged Low.</p>
              </Card>
              <Card title="Rule packs">
                <div className="grid gap-2 md:grid-cols-2">
                  {Object.entries(packs).map(([p, on]) => (
                    <button
                      key={p}
                      onClick={() => setPacks({ ...packs, [p]: !on })}
                      className={cn("flex items-center justify-between rounded-md border px-3 py-2.5 text-left text-[13px]", on ? "border-teal/40 bg-teal/10" : "hover:bg-elevated")}
                    >
                      <span>
                        <div className="font-semibold">{p}</div>
                        <div className="mono text-[11px] text-muted-foreground">
                          {p === "Core" && "10 rules · v2.4.1"}
                          {p === "SA 550 / SA 570" && "4 rules · v1.2.0"}
                          {p === "Manufacturing" && "6 rules · v1.0.4"}
                          {p === "Forensic" && "16 rules · v1.3.0"}
                          {p === "Trading / Services" && "5 rules · v1.0.0"}
                          {p === "NBFC (beta)" && "8 rules · v0.3.0"}
                        </div>
                      </span>
                      <span className={cn("flex size-5 items-center justify-center rounded-full border", on ? "border-teal bg-teal text-ink-900" : "")}>{on && <Check className="size-3" />}</span>
                    </button>
                  ))}
                </div>
              </Card>
            </>
          )}

          {step === 5 && (
            <Card title="Review & create">
              <dl className="grid gap-x-8 gap-y-3 text-[13px] md:grid-cols-2">
                {[
                  ["Organisation", `${firm.name}, ${firm.suffix}`],
                  ["Users", "5 (1 Admin · 1 Partner · 1 Manager · 1 Preparer · 1 Client)"],
                  ["Entity", entity.name],
                  ["Sector", entity.sector],
                  ["Period", `${entity.periodStart} → ${entity.periodEnd}`],
                  ["Materiality", `${inr(entity.materiality)} / ${inr(entity.performanceMateriality)} / ${inr(entity.trivial)}`],
                  ["Rule packs", Object.entries(packs).filter(([, v]) => v).map(([k]) => k).join(", ")],
                  ["Engagement", entity.engagementId],
                ].map(([k, v]) => (
                  <div key={k} className="flex justify-between gap-4 border-b py-2">
                    <dt className="text-muted-foreground">{k}</dt>
                    <dd className="text-right font-medium">{v}</dd>
                  </div>
                ))}
              </dl>
            </Card>
          )}

          <div className="flex items-center justify-between">
            <button onClick={() => setStep(Math.max(0, step - 1))} disabled={step === 0} className="flex items-center gap-1.5 rounded-md border px-3 py-2 text-sm hover:bg-elevated disabled:opacity-40">
              <ArrowLeft className="size-4" /> Back
            </button>
            {step < steps.length - 1 ? (
              <button onClick={() => setStep(step + 1)} className="flex items-center gap-1.5 rounded-md bg-teal px-4 py-2 text-sm font-semibold text-ink-900 hover:bg-teal/90">
                Continue <ArrowRight className="size-4" />
              </button>
            ) : (
              <button onClick={() => nav("/app/import")} className="flex items-center gap-1.5 rounded-md bg-teal px-4 py-2 text-sm font-semibold text-ink-900 hover:bg-teal/90">
                Create engagement & import data <ArrowRight className="size-4" />
              </button>
            )}
          </div>
          <div className="text-right text-[12px] text-muted-foreground">
            Already set up?{" "}
            <Link to="/app" className="text-teal hover:underline">
              Go to overview
            </Link>
          </div>
        </div>
      </div>
    </Shell>
  );
}
