import { useEffect, useRef, useState } from "react";
import { Link, useLocation } from "wouter";
import { cn } from "@/lib/utils";
import { useTheme } from "./theme";
import { useSession } from "./session";
import { displayNameFromEmail, engagementCode, fiscalYearLabel, initialsFromUser } from "../lib/live/session";
import { Avatar, Pill } from "./ui/bits";
import { datasetPillState } from "../lib/live/dataset";
import {
  Bell,
  Building2,
  ChevronDown,
  ClipboardList,
  Database,
  FileCheck2,
  FileStack,
  FolderOpen,
  GitCompareArrows,
  Landmark,
  Scale,
  LayoutDashboard,
  ListChecks,
  LineChart,
  LogOut,
  Moon,
  Package,
  ScanSearch,
  Search,
  Settings,
  ShieldCheck,
  Sun,
  Upload,
  UserRound,
  Workflow,
} from "lucide-react";

const groups = [
  {
    label: "Engagement",
    items: [
      { to: "/app", icon: LayoutDashboard, label: "Overview" },
      { to: "/app/planning", icon: ClipboardList, label: "Planning" },
      { to: "/app/import", icon: Upload, label: "Import data" },
      { to: "/app/dataset", icon: Database, label: "Dataset readiness" },
    ],
  },
  {
    label: "Audit workspaces",
    items: [
      { to: "/app/scrutiny", icon: ScanSearch, label: "Pre-audit scrutiny" },
      { to: "/app/analytics", icon: LineChart, label: "Analytics" },
      { to: "/app/evidence", icon: FolderOpen, label: "Evidence room" },
      { to: "/app/reconciliations", icon: GitCompareArrows, label: "Reconciliations" },
      { to: "/app/tds", icon: Landmark, label: "TDS reconciliation" },
      { to: "/app/financials", icon: Scale, label: "Financial statements" },
      { to: "/app/workpapers", icon: FileStack, label: "Workpapers" },
      { to: "/app/review", icon: ShieldCheck, label: "Review & controls" },
      { to: "/app/controls", icon: ListChecks, label: "Internal controls" },
      { to: "/app/audit-pack", icon: Package, label: "Final audit pack" },
    ],
  },
  {
    label: "Organisation",
    items: [
      { to: "/setup", icon: Building2, label: "Org & entities" },
      { to: "/flow", icon: Workflow, label: "Product flow map" },
      { to: "/app/settings", icon: Settings, label: "Settings" },
    ],
  },
];

const roleLabel = (role?: string) => (role ? role.charAt(0).toUpperCase() + role.slice(1) : "—");

// Display-only: the signed-in user's backend role.
function RoleSwitcher() {
  const { user } = useSession();
  return (
    <div className="flex shrink-0 items-center gap-2 rounded-md border px-2.5 py-1.5 text-[12px]">
      <UserRound className="size-3.5 text-teal" />
      <span className="font-semibold">{roleLabel(user?.role)}</span>
    </div>
  );
}

