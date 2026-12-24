import { useEffect, useState } from "react";
import { Link } from "wouter";
import { ArrowRight, Check, Lock } from "lucide-react";
import { cn } from "@/lib/utils";
import { useSession } from "./session";
import { getMateriality, listTeamUsers } from "../audit-api";
import { datasetPillState } from "../lib/live/dataset";
import { nextStep, setupSteps } from "../lib/live/getting-started";
import type { SetupData } from "../lib/live/getting-started";
import { settledValue } from "../lib/live/overview";
import { canManageTeam } from "../lib/live/team";
import { BASE_URL } from "../utils";

const primary = "inline-flex items-center gap-1.5 rounded-md bg-teal px-3 py-2 text-sm font-semibold text-ink-900 hover:bg-teal/90";
const quiet = "rounded-md px-2 py-1.5 text-[13px] hover:bg-elevated";

/** Set-up checklist on Overview, until every step is done or the user hides it. Findings and requests come from the page. */
export function GettingStarted({ findings, requests, loading }: Pick<SetupData, "findings" | "requests"> & { loading: boolean }) {
  const { user, authFetch, activeEngagement, periods, periodsLoading, periodsError, activePeriod, lastIngestion } = useSession();
  const storageKey = `setup-card-hidden:${user?.email ?? ""}`;
  const [hidden, setHiddenState] = useState<"no" | "yes" | "just-now">(() => {
    try {
      return localStorage.getItem(storageKey) ? "yes" : "no";
    } catch {
      return "no";
    }
  });
  const setHidden = (next: boolean) => {
    try {
      if (next) localStorage.setItem(storageKey, "1");
      else localStorage.removeItem(storageKey);
    } catch {
      /* storage blocked: the choice still holds until the page is left */
    }
    setHiddenState(next ? "just-now" : "no");
  };

  const engagementId = activeEngagement?.id ?? null;
  const isAdmin = canManageTeam(user?.role ?? null);
  const [extra, setExtra] = useState<Pick<SetupData, "materiality" | "team"> | null>(null);
  const [pickedId, setPickedId] = useState<string | null>(null);
  const show = hidden === "no";

  useEffect(() => {
    if (!show) return;
    let live = true;
    void Promise.allSettled([engagementId === null ? null : getMateriality(BASE_URL, authFetch, engagementId), isAdmin ? listTeamUsers(BASE_URL, authFetch) : null]).then(([m, t]) => {
      if (live) setExtra({ materiality: m.status === "fulfilled" ? m.value : undefined, team: settledValue(t) });
    });
    return () => {
      live = false;
    };
  }, [show, engagementId, isAdmin, authFetch]);

  if (hidden === "yes") return null;
  if (hidden === "just-now")
    return (
      <div role="status" className="card mb-4 flex items-center justify-between gap-3 py-1.5 pr-2 pl-4 text-[13px]">
        Set-up steps hidden.
        <button type="button" onClick={() => setHidden(false)} className={cn(quiet, "font-semibold")}>
          Undo
        </button>
      </div>
    );

  const checking = loading || extra === null || periodsLoading;
  const steps = setupSteps({
    isAdmin,
    engagement: activeEngagement,
    materiality: extra?.materiality,
    team: extra?.team ?? null,
    periods: periodsLoading || periodsError ? null : periods,
    activePeriod,
    readiness: lastIngestion ? datasetPillState(activePeriod, lastIngestion) : null,
    findings,
    requests,
  });
  const done = steps.filter((s) => s.done).length;

  if (!checking && done === steps.length)
    return (
      <section aria-label="Set-up complete" className="card mb-4 flex flex-wrap items-center gap-3 p-4">
        <p className="min-w-0 flex-1 basis-80 text-sm">
          <strong>Set-up complete.</strong> Work through the findings, run the reconciliations this client needs, then draft the statements and workpapers.
        </p>
        <Link to="/app/findings" className={primary}>
          Open findings <ArrowRight className="size-4" />
        </Link>
        <button type="button" onClick={() => setHidden(true)} className={quiet}>
          Hide this
        </button>
      </section>
    );

  const next = nextStep(steps);
  const current = steps.find((s) => s.id === pickedId) ?? next ?? steps.find((s) => s.done === null) ?? steps[0];
  const status = current.done ? "Done" : current.done === null ? "Could not be checked" : current.id === next?.id ? "Do this next" : "Later";

  return (
    <section aria-labelledby="setup-card" className="card mb-4">
      <header className="flex flex-wrap items-center gap-x-6 gap-y-2 border-b py-3.5 pr-3 pl-5">
        <div className="min-w-0 flex-1 basis-80">
          <h2 id="setup-card" className="text-[17px] font-bold">
            Set up your first audit
          </h2>
          <p className="text-[13px] text-muted-foreground">From an empty workspace to findings you can act on. Each step ticks itself when it is done.</p>
        </div>
        <span className="mono text-[13px] font-semibold">{checking ? "Checking…" : `${done} of ${steps.length} done`}</span>
        <span aria-hidden className="flex gap-1">
          {steps.map((s) => (
            <span key={s.id} className={cn("h-1.5 w-4 rounded-full", !checking && s.done ? "bg-success" : "bg-muted")} />
          ))}
        </span>
        <button type="button" onClick={() => setHidden(true)} className={quiet}>
          Hide this
        </button>
      </header>
      <div className="grid @3xl:grid-cols-2">
        <ol className="p-2">
          {steps.map((s, i) => {
            const isDone = !checking && s.done === true;
            const isNext = !checking && s.id === next?.id;
            const isCurrent = !checking && s.id === current.id;
            return (
              <li key={s.id}>
                <button
                  type="button"
                  onClick={() => setPickedId(s.id)}
                  aria-pressed={isCurrent}
                  className={cn("flex min-h-11 w-full items-center gap-3 rounded-md px-3 py-2 text-left text-sm", isCurrent ? "bg-teal/15" : "hover:bg-elevated", isDone && !isCurrent && "text-muted-foreground", isNext && "font-bold")}
                >
                  <span className={cn("mono grid size-6 shrink-0 place-items-center rounded-full text-[11px] font-semibold", isDone ? "bg-success/20" : isNext ? "bg-teal text-ink-900" : "bg-muted text-muted-foreground")}>
                    {isDone ? <Check className="size-3.5 text-success" aria-label="Done" /> : i + 1}
                  </span>
                  <span className="flex-1">{s.title}</span>
                  <span className="text-[12px] font-medium text-muted-foreground">{!checking && s.done === null ? "could not be checked" : s.fact}</span>
                </button>
              </li>
            );
          })}
        </ol>
        <div aria-live="polite" className="flex flex-col items-start gap-3 border-t px-7 py-6 @3xl:border-t-0 @3xl:border-l">
          {checking ? (
            <p className="text-sm text-muted-foreground">Checking what is already done…</p>
          ) : (
            <>
              <div className="text-[12px] font-semibold text-muted-foreground">
                Step {steps.indexOf(current) + 1} of {steps.length} · {status}
              </div>
              <h3 className="text-xl leading-snug font-bold">{current.title}</h3>
              <p className="max-w-[440px] text-sm">{current.why}</p>
              <p className="max-w-[440px] text-[13px] text-muted-foreground">{current.need}</p>
              {current.lock ? (
                <p className="mt-1 flex items-center gap-2 text-[13px] font-semibold">
                  <Lock className="size-3.5" /> {current.lock}
                </p>
              ) : (
                <Link to={current.to} className={cn(primary, "mt-1")}>
                  {current.button} <ArrowRight className="size-4" />
                </Link>
              )}
            </>
          )}
        </div>
      </div>
    </section>
  );
}
