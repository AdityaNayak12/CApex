import { cn } from "@/lib/utils";
import { Check, ChevronRight, X } from "lucide-react";
import { useRef } from "react";
import { Link } from "wouter";

type Tone = "teal" | "critical" | "high" | "success" | "low" | "neutral" | "ink";

const toneCls: Record<Tone, string> = {
  teal: "bg-teal/15 text-teal border-teal/30",
  critical: "bg-critical/15 text-critical border-critical/30",
  high: "bg-high/15 text-high border-high/30",
  success: "bg-success/15 text-success border-success/30",
  low: "bg-low/15 text-low border-low/30",
  neutral: "bg-muted text-muted-foreground border-border",
  ink: "bg-foreground text-background border-foreground",
};

const stateTone: Record<string, Tone> = {
  // dataset
  INVALID: "critical",
  PARTIAL: "high",
  READY: "success",
  READY_WITH_WARNINGS: "high",
  VALIDATED: "success",
  SUPERSEDED: "low",
  // findings
  open: "critical",
  assigned: "teal",
  investigating: "high",
  client_query: "high",
  resolved: "success",
  accepted_risk: "low",
  false_positive: "low",
  // evidence
  requested: "high",
  uploaded: "teal",
  under_review: "teal",
  accepted: "success",
  rejected: "critical",
  resubmitted: "teal",
  not_applicable: "low",
  // recon
  not_started: "neutral",
  imported: "teal",
  matched: "success",
  exceptions: "high",
  reviewed: "teal",
  approved: "success",
  // workpapers
  draft: "neutral",
  prepared: "teal",
  manager_review: "high",
  partner_review: "high",
  issued: "success",
  locked: "ink",
  // misc
  pass: "success",
  warn: "high",
  fail: "critical",
  cleared: "success",
  Critical: "critical",
  High: "high",
  Medium: "teal",
  Low: "low",
};

export function Pill({ state, className, children }: { state: string; className?: string; children?: React.ReactNode }) {
  const tone = stateTone[state] ?? "neutral";
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1.5 rounded-full border px-2 py-[2px] text-[11px] font-semibold tracking-wide whitespace-nowrap",
        toneCls[tone],
        className,
      )}
    >
      {children ?? state.replace(/_/g, " ")}
    </span>
  );
}

export function SeverityDot({ s }: { s: string }) {
  const tone = stateTone[s] ?? "neutral";
  const bg: Record<Tone, string> = {
    teal: "bg-teal",
    critical: "bg-critical",
    high: "bg-high",
    success: "bg-success",
    low: "bg-low",
    neutral: "bg-muted-foreground",
    ink: "bg-foreground",
  };
  return <span className={cn("inline-block size-2 rounded-full", bg[tone])} />;
}

export function Chip({ children, className }: { children: React.ReactNode; className?: string }) {
  return (
    <span className={cn("mono inline-flex rounded-md border bg-elevated px-1.5 py-[1px] text-[11px] text-muted-foreground", className)}>
      {children}
    </span>
  );
}

export function Card({ className, children, title, action, pad = true }: { className?: string; children: React.ReactNode; title?: React.ReactNode; action?: React.ReactNode; pad?: boolean }) {
  return (
    <section className={cn("card rise", className)}>
      {(title || action) && (
        <header className="flex items-center justify-between gap-3 border-b px-4 py-3">
          <h3 className="text-[15px] font-semibold">{title}</h3>
          {action}
        </header>
      )}
      <div className={pad ? "p-4" : ""}>{children}</div>
    </section>
  );
}

export function Stat({ label, value, sub, tone }: { label: string; value: React.ReactNode; sub?: React.ReactNode; tone?: Tone }) {
  return (
    <div className="card rise p-4">
      <div className="caps">{label}</div>
      <div className={cn("mono mt-2 text-2xl font-semibold leading-none", tone === "critical" && "text-critical", tone === "high" && "text-high", tone === "success" && "text-success", tone === "teal" && "text-teal")}>{value}</div>
      {sub && <div className="mt-2 text-xs text-muted-foreground">{sub}</div>}
    </div>
  );
}

