// Pure helpers behind the session layer. No React / browser imports so node --test can load this file.

export function parseStoredEngagementId(raw: string | null | undefined): number | null {
  if (!raw || !/^\d+$/.test(raw)) return null;
  const id = Number(raw);
  return id > 0 ? id : null;
}

// Keep the stored id when it still exists, otherwise default to the first engagement.
export function resolveActiveEngagementId(engagements: ReadonlyArray<{ id: number }>, storedId: number | null): number | null {
  if (engagements.length === 0) return null;
  if (storedId !== null && engagements.some((e) => e.id === storedId)) return storedId;
  return engagements[0].id;
}

export function displayNameFromEmail(email: string | null | undefined): string {
  const local = (email ?? "").split("@")[0].trim();
  if (!local) return "User";
  return local
    .split(/[._\-+\s]+/)
    .filter(Boolean)
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
    .join(" ");
}

export function initialsFromUser(email: string | null | undefined): string {
  const name = (email ?? "").split("@")[0].trim();
  if (!name) return "?";
  const parts = name.split(/[._\-+\s]+/).filter(Boolean);
  if (parts.length >= 2) return (parts[0][0] + parts[1][0]).toUpperCase();
  return name.slice(0, 2).toUpperCase();
}

// "2025-04-01" + "2026-03-31" -> "FY 2025-26". Other ranges are shown as-is.
export function fiscalYearLabel(start: string | null | undefined, end: string | null | undefined): string | null {
  if (!start || !end) return null;
  const s = /^(\d{4})-(\d{2})-(\d{2})$/.exec(start);
  const e = /^(\d{4})-(\d{2})-(\d{2})$/.exec(end);
  if (s && e && s[2] === "04" && s[3] === "01" && e[2] === "03" && e[3] === "31" && Number(e[1]) === Number(s[1]) + 1) {
    return `FY ${s[1]}-${e[1].slice(2)}`;
  }
  return `${start} → ${end}`;
}

export function engagementCode(id: number): string {
  return `ENG-${String(id).padStart(4, "0")}`;
}

/** The one page a client login has. */
export const CLIENT_HOME = "/app/evidence";

export type LandingRoute = "loading" | "error" | "/app" | "/setup" | typeof CLIENT_HOME;

// Where an authenticated user on a guest-only page should go. A failed load never counts as "no engagements".
export function resolveLandingRoute(state: { loading: boolean; error: string | null; engagements: ReadonlyArray<unknown>; role?: string | null }): LandingRoute {
  if (state.loading) return "loading";
  if (state.error) return "error";
  if (state.role === "client") return CLIENT_HOME;
  return state.engagements.length > 0 ? "/app" : "/setup";
}

// Client-role users are refused /entities (and so periods/readiness); the session must not request them.
export const canLoadEntities = (role: string | null | undefined): boolean => role !== "client";

// --- Silent token renewal. Access tokens live an hour; an active tab swaps its token through POST /auth/refresh. ---

const REFRESH_LEAD_MS = 15 * 60_000;
const MIN_REFRESH_DELAY_MS = 30_000;
const CLOCK_SLACK_MS = 5 * 60_000;
/** A tab with no pointer, key or scroll activity for this long stops renewing, so an abandoned tab really expires. */
export const ACTIVITY_WINDOW_MS = 45 * 60_000;
/** Wait before trying again after a network error, or while the user is idle but the token is still valid. */
export const REFRESH_RETRY_MS = 60_000;

function claims(token: string | null | undefined): { exp?: unknown; iat?: unknown; user_id?: unknown } | null {
  const payload = token?.split(".")[1];
  if (!payload) return null;
  try {
    return JSON.parse(atob(payload.replace(/-/g, "+").replace(/_/g, "/"))) as { exp?: unknown; iat?: unknown; user_id?: unknown };
  } catch {
    return null;
  }
}

/** The token's exp claim in ms, or null for anything that is not a JWT with a numeric exp. Not verified: the server decides. */
export function tokenExpiryMs(token: string | null | undefined): number | null {
  const exp = claims(token)?.exp;
  return typeof exp === "number" ? exp * 1000 : null;
}

