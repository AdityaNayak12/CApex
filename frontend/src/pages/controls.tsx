import { useCallback, useEffect, useRef, useState } from "react";
import { Link } from "wouter";
import { Shell } from "../components/shell";
import { LoadingScreen } from "../components/LoadingScreen";
import { useSession } from "../components/session";
import { useToast } from "../components/toast";
import { Card, Chip, Empty, FlowRail, PageHeader, Pill, Stat } from "../components/ui/bits";
import { createControl, createControlTest, createDeficiency, createQuestionnaire, listControls, updateDeficiency } from "../audit-api";
import { canWriteAudit } from "../permissions";
import { BASE_URL, requestErrorMessage } from "../utils";
import {
  CONTROL_TEST_RESULTS,
  DEFICIENCY_SEVERITIES,
  buildControlPayload,
  buildControlTestPayload,
  buildDeficiencyPayload,
  controlCounts,
  deficiencyActionsFor,
} from "../lib/live/controls";
import type { Control, ControlQuestionnaire, ControlTestResult, DeficiencyStatus } from "../types";
import { cn } from "@/lib/utils";
import { Plus, RefreshCw } from "lucide-react";

const btnCls = "flex items-center gap-1 rounded-md border px-2 py-0.5 text-[11px] hover:bg-elevated disabled:opacity-50";
const inputCls = "w-full rounded-md border bg-elevated px-2 py-1.5 text-[12px] outline-none placeholder:text-muted-foreground focus:ring-2 focus:ring-teal/50";
const submitCls = "rounded-md bg-teal px-3 py-1.5 text-[12px] font-semibold text-ink-900 hover:bg-teal/90 disabled:opacity-50";

const EMPTY_CONTROL = { code: "", title: "", description: "", risk: "", assertion: "", frequency: "" };
const EMPTY_TEST = { procedure: "", result: "not_started" as ControlTestResult, sampleSize: "", notes: "" };
const EMPTY_DEFICIENCY = { title: "", severity: "moderate", description: "", remediationPlan: "", dueDate: "" };

type OpenForm = { kind: "control"; id: number } | { kind: "test"; id: number } | { kind: "deficiency"; id: number } | null;

function TextInput({ label, value, onChange, required, type, mono }: { label: string; value: string; onChange: (v: string) => void; required?: boolean; type?: string; mono?: boolean }) {
  return (
    <label className="text-[12px]">
      <span className="caps">{label}</span>
      <input type={type ?? "text"} required={required} value={value} onChange={(e) => onChange(e.target.value)} className={cn(inputCls, "mt-1", mono && "mono")} />
    </label>
  );
}

