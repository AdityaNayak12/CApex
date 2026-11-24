import { useState } from "react";
import { MEETING_LABELS, parseApprovers } from "../lib/live/financials";
import type { FsApprovalMeeting, FsDraft } from "../lib/live/financials";

const inputCls = "rounded-md border bg-elevated px-2 py-1.5 text-[12px] outline-none focus:ring-2 focus:ring-teal/50";

type RecordBody = { meeting: FsApprovalMeeting; approved_on: string; approvers: string[]; note?: string };

// Management's adoption of one released draft: shown when recorded, otherwise a short form for approvers.
export function ApprovalCell({ draft, canApprove, busy, onRecord, onWithdraw }: { draft: FsDraft; canApprove: boolean; busy: boolean; onRecord: (body: RecordBody) => Promise<boolean>; onWithdraw: () => void }) {
  const [open, setOpen] = useState(false);
  const [form, setForm] = useState({ meeting: "board_meeting" as FsApprovalMeeting, approved_on: new Date().toISOString().slice(0, 10), approvers: "", note: "" });
  const approval = draft.approval;
  const prefix = `approval-${draft.id}`;

  if (approval) {
    return (
      <div className="text-[12px]">
        <div>{MEETING_LABELS[approval.meeting]}, {new Date(`${approval.approved_on}T00:00:00`).toLocaleDateString()}</div>
        <div className="text-[11px] text-muted-foreground">{approval.approvers.join(", ")}{approval.note ? ` · ${approval.note}` : ""}</div>
        {canApprove && <button onClick={onWithdraw} disabled={busy} className="text-[11px] text-muted-foreground hover:text-critical">Withdraw</button>}
      </div>
    );
  }
  if (!canApprove) return <span className="text-[12px] text-muted-foreground">Not yet approved</span>;
  if (!open) return <button onClick={() => setOpen(true)} className="text-[12px] font-semibold text-teal">Record approval</button>;

  const names = parseApprovers(form.approvers);
  const submit = () =>
    void onRecord({ meeting: form.meeting, approved_on: form.approved_on, approvers: names, note: form.note.trim() || undefined }).then((ok) => ok && setOpen(false));
  return (
    <div className="flex min-w-64 flex-col gap-1 text-[12px]">
      <label htmlFor={`${prefix}-meeting`} className="sr-only">Approved at</label>
      <select id={`${prefix}-meeting`} value={form.meeting} onChange={(e) => setForm({ ...form, meeting: e.target.value as FsApprovalMeeting })} className={inputCls}>
        {Object.entries(MEETING_LABELS).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
      </select>
      <label htmlFor={`${prefix}-date`} className="sr-only">Date approved</label>
      <input id={`${prefix}-date`} type="date" value={form.approved_on} onChange={(e) => setForm({ ...form, approved_on: e.target.value })} className={inputCls} />
      <label htmlFor={`${prefix}-names`} className="sr-only">Approved by</label>
      <input id={`${prefix}-names`} value={form.approvers} onChange={(e) => setForm({ ...form, approvers: e.target.value })} placeholder="Approved by (names, comma-separated)" className={inputCls} />
      <label htmlFor={`${prefix}-note`} className="sr-only">Note</label>
      <input id={`${prefix}-note`} value={form.note} onChange={(e) => setForm({ ...form, note: e.target.value })} placeholder="Resolution or reference (optional)" className={inputCls} />
      <div className="flex gap-2">
        <button onClick={submit} disabled={busy || names.length === 0 || !form.approved_on} className="font-semibold text-teal disabled:opacity-50">Save</button>
        <button onClick={() => setOpen(false)} className="text-muted-foreground">Cancel</button>
      </div>
    </div>
  );
}
