import { useId, useState } from "react";
import { useSession } from "./session";
import { useToast } from "./toast";
import { Card } from "./ui/bits";
import { createEngagement, createEntity } from "../audit-api";
import { branchEngagementId, branchesOf, fiscalYearLabel } from "../lib/live/session";
import { canWriteAudit } from "../permissions";
import { BASE_URL, requestErrorMessage } from "../utils";

// Head office and each branch are entities under the client (the group), each with its own books and engagement.
export function BranchSettings() {
  const { authFetch, user, entities, engagements, activeEntity, activeEngagement, setActiveEngagementId, refresh } = useSession();
  const { toast } = useToast();
  const ids = { name: useId(), gstin: useId(), tan: useId() };
  const [name, setName] = useState("");
  const [gstin, setGstin] = useState("");
  const [tan, setTan] = useState("");
  const [saving, setSaving] = useState(false);
  if (!activeEntity) return null;

  const group = activeEntity.parent_entity_id ? entities.find((e) => e.id === activeEntity.parent_entity_id) : null;
  if (activeEntity.parent_entity_id) {
    return (
      <Card title="Branches">
        <p className="text-[13px]">
          {activeEntity.name} is a branch of <span className="font-semibold">{group?.name ?? "its group"}</span>. Pick the group in the engagement list to read every branch together.
        </p>
      </Card>
    );
  }

  const branches = branchesOf(entities, activeEntity.id);
  const canWrite = canWriteAudit(user?.role ?? null);
  const fy = fiscalYearLabel(activeEngagement?.period_start, activeEngagement?.period_end);

  const addBranch = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!name.trim()) return toast("Name the branch", "For example: Head office, or Pune branch.", "info");
    setSaving(true);
    try {
      const branch = await createEntity(BASE_URL, authFetch, {
        name: name.trim(),
        // A branch starts with the group's materiality, sector and rule pack; each can be changed on the branch.
        materiality_threshold: Number(activeEntity.materiality_threshold),
        parent_entity_id: activeEntity.id,
        ...(gstin.trim() ? { gstin: gstin.trim().toUpperCase() } : {}),
        ...(tan.trim() ? { tan: tan.trim().toUpperCase() } : {}),
        ...(activeEntity.sector ? { sector: activeEntity.sector } : {}),
        ...(activeEntity.rule_pack ? { rule_pack: activeEntity.rule_pack } : {}),
      });
      // All branches share the group's financial year, so the branch gets an engagement for the same period.
      if (activeEngagement) {
        // Stay on the group: with nothing pinned, the session would default to the newest engagement, the branch's.
        setActiveEngagementId(activeEngagement.id);
        await createEngagement(BASE_URL, authFetch, {
          entity_id: branch.id,
          name: [branch.name, fy].filter(Boolean).join(" · "),
          ...(activeEngagement.period_start ? { period_start: activeEngagement.period_start } : {}),
          ...(activeEngagement.period_end ? { period_end: activeEngagement.period_end } : {}),
        });
      }
      await refresh();
      setName("");
      setGstin("");
      setTan("");
      toast("Branch added", branch.name);
    } catch (err: unknown) {
      toast("Could not add the branch", requestErrorMessage(err), "info");
    } finally {
      setSaving(false);
    }
  };

  return (
    <Card title="Branches">
      <p className="text-[12px] text-muted-foreground">
        Add the head office and each branch that keeps its own books. All of them share the company's PAN{activeEntity.pan ? ` (${activeEntity.pan})` : branches.find((b) => b.pan) ? ` (${branches.find((b) => b.pan)?.pan})` : ""}. Each is imported and scrutinised on its own; picking {activeEntity.name} in the engagement list reads them together.
      </p>
      {branches.length > 0 && (
        <table className="mt-3 w-full text-[13px]">
          <thead>
            <tr className="border-b text-left text-[11px] text-muted-foreground">
              <th className="py-1.5 pr-3 font-medium">Branch</th>
              <th className="py-1.5 pr-3 font-medium">GSTIN</th>
              <th className="py-1.5 pr-3 font-medium">PAN</th>
              <th className="py-1.5 pr-3 font-medium">TAN</th>
              <th className="py-1.5 pr-3 font-medium">Tally company</th>
              <th className="py-1.5 pr-3 font-medium">{fy ?? "Engagement"}</th>
            </tr>
          </thead>
          <tbody>
            {branches.map((b) => (
              <tr key={b.id} className="border-b last:border-0">
                <td className="py-1.5 pr-3 font-medium">{b.name}</td>
                <td className="mono py-1.5 pr-3">{b.gstin ?? "—"}</td>
                <td className="mono py-1.5 pr-3">{b.pan ?? "—"}</td>
                <td className="mono py-1.5 pr-3">{b.tan ?? "—"}</td>
                <td className="py-1.5 pr-3">{b.tally_company_name ?? "Not linked"}</td>
                <td className="py-1.5 pr-3">{activeEngagement && branchEngagementId(engagements, b.id, activeEngagement) !== null ? "Set up" : "None"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {canWrite && (
        <form onSubmit={addBranch} className="mt-3 grid gap-2 @lg:grid-cols-[1fr_180px_130px_auto] @lg:items-end">
          <div>
            <label htmlFor={ids.name} className="caps">Branch name</label>
            <input id={ids.name} value={name} onChange={(e) => setName(e.target.value)} placeholder="Head office" className="mt-1 w-full rounded-md border bg-background px-3 py-2 text-sm" />
          </div>
          <div>
            <label htmlFor={ids.gstin} className="caps">GSTIN</label>
            <input id={ids.gstin} value={gstin} onChange={(e) => setGstin(e.target.value)} placeholder="Optional" className="mono mt-1 w-full rounded-md border bg-background px-3 py-2 text-sm" />
          </div>
          <div>
            <label htmlFor={ids.tan} className="caps">TAN</label>
            <input id={ids.tan} value={tan} onChange={(e) => setTan(e.target.value)} placeholder="Optional" className="mono mt-1 w-full rounded-md border bg-background px-3 py-2 text-sm" />
          </div>
          <button type="submit" disabled={saving} className="rounded-md bg-teal px-3 py-2 text-[13px] font-semibold text-ink-900 hover:bg-teal/90 disabled:opacity-60">
            {saving ? "Adding…" : "Add branch"}
          </button>
        </form>
      )}
    </Card>
  );
}
