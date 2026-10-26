import { useEffect, useRef, useState } from "react";
import { Link, useLocation } from "wouter";
import { cn } from "@/lib/utils";
import { useTheme } from "./theme";
import { useRole } from "./role";
import { useSession } from "./session";
import { engagementCode, fiscalYearLabel } from "../lib/live/session";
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
  LayoutDashboard,
  LayoutGrid,
  LineChart,
  Lock,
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

export const moduleLinks = [
  { to: "/app/modules/tds", code: "M3", label: "TDS deducted or not" },
  { to: "/app/modules/gst-details", code: "M4", label: "GST details" },
  { to: "/app/modules/gst-recon", code: "M5", label: "GST reconciliation" },
  { to: "/app/modules/income-tax", code: "M6", label: "Income tax details" },
  { to: "/app/modules/income-tax-fetch", code: "M7", label: "26AS / AIS fetch" },
  { to: "/app/confidentiality", code: "M8", label: "Confidentiality" },
  { to: "/app/modules/gst-booked", code: "M9", label: "GST booked vs not" },
  { to: "/app/modules/tds-challans", code: "M10", label: "TDS challans" },
  { to: "/app/modules/tb-documents", code: "M11", label: "Documents vs TB" },
  { to: "/app/modules/pf-esic", code: "M12", label: "PF & ESIC" },
  { to: "/app/modules/customs", code: "M13", label: "Customs duty" },
];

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
      { to: "/app/scrutiny", icon: ScanSearch, label: "Pre-audit scrutiny", badge: "12" },
      { to: "/app/analytics", icon: LineChart, label: "Analytics" },
      { to: "/app/evidence", icon: FolderOpen, label: "Evidence room", badge: "3" },
      { to: "/app/reconciliations", icon: GitCompareArrows, label: "Reconciliations" },
      { to: "/app/workpapers", icon: FileStack, label: "Workpapers" },
      { to: "/app/review", icon: ShieldCheck, label: "Review & controls", badge: "3" },
      { to: "/app/audit-pack", icon: Package, label: "Final audit pack" },
    ],
  },
  {
    label: "Compliance modules",
    items: [
      { to: "/app/modules", icon: LayoutGrid, label: "All modules", badge: "11" },
      { to: "/app/confidentiality", icon: Lock, label: "Confidentiality & access" },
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

// Display-only: the role comes from the signed-in user's backend role.
function RoleSwitcher() {
  const { role } = useRole();
  return (
    <div className="relative">
      <button className="flex shrink-0 items-center gap-2 rounded-md border px-2.5 py-1.5 text-[12px] hover:bg-elevated" title="Demo role switcher">
        <UserRound className="size-3.5 text-teal" />
        <span className="hidden sm:inline">Viewing as</span>
        <span className="font-semibold">{role === "Article" ? "Article / Staff" : role}</span>
        <ChevronDown className="size-3" />
      </button>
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
  const { user, role } = useRole();
  const { user: authUser, logout, activeEngagement, activeEntity, activePeriod, lastIngestion, periodsLoading, periodsError } = useSession();
  const firmName = authUser?.organization_name ?? "";
  const fy = fiscalYearLabel(activeEngagement?.period_start, activeEngagement?.period_end);
  const inModules = loc.startsWith("/app/modules");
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
                const active = it.to === "/app" ? loc === "/app" : it.to === "/app/modules" ? loc === "/app/modules" : loc.startsWith(it.to);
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
                    {"badge" in it && it.badge && (
                      <span className="mono rounded-full bg-elevated px-1.5 text-[10px] text-muted-foreground">{it.badge}</span>
                    )}
                  </Link>
                );
              })}
              {g.label === "Compliance modules" && inModules && (
                <div className="ml-4 mt-1 border-l pl-2">
                  {moduleLinks
                    .filter((m) => m.to.startsWith("/app/modules"))
                    .map((m) => {
                      const active = loc.startsWith(m.to);
                      return (
                        <Link key={m.to} to={m.to} className={cn("flex items-center gap-2 rounded-md px-2 py-[5px] text-[12px]", active ? "font-semibold text-teal" : "text-sidebar-foreground/70 hover:text-foreground")}>
                          <span className="mono w-7 text-[10px] text-muted-foreground">{m.code}</span>
                          <span className="truncate">{m.label}</span>
                        </Link>
                      );
                    })}
                </div>
              )}
            </div>
          ))}
        </nav>

        <div className="border-t px-3 py-3">
          <div className="flex items-center gap-2.5">
            <Avatar initials={user.initials} />
            <div className="min-w-0 flex-1 leading-tight">
              <div className="truncate text-[13px] font-semibold">{user.name}</div>
              <div className="truncate text-[11px] text-muted-foreground">
                {role === "Article" ? "Article / Staff" : role} · {firmName}
              </div>
            </div>
            <button onClick={logout} className="shrink-0 rounded-md p-2 hover:bg-elevated" aria-label="Sign out" title="Sign out">
              <LogOut className="size-4" />
            </button>
          </div>
          <Link to="/app/confidentiality" className="mt-2.5 flex items-center gap-1.5 text-[10px] text-muted-foreground hover:text-teal">
            <Lock className="size-3" /> Client data encrypted · every view logged
          </Link>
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
