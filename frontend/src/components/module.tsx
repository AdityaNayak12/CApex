import { useEffect, useState } from "react";
import { Link } from "wouter";
import { cn } from "@/lib/utils";
import { Shell } from "./shell";
import { Card, Pill, Progress, Th, Td } from "./ui/bits";
import { useRole, type Action } from "./role";
import { useToast } from "./toast";
import { AlertTriangle, ArrowLeft, ArrowRight, Check, CheckCircle2, ChevronRight, Download, FileSpreadsheet, FileUp, Lock, Play, ShieldAlert, X } from "lucide-react";

/* ------------------------------------------------------------------ */
/* Module shell: header + numbered step tabs + export                  */
/* ------------------------------------------------------------------ */

export type ModuleNav = { step: number; go: (i: number) => void; next: () => void; back: () => void };

export function ModuleShell({
  code,
  title,
  desc,
  steps,
  requires,
  exportName,
  children,
  initialStep = 0,
  headerRight,
}: {
  code: string;
  title: string;
  desc: string;
  steps: string[];
  requires?: Action;
  exportName?: string;
  children: (nav: ModuleNav) => React.ReactNode;
  initialStep?: number;
  headerRight?: React.ReactNode;
}) {
  const [step, setStep] = useState(initialStep);
  const { can, record, role } = useRole();
  const nav: ModuleNav = {
    step,
    go: (i) => setStep(Math.max(0, Math.min(steps.length - 1, i))),
    next: () => setStep((s) => Math.min(steps.length - 1, s + 1)),
    back: () => setStep((s) => Math.max(0, s - 1)),
  };

  useEffect(() => {
    record("viewed", `${code} · ${title} · ${steps[step]}${can("unmask_pan") ? "" : " (masked)"}`);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [step]);

  const blocked = requires && !can(requires);

  return (
    <Shell>
      <div className="mx-auto max-w-[1180px]">
        <div className="mb-4 flex flex-wrap items-end justify-between gap-3">
          <div>
            <div className="caps mb-1 flex items-center gap-2">
              <Link to="/app/modules" className="hover:text-teal">
                Compliance modules
              </Link>
              <ChevronRight className="size-3" />
              <span className="mono">{code}</span>
            </div>
            <h1 className="text-[22px] font-bold leading-tight">{title}</h1>
            <p className="mt-1 max-w-2xl text-sm text-muted-foreground">{desc}</p>
          </div>
          <div className="flex items-center gap-2">
            {headerRight}
            {exportName && <ExportButton name={exportName} />}
          </div>
        </div>

        {blocked ? (
          <Restricted action={requires!} role={role} />
        ) : (
          <>
            <StepTabs steps={steps} step={step} go={nav.go} />
            <div key={step} className="rise mt-4">
              {children(nav)}
            </div>
            <div className="mt-5 flex items-center justify-between">
              <button onClick={nav.back} disabled={step === 0} className="flex items-center gap-1.5 rounded-md border px-3 py-2 text-[13px] hover:bg-elevated disabled:opacity-40">
                <ArrowLeft className="size-3.5" /> {step > 0 ? steps[step - 1] : "Back"}
              </button>
              {step < steps.length - 1 ? (
                <button onClick={nav.next} className="flex items-center gap-1.5 rounded-md bg-teal px-3 py-2 text-[13px] font-semibold text-ink-900 hover:bg-teal/90">
                  {steps[step + 1]} <ArrowRight className="size-3.5" />
                </button>
              ) : (
                <Link to="/app/modules" className="flex items-center gap-1.5 rounded-md border px-3 py-2 text-[13px] hover:bg-elevated">
                  All modules <ArrowRight className="size-3.5" />
                </Link>
              )}
            </div>
          </>
        )}
      </div>
    </Shell>
  );
}

export function StepTabs({ steps, step, go }: { steps: string[]; step: number; go: (i: number) => void }) {
  return (
    <div className="flex items-center gap-1 overflow-x-auto rounded-[10px] border bg-card p-1.5">
      {steps.map((s, i) => {
        const cur = i === step;
        const done = i < step;
        return (
          <button
            key={s}
            onClick={() => go(i)}
            className={cn(
              "flex flex-1 items-center justify-center gap-2 rounded-md px-3 py-2 text-[13px] whitespace-nowrap transition-colors",
              cur ? "bg-teal/15 font-semibold text-teal" : "text-muted-foreground hover:bg-elevated hover:text-foreground",
            )}
          >
            <span className={cn("mono flex size-5 items-center justify-center rounded-full text-[10px]", cur ? "bg-teal text-ink-900" : done ? "bg-success/20 text-success" : "bg-muted")}>
              {done ? <Check className="size-3" /> : i + 1}
            </span>
            {s}
          </button>
        );
      })}
    </div>
  );
}

export function Restricted({ action, role }: { action: Action; role: string }) {
  return (
    <div className="card mt-6 flex flex-col items-center gap-3 p-10 text-center">
      <span className="flex size-12 items-center justify-center rounded-full bg-critical/15 text-critical">
        <Lock className="size-5" />
      </span>
      <div className="text-[16px] font-semibold">Restricted for your role ({role})</div>
      <p className="max-w-md text-sm text-muted-foreground">
        This module needs the permission <span className="mono">{action}</span>. Ask the engagement partner to grant access, or switch role from the top bar in this demo.
        Your attempt has been recorded in the audit log.
      </p>
      <Link to="/app/confidentiality" className="text-[13px] text-teal hover:underline">
        See roles & permissions →
      </Link>
    </div>
  );
}

export function ExportButton({ name, label = "Export to Excel", small }: { name: string; label?: string; small?: boolean }) {
  const { can, record } = useRole();
  const { toast } = useToast();
  const allowed = can("export");
  return (
    <button
      onClick={() => {
        if (!allowed) {
          toast("Export not permitted", "Article/Staff role cannot download client data. Ask a Manager or Partner.", "info");
          record("exported", `${name} · blocked (role lacks export)`);
          return;
        }
        record("exported", name);
        toast("Export ready", `${name} generated with your role's masking applied. Download logged in the audit trail.`);
      }}
      className={cn(
        "flex items-center gap-1.5 rounded-md border text-[13px] hover:bg-elevated",
        small ? "px-2 py-1 text-[12px]" : "px-3 py-2",
        !allowed && "opacity-60",
      )}
      title={allowed ? `Download ${name}` : "Your role cannot export"}
    >
      {allowed ? <FileSpreadsheet className="size-3.5 text-success" /> : <Lock className="size-3.5" />} {label}
    </button>
  );
}

/* ------------------------------------------------------------------ */
/* Input step: list of required files + sample data + run             */
/* ------------------------------------------------------------------ */

export type InputSpec = { key: string; label: string; desc: string; formats: string; sample: string; rows?: number; optional?: boolean };

export function UploadStep({ inputs, onRun, runLabel = "Run checks", note, extra }: { inputs: InputSpec[]; onRun: () => void; runLabel?: string; note?: string; extra?: React.ReactNode }) {
  const [loaded, setLoaded] = useState<Record<string, "none" | "loading" | "done">>(() => Object.fromEntries(inputs.map((i) => [i.key, "none"])));
  const [running, setRunning] = useState(false);
  const [pct, setPct] = useState(0);
  const { toast } = useToast();

  const load = (k: string, mode: "sample" | "upload") => {
    setLoaded((s) => ({ ...s, [k]: "loading" }));
    setTimeout(() => {
      setLoaded((s) => ({ ...s, [k]: "done" }));
      if (mode === "upload") toast("File received", "Parsed and hashed (SHA-256). Stored encrypted in this client's data room.");
    }, 700);
  };
  const loadAll = () => inputs.forEach((i) => loaded[i.key] !== "done" && load(i.key, "sample"));
  const ready = inputs.filter((i) => !i.optional).every((i) => loaded[i.key] === "done");

  const run = () => {
    setRunning(true);
    setPct(0);
    let p = 0;
    const t = setInterval(() => {
      p += 18;
      setPct(Math.min(100, p));
      if (p >= 100) {
        clearInterval(t);
        setTimeout(onRun, 250);
      }
    }, 140);
  };

  return (
    <div className="grid gap-4 lg:grid-cols-[1fr_300px]">
      <Card title="Inputs" action={<button onClick={loadAll} className="text-[12px] text-teal hover:underline">Use all sample files</button>} pad={false}>
        <ul>
          {inputs.map((i) => {
            const st = loaded[i.key];
            return (
              <li key={i.key} className="flex items-center gap-4 border-b px-4 py-3.5 last:border-0">
                <span className={cn("flex size-9 shrink-0 items-center justify-center rounded-md", st === "done" ? "bg-success/15 text-success" : "bg-elevated text-muted-foreground")}>
                  {st === "done" ? <CheckCircle2 className="size-4" /> : <FileUp className="size-4" />}
                </span>
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-2 text-[13px] font-semibold">
                    {i.label}
                    {i.optional && <span className="caps text-[9px]">optional</span>}
                  </div>
                  <div className="text-[12px] text-muted-foreground">{i.desc}</div>
                  <div className="mono mt-0.5 text-[11px] text-muted-foreground/80">{st === "done" ? `${i.sample}${i.rows ? ` · ${i.rows.toLocaleString("en-IN")} rows` : ""}` : i.formats}</div>
                </div>
                {st === "loading" ? (
                  <span className="text-[12px] text-muted-foreground">Parsing…</span>
                ) : st === "done" ? (
                  <button onClick={() => setLoaded((s) => ({ ...s, [i.key]: "none" }))} className="text-[12px] text-muted-foreground hover:text-foreground">
                    Replace
                  </button>
                ) : (
                  <div className="flex gap-1.5">
                    <button onClick={() => load(i.key, "upload")} className="rounded-md border px-2.5 py-1 text-[12px] hover:bg-elevated">
                      Upload
                    </button>
                    <button onClick={() => load(i.key, "sample")} className="rounded-md bg-teal/15 px-2.5 py-1 text-[12px] font-semibold text-teal hover:bg-teal/25">
                      Sample
                    </button>
                  </div>
                )}
              </li>
            );
          })}
        </ul>
        {extra && <div className="border-t p-4">{extra}</div>}
      </Card>

      <div className="space-y-4">
        <Card>
          <div className="caps mb-2">Run</div>
          {running ? (
            <>
              <Progress value={pct} />
              <div className="mt-2 text-[12px] text-muted-foreground">{pct < 40 ? "Normalising columns…" : pct < 80 ? "Applying deterministic rules…" : "Building exceptions…"}</div>
            </>
          ) : (
            <>
              <button onClick={run} disabled={!ready} className="flex w-full items-center justify-center gap-2 rounded-md bg-teal px-3 py-2.5 text-[13px] font-semibold text-ink-900 hover:bg-teal/90 disabled:opacity-40">
                <Play className="size-3.5" /> {runLabel}
              </button>
              <p className="mt-2 text-[12px] text-muted-foreground">{ready ? "All required inputs loaded." : "Load the required inputs to enable the run."}</p>
            </>
          )}
        </Card>
        <div className="rounded-md border border-dashed p-3 text-[12px] text-muted-foreground">
          <div className="mb-1 flex items-center gap-1.5 font-semibold text-foreground">
            <ShieldAlert className="size-3.5 text-teal" /> How this runs
          </div>
          {note ?? "Rules are deterministic thresholds and mappings from the Act and CBDT/CBIC notifications. No LLM decides anything. Every row links back to its source line."}
        </div>
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Data table + drawer + flags                                        */
/* ------------------------------------------------------------------ */

export type Col<T> = { key: string; label: string; right?: boolean; mono?: boolean; render?: (row: T) => React.ReactNode; className?: string };

export function DataTable<T extends { id?: string }>({
  cols,
  rows,
  onRow,
  limit = 10,
  empty = "Nothing to show.",
  selectedId,
}: {
  cols: Col<T>[];
  rows: T[];
  onRow?: (r: T) => void;
  limit?: number;
  empty?: string;
  selectedId?: string;
}) {
  const [all, setAll] = useState(false);
  const shown = all ? rows : rows.slice(0, limit);
  return (
    <div>
      <div className="overflow-x-auto">
        <table className="w-full">
          <thead>
            <tr className="border-b">
              {cols.map((c) => (
                <Th key={c.key} right={c.right} className={c.className}>
                  {c.label}
                </Th>
              ))}
            </tr>
          </thead>
          <tbody>
            {shown.map((r, i) => (
              <tr
                key={r.id ?? i}
                onClick={onRow ? () => onRow(r) : undefined}
                className={cn("border-b last:border-0", onRow && "cursor-pointer hover:bg-elevated/60", selectedId && r.id === selectedId && "bg-teal/5")}
              >
                {cols.map((c) => (
                  <Td key={c.key} right={c.right} mono={c.mono} className={c.className}>
                    {c.render ? c.render(r) : String((r as Record<string, unknown>)[c.key] ?? "")}
                  </Td>
                ))}
              </tr>
            ))}
            {shown.length === 0 && (
              <tr>
                <td colSpan={cols.length} className="p-6 text-center text-sm text-muted-foreground">
                  {empty}
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
      {rows.length > limit && (
        <div className="flex items-center justify-between border-t px-4 py-2 text-[12px] text-muted-foreground">
          <span>
            Showing {shown.length} of {rows.length}
          </span>
          <button onClick={() => setAll((a) => !a)} className="text-teal hover:underline">
            {all ? "Show fewer" : `Show all ${rows.length}`}
          </button>
        </div>
      )}
    </div>
  );
}

export function Flag({ f }: { f: string }) {
  const ok = /^(ok|matched|verified|filed|active|within|booked|paid on time|no action)/i.test(f);
  const warn = /(short|late|mismatch|pending|unmapped|missing|missed|not booked|not accrued|not claimed|below|partial|query|suspended|review|≠)/i.test(f);
  const crit = /(not deducted|no pan|unpaid|not in|cancelled|discrepancy|blocked|disallow|unregistered|risk|excess|wrong)/i.test(f);
  const tone = ok ? "resolved" : crit ? "open" : warn ? "investigating" : "draft";
  return <Pill state={tone}>{f}</Pill>;
}

export function YN({ v }: { v: boolean }) {
  return v ? <span className="inline-flex items-center gap-1 text-success"><Check className="size-3.5" /> Y</span> : <span className="inline-flex items-center gap-1 text-critical"><X className="size-3.5" /> N</span>;
}

export function Drawer({ open, onClose, title, sub, children }: { open: boolean; onClose: () => void; title: React.ReactNode; sub?: React.ReactNode; children: React.ReactNode }) {
  if (!open) return null;
  return (
    <div className="fixed inset-0 z-50 flex justify-end">
      <div className="flex-1 bg-ink-900/40 backdrop-blur-[1px]" onClick={onClose} />
      <aside className="flex h-full w-[460px] max-w-full flex-col border-l bg-card shadow-2xl">
        <header className="flex items-start justify-between gap-3 border-b px-5 py-4">
          <div>
            <div className="text-[15px] font-semibold">{title}</div>
            {sub && <div className="mt-0.5 text-[12px] text-muted-foreground">{sub}</div>}
          </div>
          <button onClick={onClose} className="rounded-md p-1 hover:bg-elevated" aria-label="Close">
            <X className="size-4" />
          </button>
        </header>
        <div className="flex-1 overflow-y-auto p-5">{children}</div>
      </aside>
    </div>
  );
}

export function KV({ rows }: { rows: [string, React.ReactNode][] }) {
  return (
    <dl className="grid grid-cols-[130px_1fr] gap-x-3 gap-y-2 text-[13px]">
      {rows.map(([k, v]) => (
        <div key={k} className="contents">
          <dt className="text-muted-foreground">{k}</dt>
          <dd className="min-w-0 break-words">{v}</dd>
        </div>
      ))}
    </dl>
  );
}

export function Money({ n, tone }: { n: number; tone?: "critical" | "success" | "high" }) {
  const s = new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 0 }).format(n);
  return <span className={cn("mono", tone === "critical" && "text-critical", tone === "success" && "text-success", tone === "high" && "text-high")}>{s}</span>;
}

export function SummaryStat({ label, value, sub, tone }: { label: string; value: React.ReactNode; sub?: React.ReactNode; tone?: "critical" | "high" | "success" | "teal" }) {
  return (
    <div className="card p-4">
      <div className="caps">{label}</div>
      <div className={cn("mono mt-2 text-[22px] font-semibold leading-none", tone === "critical" && "text-critical", tone === "high" && "text-high", tone === "success" && "text-success", tone === "teal" && "text-teal")}>{value}</div>
      {sub && <div className="mt-2 text-[12px] text-muted-foreground">{sub}</div>}
    </div>
  );
}

export function Callout({ tone = "high", title, children }: { tone?: "high" | "critical" | "teal" | "success"; title: string; children: React.ReactNode }) {
  const cls = { high: "border-high/40 bg-high/10", critical: "border-critical/40 bg-critical/10", teal: "border-teal/40 bg-teal/10", success: "border-success/40 bg-success/10" }[tone];
  const ic = { high: "text-high", critical: "text-critical", teal: "text-teal", success: "text-success" }[tone];
  return (
    <div className={cn("rounded-md border p-3.5 text-[13px]", cls)}>
      <div className={cn("mb-1 flex items-center gap-1.5 font-semibold", ic)}>
        <AlertTriangle className="size-3.5" /> {title}
      </div>
      <div className="text-foreground/90">{children}</div>
    </div>
  );
}

export function Toggle({ on, set, label }: { on: boolean; set: (v: boolean) => void; label: string }) {
  return (
    <label className="flex cursor-pointer items-center gap-2 text-[12px] text-muted-foreground">
      <span onClick={() => set(!on)} className={cn("relative h-4 w-7 rounded-full transition-colors", on ? "bg-teal" : "bg-muted")}>
        <span className={cn("absolute top-0.5 size-3 rounded-full bg-white transition-all", on ? "left-3.5" : "left-0.5")} />
      </span>
      {label}
    </label>
  );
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

/* ------------------------------------------------------------------ */
/* Consent modal for external fetch                                    */
/* ------------------------------------------------------------------ */

export function ConsentModal({ open, onClose, onConsent, portal, payload }: { open: boolean; onClose: () => void; onConsent: () => void; portal: string; payload: string[] }) {
  const [tick, setTick] = useState(false);
  const { record } = useRole();
  if (!open) return null;
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-ink-900/50 p-4">
      <div className="card w-[520px] max-w-full p-6 shadow-2xl">
        <div className="flex items-center gap-2 text-[16px] font-semibold">
          <ShieldAlert className="size-5 text-high" /> Consent to send client data outside CAPEX
        </div>
        <p className="mt-2 text-[13px] text-muted-foreground">
          You are about to call <span className="font-semibold text-foreground">{portal}</span>. Nothing leaves this workspace unless you confirm. The request is logged with your name, role and time.
        </p>
        <div className="mt-3 rounded-md border bg-elevated p-3 text-[12px]">
          <div className="caps mb-1">Data that will be sent</div>
          <ul className="mono space-y-0.5">
            {payload.map((p) => (
              <li key={p}>• {p}</li>
            ))}
          </ul>
        </div>
        <label className="mt-4 flex items-start gap-2 text-[13px]">
          <input type="checkbox" checked={tick} onChange={(e) => setTick(e.target.checked)} className="mt-0.5 accent-teal" />
          I have the client's written authorisation to fetch this data and I understand it will be stored encrypted in the client's data room.
        </label>
        <div className="mt-5 flex justify-end gap-2">
          <button onClick={onClose} className="rounded-md border px-3 py-2 text-[13px] hover:bg-elevated">
            Cancel
          </button>
          <button
            disabled={!tick}
            onClick={() => {
              record("consent", `${portal} · consent given for ${payload.length} field(s)`);
              onConsent();
            }}
            className="flex items-center gap-1.5 rounded-md bg-teal px-3 py-2 text-[13px] font-semibold text-ink-900 hover:bg-teal/90 disabled:opacity-40"
          >
            <Download className="size-3.5" /> Consent & fetch
          </button>
        </div>
      </div>
    </div>
  );
}
