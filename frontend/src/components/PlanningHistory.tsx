import { useEffect, useState } from "react";
import { getPlanningHistory, type AuthFetch } from "../audit-api";
import { Card } from "./ui/bits";
import { BASE_URL, requestErrorMessage } from "../utils";
import { historyLabel, isPlanningActivity, utcDate } from "../lib/live/planning";
import type { EngagementActivity } from "../types";

const SHOWN = 20;

/** Planning changes for the engagement, newest first; `version` changes whenever the page saves something. */
export function PlanningHistory({ authFetch, engagementId, version }: { authFetch: AuthFetch; engagementId: number; version: unknown }) {
  const [state, setState] = useState<{ engagementId: number; rows: EngagementActivity[]; error: string | null } | null>(null);
  const [showAll, setShowAll] = useState(false);

  useEffect(() => {
    let live = true;
    getPlanningHistory(BASE_URL, authFetch, engagementId)
      .then((rows) => live && setState({ engagementId, rows: rows.filter((r) => isPlanningActivity(r.action)).reverse(), error: null }))
      .catch((err: unknown) => live && setState({ engagementId, rows: [], error: requestErrorMessage(err) }));
    return () => {
      live = false;
    };
  }, [authFetch, engagementId, version]);

  const loaded = state?.engagementId === engagementId ? state : null;
  const rows = loaded?.rows ?? [];
  const shown = showAll ? rows : rows.slice(0, SHOWN);
  return (
    <Card title="History" action={rows.length > 0 ? <span className="text-[12px] text-muted-foreground">{rows.length} change{rows.length === 1 ? "" : "s"}</span> : undefined}>
      {!loaded ? (
        <div className="text-[12px] text-muted-foreground">Loading history…</div>
      ) : loaded.error ? (
        <div className="text-[12px] text-muted-foreground">Could not load history: {loaded.error}</div>
      ) : rows.length === 0 ? (
        <div className="text-[12px] text-muted-foreground">No planning changes recorded yet.</div>
      ) : (
        <ul className="space-y-2 text-[12px]">
          {shown.map((r) => (
            <li key={r.id} className="flex items-baseline justify-between gap-3">
              <span>
                {historyLabel(r.action)}
                <span className="text-muted-foreground"> · {r.actor_id === null ? "System" : `User #${r.actor_id}`}</span>
              </span>
              <time dateTime={r.created_at} className="mono shrink-0 text-[11px] text-muted-foreground">
                {utcDate(r.created_at).toLocaleString("en-IN", { day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" })}
              </time>
            </li>
          ))}
        </ul>
      )}
      {rows.length > SHOWN && (
        <button onClick={() => setShowAll((v) => !v)} className="mt-3 text-[12px] text-teal hover:underline">
          {showAll ? "Show fewer" : `Show all ${rows.length}`}
        </button>
      )}
    </Card>
  );
}
