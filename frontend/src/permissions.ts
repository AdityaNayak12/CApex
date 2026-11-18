import type { PlanningRole } from "./types";

const OPERATIONAL_ROLES: readonly PlanningRole[] = ["admin", "partner", "manager", "preparer"];

/** UI affordances mirror server policy; the API remains authoritative. */
export const canWriteAudit = (role: PlanningRole | null): boolean => role !== null && OPERATIONAL_ROLES.includes(role);
export const canWriteEvidence = (role: PlanningRole | null): boolean => canWriteAudit(role) || role === "client";
export const canApproveFinalPack = (role: PlanningRole | null): boolean => role === "admin" || role === "partner";
export const canApproveEngagement = (role: PlanningRole | null): boolean => role === "admin" || role === "partner";
export const canReviewControls = (role: PlanningRole | null): boolean => role === "admin" || role === "partner" || role === "manager" || role === "preparer";
export const canManageConnector = (role: PlanningRole | null): boolean => role === "admin" || role === "partner" || role === "manager";
