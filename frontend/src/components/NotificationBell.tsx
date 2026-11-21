import { useCallback, useEffect, useRef, useState } from "react";
import { useLocation } from "wouter";
import { Bell } from "lucide-react";
import { cn } from "@/lib/utils";
import { useSession } from "./session";
import { listNotifications, markNotificationsRead } from "../audit-api";
import { notificationRoute, timeAgo, unreadBadge } from "../lib/live/notifications";
import type { AppNotification } from "../lib/live/notifications";
import { BASE_URL } from "../utils";

const POLL_MS = 60_000;

export function NotificationBell() {
  const { authFetch, setActiveEngagementId } = useSession();
  const [, navigate] = useLocation();
  const [open, setOpen] = useState(false);
  const [items, setItems] = useState<AppNotification[]>([]);
  const [unread, setUnread] = useState(0);
  const [failed, setFailed] = useState(false);
  const ref = useRef<HTMLDivElement>(null);

  const load = useCallback(async () => {
    try {
      const page = await listNotifications(BASE_URL, authFetch);
      setItems(page.items);
      setUnread(page.unread);
      setFailed(false);
    } catch {
      setFailed(true);
    }
  }, [authFetch]);

  useEffect(() => {
    void load();
    const timer = setInterval(() => void load(), POLL_MS);
    return () => clearInterval(timer);
  }, [load]);

  useEffect(() => {
    if (!open) return;
    const outside = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false);
    };
    const escape = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    document.addEventListener("mousedown", outside);
    document.addEventListener("keydown", escape);
    return () => {
      document.removeEventListener("mousedown", outside);
      document.removeEventListener("keydown", escape);
    };
  }, [open]);

  const markRead = async () => {
    try {
      await markNotificationsRead(BASE_URL, authFetch);
      setUnread(0);
      setItems((rows) => rows.map((r) => ({ ...r, unread: false })));
    } catch {
      setFailed(true);
    }
  };

  const go = (item: AppNotification) => {
    setActiveEngagementId(item.engagement_id);
    setOpen(false);
    navigate(notificationRoute(item.action));
  };

  const badge = unreadBadge(unread);
  return (
    <div ref={ref} className="relative">
      <button
        onClick={() => {
          setOpen((o) => !o);
          if (!open) void load();
        }}
        className="relative rounded-md p-2 hover:bg-elevated"
        aria-label={badge ? `Notifications, ${unread} unread` : "Notifications"}
        aria-haspopup="dialog"
        aria-expanded={open}
      >
        <Bell className="size-4" />
        {badge && <span className="mono absolute -right-0.5 -top-0.5 flex min-w-4 items-center justify-center rounded-full bg-critical px-1 text-[9px] font-semibold leading-4 text-white">{badge}</span>}
      </button>
      {open && (
        <div role="dialog" aria-label="Notifications" className="card absolute right-0 top-full z-40 mt-1 w-[340px] max-w-[90vw] p-0 shadow-xl">
          <div className="flex items-center justify-between border-b px-3 py-2">
            <span className="text-[13px] font-semibold">Notifications</span>
            <button onClick={() => void markRead()} disabled={unread === 0} className="text-[12px] text-teal hover:underline disabled:cursor-not-allowed disabled:opacity-50 disabled:no-underline">
              Mark all read
            </button>
          </div>
          <div className="max-h-[360px] overflow-y-auto">
            {failed && <div className="px-3 py-3 text-[12px] text-muted-foreground">Could not load notifications.</div>}
            {!failed && items.length === 0 && <div className="px-3 py-4 text-[12px] text-muted-foreground">Nothing new. Activity from your team on your engagements shows up here.</div>}
            {items.map((item) => (
              <button key={item.id} onClick={() => go(item)} className={cn("flex w-full items-start gap-2 border-b px-3 py-2.5 text-left last:border-0 hover:bg-elevated", item.unread && "bg-teal/5")}>
                <span className={cn("mt-1.5 size-2 shrink-0 rounded-full", item.unread ? "bg-critical" : "bg-transparent")} />
                <span className="min-w-0 flex-1">
                  <span className="block text-[13px]">{item.text}</span>
                  <span className="mono block whitespace-normal break-words text-[11px] text-muted-foreground">{[item.engagement_name, timeAgo(item.created_at)].filter(Boolean).join(" · ")}</span>
                </span>
              </button>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
