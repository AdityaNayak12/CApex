import type { Exception } from "../types";
import { formatSeverity, ruleLabel } from "../utils";

interface ExceptionDrawerProps {
  selectedException: Exception | null;
  noteText: string;
  updatingExcId: number | null;
  onClose: () => void;
  onNoteChange: (value: string) => void;
  onUpdateStatus: (exceptionId: number, status: string, notes: string | null) => void;
}

export default function ExceptionDrawer({
  selectedException,
  noteText,
  updatingExcId,
  onClose,
  onNoteChange,
  onUpdateStatus,
}: ExceptionDrawerProps) {
  if (!selectedException) return null;

  return (
    <div className="workpaper-backdrop fixed inset-0 z-50 flex justify-end">
      <div className="w-full max-w-xl bg-slate-900 border-l border-slate-800 h-full flex flex-col p-6 shadow-2xl overflow-y-auto">
        <div className="flex justify-between items-center pb-4 border-b border-slate-800 mb-6">
          <div>
            <span className="text-xxs font-bold uppercase tracking-wider text-indigo-400 bg-indigo-950 border border-indigo-800/60 px-2.5 py-0.5 rounded-full">
              Audit Workpaper Review
            </span>
            <h3 className="text-xl font-bold text-white mt-2 m-0">Exception #{selectedException.id}</h3>
          </div>
          <button
            onClick={onClose}
            className="text-slate-400 hover:text-slate-200 text-2xl font-bold focus:outline-none cursor-pointer"
          >
            &times;
          </button>
        </div>

        <div className="space-y-6 flex-1">

          {/* DETAILS CARD */}
          <div className="bg-slate-950/60 rounded-xl border border-slate-800 p-4 space-y-3">
            <div className="flex justify-between items-center text-xs">
              <span className="text-slate-400 font-semibold">Scope:</span>
              {selectedException.ledger_account_name ? (
                <span className="font-bold text-slate-100">{selectedException.ledger_account_name}</span>
              ) : (
                <span className="inline-flex items-center px-2 py-0.5 rounded-full text-xxs font-bold uppercase tracking-wider text-slate-300 bg-slate-800 border border-slate-700">
                  Entity-wide
                </span>
              )}
            </div>
            <div className="flex justify-between items-center text-xs">
              <span className="text-slate-400 font-semibold">Rule Triggered:</span>
              <span className="font-bold text-indigo-300 text-right">
                {ruleLabel(selectedException.rule_name)}
                <span className="block text-xxs font-normal text-slate-500">{selectedException.rule_name}</span>
              </span>
            </div>
            <div className="flex justify-between items-center text-xs">
              <span className="text-slate-400 font-semibold">Severity:</span>
              <span className="font-bold uppercase text-rose-400">
                {formatSeverity(selectedException.severity)}
              </span>
            </div>
          </div>

          {/* MESSAGE */}
          <div>
            <h4 className="text-xs font-semibold uppercase tracking-wider text-slate-400 mb-2">Audit Observation Description</h4>
            <div className="bg-slate-950 border border-slate-800 rounded-xl p-4 text-xs text-slate-200 leading-relaxed font-mono">
              {selectedException.message}
            </div>
          </div>

          {/* AUDITOR NOTES INPUT */}
          <div>
            <h4 className="text-xs font-semibold uppercase tracking-wider text-slate-400 mb-2">Auditor Notes & Justification</h4>
            <textarea
              rows={4}
              value={noteText}
              onChange={(e) => onNoteChange(e.target.value)}
              placeholder="Enter auditor review notes, justification, or board resolution details..."
              className="w-full bg-slate-950 border border-slate-800 rounded-xl p-3 text-xs text-slate-100 placeholder-slate-600 focus:outline-none focus:border-indigo-500 transition-colors"
            />
          </div>

          {/* REVIEW STATUS ACTION BUTTONS */}
          <div>
            <h4 className="text-xs font-semibold uppercase tracking-wider text-slate-400 mb-2">Update Review State</h4>
            <div className="grid grid-cols-3 gap-3">
              <button
                onClick={() => onUpdateStatus(selectedException.id, "PENDING", noteText)}
                disabled={updatingExcId === selectedException.id}
                className={`py-2.5 rounded-xl text-xs font-bold border transition-all cursor-pointer ${
                  selectedException.status === "PENDING"
                    ? "bg-slate-800 border-slate-600 text-slate-100"
                    : "bg-slate-950 border-slate-800 text-slate-400 hover:bg-slate-850"
                }`}
              >
                Set Pending
              </button>

              <button
                onClick={() => onUpdateStatus(selectedException.id, "REVIEWED", noteText)}
                disabled={updatingExcId === selectedException.id}
                className={`py-2.5 rounded-xl text-xs font-bold border transition-all cursor-pointer ${
                  selectedException.status === "REVIEWED"
                    ? "bg-indigo-900/80 border-indigo-600 text-indigo-200"
                    : "bg-slate-950 border-slate-800 text-slate-400 hover:bg-indigo-950/40"
                }`}
              >
                Mark Reviewed
              </button>

              <button
                onClick={() => onUpdateStatus(selectedException.id, "CLEARED", noteText)}
                disabled={updatingExcId === selectedException.id}
                className={`py-2.5 rounded-xl text-xs font-bold border transition-all cursor-pointer ${
                  selectedException.status === "CLEARED"
                    ? "bg-emerald-900/80 border-emerald-600 text-emerald-200"
                    : "bg-slate-950 border-slate-800 text-slate-400 hover:bg-emerald-950/40"
                }`}
              >
                Clear Exception
              </button>
            </div>
          </div>

        </div>

        <div className="pt-6 border-t border-slate-800 flex justify-end">
          <button
            onClick={onClose}
            className="bg-indigo-600 hover:bg-indigo-500 text-white font-bold px-5 py-2.5 rounded-xl text-xs transition-all shadow-lg shadow-indigo-950/50 cursor-pointer"
          >
            Close Workpaper
          </button>
        </div>
      </div>
    </div>
  );
}