function EngagementSwitcher() {
  const { engagements, entities, activeEngagement, activeEntity, setActiveEngagementId } = useSession();
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const h = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", h);
    return () => document.removeEventListener("mousedown", h);
  }, []);
  const fy = fiscalYearLabel(activeEngagement?.period_start, activeEngagement?.period_end);
  return (
    <div ref={ref} className="relative mx-3 mb-2 rounded-md border bg-elevated px-3 py-2">
      <div className="caps text-[9px]">Client entity</div>
      <button onClick={() => setOpen((o) => !o)} className="mt-0.5 flex w-full items-center justify-between text-left text-[13px] font-semibold">
        <span className="truncate">{activeEntity?.name ?? "No engagement"}</span>
        <ChevronDown className="size-3.5 text-muted-foreground" />
      </button>
      <div className="mono mt-0.5 text-[11px] text-muted-foreground">
        {activeEngagement ? [fy, engagementCode(activeEngagement.id)].filter(Boolean).join(" · ") : "—"}
      </div>
      {open && (
        <div className="card absolute left-0 right-0 top-full z-40 mt-1 max-h-[300px] overflow-y-auto p-1.5 shadow-xl">
          {engagements.length === 0 && <div className="px-2 py-2 text-[12px] text-muted-foreground">No engagements yet.</div>}
          {engagements.map((eng) => {
            const ent = entities.find((x) => x.id === eng.entity_id);
            return (
              <button
                key={eng.id}
                onClick={() => {
                  setActiveEngagementId(eng.id);
                  setOpen(false);
                }}
                className={cn("flex w-full items-start gap-2 rounded-md px-2 py-2 text-left hover:bg-elevated", eng.id === activeEngagement?.id && "bg-teal/10")}
              >
                <span className={cn("mt-1 size-2 shrink-0 rounded-full", eng.id === activeEngagement?.id ? "bg-teal" : "bg-muted")} />
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-[13px] font-semibold">{ent?.name ?? eng.name}</span>
                  <span className="mono block text-[11px] text-muted-foreground">
                    {[fiscalYearLabel(eng.period_start, eng.period_end), engagementCode(eng.id)].filter(Boolean).join(" · ")}
                  </span>
                </span>
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
}

export function Shell({ children }: { children: React.ReactNode }) {
  const [loc] = useLocation();
  const { theme, toggle } = useTheme();
  const { user: authUser, logout, activeEngagement, activeEntity, activePeriod, lastIngestion, periodsLoading, periodsError } = useSession();
  const firmName = authUser?.organization_name ?? "";
  const fy = fiscalYearLabel(activeEngagement?.period_start, activeEngagement?.period_end);
  return (
    <div className="flex h-screen overflow-hidden">
      <aside className="flex w-[240px] shrink-0 flex-col border-r bg-sidebar text-sidebar-foreground">
        <Link to="/app" className="flex items-center gap-2.5 px-4 py-4">
          <img src={theme === "dark" ? "/images/logo-light.png" : "/images/logo-dark.png"} alt="CAPEX" className="size-7" />
          <div className="leading-tight">
            <div className="text-[15px] font-extrabold tracking-tight">CAPEX</div>
            <div className="caps text-[9px]">CA at apex</div>
          </div>
        </Link>

        <EngagementSwitcher />

        <nav className="flex-1 overflow-y-auto px-2 pb-4">
          {groups.map((g) => (
            <div key={g.label} className="mt-3">
              <div className="caps px-3 pb-1 text-[10px]">{g.label}</div>
              {g.items.map((it) => {
                const active = it.to === "/app" ? loc === "/app" : loc.startsWith(it.to);
                return (
                  <Link
                    key={it.to}
                    to={it.to}
                    className={cn(
                      "group my-[1px] flex items-center gap-2.5 rounded-md px-3 py-[7px] text-[13px] transition-colors",
                      active ? "bg-teal/15 font-semibold text-teal" : "text-sidebar-foreground/80 hover:bg-elevated hover:text-foreground",
                    )}
                  >
                    <it.icon className={cn("size-4", active ? "text-teal" : "text-muted-foreground group-hover:text-foreground")} />
                    <span className="flex-1">{it.label}</span>
                  </Link>
                );
              })}
            </div>
          ))}
        </nav>

        <div className="border-t px-3 py-3">
          <div className="flex items-center gap-2.5">
            <Avatar initials={initialsFromUser(authUser?.email)} />
            <div className="min-w-0 flex-1 leading-tight">
              <div className="truncate text-[13px] font-semibold">{displayNameFromEmail(authUser?.email)}</div>
              <div className="truncate text-[11px] text-muted-foreground">
                {roleLabel(authUser?.role)} · {firmName}
              </div>
            </div>
            <button onClick={logout} className="shrink-0 rounded-md p-2 hover:bg-elevated" aria-label="Sign out" title="Sign out">
              <LogOut className="size-4" />
            </button>
          </div>
        </div>
      </aside>

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex h-14 shrink-0 items-center gap-3 whitespace-nowrap border-b bg-card px-5">
          <div className="flex min-w-0 items-center gap-2 truncate text-[13px]">
            <span className="hidden text-muted-foreground xl:inline">{firmName}</span>
            <span className="hidden text-muted-foreground/40 xl:inline">/</span>
            <span className="font-semibold">{activeEntity?.name ?? "No engagement"}</span>
            <span className="text-muted-foreground/40">/</span>
            <span className="mono text-muted-foreground">{fy ?? "—"}</span>
          </div>
          <div className="ml-2 hidden items-center gap-2 lg:flex">
            <span className="caps">Dataset</span>
            <Link to="/app/dataset">
              <Pill state={datasetPillState(activePeriod, lastIngestion, { loading: periodsLoading, error: periodsError })} />
            </Link>
          </div>
          <div className="flex-1" />
          <div className="hidden items-center gap-2 rounded-md border bg-background px-3 py-1.5 text-[12px] text-muted-foreground 2xl:flex">
            <Search className="size-3.5" />
            Search vouchers, accounts, findings…
            <kbd className="mono ml-4 rounded border px-1 text-[10px]">⌘K</kbd>
          </div>
          <RoleSwitcher />
          <button className="relative rounded-md p-2 hover:bg-elevated" aria-label="Notifications">
            <Bell className="size-4" />
            <span className="absolute right-1.5 top-1.5 size-1.5 rounded-full bg-critical" />
          </button>
          <button
            onClick={toggle}
            className="flex shrink-0 items-center gap-2 rounded-md border px-2.5 py-1.5 text-[12px] hover:bg-elevated"
            aria-label="Toggle theme"
          >
            {theme === "dark" ? <Sun className="size-3.5" /> : <Moon className="size-3.5" />}
            {theme === "dark" ? "Light" : "Dark"}
          </button>
          <Link to="/app/audit-pack" className="flex shrink-0 items-center gap-2 rounded-md bg-teal px-3 py-1.5 text-[12px] font-semibold text-ink-900 hover:bg-teal/90">
            <FileCheck2 className="size-3.5" /> Audit pack
          </Link>
        </header>
        <main className="flex-1 overflow-y-auto p-6">{children}</main>
      </div>
    </div>
  );
}
