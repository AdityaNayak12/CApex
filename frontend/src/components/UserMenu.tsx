import { useEffect, useRef, useState } from "react";
import { Link } from "wouter";
import { ChevronsUpDown, Keyboard, LogOut, Settings, UserRound } from "lucide-react";
import { useSession } from "./session";
import { useToast } from "./toast";
import { AccountDialog } from "./AccountDialog";
import { Avatar } from "./ui/bits";
import { logoutEverywhere } from "../audit-api";
import { displayNameFromEmail, initialsFromUser } from "../lib/live/session";
import { BASE_URL, requestErrorMessage } from "../utils";

const roleLabel = (role?: string) => (role ? role.charAt(0).toUpperCase() + role.slice(1) : "—");
const itemCls = "flex w-full items-center gap-2.5 rounded-md px-2.5 py-2 text-left text-[13px] hover:bg-elevated";

/** The sidebar's signed-in user block; opens a menu with the account dialog, settings and sign-out. */
export function UserMenu({ onShortcuts }: { onShortcuts: () => void }) {
  const { user, logout, authFetch } = useSession();
  const { toast } = useToast();
  const [open, setOpen] = useState(false);
  const [showAccount, setShowAccount] = useState(false);
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const down = (e: MouseEvent) => ref.current && !ref.current.contains(e.target as Node) && setOpen(false);
    const key = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    document.addEventListener("mousedown", down);
    document.addEventListener("keydown", key);
    return () => {
      document.removeEventListener("mousedown", down);
      document.removeEventListener("keydown", key);
    };
  }, [open]);

  const signOutEverywhere = async () => {
    setOpen(false);
    if (!window.confirm("Sign out on every device, including this one?")) return;
    try {
      await logoutEverywhere(BASE_URL, authFetch);
      logout();
    } catch (err: unknown) {
      toast("Could not sign out everywhere", requestErrorMessage(err), "info");
    }
  };

  return (
    <div ref={ref} className="relative border-t px-3 py-3">
      {open && (
        <div role="menu" className="card absolute inset-x-3 bottom-full z-40 mb-1 p-1.5 shadow-xl">
          <div className="truncate px-2.5 py-1.5 text-[12px] text-muted-foreground">{user?.email}</div>
          <button role="menuitem" className={itemCls} onClick={() => { setOpen(false); setShowAccount(true); }}>
            <UserRound className="size-4 text-muted-foreground" /> Account
          </button>
          <Link to="/app/settings" role="menuitem" className={itemCls} onClick={() => setOpen(false)}>
            <Settings className="size-4 text-muted-foreground" /> Settings
          </Link>
          <button role="menuitem" className={itemCls} onClick={() => { setOpen(false); onShortcuts(); }}>
            <Keyboard className="size-4 text-muted-foreground" /> Keyboard shortcuts
          </button>
          <div className="my-1 border-t" />
          <button role="menuitem" className={itemCls} onClick={() => void signOutEverywhere()}>
            <LogOut className="size-4 text-muted-foreground" /> Sign out everywhere
          </button>
          <button role="menuitem" className={itemCls} onClick={logout}>
            <LogOut className="size-4 text-muted-foreground" /> Sign out
          </button>
        </div>
      )}
      <button type="button" aria-haspopup="menu" aria-expanded={open} onClick={() => setOpen((o) => !o)} className="flex w-full items-center gap-2.5 rounded-md p-1.5 text-left hover:bg-white/15 dark:hover:bg-elevated">
        <Avatar initials={initialsFromUser(user?.email)} className="bg-ink-900/15 text-ink-900 dark:bg-teal/20 dark:text-teal" />
        <div className="min-w-0 flex-1 leading-tight">
          <div className="truncate text-[13px] font-semibold">{displayNameFromEmail(user?.email)}</div>
          <div className="truncate text-[11px] text-sidebar-foreground/80 dark:text-muted-foreground">
            {roleLabel(user?.role)} · {user?.organization_name ?? ""}
          </div>
        </div>
        <ChevronsUpDown className="size-4 shrink-0 text-sidebar-foreground/80 dark:text-muted-foreground" />
      </button>
      {showAccount && <AccountDialog onClose={() => setShowAccount(false)} />}
    </div>
  );
}
