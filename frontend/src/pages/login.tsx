import { Link, useLocation } from "wouter";
import { useState } from "react";
import { useTheme } from "../components/theme";
import { ArrowRight, Lock, Moon, Sun } from "lucide-react";

export default function LoginPage() {
  const [, nav] = useLocation();
  const { theme, toggle } = useTheme();
  const [loading, setLoading] = useState(false);
  const go = () => {
    setLoading(true);
    setTimeout(() => nav("/app"), 700);
  };
  return (
    <div className="grid min-h-screen lg:grid-cols-[1.1fr_1fr]">
      <div className="relative hidden flex-col justify-between overflow-hidden bg-ink-900 p-10 text-mist lg:flex">
        <div className="grid-bg absolute inset-0 opacity-40" />
        <div className="absolute -right-32 -top-32 size-[520px] rounded-full bg-teal/20 blur-3xl" />
        <div className="relative flex items-center gap-3">
          <img src="/images/logo-light.png" alt="CAPEX" className="size-9" />
          <div>
            <div className="text-lg font-extrabold tracking-tight">CAPEX</div>
            <div className="caps text-mist/60">CA at apex</div>
          </div>
        </div>
        <div className="relative max-w-lg">
          <h1 className="text-4xl font-extrabold leading-[1.1] tracking-tight">
            The audit does itself.
            <br />
            <span className="text-teal">The CA still decides.</span>
          </h1>
          <p className="mt-5 text-[15px] leading-relaxed text-mist/70">
            Deterministic ledger scrutiny, evidence-linked workpapers, reconciliations and partner-controlled audit packs. From Tally file to signed pack, in one
            organisation-scoped workspace.
          </p>
          <div className="mt-8 grid grid-cols-3 gap-3">
            {[
              ["100%", "of transactions tested"],
              ["0", "LLM decisions in audit rules"],
              ["SHA-256", "on every file and pack"],
            ].map(([v, l]) => (
              <div key={l} className="rounded-lg border border-mist/10 bg-ink-700/60 p-3">
                <div className="mono text-xl font-semibold text-teal">{v}</div>
                <div className="mt-1 text-[11px] text-mist/60">{l}</div>
              </div>
            ))}
          </div>
        </div>
        <div className="relative flex items-center justify-between text-[11px] text-mist/50">
          <span>© 2026 CAPEX · Prototype build</span>
          <span className="mono">v0.9.0 · rules-core 2.4.1</span>
        </div>
      </div>

      <div className="flex flex-col items-center justify-center p-8">
        <div className="mb-6 flex w-full max-w-sm items-center justify-between lg:hidden">
          <img src={theme === "dark" ? "/images/logo-light.png" : "/images/logo-dark.png"} alt="" className="size-8" />
        </div>
        <div className="card rise w-full max-w-sm p-7">
          <div className="caps mb-1">Sign in</div>
          <h2 className="text-xl font-bold">Welcome back</h2>
          <p className="mt-1 text-sm text-muted-foreground">Access is organisation-scoped. You will only see your firm's entities.</p>

          <button onClick={go} className="mt-6 flex w-full items-center justify-center gap-2 rounded-md border bg-card px-4 py-2.5 text-sm font-medium hover:bg-elevated">
            <svg className="size-4" viewBox="0 0 24 24">
              <path fill="#EA4335" d="M12 10.2v3.9h5.5c-.2 1.3-1.6 3.8-5.5 3.8-3.3 0-6-2.7-6-6.1s2.7-6.1 6-6.1c1.9 0 3.1.8 3.8 1.5l2.6-2.5C16.8 3.1 14.6 2 12 2 6.5 2 2 6.5 2 12s4.5 10 10 10c5.8 0 9.6-4.1 9.6-9.8 0-.7-.1-1.2-.2-1.7H12z" />
            </svg>
            Continue with Google
          </button>
          <div className="my-5 flex items-center gap-3 text-[11px] text-muted-foreground">
            <div className="h-px flex-1 bg-border" /> or with email <div className="h-px flex-1 bg-border" />
          </div>
          <label className="caps">Work email</label>
          <input defaultValue="priya@mkassociates.in" className="mt-1 w-full rounded-md border bg-background px-3 py-2 text-sm outline-none focus:ring-2 focus:ring-teal/50" />
          <label className="caps mt-4 block">Password</label>
          <input type="password" defaultValue="••••••••••" className="mt-1 w-full rounded-md border bg-background px-3 py-2 text-sm outline-none focus:ring-2 focus:ring-teal/50" />
          <button
            onClick={go}
            disabled={loading}
            className="mt-5 flex w-full items-center justify-center gap-2 rounded-md bg-teal px-4 py-2.5 text-sm font-semibold text-ink-900 hover:bg-teal/90 disabled:opacity-60"
          >
            {loading ? "Signing in…" : "Sign in"} {!loading && <ArrowRight className="size-4" />}
          </button>
          <div className="mt-4 flex items-center justify-between text-[12px]">
            <span className="flex items-center gap-1 text-muted-foreground">
              <Lock className="size-3" /> JWT · bcrypt · org isolation
            </span>
            <Link to="/setup" className="text-teal hover:underline">
              New firm? Set up
            </Link>
          </div>
        </div>
        <button onClick={toggle} className="mt-6 flex items-center gap-2 rounded-md border px-3 py-1.5 text-[12px] text-muted-foreground hover:bg-elevated">
          {theme === "dark" ? <Sun className="size-3.5" /> : <Moon className="size-3.5" />} Switch to {theme === "dark" ? "light" : "dark"} theme
        </button>
        <Link to="/flow" className="mt-3 text-[12px] text-muted-foreground hover:text-teal">
          View the end-to-end product flow map →
        </Link>
      </div>
    </div>
  );
}