/** Whose token it is (the user_id claim), to tell a renewal of the same account from a different account signing in. */
export function tokenUserId(token: string | null | undefined): number | null {
  const id = claims(token)?.user_id;
  return typeof id === "number" ? id : null;
}

/** How long the token was issued for (exp - iat), which does not depend on this machine's clock. */
export function tokenLifetimeMs(token: string | null | undefined): number | null {
  const c = claims(token);
  return typeof c?.exp === "number" && typeof c.iat === "number" && c.exp > c.iat ? (c.exp - c.iat) * 1000 : null;
}

export interface RenewalPlan {
  /** Wait this long, then try to renew. */
  delayMs: number;
  /** Stop trying at this local time: the token is expired by then. */
  deadlineMs: number;
}

/**
 * When to renew, measured on the local clock.
 *
 * A token that has just arrived lasts its own lifetime from now, so a wrong clock cannot matter. One read back from
 * storage on page load can only be judged against its exp; if that disagrees with its lifetime (clock skew, or already
 * expired) renew straight away and let the server decide. A fresh token with under 15 minutes left was cut short by the
 * session cap, so renewing it would gain nothing: null.
 */
export function planRenewal(token: string | null | undefined, nowMs: number, fresh: boolean): RenewalPlan | null {
  const expiry = tokenExpiryMs(token);
  const lifetime = tokenLifetimeMs(token);
  if (expiry === null || lifetime === null) return null;
  const remaining = fresh ? lifetime : expiry - nowMs;
  if (!fresh && (remaining <= 0 || remaining > lifetime + CLOCK_SLACK_MS)) return { delayMs: MIN_REFRESH_DELAY_MS, deadlineMs: nowMs + lifetime };
  const left = Math.min(remaining, lifetime);
  if (fresh && left <= REFRESH_LEAD_MS) return null;
  return { delayMs: Math.max(MIN_REFRESH_DELAY_MS, left - REFRESH_LEAD_MS), deadlineMs: nowMs + left };
}

export const wasRecentlyActive = (lastActivityMs: number, nowMs: number): boolean => nowMs - lastActivityMs <= ACTIVITY_WINDOW_MS;

// --- Group and branch entities. A branch (head office included) has parent_entity_id set to its group. ---

type BranchEntity = { id: number; name: string; parent_entity_id?: number | null };
type PeriodEngagement = { id: number; entity_id: number; period_start: string | null; period_end: string | null };

export const branchesOf = <E extends BranchEntity>(entities: ReadonlyArray<E>, groupId: number | null | undefined): E[] =>
  groupId == null ? [] : entities.filter((e) => e.parent_entity_id === groupId);

/** Picker order: each group's engagement with its branches' same-period engagements under it (depth 1); everything else as listed. */
export function orderEngagements<G extends PeriodEngagement>(engagements: ReadonlyArray<G>, entities: ReadonlyArray<BranchEntity>): { engagement: G; depth: 0 | 1 }[] {
  const parentOf = new Map(entities.map((e) => [e.id, e.parent_entity_id ?? null]));
  const placed = new Set<number>();
  const out: { engagement: G; depth: 0 | 1 }[] = [];
  for (const eng of engagements) {
    if (placed.has(eng.id)) continue;
    const parent = parentOf.get(eng.entity_id) ?? null;
    // A branch engagement waits for its group's engagement of the same period, unless there is none.
    if (parent !== null && engagements.some((g) => g.entity_id === parent && g.period_start === eng.period_start && g.period_end === eng.period_end)) continue;
    out.push({ engagement: eng, depth: 0 });
    placed.add(eng.id);
    for (const child of engagements) {
      if (!placed.has(child.id) && parentOf.get(child.entity_id) === eng.entity_id && child.period_start === eng.period_start && child.period_end === eng.period_end) {
        out.push({ engagement: child, depth: 1 });
        placed.add(child.id);
      }
    }
  }
  return out;
}

/** The branch's engagement for the same period as the group's, or null when it has none. */
export function branchEngagementId(engagements: ReadonlyArray<PeriodEngagement>, branchId: number, group: PeriodEngagement): number | null {
  return engagements.find((e) => e.entity_id === branchId && e.period_start === group.period_start && e.period_end === group.period_end)?.id ?? null;
}
