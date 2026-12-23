import { useState } from "react";
import { AlertTriangle } from "lucide-react";
import { useSession } from "./session";
import { useToast } from "./toast";
import { setTallyRollforwardOverride } from "../audit-api";
import { canManageConnector } from "../permissions";
import { BASE_URL, requestErrorMessage } from "../utils";

const button = "rounded-md border px-3 py-2 text-[13px] font-semibold hover:bg-elevated disabled:opacity-60";

/** A connector sync refused because ledgers do not roll forward, and the approver's one-time leave to import the next. */
export default function TallyRollforwardReview() {
  const { authFetch, user, activeEntity, refresh } = useSession();
  const { toast } = useToast();
  const [saving, setSaving] = useState(false);
  const rejection = activeEntity?.tally_rollforward_rejection;
  if (!activeEntity || !rejection) return null;
  const override = activeEntity.tally_rollforward_override;
  const canApprove = canManageConnector(user?.role ?? null);

  const toggle = async (allow: boolean) => {
    setSaving(true);
    try {
      await setTallyRollforwardOverride(BASE_URL, authFetch, activeEntity.id, allow);
      await refresh();
      toast(allow ? "Next sync will import" : "Leave withdrawn", allow ? "Run the connector again for this year." : "The next sync is checked as usual.");
    } catch (err: unknown) {
      toast("Could not change the override", requestErrorMessage(err), "info");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div role="alert" className="space-y-2 rounded-md border border-high/30 bg-high/10 p-3 text-[12px]">
      <div className="flex items-center gap-2 text-[13px] font-semibold text-high">
        <AlertTriangle className="size-4" /> Last sync refused: {rejection.ledger_count} ledger{rejection.ledger_count === 1 ? "" : "s"} do not roll forward
      </div>
      <p className="text-muted-foreground">
        For {rejection.period_start} to {rejection.period_end}, opening balance plus vouchers did not give Tally's closing balance.
        A voucher, a line or a period may be missing. Check these in Tally before importing.
      </p>
      <div className="max-h-48 overflow-auto rounded border">
        <table className="w-full text-left">
          <thead className="text-muted-foreground">
            <tr><th className="px-2 py-1">Ledger</th><th className="px-2 py-1 text-right">Opening</th><th className="px-2 py-1 text-right">Vouchers</th><th className="px-2 py-1 text-right">Closing</th><th className="px-2 py-1 text-right">Difference</th></tr>
          </thead>
          <tbody className="mono">
            {rejection.ledgers.map((row) => (
              <tr key={row.ledger} className="border-t">
                <td className="px-2 py-1 font-sans">{row.ledger}</td>
                <td className="px-2 py-1 text-right">{row.opening}</td>
                <td className="px-2 py-1 text-right">{row.vouchers}</td>
                <td className="px-2 py-1 text-right">{row.closing}</td>
                <td className="px-2 py-1 text-right">{row.difference}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {rejection.unmatched_names?.length ? (
        <div>
          <p className="text-muted-foreground">Vouchers also use these names, which match no ledger:</p>
          <ul className="mono max-h-32 overflow-auto whitespace-pre">
            {rejection.unmatched_names.map((name) => <li key={name}>"{name}"</li>)}
          </ul>
        </div>
      ) : null}
      {rejection.ledger_count > rejection.ledgers.length && <p className="text-muted-foreground">Showing the {rejection.ledgers.length} largest differences.</p>}
      {override ? (
        <div className="flex flex-wrap items-center gap-2">
          <span>{override.by} allowed the next sync to import anyway. Run the connector again for this year.</span>
          {canApprove && <button type="button" className={button} disabled={saving} onClick={() => void toggle(false)}>Withdraw</button>}
        </div>
      ) : canApprove ? (
        <button type="button" className={button} disabled={saving} onClick={() => void toggle(true)}>Allow the next sync to import anyway</button>
      ) : (
        <p className="text-muted-foreground">An admin, partner or manager can allow the next sync to import anyway.</p>
      )}
    </div>
  );
}
