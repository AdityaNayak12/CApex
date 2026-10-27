import { tallyBindingLabel } from "../audit-api";
import type { Entity } from "../types";

interface EntityTallyBindingProps {
  entity: Pick<Entity, "tally_company_guid" | "tally_company_name">;
}

export default function EntityTallyBinding({ entity }: EntityTallyBindingProps) {
  const linked = Boolean(entity.tally_company_guid || entity.tally_company_name);
  return (
    <span
      title={linked ? "This client is linked to a Tally company via the Tally connector" : "No Tally company is linked to this client yet"}
      className={`px-2.5 py-0.5 rounded-full text-xs font-semibold border ${
        linked
          ? "bg-emerald-950 border-emerald-800/60 text-emerald-300"
          : "bg-slate-900 border-slate-700 text-slate-400"
      }`}
    >
      {tallyBindingLabel(entity)}
    </span>
  );
}
