import { createContext, useCallback, useContext, useEffect, useState } from "react";
import { displayNameFromEmail, initialsFromUser, toCapexRole, type CapexRole } from "../lib/live/session";
import { useSession } from "./session";

export type Role = CapexRole;

export const roleUsers: Record<Role, { name: string; initials: string; email: string; title: string }> = {
  Partner: { name: "CA Rohit Mehta", initials: "RM", email: "rohit@mkassociates.in", title: "Engagement partner · M.No. 204817" },
  Manager: { name: "Priya Nair", initials: "PN", email: "priya@mkassociates.in", title: "Audit manager" },
  Article: { name: "Aditya Nayak", initials: "AN", email: "aditya@mkassociates.in", title: "Article assistant" },
};

export type Action = "unmask_pan" | "unmask_gstin" | "unmask_bank" | "export" | "delete_data" | "approve" | "external_fetch" | "view_income_tax" | "view_audit_pack" | "manage_access" | "view_audit_log";

const matrix: Record<Role, Action[]> = {
  Partner: ["unmask_pan", "unmask_gstin", "unmask_bank", "export", "delete_data", "approve", "external_fetch", "view_income_tax", "view_audit_pack", "manage_access", "view_audit_log"],
  Manager: ["unmask_gstin", "export", "external_fetch", "view_income_tax", "view_audit_pack", "view_audit_log"],
  Article: [],
};

export const actionLabels: Record<Action, string> = {
  unmask_pan: "See PAN unmasked",
  unmask_gstin: "See GSTIN unmasked",
  unmask_bank: "See bank details unmasked",
  export: "Export to Excel / download",
  delete_data: "Delete client data",
  approve: "Approve / sign off",
  external_fetch: "Fetch from external portals",
  view_income_tax: "Income tax modules",
  view_audit_pack: "Final audit pack",
  manage_access: "Manage roles & access",
  view_audit_log: "View audit log",
};

export type LogEntry = { at: string; who: string; role: Role; action: "viewed" | "exported" | "downloaded" | "fetched" | "deleted" | "role_changed" | "consent"; what: string };

const seedLog: LogEntry[] = [
  { at: "28 Sep 2026, 18:02", who: "CA Rohit Mehta", role: "Partner", action: "viewed", what: "Final audit pack · readiness gate" },
  { at: "28 Sep 2026, 16:40", who: "Priya Nair", role: "Manager", action: "exported", what: "TDS applicability · results.xlsx" },
  { at: "28 Sep 2026, 15:12", who: "Aditya Nayak", role: "Article", action: "viewed", what: "GST reconciliation · 2B vs purchase register (masked)" },
  { at: "27 Sep 2026, 11:05", who: "Priya Nair", role: "Manager", action: "fetched", what: "GST portal · return filing status for 27AAFCA4821K1ZP (consent given)" },
  { at: "26 Sep 2026, 19:30", who: "Aditya Nayak", role: "Article", action: "downloaded", what: "Evidence EV-0121 · bank advice (PAN masked)" },
];

type RoleCtx = {
  role: Role;
  // Roles come from the backend; this is a no-op kept so demo-only screens still compile.
  setRole: (r: Role) => void;
  user: (typeof roleUsers)[Role];
  can: (a: Action) => boolean;
  maskPAN: (p: string) => string;
  maskGSTIN: (g: string) => string;
  maskBank: (b: string) => string;
  log: LogEntry[];
  record: (action: LogEntry["action"], what: string) => void;
  clearLog: () => void;
  consent: boolean;
  setConsent: (v: boolean) => void;
};

const Ctx = createContext<RoleCtx>(null as unknown as RoleCtx);

function now() {
  const d = new Date();
  return d.toLocaleString("en-IN", { day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" }).replace(/ (am|pm)/i, "");
}

export function RoleProvider({ children }: { children: React.ReactNode }) {
  const { user: sessionUser } = useSession();
  const role = toCapexRole(sessionUser?.role);
  const user = {
    name: displayNameFromEmail(sessionUser?.email),
    initials: initialsFromUser(sessionUser?.email),
    email: sessionUser?.email ?? "",
    title: sessionUser?.organization_name ?? "",
  };
  const [log, setLog] = useState<LogEntry[]>(() => {
    try {
      const s = localStorage.getItem("capex-log");
      return s ? (JSON.parse(s) as LogEntry[]) : seedLog;
    } catch {
      return seedLog;
    }
  });
  const [consent, setConsent] = useState(false);

  useEffect(() => {
    try {
      localStorage.setItem("capex-log", JSON.stringify(log.slice(0, 60)));
    } catch {}
  }, [log]);

  const record = useCallback(
    (action: LogEntry["action"], what: string) => {
      setLog((l) => {
        if (l[0] && l[0].action === action && l[0].what === what) return l;
        return [{ at: now(), who: user.name, role, action, what }, ...l];
      });
    },
    [role, user.name],
  );

  const setRole = () => {};

  const can = (a: Action) => matrix[role].includes(a);
  const maskPAN = (p: string) => (can("unmask_pan") || !p || p === "—" ? p : `XXXXX${p.slice(5)}`);
  const maskGSTIN = (g: string) => (can("unmask_gstin") || !g || g === "—" ? g : `${g.slice(0, 2)}XXXXXXXXXX${g.slice(12)}`);
  const maskBank = (b: string) => (can("unmask_bank") || !b ? b : `XXXXXXXX${b.slice(-4)}`);

  return (
    <Ctx.Provider value={{ role, setRole, user, can, maskPAN, maskGSTIN, maskBank, log, record, clearLog: () => setLog(seedLog), consent, setConsent }}>
      {children}
    </Ctx.Provider>
  );
}

export const useRole = () => useContext(Ctx);
export const permissionMatrix = matrix;
