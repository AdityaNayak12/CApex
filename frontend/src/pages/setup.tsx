import { useRef, useState } from "react";
import { Link, useLocation } from "wouter";
import { Shell } from "../components/shell";
import { useSession } from "../components/session";
import { useToast } from "../components/toast";
import { createEntity, createEngagement } from "../audit-api";
import { buildEngagementPayload, buildEntityPayload } from "../lib/live/setup";
import { BASE_URL, requestErrorMessage } from "../utils";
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

// Fields wired to the backend pass onChange (controlled); the rest stay uncontrolled mock values.
function Field({ label, value, mono, hint, placeholder, onChange }: { label: string; value: string; mono?: boolean; hint?: string; placeholder?: string; onChange?: (v: string) => void }) {
  return (
    <div>
      <label className="caps">{label}</label>
      <input placeholder={placeholder} {...(onChange ? { value, onChange: (e: React.ChangeEvent<HTMLInputElement>) => onChange(e.target.value) } : { defaultValue: value })} className={cn("mt-1 w-full rounded-md border bg-background px-3 py-2 text-sm outline-none focus:ring-2 focus:ring-teal/50", mono && "mono")} />
      {hint && <div className="mt-1 text-[11px] text-muted-foreground">{hint}</div>}
    </div>
  );
}

export default function SetupPage() {
  const [step, setStep] = useState(0);
  const [, nav] = useLocation();
  const { user: authUser, authFetch, setActiveEngagementId, refresh } = useSession();
  const { toast } = useToast();
  const [entityName, setEntityName] = useState("");
  const [gstin, setGstin] = useState("");
  const [sector, setSector] = useState("Manufacturing");
  const [materiality, setMateriality] = useState("");
  const [fy, setFy] = useState("FY 2025-26");
  const [periodStart, setPeriodStart] = useState(entity.periodStart);
  const [periodEnd, setPeriodEnd] = useState(entity.periodEnd);
  const [submitting, setSubmitting] = useState(false);
  // Reused when a retry follows a failed engagement create, so the entity is not duplicated.
  const createdEntityId = useRef<number | null>(null);
  // Editing any entity field invalidates an entity created by an earlier failed attempt.
  const editEntity = (set: (v: string) => void) => (v: string) => {
    createdEntityId.current = null;
    set(v);
  };

  const finish = async () => {
    const entityPayload = buildEntityPayload({ name: entityName, materiality, gstin, sector });
    if (!entityPayload) {
      toast("Check the client entity", "Legal name and a numeric overall materiality are required.", "info");
      setStep(entityName.trim() ? 4 : 2);
      return;
    }
    if (!buildEngagementPayload(0, { name: "", periodStart, periodEnd })) {
      toast("Check the engagement period", "Use dates like 01 Apr 2025 or 2025-04-01.", "info");
      setStep(3);
      return;
    }
    setSubmitting(true);
    try {
      if (createdEntityId.current === null) {
        createdEntityId.current = (await createEntity(BASE_URL, authFetch, entityPayload)).id;
      }
      const engagementPayload = buildEngagementPayload(createdEntityId.current, { name: `${entityPayload.name} · ${fy.trim()}`, periodStart, periodEnd });
      if (!engagementPayload) throw new Error("Check the engagement period.");
      const engagement = await createEngagement(BASE_URL, authFetch, engagementPayload);
      createdEntityId.current = null;
      setActiveEngagementId(engagement.id);
      await refresh();
      toast("Engagement created", entityPayload.name);
      nav("/app/import");
    } catch (err: unknown) {
      toast("Could not create engagement", requestErrorMessage(err), "info");
    } finally {
      setSubmitting(false);
    }
  };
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
                <Field label="Firm name" value={authUser?.organization_name ?? firm.name} />
                <Field label="Registration no." value={firm.frn} mono />
                <Field label="City" value={firm.city} />
                <Field label="Primary contact" value={authUser?.email ?? "rohit@mkassociates.in"} />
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
                  <Field label="Legal name" value={entityName} placeholder={entity.name} onChange={editEntity(setEntityName)} />
                </div>
                <Field label="CIN" value={entity.cin} mono />
                <Field label="PAN" value={entity.pan} mono />
                <Field label="GSTIN (principal)" value={gstin} mono placeholder={entity.gstin} onChange={editEntity(setGstin)} />
                <div>
                  <label className="caps">Sector</label>
                  <select value={sector} onChange={(e) => editEntity(setSector)(e.target.value)} className="mt-1 w-full rounded-md border bg-background px-3 py-2 text-sm">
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
                <Field label="Financial year" value={fy} onChange={setFy} />
                <Field label="Period start" value={periodStart} mono onChange={setPeriodStart} />
                <Field label="Period end" value={periodEnd} mono onChange={setPeriodEnd} />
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
                  <Field label="Overall materiality" value={materiality} mono placeholder={inr(entity.materiality)} onChange={editEntity(setMateriality)} hint="0.5% of revenue (₹25.0 Cr)" />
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
                  ["Organisation", authUser?.organization_name ?? `${firm.name}, ${firm.suffix}`],
                  ["Users", "—"],
                  ["Entity", entityName.trim() || "—"],
                  ["Sector", sector],
                  ["Period", `${periodStart} → ${periodEnd}`],
                  ["Materiality", `${materiality.trim() || "—"} / — / —`],
                  ["Rule packs", Object.entries(packs).filter(([, v]) => v).map(([k]) => k).join(", ")],
                  ["Engagement", `${entityName.trim() || "—"} · ${fy.trim()}`],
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
              <button onClick={finish} disabled={submitting} className="flex items-center gap-1.5 rounded-md bg-teal px-4 py-2 text-sm font-semibold text-ink-900 hover:bg-teal/90 disabled:opacity-60">
                {submitting ? "Creating…" : "Create engagement & import data"} <ArrowRight className="size-4" />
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
