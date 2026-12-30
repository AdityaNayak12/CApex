import { useEffect, useState } from "react";
import { createPortal } from "react-dom";
import { Loader2 } from "lucide-react";

const TICK_MS = 500; // also the wait before it shows, so a quick save does not flash a loading screen

/** Covers the page while `title` is set, so slow work never looks like a hang. The sidebar and top bar stay usable. */
export function LoadingScreen({ title }: { title: string | null }) {
  return title === null ? null : <Cover title={title} />;
}

function Cover({ title }: { title: string }) {
  const [elapsed, setElapsed] = useState(0);
  useEffect(() => {
    const started = Date.now();
    const timer = setInterval(() => setElapsed(Date.now() - started), TICK_MS);
    return () => clearInterval(timer);
  }, []);
  if (elapsed === 0) return null;
  return createPortal(
    <div className="absolute inset-x-0 bottom-0 top-14 z-30 grid place-items-center bg-background/70 p-6 animate-in fade-in">
      <div role="status" className="flex max-w-sm items-center gap-3 rounded-lg border bg-card px-5 py-4 shadow-lg">
        <Loader2 aria-hidden className="size-6 shrink-0 text-teal motion-safe:animate-spin" />
        <div className="min-w-0">
          <div className="break-words text-sm font-semibold">{title}</div>
          {/* The count moves even when animations are off. Hidden from screen readers, which would read out every second. */}
          <div aria-hidden className="mono text-[12px] text-muted-foreground">
            {Math.floor(elapsed / 1000)} s
          </div>
        </div>
      </div>
    </div>,
    document.getElementById("page-column") ?? document.body,
  );
}
