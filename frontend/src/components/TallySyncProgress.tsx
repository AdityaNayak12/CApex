import { useEffect, useRef, useState } from "react";
import { AlertTriangle, CheckCircle2, Loader2 } from "lucide-react";
import { useSession } from "./session";
import { Progress } from "./ui/bits";
import { formatServerTimestamp, getTallySync, parseServerTimestamp } from "../audit-api";
import { syncJustEnded } from "../lib/live/connector";
import { fiscalYearLabel } from "../lib/live/session";
import type { TallySync } from "../types";
import { BASE_URL } from "../utils";
import { cn } from "@/lib/utils";

const RUNNING_POLL_MS = 2000;
const IDLE_POLL_MS = 10_000; // notices a sync started while this page was already open
const SUCCESS_SHOWN_MS = 24 * 60 * 60_000; // after that the import is only a row under Imported files

// Percent at which each step is finished: the connector reports up to 75, the import job the rest.
const steps: [string, number][] = [
  ["Read from Tally", 50],
  ["Upload", 75],
  ["Check and import", 100],
];

/** The latest connector sync of a client: a loading bar while it runs, its error if it fails. */
export default function TallySyncProgress({ entityId, onEnded }: { entityId: number; onEnded: (sync: TallySync) => void }) {
  const { authFetch } = useSession();
  const [sync, setSync] = useState<TallySync | null>(null);
  const [offline, setOffline] = useState(false);
  const onEndedRef = useRef(onEnded);
  onEndedRef.current = onEnded;

  useEffect(() => {
    let stopped = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let last: TallySync | null | undefined;
    const poll = async () => {
      try {
        const next = await getTallySync(BASE_URL, authFetch, entityId);
        if (stopped) return;
        setSync(next);
        setOffline(false);
        if (next && syncJustEnded(last, next)) onEndedRef.current(next);
        last = next;
      } catch {
        if (stopped) return;
        setOffline(true); // keep what is shown; the next look corrects it
      }
      timer = setTimeout(poll, last?.status === "running" ? RUNNING_POLL_MS : IDLE_POLL_MS);
    };
    setSync(null);
    setOffline(false);
    void poll();
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, [authFetch, entityId]);

  if (!sync) return null;
  const year = fiscalYearLabel(sync.period_start, sync.period_end);

  if (sync.status === "failed") {
    return (
      <div role="alert" className="space-y-1 rounded-md border border-critical/30 bg-critical/10 p-3 text-[12px]">
        <div className="flex items-center gap-2 text-[13px] font-semibold text-critical">
          <AlertTriangle className="size-4 shrink-0" /> Tally import failed · {year}
        </div>
        <p className="break-words">{sync.message}</p>
        <p className="text-muted-foreground">{formatServerTimestamp(sync.updated_at)} · Once it is fixed, press Sync in the connector again.</p>
      </div>
    );
  }

  if (sync.status === "succeeded") {
    if (Date.now() - parseServerTimestamp(sync.updated_at).getTime() > SUCCESS_SHOWN_MS) return null;
    return (
      <div className="flex items-start gap-2 rounded-md border border-success/30 bg-success/10 p-3 text-[12px]">
        <CheckCircle2 className="mt-0.5 size-4 shrink-0 text-success" />
        <span>
          <span className="font-semibold">Tally import finished · {year}.</span> {sync.message}{" "}
          <span className="text-muted-foreground">{formatServerTimestamp(sync.updated_at)}</span>
        </span>
      </div>
    );
  }

  return (
    <div className="rounded-lg border p-4">
      <div className="flex items-center gap-3">
        <Loader2 className="size-5 shrink-0 text-teal motion-safe:animate-spin" />
        <div className="min-w-0 flex-1">
          <div className="text-[13px] font-semibold">Importing from Tally · {year}</div>
          <div role="status" className="break-words text-[12px] text-muted-foreground">{offline ? "Connection lost. Trying again…" : sync.message}</div>
        </div>
        <span className="mono text-[12px] text-muted-foreground">{sync.percent}%</span>
      </div>
      <div role="progressbar" aria-label="Tally import" aria-valuemin={0} aria-valuemax={100} aria-valuenow={sync.percent}>
        <Progress value={sync.percent} className="mt-3 motion-safe:animate-pulse" />
      </div>
      <ol className="mt-3 grid grid-cols-3 gap-2 text-[11px]">
        {steps.map(([label, doneAt]) => (
          <li key={label} className={cn("flex items-center gap-1.5 rounded-md border px-2 py-1.5", sync.percent >= doneAt ? "border-success/40 text-success" : "text-muted-foreground")}>
            {sync.percent >= doneAt ? <CheckCircle2 className="size-3.5 shrink-0" /> : <span className="size-3.5 shrink-0 rounded-full border" />} {label}
          </li>
        ))}
      </ol>
      <p className="mt-3 text-[11px] text-muted-foreground">
        {sync.percent < 75
          ? "A large company can take several minutes. Keep Tally and the connector open."
          : "Everything has left Tally. You can keep working; the import finishes on its own."}
      </p>
    </div>
  );
}
