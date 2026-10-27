import { Shell } from "../components/shell";
import { useTheme } from "../components/theme";
import { Card, Chip, PageHeader, Pill } from "../components/ui/bits";
import { currentUser, firm } from "../lib/mock";
import { cn } from "@/lib/utils";
import { Moon, Sun } from "lucide-react";
import ConnectorSettings from "../components/ConnectorSettings";
import { useSession } from "../components/session";
import { canManageConnector } from "../permissions";
import { BASE_URL } from "../utils";

export default function SettingsPage() {
  const { theme, toggle } = useTheme();
  const { authFetch, user } = useSession();
  const role = user?.role ?? null;
  return (
    <Shell>
      <PageHeader eyebrow={firm.name} title="Settings" desc="Firm-level configuration. Rule packs and adapters are versioned; changes apply to new scrutiny runs only." />
      <div className="grid gap-4 xl:grid-cols-3">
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
              <dt className="text-muted-foreground">Name</dt>
              <dd>{currentUser.name}</dd>
            </div>
            <div className="flex justify-between">
              <dt className="text-muted-foreground">Role</dt>
              <dd>
                <Pill state="teal">{currentUser.role}</Pill>
              </dd>
            </div>
            <div className="flex justify-between">
              <dt className="text-muted-foreground">Email</dt>
              <dd>{currentUser.email}</dd>
            </div>
            <div className="flex justify-between">
              <dt className="text-muted-foreground">MFA</dt>
              <dd>
                <Pill state="pass">enabled</Pill>
              </dd>
            </div>
          </dl>
        </Card>
        <Card title="Adapters & rule packs">
          <ul className="space-y-1.5 text-[12px]">
            {[
              ["tally-xml", "v2.4.1"],
              ["gl-xlsx", "v1.3.2"],
              ["baseline-xlsx", "v1.2.0"],
              ["bank-generic", "v1.0.3"],
              ["gst-2b / 1 / 3b", "v1.1.0"],
              ["core rules", "v2.4.1"],
              ["compliance rules", "v1.2.0"],
              ["manufacturing rules", "v1.0.4"],
              ["forensic rules", "v1.3.0"],
            ].map(([k, v]) => (
              <li key={k} className="flex items-center justify-between">
                <span>{k}</span>
                <Chip>{v}</Chip>
              </li>
            ))}
          </ul>
          <p className="mt-3 text-[11px] text-muted-foreground">File-based adapters only. No live SAP, Zoho, GST portal or bank connections in this release.</p>
        </Card>
      </div>
      {canManageConnector(role) && (
        <div className="mt-4">
          <ConnectorSettings baseUrl={BASE_URL} authFetch={authFetch} role={role} />
        </div>
      )}
    </Shell>
  );
}
