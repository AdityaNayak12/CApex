import { useEffect, useId, useRef, useState } from "react";
import { Link, useLocation } from "wouter";
import { Shell } from "../components/shell";
import { LoadingScreen } from "../components/LoadingScreen";
import { useSession } from "../components/session";
import { useToast } from "../components/toast";
import { createEntity, createEngagement, listSectors, parseGstin } from "../audit-api";
import { RULE_PACKS, buildEngagementPayload, buildEntityPayload, rulePackError } from "../lib/live/setup";
import { BASE_URL, requestErrorMessage } from "../utils";
import { Card, PageHeader } from "../components/ui/bits";
import { defaultPeriodRange } from "../lib/live/dataset";
import { fiscalYearLabel } from "../lib/live/session";
import { cn } from "@/lib/utils";
import { ArrowLeft, ArrowRight, Check } from "lucide-react";

const steps = ["Client entity", "Financial period", "Review"];

// Controlled input wired to the backend payload.
function Field({ label, value, mono, placeholder, onChange }: { label: string; value: string; mono?: boolean; placeholder?: string; onChange: (v: string) => void }) {
  const id = useId();
  return (
    <div>
      <label htmlFor={id} className="caps">{label}</label>
      <input id={id} placeholder={placeholder} value={value} onChange={(e) => onChange(e.target.value)} className={cn("mt-1 w-full rounded-md border bg-background px-3 py-2 text-sm outline-none focus:ring-2 focus:ring-teal/50", mono && "mono")} />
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
  const [sector, setSector] = useState("manufacturing");
  const [sectors, setSectors] = useState<{ id: string; label: string }[]>([]);
  const [rulePack, setRulePack] = useState("");
  const [gstinHint, setGstinHint] = useState("");
  const [materiality, setMateriality] = useState("");
  const [range] = useState(() => defaultPeriodRange(new Date()));
  const [fy, setFy] = useState(fiscalYearLabel(range.start, range.end) ?? "");
  const [periodStart, setPeriodStart] = useState(range.start);
  const [periodEnd, setPeriodEnd] = useState(range.end);
  const [submitting, setSubmitting] = useState(false);
  // Reused when a retry follows a failed engagement create, so the entity is not duplicated.
  const createdEntityId = useRef<number | null>(null);
  // Editing any entity field invalidates an entity created by an earlier failed attempt.
  const editEntity = (set: (v: string) => void) => (v: string) => {
    createdEntityId.current = null;
    set(v);
  };

  useEffect(() => {
    // Without the list, send no sector rather than a default the user never saw.
    listSectors(BASE_URL, authFetch).then(setSectors, () => setSector(""));
  }, [authFetch]);

  // Check a full-length GSTIN as it is typed, so a typo shows before submit.
  useEffect(() => {
    const value = gstin.trim();
    setGstinHint("");
    if (value.length !== 15) return;
    let current = true;
    parseGstin(BASE_URL, authFetch, value).then(
      (parsed) => current && setGstinHint(`${parsed.state} · ${parsed.pan_holder}`),
      (err: unknown) => current && setGstinHint(requestErrorMessage(err)),
    );
    return () => {
      current = false;
    };
  }, [gstin, authFetch]);

  const packError = rulePackError(rulePack, sector);

  const finish = async () => {
    if (packError) {
      toast("Check the rule pack", packError, "info");
      setStep(0);
      return;
    }
    const entityPayload = buildEntityPayload({ name: entityName, materiality, gstin, sector, rulePack });
    if (!entityPayload) {
      toast("Check the client entity", "Legal name and a numeric overall materiality are required.", "info");
      setStep(0);
      return;
    }
    if (!buildEngagementPayload(0, { name: "", periodStart, periodEnd })) {
      toast("Check the engagement period", "Use dates like 01 Apr 2025 or 2025-04-01.", "info");
      setStep(1);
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

  return (
    <Shell>
      <LoadingScreen title={submitting ? "Creating the engagement…" : null} />
      <PageHeader title="Client entity & financial period" desc="Add the client entity, set the financial period and review. Records are scoped to your organisation and invisible to any other firm." />

      <div className="grid gap-5 @3xl:grid-cols-[220px_1fr]">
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
            <Card title="Client entity">
              <div className="grid gap-4 @lg:grid-cols-2">
                <div className="@lg:col-span-2">
                  <Field label="Legal name" value={entityName} placeholder="Legal name" onChange={editEntity(setEntityName)} />
                </div>
                <div>
                  <Field label="GSTIN (principal)" value={gstin} mono placeholder="15-character GSTIN" onChange={editEntity(setGstin)} />
                  <div aria-live="polite" className="mt-1 text-[11px] text-muted-foreground">{gstinHint}</div>
                </div>
                <div>
                  <label htmlFor="setup-sector" className="caps">Sector</label>
                  <select id="setup-sector" value={sector} onChange={(e) => editEntity(setSector)(e.target.value)} className="mt-1 w-full rounded-md border bg-background px-3 py-2 text-sm">
                    <option value="">Not set</option>
                    {sectors.map((s) => <option key={s.id} value={s.id}>{s.label}</option>)}
                  </select>
                  <div className="mt-1 text-[11px] text-muted-foreground">Sector unlocks sector-specific rule packs.</div>
                </div>
                <Field label="Overall materiality" value={materiality} mono placeholder="Amount in ₹" onChange={editEntity(setMateriality)} />
                <div>
                  <label htmlFor="setup-rule-pack" className="caps">Scrutiny rule pack</label>
                  <select id="setup-rule-pack" value={rulePack} onChange={(e) => editEntity(setRulePack)(e.target.value)} aria-describedby="setup-rule-pack-hint" className="mt-1 w-full rounded-md border bg-background px-3 py-2 text-sm">
                    {RULE_PACKS.map((p) => <option key={p.id} value={p.id}>{p.label}</option>)}
                  </select>
                  <div id="setup-rule-pack-hint" aria-live="polite" className={cn("mt-1 text-[11px]", packError ? "text-critical" : "text-muted-foreground")}>
                    {packError ?? "Checks added on top of the core rules. Manufacturing needs the Manufacturing sector."}
                  </div>
                </div>
              </div>
            </Card>
          )}

          {step === 1 && (
            <Card title="Financial period & engagement">
              <div className="grid gap-4 @lg:grid-cols-3">
                <Field label="Financial year" value={fy} onChange={setFy} />
                <Field label="Period start" value={periodStart} mono onChange={setPeriodStart} />
                <Field label="Period end" value={periodEnd} mono onChange={setPeriodEnd} />
              </div>
              <div className="mt-4 rounded-md border border-high/30 bg-high/10 p-3 text-[12px]">
                Opening balances for the start of the period must be supplied as an account-level baseline before the dataset can reach READY. Scrutiny is blocked until then.
              </div>
            </Card>
          )}

          {step === 2 && (
            <Card title="Review & create">
              <dl className="grid gap-x-8 gap-y-3 text-[13px] @lg:grid-cols-2">
                {[
                  ["Organisation", authUser?.organization_name ?? "—"],
                  ["Entity", entityName.trim() || "—"],
                  ["Sector", sectors.find((s) => s.id === sector)?.label ?? "—"],
                  ["Rule pack", RULE_PACKS.find((p) => p.id === rulePack)?.label ?? "—"],
                  ["Period", `${periodStart} → ${periodEnd}`],
                  ["Overall materiality", materiality.trim() || "—"],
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
            <button onClick={() => (step === 0 ? nav("/app") : setStep(step - 1))} className="flex items-center gap-1.5 rounded-md border px-3 py-2 text-sm hover:bg-elevated">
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