export function PageHeader({ eyebrow, title, desc, actions }: { eyebrow?: string; title: string; desc?: string; actions?: React.ReactNode }) {
  return (
    <div className="mb-5 flex flex-wrap items-end justify-between gap-4">
      <div>
        {eyebrow && <div className="caps mb-1">{eyebrow}</div>}
        <h1 className="text-[22px] font-bold leading-tight">{title}</h1>
        {desc && <p className="mt-1 max-w-2xl text-sm text-muted-foreground">{desc}</p>}
      </div>
      {actions && <div className="flex items-center gap-2">{actions}</div>}
    </div>
  );
}

const flowSteps = [
  { key: "import", label: "Accounting file", to: "/app/import" },
  { key: "parse", label: "Parse & validate", to: "/app/import" },
  { key: "canonical", label: "Imported records", to: "/app/dataset" },
  { key: "readiness", label: "Dataset readiness", to: "/app/dataset" },
  { key: "scrutiny", label: "Scrutiny rules", to: "/app/scrutiny" },
  { key: "findings", label: "Findings", to: "/app/findings" },
  { key: "evidence", label: "Evidence & review", to: "/app/evidence" },
  { key: "analytics", label: "Analytics & recons", to: "/app/analytics" },
  { key: "workpapers", label: "Workpapers", to: "/app/workpapers" },
  { key: "pack", label: "Audit pack", to: "/app/audit-pack" },
];

export function FlowRail({ active }: { active: string }) {
  const idx = flowSteps.findIndex((s) => s.key === active);
  return (
    <div className="mb-5 flex items-center gap-1 overflow-x-auto rounded-[10px] border bg-card px-3 py-2">
      {flowSteps.map((s, i) => {
        const done = i < idx;
        const cur = i === idx;
        return (
          <div key={s.key} className="flex items-center gap-1">
            <Link
              to={s.to}
              className={cn(
                "flex items-center gap-1.5 rounded-md px-2 py-1 text-[12px] whitespace-nowrap transition-colors hover:bg-elevated",
                cur ? "bg-teal/15 font-semibold text-teal" : done ? "text-foreground" : "text-muted-foreground",
              )}
            >
              <span
                className={cn(
                  "mono flex size-4 items-center justify-center rounded-full text-[9px]",
                  cur ? "bg-teal text-ink-900" : done ? "bg-success/20 text-success" : "bg-muted text-muted-foreground",
                )}
              >
                {done ? <Check className="size-2.5" /> : i + 1}
              </span>
              {s.label}
            </Link>
            {i < flowSteps.length - 1 && <ChevronRight className="size-3 shrink-0 text-muted-foreground/50" />}
          </div>
        );
      })}
    </div>
  );
}

export function Th({ children, right, className }: { children?: React.ReactNode; right?: boolean; className?: string }) {
  return <th className={cn("caps sticky top-0 bg-card px-3 py-2 text-left font-semibold", right && "text-right", className)}>{children}</th>;
}
export function Td({ children, right, mono, className }: { children?: React.ReactNode; right?: boolean; mono?: boolean; className?: string }) {
  return <td className={cn("px-3 py-2.5 align-middle text-[13px]", right && "text-right", mono && "mono", className)}>{children}</td>;
}

export function Avatar({ initials, size = 7, className }: { initials: string; size?: number; className?: string }) {
  return (
    <span
      className={cn("inline-flex shrink-0 items-center justify-center rounded-full bg-teal/20 font-semibold text-teal", className)}
      style={{ width: size * 4, height: size * 4, fontSize: size * 1.4 }}
    >
      {initials}
    </span>
  );
}

