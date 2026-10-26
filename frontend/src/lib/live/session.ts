// Pure helpers behind the session layer. No React / browser imports so node --test can load this file.

export type CapexRole = "Partner" | "Manager" | "Article";

// Backend role -> CAPEX demo role. Unknown roles get the least-privileged view.
export function toCapexRole(role: string | null | undefined): CapexRole {
  switch (role) {
    case "partner":
      return "Partner";
    case "admin":
    case "manager":
      return "Manager";
    default:
      return "Article";
  }
}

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

export type LandingRoute = "loading" | "error" | "/app" | "/setup";

// Where an authenticated user on a guest-only page should go. A failed load never counts as "no engagements".
export function resolveLandingRoute(state: { loading: boolean; error: string | null; engagements: ReadonlyArray<unknown> }): LandingRoute {
  if (state.loading) return "loading";
  if (state.error) return "error";
  return state.engagements.length > 0 ? "/app" : "/setup";
}
