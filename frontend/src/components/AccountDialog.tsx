import { useEffect, useState } from "react";
import { X } from "lucide-react";
import { useSession } from "./session";
import YourData from "./YourData";
import { Avatar } from "./ui/bits";
import { getMyAccount } from "../audit-api";
import { displayNameFromEmail, initialsFromUser } from "../lib/live/session";
import { ROLE_HINTS } from "../lib/live/team";
import { BASE_URL, requestErrorMessage } from "../utils";
import type { AccountDetails } from "../types";

const METHOD_LABELS: Record<string, string> = { password: "Email & password", google: "Google" };
const capitalise = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);

/** The signed-in user's own account details, plus the self-service privacy actions. */
export function AccountDialog({ onClose }: { onClose: () => void }) {
  const { authFetch, user, logout } = useSession();
  const [account, setAccount] = useState<AccountDetails | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let live = true;
    getMyAccount(BASE_URL, authFetch)
      .then((a) => live && setAccount(a))
      .catch((err: unknown) => live && setError(requestErrorMessage(err)));
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    document.addEventListener("keydown", onKey);
    return () => {
      live = false;
      document.removeEventListener("keydown", onKey);
    };
  }, [authFetch, onClose]);

  const email = account?.email ?? user?.email;
  const role = account?.role ?? user?.role;
  const since = account?.created_at ? new Date(account.created_at + (account.created_at.endsWith("Z") ? "" : "Z")) : null;
  const rows: [string, string][] = [
    ["Email", email ?? "—"],
    ["Role", role ? `${capitalise(role)} · ${ROLE_HINTS[role]}` : "—"],
    ["Firm", account?.organization_name ?? user?.organization_name ?? "—"],
    ["Sign-in", account?.sign_in_methods.map((m) => METHOD_LABELS[m] ?? m).join(", ") || "—"],
    ["Member since", since ? since.toLocaleDateString(undefined, { day: "numeric", month: "long", year: "numeric" }) : "—"],
  ];

  return (
    <div className="fixed inset-0 z-50 overflow-y-auto bg-black/50 py-[8vh]" onMouseDown={onClose}>
      <div role="dialog" aria-modal="true" aria-label="Account" className="card mx-auto w-[520px] max-w-[92vw] p-0 shadow-2xl" onMouseDown={(e) => e.stopPropagation()}>
        <div className="flex items-center justify-between border-b px-5 py-3">
          <h2 className="text-[14px] font-semibold">Account</h2>
          <button type="button" onClick={onClose} aria-label="Close" className="rounded-md p-1.5 hover:bg-elevated">
            <X className="size-4" />
          </button>
        </div>
        <div className="p-5">
          <div className="mb-4 flex items-center gap-3">
            <Avatar initials={initialsFromUser(email)} size={12} />
            <div className="min-w-0">
              <div className="truncate text-[15px] font-semibold">{displayNameFromEmail(email)}</div>
              <div className="truncate text-[12px] text-muted-foreground">{email}</div>
            </div>
          </div>
          {error && <p className="mb-3 text-[12px] text-rose-400">Could not load all details: {error}</p>}
          <dl className="space-y-2 text-[13px]">
            {rows.map(([k, v]) => (
              <div key={k} className="flex justify-between gap-4">
                <dt className="shrink-0 text-muted-foreground">{k}</dt>
                <dd className="text-right">{v}</dd>
              </div>
            ))}
          </dl>
        </div>
        {email && (
          <div className="border-t">
            <YourData baseUrl={BASE_URL} authFetch={authFetch} email={email} onClosed={logout} />
          </div>
        )}
      </div>
    </div>
  );
}