export function Progress({ value, tone = "teal", className }: { value: number; tone?: Tone; className?: string }) {
  const bg = tone === "success" ? "bg-success" : tone === "high" ? "bg-high" : tone === "critical" ? "bg-critical" : "bg-teal";
  return (
    <div className={cn("h-1.5 w-full overflow-hidden rounded-full bg-muted", className)}>
      <div className={cn("h-full rounded-full transition-all duration-500", bg)} style={{ width: `${Math.min(100, value)}%` }} />
    </div>
  );
}

export function StateFlow({ states, current, branches }: { states: string[]; current: string; branches?: string[] }) {
  return (
    <div className="flex flex-wrap items-center gap-1">
      {states.map((s, i) => (
        <div key={s} className="flex items-center gap-1">
          <Pill state={s} className={cn(s !== current && "opacity-50")} />
          {i < states.length - 1 && <span className="text-muted-foreground/60">→</span>}
        </div>
      ))}
      {branches && branches.length > 0 && (
        <>
          <span className="mx-1 text-muted-foreground/60">↘</span>
          {branches.map((b) => (
            <Pill key={b} state={b} className={cn(b !== current && "opacity-50")} />
          ))}
        </>
      )}
    </div>
  );
}

/** Amber status line, e.g. when a list was cut at the server's cap. Renders nothing for null. */
export function Notice({ text }: { text: string | null }) {
  if (!text) return null;
  return (
    <p role="status" className="mb-4 rounded-md border border-amber-600/60 bg-amber-500/10 px-3 py-2 text-[13px]">
      {text}
    </p>
  );
}

/** Short alert with an optional "Learn more" button (bottom right) that opens the full explanation in a dialog. */
export function Alert({ title, summary, tone = "high", detailsTitle, children, className }: { title: string; summary?: React.ReactNode; tone?: "high" | "critical"; detailsTitle?: string; children?: React.ReactNode; className?: string }) {
  const ref = useRef<HTMLDialogElement>(null);
  return (
    <div role={tone === "critical" ? "alert" : "status"} className={cn("rounded-md border p-3 text-[12px]", tone === "critical" ? "border-critical/40 bg-critical/5" : "border-high/40 bg-high/5", className)}>
      <div className="font-medium">{title}</div>
      {summary && <div className="text-muted-foreground">{summary}</div>}
      {children && (
        <>
          <div className="mt-2 flex justify-end">
            <button type="button" onClick={() => ref.current?.showModal()} className="text-[12px] font-medium text-teal hover:underline">
              Learn more
            </button>
          </div>
          <dialog ref={ref} onClick={(e) => e.target === ref.current && ref.current.close()} className="m-auto w-[min(480px,92vw)] rounded-lg border bg-card p-0 text-foreground backdrop:bg-black/50">
            <div className="flex items-start justify-between gap-3 border-b px-4 py-3">
              <h2 className="text-[14px] font-semibold">{detailsTitle ?? title}</h2>
              <button type="button" aria-label="Close" onClick={() => ref.current?.close()} className="text-muted-foreground hover:text-foreground">
                <X className="size-4" />
              </button>
            </div>
            <div className="max-h-[60vh] overflow-auto px-4 py-3 text-[13px]">{children}</div>
          </dialog>
        </>
      )}
    </div>
  );
}

export function Empty({ text }: { text: string }) {
  return <div className="rounded-md border border-dashed p-6 text-center text-sm text-muted-foreground">{text}</div>;
}

export function SegTabs<T extends string>({ tabs, cur, set }: { tabs: { key: T; label: string; count?: number }[]; cur: T; set: (t: T) => void }) {
  return (
    <div className="inline-flex rounded-md border bg-card p-0.5 text-[12px]">
      {tabs.map((t) => (
        <button key={t.key} onClick={() => set(t.key)} className={cn("flex items-center gap-1.5 rounded px-3 py-1.5", cur === t.key ? "bg-teal/15 font-semibold text-teal" : "text-muted-foreground hover:text-foreground")}>
          {t.label}
          {t.count !== undefined && <span className="mono rounded-full bg-elevated px-1.5 text-[10px]">{t.count}</span>}
        </button>
      ))}
    </div>
  );
}
