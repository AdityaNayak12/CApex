import { useEffect, useRef, useState } from "react";
import { Link, useLocation } from "wouter";
import { cn } from "@/lib/utils";
import { useTheme } from "./theme";
import { useSession } from "./session";
import { CLIENT_HOME, branchesOf, engagementCode, fiscalYearLabel, orderEngagements } from "../lib/live/session";
import { Pill } from "./ui/bits";
import { NotificationBell } from "./NotificationBell";
import { datasetPillState } from "../lib/live/dataset";
import { ChevronDown, FileCheck2, Moon, PanelLeftClose, PanelLeftOpen, Search, Sun, UserRound } from "lucide-react";
import { navFor } from "./nav";
import { PageGuide } from "./PageGuide";
import { CommandPalette } from "./CommandPalette";
import { UserMenu } from "./UserMenu";
import { isMacPlatform } from "../lib/platform";
import { isPaletteShortcut, shortcutLabel } from "../lib/live/search";
import { globalKeyAction, isGoToShortcut } from "../lib/live/shortcuts";
import { ShortcutsDialog } from "./ShortcutsDialog";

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

function EngagementSwitcher({ open, setOpen }: { open: boolean; setOpen: (open: boolean) => void }) {
  const { engagements, entities, activeEngagement, activeEntity, setActiveEngagementId } = useSession();
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const h = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false);
    };
    const esc = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    document.addEventListener("mousedown", h);
    document.addEventListener("keydown", esc);
    // F2/F3 land here: put focus on the current engagement so arrows/Tab and Enter work at once.
    (ref.current?.querySelector<HTMLElement>("[data-current='true']") ?? ref.current?.querySelector<HTMLElement>("[data-engagement]"))?.focus();
    return () => {
      document.removeEventListener("mousedown", h);
      document.removeEventListener("keydown", esc);
    };
  }, [open, setOpen]);
  const fy = fiscalYearLabel(activeEngagement?.period_start, activeEngagement?.period_end);
  return (
    <div ref={ref} className="relative mx-3 mb-2 rounded-md border bg-elevated px-3 py-2">
      <div className="caps text-[9px]">Client entity</div>
      <button onClick={() => setOpen(!open)} aria-haspopup="listbox" aria-expanded={open} title="Change company / period (F2, F3)" className="mt-0.5 flex w-full items-center justify-between text-left text-[13px] font-semibold">
        <span className="truncate">{activeEntity ? `${activeEntity.name}${branchesOf(entities, activeEntity.id).length ? " · whole company" : ""}` : (activeEngagement?.name ?? "No engagement")}</span>
        <ChevronDown className="size-3.5 text-muted-foreground" />
      </button>
      <div className="mono mt-0.5 text-[11px] text-muted-foreground">
        {activeEngagement ? [fy, engagementCode(activeEngagement.id)].filter(Boolean).join(" · ") : "—"}
      </div>
      {open && (
        <div role="listbox" aria-label="Engagements" className="card absolute left-0 right-0 top-full z-40 mt-1 max-h-[300px] overflow-y-auto p-1.5 shadow-xl">
          {engagements.length === 0 && <div className="px-2 py-2 text-[12px] text-muted-foreground">No engagements yet.</div>}
          {orderEngagements(engagements, entities).map(({ engagement: eng, depth }) => {
            const ent = entities.find((x) => x.id === eng.entity_id);
            const branchCount = branchesOf(entities, eng.entity_id).length;
            return (
              <button
                key={eng.id}
                role="option"
                aria-selected={eng.id === activeEngagement?.id}
                data-engagement
                data-current={eng.id === activeEngagement?.id}
                onClick={() => {
                  setActiveEngagementId(eng.id);
                  setOpen(false);
                }}
                className={cn("flex w-full items-start gap-2 rounded-md px-2 py-2 text-left hover:bg-elevated", depth === 1 && "pl-6", eng.id === activeEngagement?.id && "bg-teal/10")}
              >
                <span className={cn("mt-1 size-2 shrink-0 rounded-full", eng.id === activeEngagement?.id ? "bg-teal" : "bg-muted")} />
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-[13px] font-semibold">{ent?.name ?? eng.name}</span>
                  <span className="mono block text-[11px] text-muted-foreground">
                    {[branchCount ? `Whole company · ${branchCount} branch${branchCount === 1 ? "" : "es"}` : depth === 1 ? "Branch" : null, fiscalYearLabel(eng.period_start, eng.period_end), engagementCode(eng.id)].filter(Boolean).join(" · ")}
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
  const { user: authUser, activeEngagement, activeEntity, activePeriod, lastIngestion, periodsLoading, periodsError } = useSession();
  const firmName = authUser?.organization_name ?? "";
  const role = authUser?.role ?? null;
  const isClient = role === "client";
  const home = isClient ? CLIENT_HOME : "/app";
  const fy = fiscalYearLabel(activeEngagement?.period_start, activeEngagement?.period_end);
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [pickerOpen, setPickerOpen] = useState(false);
  const [helpOpen, setHelpOpen] = useState(false);
  const mac = isMacPlatform();
  // On a phone the open sidebar leaves no room for the page, so every page starts with it closed and the choice is not saved.
  const [phone] = useState(() => window.matchMedia("(max-width: 767px)").matches);
  const [collapsed, setCollapsed] = useState(() => {
    if (phone) return true;
    try {
      return localStorage.getItem("sidebar-collapsed") === "1";
    } catch {
      return false;
    }
  });
  const setSidebarCollapsed = (next: boolean) => {
    try {
      if (!phone) localStorage.setItem("sidebar-collapsed", next ? "1" : "0");
    } catch {
      /* storage blocked: state still works for this session */
    }
    setCollapsed(next);
  };
  const toggleSidebar = () => setSidebarCollapsed(!collapsed);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (!isPaletteShortcut(e, mac) && !isGoToShortcut(e)) return;
      e.preventDefault();
      setPaletteOpen((open) => !open);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [mac]);
  // F2/F3 open the engagement list, Esc goes back, ? shows the cheat sheet. Capture phase, so an open
  // dialog or menu is still in the DOM and keeps its own Esc before this sees it.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement | null;
      const action = globalKeyAction(e, {
        editing: !!t && (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName)),
        overlayOpen: !!document.querySelector('[role="dialog"],[role="menu"],[role="listbox"]'),
        canGoBack: loc !== home && window.history.length > 1,
      });
      if (!action) return;
      e.preventDefault();
      if (action === "back") window.history.back();
      else if (action === "help") setHelpOpen(true);
      else {
        if (collapsed) setSidebarCollapsed(false);
        setPickerOpen(true);
      }
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  });
  return (
    <div className="flex h-screen overflow-hidden">
      <aside
        id="app-sidebar"
        aria-hidden={collapsed}
        className={cn("w-[240px] shrink-0 flex-col border-r bg-sidebar text-sidebar-foreground", collapsed ? "hidden" : "flex")}
      >
        <Link to={home} className="flex items-center gap-2.5 px-4 py-4">
          <img src={theme === "dark" ? "/images/logo-light.png" : "/images/logo-dark.png"} alt="CAPEX" className="size-7" />
          <div className="leading-tight">
            <div className="text-[15px] font-extrabold tracking-tight">CAPEX</div>
            <div className="caps text-[9px]">CA at apex</div>
          </div>
        </Link>

        <EngagementSwitcher open={pickerOpen} setOpen={setPickerOpen} />

        <nav className="flex-1 overflow-y-auto px-2 pb-4">
          {navFor(role).map((g) => (
            <div key={g.label} className="mt-3">
              <div className="caps px-3 pb-1 text-[10px]">{g.label}</div>
              {g.items.map((it) => {
                const active = it.to === "/app" ? loc === "/app" : loc.startsWith(it.to);
                return (
                  <Link
                    key={it.to}
                    to={it.to}
                    onClick={() => phone && setCollapsed(true)}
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

        <UserMenu onShortcuts={() => setHelpOpen(true)} />
      </aside>

      <div id="page-column" className="relative flex min-w-0 flex-1 flex-col">
        <header className="flex h-14 shrink-0 items-center gap-3 whitespace-nowrap border-b bg-card px-5">
          <button
            onClick={toggleSidebar}
            className="-ml-2 shrink-0 rounded-md p-2 text-muted-foreground hover:bg-elevated hover:text-foreground"
            aria-label={collapsed ? "Show sidebar" : "Hide sidebar"}
            aria-expanded={!collapsed}
            aria-controls="app-sidebar"
            title={collapsed ? "Show sidebar" : "Hide sidebar"}
          >
            {collapsed ? <PanelLeftOpen className="size-4" /> : <PanelLeftClose className="size-4" />}
          </button>
          <div className="flex min-w-0 items-center gap-2 truncate text-[13px]">
            <span className="hidden text-muted-foreground xl:inline">{firmName}</span>
            <span className="hidden text-muted-foreground/40 xl:inline">/</span>
            <span className="font-semibold">{activeEntity?.name ?? activeEngagement?.name ?? "No engagement"}</span>
            <span className="text-muted-foreground/40">/</span>
            <span className="mono text-muted-foreground">{fy ?? "—"}</span>
          </div>
          {!isClient && (
            <div className="ml-2 hidden items-center gap-2 lg:flex">
              <span className="caps">Dataset</span>
              <Link to="/app/dataset">
                <Pill state={datasetPillState(activePeriod, lastIngestion, { loading: periodsLoading, error: periodsError })} />
              </Link>
            </div>
          )}
          <div className="flex-1" />
          {!isClient && (
            <button
              onClick={() => setPaletteOpen(true)}
              className="hidden items-center gap-2 rounded-md border bg-background px-3 py-1.5 text-[12px] text-muted-foreground hover:bg-elevated 2xl:flex"
              aria-label="Search"
            >
              <Search className="size-3.5" />
              Go To: pages, findings, workpapers…
              <kbd className="mono ml-4 rounded border px-1 text-[10px]">Alt G</kbd>
            </button>
          )}
          <button onClick={() => setPaletteOpen(true)} className={cn("rounded-md p-2 hover:bg-elevated", !isClient && "2xl:hidden")} aria-label="Search" title={`Go To (Alt G, ${shortcutLabel(mac)})`}>
            <Search className="size-4" />
          </button>
          <RoleSwitcher />
          <NotificationBell />
          <button
            onClick={toggle}
            className="flex shrink-0 items-center gap-2 rounded-md border px-2.5 py-1.5 text-[12px] hover:bg-elevated"
            aria-label="Toggle theme"
          >
            {theme === "dark" ? <Sun className="size-3.5" /> : <Moon className="size-3.5" />}
            {theme === "dark" ? "Light" : "Dark"}
          </button>
          {!isClient && (
            <Link to="/app/audit-pack" className="flex shrink-0 items-center gap-2 rounded-md bg-teal px-3 py-1.5 text-[12px] font-semibold text-ink-900 hover:bg-teal/90">
              <FileCheck2 className="size-3.5" /> Audit pack
            </Link>
          )}
        </header>
        {/* Capped, centred column: hiding the sidebar adds margin instead of stretching the page.
            @container lets page grids break on this column's width, not the window's. */}
        <main className="@container flex-1 overflow-y-auto p-6">
          <div className="mx-auto w-full max-w-[1440px]">
            <PageGuide path={loc} role={role} />
            {children}
          </div>
        </main>
      </div>
      <CommandPalette open={paletteOpen} onClose={() => setPaletteOpen(false)} />
      {helpOpen && <ShortcutsDialog onClose={() => setHelpOpen(false)} />}
    </div>
  );
}
