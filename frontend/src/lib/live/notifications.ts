// Pure helpers behind the notification bell. No React / browser imports so node --test can load this file.

export interface AppNotification {
  id: number;
  action: string;
  text: string;
  engagement_id: number;
  engagement_name: string | null;
  created_at: string;
  unread: boolean;
}

// The workspace page that shows what the activity was about.
export function notificationRoute(action: string): string {
  const area = action.split(".")[0];
  switch (area) {
    case "evidence":
      return "/app/evidence";
    case "review_point":
      return "/app/review";
    case "audit_pack":
      return "/app/audit-pack";
    case "workpaper":
      return "/app/workpapers";
    case "reconciliation":
      return "/app/reconciliations";
    case "engagement":
      return "/app/planning";
    default:
      return "/app";
  }
}

// The API sends UTC without a zone suffix; read it as UTC, not local time.
export function timeAgo(createdAt: string, now: number = Date.now()): string {
  const stamp = /(Z|[+-]\d{2}:?\d{2})$/.test(createdAt) ? createdAt : `${createdAt}Z`;
  const minutes = Math.floor((now - Date.parse(stamp)) / 60000);
  if (!Number.isFinite(minutes) || minutes < 1) return "just now";
  if (minutes < 60) return `${minutes} min ago`;
  if (minutes < 60 * 24) return `${Math.floor(minutes / 60)} h ago`;
  return `${Math.floor(minutes / (60 * 24))} d ago`;
}

export const unreadBadge = (unread: number): string | null => (unread <= 0 ? null : unread > 9 ? "9+" : String(unread));
