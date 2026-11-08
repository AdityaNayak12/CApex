import { Shell } from "../components/shell";
import { useTheme } from "../components/theme";
import { useSession } from "../components/session";
import { Card, PageHeader } from "../components/ui/bits";
import { cn } from "@/lib/utils";
import { Moon, Sun } from "lucide-react";
import ConnectorSettings from "../components/ConnectorSettings";
import TeamSettings from "../components/TeamSettings";
import YourData from "../components/YourData";
import { canManageTeam } from "../lib/live/team";
import { canManageConnector } from "../permissions";
import { logoutEverywhere } from "../audit-api";
import { useToast } from "../components/toast";
import { BASE_URL, requestErrorMessage } from "../utils";

export default function SettingsPage() {
  const { theme, toggle } = useTheme();
  const { authFetch, user, logout } = useSession();
  const { toast } = useToast();
  const signOutEverywhere = async () => {
    if (!window.confirm("Sign out on every device, including this one?")) return;
    try {
      await logoutEverywhere(BASE_URL, authFetch);
      logout();
    } catch (err: unknown) {
      toast("Could not sign out everywhere", requestErrorMessage(err), "info");
    }
  };
  const role = user?.role ?? null;
  return (
    <Shell>
      <PageHeader eyebrow={user?.organization_name ?? "Settings"} title="Settings" />
      <div className="grid gap-4 xl:grid-cols-2">
        <Card title="Appearance">
          <div className="grid grid-cols-2 gap-2">
            {(["dark", "light"] as const).map((t) => (
              <button key={t} onClick={() => theme !== t && toggle()} className={cn("flex items-center justify-center gap-2 rounded-md border px-3 py-3 text-[13px] capitalize", theme === t ? "border-teal bg-teal/10 font-semibold text-teal" : "hover:bg-elevated")}>
                {t === "dark" ? <Moon className="size-4" /> : <Sun className="size-4" />} {t}
              </button>
            ))}
          </div>
          <p className="mt-3 text-[12px] text-muted-foreground">Palette: #222831 · #31363F · #76ABAE · #EEEEEE</p>
        </Card>
        <Card title="Profile">
          <dl className="space-y-2 text-[13px]">
            <div className="flex justify-between">
              <dt className="text-muted-foreground">Email</dt>
              <dd>{user?.email ?? "—"}</dd>
            </div>
            <div className="flex justify-between">
              <dt className="text-muted-foreground">Role</dt>
              <dd className="capitalize">{user?.role ?? "—"}</dd>
            </div>
            <div className="flex justify-between">
              <dt className="text-muted-foreground">Firm</dt>
              <dd>{user?.organization_name ?? "—"}</dd>
            </div>
          </dl>
          <button type="button" onClick={() => void signOutEverywhere()} className="mt-4 rounded-md border px-3 py-1.5 text-[12px] hover:bg-elevated">
            Sign out everywhere
          </button>
        </Card>
        {user?.email && <YourData baseUrl={BASE_URL} authFetch={authFetch} email={user.email} onClosed={logout} />}
      </div>
      {canManageTeam(role) && (
        <div className="mt-4">
          <TeamSettings baseUrl={BASE_URL} authFetch={authFetch} currentEmail={user?.email ?? null} />
        </div>
      )}
      {canManageConnector(role) && (
        <div className="mt-4">
          <ConnectorSettings baseUrl={BASE_URL} authFetch={authFetch} role={role} />
        </div>
      )}
    </Shell>
  );
}
