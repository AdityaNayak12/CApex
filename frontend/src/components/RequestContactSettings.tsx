import { useEffect, useState } from "react";
import { useSession } from "./session";
import { useToast } from "./toast";
import { Card } from "./ui/bits";
import { getFirmSettings, updateEntity, updateFirmSettings } from "../audit-api";
import { canWriteAudit } from "../permissions";
import { BASE_URL, requestErrorMessage } from "../utils";

const field = "mt-1 w-full rounded-md border bg-background px-3 py-2 text-sm disabled:opacity-60";
const save = "rounded-md border px-3 py-2 text-[13px] font-semibold hover:bg-elevated disabled:opacity-60";

/** The firm's official email document requests go out from: Gmail drafts open in this account. Admins change it. */
export function FirmEmailSettings() {
  const { authFetch, user } = useSession();
  const { toast } = useToast();
  const [email, setEmail] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const isAdmin = user?.role === "admin";

  useEffect(() => {
    getFirmSettings(BASE_URL, authFetch).then((f) => setEmail(f.email ?? "")).catch(() => setEmail(""));
  }, [authFetch]);

  const submit = async () => {
    setSaving(true);
    try {
      const saved = await updateFirmSettings(BASE_URL, authFetch, { email: email?.trim() || null });
      setEmail(saved.email ?? "");
      toast("Firm email saved", saved.email ?? "Cleared");
    } catch (err: unknown) {
      toast("Could not save the firm email", requestErrorMessage(err), "info");
    } finally {
      setSaving(false);
    }
  };

  return (
    <Card title="Firm email">
      <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); void submit(); }}>
        <input aria-label="Firm email" type="email" value={email ?? ""} onChange={(e) => setEmail(e.target.value)} disabled={!isAdmin || saving || email === null} placeholder="audit@yourfirm.in" className={field} />
        {isAdmin && <button type="submit" disabled={saving || email === null} className={save}>Save</button>}
      </form>
      <p className="mt-2 text-[12px] text-muted-foreground">Document requests open as Gmail drafts in this account, so sign in to it in your browser. {isAdmin ? "" : "Only an admin can change it."}</p>
    </Card>
  );
}

/** Who this client's document requests go to, by email or WhatsApp. */
export function ClientContactSettings() {
  const { authFetch, user, activeEntity, refresh } = useSession();
  const { toast } = useToast();
  const [draft, setDraft] = useState<{ entityId: number; name: string; email: string; phone: string } | null>(null);
  const [saving, setSaving] = useState(false);
  if (!activeEntity) return null;
  const value = draft?.entityId === activeEntity.id ? draft : { entityId: activeEntity.id, name: activeEntity.contact_name ?? "", email: activeEntity.contact_email ?? "", phone: activeEntity.contact_phone ?? "" };
  const set = (key: "name" | "email" | "phone", text: string) => setDraft({ ...value, [key]: text });
  const canWrite = canWriteAudit(user?.role ?? null);

  const submit = async () => {
    setSaving(true);
    try {
      await updateEntity(BASE_URL, authFetch, activeEntity.id, { contact_name: value.name.trim() || null, contact_email: value.email.trim() || null, contact_phone: value.phone.trim() || null });
      await refresh();
      setDraft(null);
      toast("Client contact saved", activeEntity.name);
    } catch (err: unknown) {
      toast("Could not save the client contact", requestErrorMessage(err), "info");
    } finally {
      setSaving(false);
    }
  };

  return (
    <Card title="Client contact for document requests">
      <form className="grid gap-2" onSubmit={(e) => { e.preventDefault(); void submit(); }}>
        <div className="caps">{activeEntity.name}</div>
        <input aria-label="Contact name" value={value.name} onChange={(e) => set("name", e.target.value)} disabled={!canWrite || saving} placeholder="Contact name" className={field} />
        <input aria-label="Contact email" type="email" value={value.email} onChange={(e) => set("email", e.target.value)} disabled={!canWrite || saving} placeholder="Email" className={field} />
        <input aria-label="Contact WhatsApp number" value={value.phone} onChange={(e) => set("phone", e.target.value)} disabled={!canWrite || saving} placeholder="WhatsApp number, for example +91 98200 12345" className={field} />
        {canWrite && (
          <div className="flex justify-end">
            <button type="submit" disabled={saving || draft?.entityId !== activeEntity.id} className={save}>Save</button>
          </div>
        )}
      </form>
    </Card>
  );
}
