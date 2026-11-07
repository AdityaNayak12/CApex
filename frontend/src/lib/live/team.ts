import type { PlanningRole } from "../../types";

export const TEAM_ROLES: readonly PlanningRole[] = ["admin", "partner", "manager", "preparer", "client"];

export const ROLE_HINTS: Record<PlanningRole, string> = {
  admin: "Manages the team and firm settings",
  partner: "Signs off engagements and final packs",
  manager: "Reviews work and manages connector tokens",
  preparer: "Imports data and prepares workpapers",
  client: "Uploads evidence only",
};

/** The one-time link the admin shares; the token travels in the query string like any invite link. */
export const inviteLink = (origin: string, token: string): string => `${origin.replace(/\/$/, "")}/invite?token=${encodeURIComponent(token)}`;

/** Token from `?token=…`, or null when absent or blank. */
export const readInviteToken = (search: string): string | null => {
  const token = new URLSearchParams(search).get("token");
  return token && token.trim() ? token.trim() : null;
};

export const canManageTeam = (role: PlanningRole | null): boolean => role === "admin";
