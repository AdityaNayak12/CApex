import { useState } from "react";
import { Shell } from "../components/shell";
import { useTheme } from "../components/theme";
import { useSession } from "../components/session";
import { Card, PageHeader } from "../components/ui/bits";
import { cn } from "@/lib/utils";
import { Moon, Sun } from "lucide-react";
import TeamSettings from "../components/TeamSettings";
import { BranchSettings } from "../components/BranchSettings";
import { ClientContactSettings, FirmEmailSettings } from "../components/RequestContactSettings";
import { canManageTeam } from "../lib/live/team";
import { canWriteAudit } from "../permissions";
import { updateEntity } from "../audit-api";
import { RULE_PACKS, parseMateriality, rulePackError } from "../lib/live/setup";
import { useToast } from "../components/toast";
import { BASE_URL, requestErrorMessage } from "../utils";

export default function SettingsPage() {
  const { theme, toggle } = useTheme();
  const { authFetch, user, activeEntity, refresh } = useSession();
  const { toast } = useToast();
  const [savingPack, setSavingPack] = useState(false);
  const setRulePack = async (value: string) => {
    if (!activeEntity) return;
    setSavingPack(true);
    try {
      await updateEntity(BASE_URL, authFetch, activeEntity.id, { rule_pack: value || null });
      await refresh();
      toast("Rule pack saved", RULE_PACKS.find((p) => p.id === value)?.label ?? value);
    } catch (err: unknown) {
      toast("Could not change the rule pack", requestErrorMessage(err), "info");
    } finally {
      setSavingPack(false);
    }
  };
  // The draft is kept per entity so switching client shows that client's saved value.
  const [materialityDraft, setMaterialityDraft] = useState<{ entityId: number; text: string } | null>(null);
  const [savingMateriality, setSavingMateriality] = useState(false);
  const materialityText = activeEntity && materialityDraft?.entityId === activeEntity.id ? materialityDraft.text : String(activeEntity?.materiality_threshold ?? "");
  const saveMateriality = async () => {
    if (!activeEntity) return;
    const value = parseMateriality(materialityText);
    if (value === null) {
      toast("Check the materiality", "Enter an amount in ₹, for example 250000.", "info");
      return;
    }
    setSavingMateriality(true);
    try {
      await updateEntity(BASE_URL, authFetch, activeEntity.id, { materiality_threshold: value });
      await refresh();
      setMaterialityDraft(null);
      toast("Materiality saved", activeEntity.name);
    } catch (err: unknown) {
      toast("Could not change the materiality", requestErrorMessage(err), "info");
    } finally {
      setSavingMateriality(false);
    }
  };
  const role = user?.role ?? null;
  return (
    <Shell>
      <PageHeader eyebrow={user?.organization_name ?? "Settings"} title="Settings" />
      <div className="grid gap-4 @5xl:grid-cols-2">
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
        {activeEntity && (
          <Card title="Scrutiny rule pack">
            <label htmlFor="settings-rule-pack" className="caps">{activeEntity.name}</label>
            <select
              id="settings-rule-pack"
              value={activeEntity.rule_pack ?? ""}
              onChange={(e) => void setRulePack(e.target.value)}
              disabled={!canWriteAudit(role) || savingPack}
              className="mt-1 w-full rounded-md border bg-background px-3 py-2 text-sm disabled:opacity-60"
            >
              {RULE_PACKS.map((p) => (
                <option key={p.id} value={p.id} disabled={rulePackError(p.id, activeEntity.sector ?? "") !== null}>
                  {p.label}
                </option>
              ))}
            </select>
            <p className="mt-2 text-[12px] text-muted-foreground">An engagement keeps the pack pinned when it was created; new engagements use this one. Manufacturing needs the Manufacturing sector.</p>
          </Card>
        )}
        {activeEntity && (
          <Card title="Client materiality">
            <label htmlFor="settings-materiality" className="caps">{activeEntity.name}</label>
            <form
              className="mt-1 flex gap-2"
              onSubmit={(e) => {
                e.preventDefault();
                void saveMateriality();
              }}
            >
              <input
                id="settings-materiality"
                inputMode="decimal"
                value={materialityText}
                onChange={(e) => setMaterialityDraft({ entityId: activeEntity.id, text: e.target.value })}
                disabled={!canWriteAudit(role) || savingMateriality}
                placeholder="Amount in ₹"
                className="mono w-full rounded-md border bg-background px-3 py-2 text-sm disabled:opacity-60"
              />
              <button
                type="submit"
                disabled={!canWriteAudit(role) || savingMateriality || materialityDraft?.entityId !== activeEntity.id}
                className="rounded-md border px-3 py-2 text-[13px] font-semibold hover:bg-elevated disabled:opacity-60"
              >
                Save
              </button>
            </form>
            <p className="mt-2 text-[12px] text-muted-foreground">Scrutiny uses the engagement's performance materiality from Planning. This amount applies only when Planning has none.</p>
          </Card>
        )}
        {canWriteAudit(role) && <FirmEmailSettings />}
        <ClientContactSettings />
      </div>
      <div className="mt-4">
        <BranchSettings />
      </div>
      {canManageTeam(role) && (
        <div className="mt-4">
          <TeamSettings baseUrl={BASE_URL} authFetch={authFetch} currentEmail={user?.email ?? null} />
        </div>
      )}
    </Shell>
  );
}
