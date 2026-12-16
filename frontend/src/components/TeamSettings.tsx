import { useCallback, useEffect, useState } from "react";
import { createTeamInvite, formatServerTimestamp, issuePasswordReset, listTeamInvites, listTeamUsers, revokeTeamInvite, updateTeamUser, type AuthFetch } from "../audit-api";
import type { IssuedLink, PlanningRole, TeamInvite, TeamUser } from "../types";
import { ROLE_HINTS, TEAM_ROLES, inviteLink } from "../lib/live/team";
import { requestErrorMessage } from "../utils";
import { Card, Empty, Td, Th } from "./ui/bits";
import { cn } from "@/lib/utils";

const fieldCls = "mt-1 w-full rounded-md border bg-background px-3 py-2 text-sm outline-none focus:ring-2 focus:ring-teal/50";
const primaryBtn = "rounded-md bg-teal px-3 py-2 text-sm font-semibold text-ink-900 hover:bg-teal/90 disabled:opacity-50";
const quietBtn = "rounded-md border px-2.5 py-1 text-[12px] hover:bg-elevated disabled:opacity-50";

type Shown = { link: string; label: string; expires: string };

export default function TeamSettings({ baseUrl, authFetch, currentEmail }: { baseUrl: string; authFetch: AuthFetch; currentEmail: string | null }) {
  const [users, setUsers] = useState<TeamUser[]>([]);
  const [invites, setInvites] = useState<TeamInvite[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<PlanningRole>("preparer");
  // The link holds the only copy of the token; it lives in this state until dismissed.
  const [shown, setShown] = useState<Shown | null>(null);
  const [copied, setCopied] = useState<"idle" | "copied" | "failed">("idle");

  const load = useCallback(async () => {
    setError(null);
    try {
      const [u, i] = await Promise.all([listTeamUsers(baseUrl, authFetch), listTeamInvites(baseUrl, authFetch)]);
      setUsers(u);
      setInvites(i);
    } catch (err: unknown) {
      setError(requestErrorMessage(err));
    }
  }, [authFetch, baseUrl]);

  useEffect(() => {
    void load();
  }, [load]);

  const act = async (key: string, fn: () => Promise<unknown>) => {
    setBusy(key);
    setError(null);
    try {
      await fn();
      await load();
    } catch (err: unknown) {
      setError(requestErrorMessage(err));
    } finally {
      setBusy(null);
    }
  };

  const show = (issued: IssuedLink, label: string) => {
    setShown({ link: inviteLink(window.location.origin, issued.token), label, expires: formatServerTimestamp(issued.expires_at) });
    setCopied("idle");
  };

  const invite = (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!email.trim()) return;
    void act("invite", async () => {
      const issued = await createTeamInvite(baseUrl, authFetch, email, role);
      show(issued, `Invite for ${issued.email} as ${issued.role}`);
      setEmail("");
    });
  };

  const reset = (user: TeamUser) => {
    if (!window.confirm(`Create a password reset link for ${user.email}? Any earlier reset link for them stops working.`)) return;
    void act(`reset-${user.id}`, async () => show(await issuePasswordReset(baseUrl, authFetch, user.id), `Password reset for ${user.email}`));
  };

  const toggleActive = (user: TeamUser) => {
    if (user.is_active && !window.confirm(`Deactivate ${user.email}? They are signed out at once and cannot sign in until reactivated.`)) return;
    void act(`active-${user.id}`, () => updateTeamUser(baseUrl, authFetch, user.id, { is_active: !user.is_active }));
  };

  const copy = async () => {
    if (!shown) return;
    try {
      await navigator.clipboard.writeText(shown.link);
      setCopied("copied");
    } catch {
      setCopied("failed");
    }
  };

  return (
    <Card title="Team">
      <p className="text-[12px] text-muted-foreground">Invite teammates with a one-time link you share yourself. Links expire after 7 days (password resets after 24 hours).</p>

      <form onSubmit={invite} className="mt-3 grid gap-3 @lg:grid-cols-[1fr_180px_auto] @lg:items-end">
        <label className="text-[12px]">
          <span className="caps">Email</span>
          <input type="email" required value={email} onChange={(e) => setEmail(e.target.value)} placeholder="colleague@cafirm.com" className={fieldCls} />
        </label>
        <label className="text-[12px]">
          <span className="caps">Role</span>
          <select value={role} onChange={(e) => setRole(e.target.value as PlanningRole)} className={fieldCls} title={ROLE_HINTS[role]}>
            {TEAM_ROLES.map((r) => (
              <option key={r} value={r}>
                {r}
              </option>
            ))}
          </select>
        </label>
        <button type="submit" disabled={busy === "invite" || !email.trim()} className={primaryBtn}>
          {busy === "invite" ? "Creating…" : "Create invite link"}
        </button>
      </form>
      <p className="mt-1 text-[11px] text-muted-foreground">{ROLE_HINTS[role]}.</p>

      {shown && (
        <div role="alert" className="mt-3 space-y-2 rounded-md border border-amber-600/60 bg-amber-500/10 p-3 text-[13px]">
          <div className="font-semibold">{shown.label}. Copy this link now; it is shown only once.</div>
          <code data-testid="team-issued-link" className="mono block break-all rounded border bg-background p-2 text-[12px]">{shown.link}</code>
          <div className="flex flex-wrap items-center gap-2">
            <button type="button" onClick={() => void copy()} className={quietBtn}>
              {copied === "copied" ? "Copied" : "Copy link"}
            </button>
            <button type="button" onClick={() => setShown(null)} className={quietBtn}>
              Done
            </button>
            <span className="text-[11px] text-muted-foreground">Expires {shown.expires}</span>
            {copied === "failed" && <span className="text-[11px] text-rose-400">Copy failed. Select the link and copy it manually.</span>}
          </div>
        </div>
      )}

      {error && (
        <div role="alert" className="mt-3 rounded-md border border-rose-700/60 bg-rose-500/10 p-3 text-[13px]">
          {error}
        </div>
      )}

      <div className="mt-4 overflow-x-auto rounded-md border">
        <table className="w-full min-w-[36rem] border-collapse">
          <caption className="sr-only">Team members</caption>
          <thead>
            <tr>
              <Th>Email</Th>
              <Th>Role</Th>
              <Th>Status</Th>
              <Th right>
                <span className="sr-only">Actions</span>
              </Th>
            </tr>
          </thead>
          <tbody>
            {users.map((u) => {
              const self = u.email === currentEmail;
              return (
                <tr key={u.id} className="border-t">
                  <Td>
                    {u.email}
                    {self && <span className="ml-2 text-[11px] text-muted-foreground">(you)</span>}
                  </Td>
                  <Td>
                    <select
                      aria-label={`Role for ${u.email}`}
                      value={u.role}
                      disabled={self || busy !== null}
                      onChange={(e) => void act(`role-${u.id}`, () => updateTeamUser(baseUrl, authFetch, u.id, { role: e.target.value as PlanningRole }))}
                      className="rounded-md border bg-background px-2 py-1 text-[13px] disabled:opacity-60"
                    >
                      {TEAM_ROLES.map((r) => (
                        <option key={r} value={r}>
                          {r}
                        </option>
                      ))}
                    </select>
                  </Td>
                  <Td>
                    <span className={cn("rounded-full border px-2 py-0.5 text-[11px] font-semibold", u.is_active ? "border-emerald-600/50 text-emerald-400" : "text-muted-foreground")}>
                      {u.is_active ? "Active" : "Deactivated"}
                    </span>
                  </Td>
                  <Td right>
                    {!self && (
                      <span className="inline-flex gap-2">
                        {u.is_active && (
                          <button type="button" disabled={busy !== null} onClick={() => reset(u)} className={quietBtn}>
                            Reset password
                          </button>
                        )}
                        <button type="button" disabled={busy !== null} onClick={() => toggleActive(u)} className={quietBtn}>
                          {u.is_active ? "Deactivate" : "Reactivate"}
                        </button>
                      </span>
                    )}
                  </Td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>

      <div className="mt-4">
        <div className="caps mb-2">Pending invites</div>
        {invites.length === 0 ? (
          <Empty text="No pending invites." />
        ) : (
          <ul className="divide-y rounded-md border">
            {invites.map((i) => (
              <li key={i.id} className="flex flex-wrap items-center justify-between gap-2 px-3 py-2 text-[13px]">
                <span>
                  {i.email} <span className="text-muted-foreground">· {i.role} · expires {formatServerTimestamp(i.expires_at)}</span>
                </span>
                <button type="button" disabled={busy !== null} onClick={() => void act(`revoke-${i.id}`, () => revokeTeamInvite(baseUrl, authFetch, i.id))} className={quietBtn}>
                  Revoke
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>
    </Card>
  );
}