export default function ControlsPage() {
  const { authFetch, user, activeEngagement, loading: sessionLoading } = useSession();
  const { toast } = useToast();
  const engagementId = activeEngagement?.id ?? null;
  const role = user?.role ?? null;
  const canWrite = canWriteAudit(role);

  const [list, setList] = useState<ControlQuestionnaire[]>([]);
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [questionnaireTitle, setQuestionnaireTitle] = useState("");
  const [open, setOpen] = useState<OpenForm>(null);
  const [controlDraft, setControlDraft] = useState(EMPTY_CONTROL);
  const [testDraft, setTestDraft] = useState(EMPTY_TEST);
  const [deficiencyDraft, setDeficiencyDraft] = useState(EMPTY_DEFICIENCY);
  const currentEngagement = useRef<number | null>(engagementId);
  currentEngagement.current = engagementId;

  const load = useCallback(async (id: number) => {
    setLoading(true);
    try {
      const rows = await listControls(BASE_URL, authFetch, id);
      if (currentEngagement.current !== id) return;
      setList(rows);
    } catch (err) {
      if (currentEngagement.current === id) toast("Could not load controls", requestErrorMessage(err), "info");
    } finally {
      if (currentEngagement.current === id) setLoading(false);
    }
  }, [authFetch, toast]);

  useEffect(() => {
    setList([]);
    setOpen(null);
    setQuestionnaireTitle("");
    if (engagementId !== null) void load(engagementId);
    else setLoading(false);
  }, [engagementId, load]);

  const toggle = (next: Exclude<OpenForm, null>) => {
    setOpen((cur) => (cur && cur.kind === next.kind && cur.id === next.id ? null : next));
    setControlDraft(EMPTY_CONTROL);
    setTestDraft(EMPTY_TEST);
    setDeficiencyDraft(EMPTY_DEFICIENCY);
  };

  // Runs one mutation for the engagement it started on, then reloads; returns whether it succeeded.
  const act = async (done: string, failed: string, run: (id: number) => Promise<unknown>) => {
    if (engagementId === null || busy) return false;
    const startedFor = engagementId;
    setBusy(true);
    try {
      await run(startedFor);
      if (currentEngagement.current !== startedFor) return false;
      toast(done);
      await load(startedFor);
      return true;
    } catch (err) {
      if (currentEngagement.current === startedFor) toast(failed, requestErrorMessage(err), "info");
      return false;
    } finally {
      setBusy(false);
    }
  };

  const addQuestionnaire = async () => {
    const title = questionnaireTitle.trim();
    if (!title) return;
    if (await act("Questionnaire added", "Could not add questionnaire", (id) => createQuestionnaire(BASE_URL, authFetch, id, title))) setQuestionnaireTitle("");
  };

  const addControl = async (questionnaireId: number) => {
    const payload = buildControlPayload(controlDraft);
    if (!payload) return toast("Check the control", "Code and title are required.", "info");
    if (await act("Control added", "Could not add control", (id) => createControl(BASE_URL, authFetch, id, questionnaireId, payload))) setOpen(null);
  };

  const addTest = async (controlId: number) => {
    const payload = buildControlTestPayload(testDraft);
    if (!payload) return toast("Check the test", "A procedure is required; sample size must be a whole number.", "info");
    if (await act("Control test recorded", "Could not record test", (id) => createControlTest(BASE_URL, authFetch, id, controlId, payload))) setOpen(null);
  };

  const addDeficiency = async (controlId: number) => {
    const payload = buildDeficiencyPayload(deficiencyDraft);
    if (!payload) return toast("Check the deficiency", "A title and severity are required.", "info");
    if (await act("Deficiency raised", "Could not raise deficiency", (id) => createDeficiency(BASE_URL, authFetch, id, controlId, payload))) setOpen(null);
  };

  const moveDeficiency = (deficiencyId: number, status: DeficiencyStatus) =>
    void act("Deficiency updated", "Deficiency update failed", (id) => updateDeficiency(BASE_URL, authFetch, id, deficiencyId, { status }));

  if (engagementId === null) {
    return (
      <Shell>
        <FlowRail active="workpapers" />
        <PageHeader eyebrow="Manager & partner workspace" title="Internal controls" />
        {sessionLoading ? (
          <div className="text-sm text-muted-foreground">Loading engagement…</div>
        ) : (
          <>
            <Empty text="No engagement yet. Create one in Setup to document its controls." />
            <Link to="/setup" className="mt-3 inline-block text-[12px] text-teal hover:underline">
              Go to setup →
            </Link>
          </>
        )}
      </Shell>
    );
  }

  const counts = controlCounts(list);

  const controlBlock = (control: Control) => {
    const testOpen = open?.kind === "test" && open.id === control.id;
    const deficiencyOpen = open?.kind === "deficiency" && open.id === control.id;
    return (
      <li key={control.id} className="border-b px-4 py-3 last:border-0">
        <div className="flex flex-wrap items-center gap-2 text-[13px]">
          <span className="mono text-muted-foreground">{control.code}</span>
          <span className="font-semibold">{control.title}</span>
          <Pill state={control.status} />
          {canWrite && (
            <span className="ml-auto flex gap-2">
              <button type="button" aria-expanded={testOpen} onClick={() => toggle({ kind: "test", id: control.id })} className={btnCls}>
                <Plus className="size-3" /> Test
              </button>
              <button type="button" aria-expanded={deficiencyOpen} onClick={() => toggle({ kind: "deficiency", id: control.id })} className={btnCls}>
                <Plus className="size-3" /> Deficiency
              </button>
            </span>
          )}
        </div>
        {(control.description || control.risk || control.assertion || control.frequency) && (
          <p className="mt-1 text-[12px] text-muted-foreground">
            {[control.description, control.risk && `Risk: ${control.risk}`, control.assertion && `Assertion: ${control.assertion}`, control.frequency && `Frequency: ${control.frequency}`].filter(Boolean).join(" · ")}
          </p>
        )}

        {control.tests.length > 0 && (
          <div className="mt-2">
            <div className="caps text-[10px]">Tests</div>
            <ul className="mt-1 space-y-1 text-[12px]">
              {control.tests.map((t) => (
                <li key={t.id} className="flex flex-wrap items-center gap-2">
                  <Pill state={t.result} />
                  <span>{t.procedure}</span>
                  {t.sample_size !== null && <span className="text-muted-foreground">sample {t.sample_size}</span>}
                  {t.notes && <span className="text-muted-foreground">— {t.notes}</span>}
                </li>
              ))}
            </ul>
          </div>
        )}

        {control.deficiencies.length > 0 && (
          <div className="mt-2">
            <div className="caps text-[10px]">Deficiencies</div>
            <ul className="mt-1 space-y-2 text-[12px]">
              {control.deficiencies.map((d) => (
                <li key={d.id}>
                  <div className="flex flex-wrap items-center gap-2">
                    <Chip>{d.severity}</Chip>
                    <span className="font-medium">{d.title}</span>
                    <Pill state={d.status} />
                    {d.due_date && <span className="text-muted-foreground">due {d.due_date}</span>}
                    {deficiencyActionsFor(d.status, role).map((target) => (
                      <button key={target} type="button" disabled={busy} onClick={() => moveDeficiency(d.id, target)} className={btnCls}>
                        {target}
                      </button>
                    ))}
                  </div>
                  {(d.description || d.remediation_plan) && (
                    <p className="mt-0.5 text-muted-foreground">{[d.description, d.remediation_plan && `Remediation: ${d.remediation_plan}`].filter(Boolean).join(" · ")}</p>
                  )}
                </li>
              ))}
            </ul>
          </div>
        )}

        {testOpen && (
          <form
            onSubmit={(e) => {
              e.preventDefault();
              void addTest(control.id);
            }}
            className="mt-3 grid gap-2 rounded-md border p-3 @lg:grid-cols-2"
          >
            <div className="@lg:col-span-2">
              <TextInput label="Procedure" required value={testDraft.procedure} onChange={(v) => setTestDraft((d) => ({ ...d, procedure: v }))} />
            </div>
            <label className="text-[12px]">
              <span className="caps">Result</span>
              <select value={testDraft.result} onChange={(e) => setTestDraft((d) => ({ ...d, result: e.target.value as ControlTestResult }))} className={cn(inputCls, "mt-1")}>
                {CONTROL_TEST_RESULTS.map((r) => <option key={r} value={r}>{r.replace(/_/g, " ")}</option>)}
              </select>
            </label>
            <TextInput label="Sample size" mono value={testDraft.sampleSize} onChange={(v) => setTestDraft((d) => ({ ...d, sampleSize: v }))} />
            <div className="@lg:col-span-2">
              <TextInput label="Notes" value={testDraft.notes} onChange={(v) => setTestDraft((d) => ({ ...d, notes: v }))} />
            </div>
            <div className="@lg:col-span-2">
              <button type="submit" disabled={busy} className={submitCls}>Record test</button>
            </div>
          </form>
        )}

        {deficiencyOpen && (
          <form
            onSubmit={(e) => {
              e.preventDefault();
              void addDeficiency(control.id);
            }}
            className="mt-3 grid gap-2 rounded-md border p-3 @lg:grid-cols-2"
          >
            <div className="@lg:col-span-2">
              <TextInput label="Title" required value={deficiencyDraft.title} onChange={(v) => setDeficiencyDraft((d) => ({ ...d, title: v }))} />
            </div>
            <label className="text-[12px]">
              <span className="caps">Severity</span>
              <select value={deficiencyDraft.severity} onChange={(e) => setDeficiencyDraft((d) => ({ ...d, severity: e.target.value }))} className={cn(inputCls, "mt-1")}>
                {DEFICIENCY_SEVERITIES.map((s) => <option key={s} value={s}>{s}</option>)}
              </select>
            </label>
            <TextInput label="Due date" type="date" value={deficiencyDraft.dueDate} onChange={(v) => setDeficiencyDraft((d) => ({ ...d, dueDate: v }))} />
            <div className="@lg:col-span-2">
              <TextInput label="Description" value={deficiencyDraft.description} onChange={(v) => setDeficiencyDraft((d) => ({ ...d, description: v }))} />
            </div>
            <div className="@lg:col-span-2">
              <TextInput label="Remediation plan" value={deficiencyDraft.remediationPlan} onChange={(v) => setDeficiencyDraft((d) => ({ ...d, remediationPlan: v }))} />
            </div>
            <p className="text-[11px] text-muted-foreground @lg:col-span-2">High and critical deficiencies also raise a blocking review point.</p>
            <div className="@lg:col-span-2">
              <button type="submit" disabled={busy} className={submitCls}>Raise deficiency</button>
            </div>
          </form>
        )}
      </li>
    );
  };

  return (
    <Shell>
      <LoadingScreen title={busy ? "Working…" : null} />
      <FlowRail active="workpapers" />
      <PageHeader eyebrow="Manager & partner workspace" title="Internal controls" desc="Control questionnaires, tests of controls and the deficiencies they find." />

      <div className="grid gap-4 @lg:grid-cols-2 @5xl:grid-cols-4">
        <Stat label="Controls" value={counts.controls} sub={`${list.length} questionnaire${list.length === 1 ? "" : "s"}`} />
        <Stat label="Tested" value={counts.tested} sub="At least one test recorded" />
        <Stat label="Deficient" value={counts.deficient} tone={counts.deficient ? "high" : "success"} sub="Controls with a deficiency" />
        <Stat label="Open deficiencies" value={counts.openDeficiencies} tone={counts.openDeficiencies ? "critical" : "success"} sub="Not yet remediated, accepted or closed" />
      </div>

      {canWrite && (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            void addQuestionnaire();
          }}
          className="mt-4 flex flex-wrap items-end gap-2"
        >
          <label className="min-w-[16rem] flex-1 text-[12px]">
            <span className="caps">New questionnaire</span>
            <input required maxLength={255} placeholder="e.g. Purchase to pay" value={questionnaireTitle} onChange={(e) => setQuestionnaireTitle(e.target.value)} className={cn(inputCls, "mt-1")} />
          </label>
          <button type="submit" disabled={busy || !questionnaireTitle.trim()} className={cn(submitCls, "flex items-center gap-1")}>
            <Plus className="size-3.5" /> Add questionnaire
          </button>
        </form>
      )}

      <div className="mt-4 space-y-4">
        {loading ? (
          <div className="text-sm text-muted-foreground">Loading controls…</div>
        ) : list.length === 0 ? (
          <Empty text={canWrite ? "No control questionnaires yet. Add one above." : "No control questionnaires yet."} />
        ) : (
          list.map((q) => {
            const controlOpen = open?.kind === "control" && open.id === q.id;
            return (
              <Card
                key={q.id}
                title={q.title}
                pad={false}
                action={
                  <span className="flex gap-2">
                    {canWrite && (
                      <button type="button" aria-expanded={controlOpen} onClick={() => toggle({ kind: "control", id: q.id })} className={btnCls}>
                        <Plus className="size-3" /> Control
                      </button>
                    )}
                    <button type="button" onClick={() => void load(engagementId)} disabled={loading} className={btnCls}>
                      <RefreshCw className="size-3" /> Refresh
                    </button>
                  </span>
                }
              >
                {controlOpen && (
                  <form
                    onSubmit={(e) => {
                      e.preventDefault();
                      void addControl(q.id);
                    }}
                    className="grid gap-2 border-b p-4 @lg:grid-cols-3"
                  >
                    <TextInput label="Code" required mono value={controlDraft.code} onChange={(v) => setControlDraft((d) => ({ ...d, code: v }))} />
                    <div className="@lg:col-span-2">
                      <TextInput label="Title" required value={controlDraft.title} onChange={(v) => setControlDraft((d) => ({ ...d, title: v }))} />
                    </div>
                    <TextInput label="Risk" value={controlDraft.risk} onChange={(v) => setControlDraft((d) => ({ ...d, risk: v }))} />
                    <TextInput label="Assertion" value={controlDraft.assertion} onChange={(v) => setControlDraft((d) => ({ ...d, assertion: v }))} />
                    <TextInput label="Frequency" value={controlDraft.frequency} onChange={(v) => setControlDraft((d) => ({ ...d, frequency: v }))} />
                    <div className="@lg:col-span-3">
                      <TextInput label="Description" value={controlDraft.description} onChange={(v) => setControlDraft((d) => ({ ...d, description: v }))} />
                    </div>
                    <div className="@lg:col-span-3">
                      <button type="submit" disabled={busy} className={submitCls}>Add control</button>
                    </div>
                  </form>
                )}
                {q.controls.length === 0 ? (
                  <div className="p-4">
                    <Empty text="No controls in this questionnaire." />
                  </div>
                ) : (
                  <ul>{q.controls.map(controlBlock)}</ul>
                )}
              </Card>
            );
          })
        )}
      </div>
    </Shell>
  );
}
