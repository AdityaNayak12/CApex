import { useEffect, useRef } from "react";
import type { Exception, PlanningRole } from "../types";
import { canWriteAudit } from "../permissions";
import { formatSeverity, ruleLabel } from "../utils";

interface ExceptionDrawerProps {
  selectedException: Exception | null;
  noteText: string;
  updatingExcId: number | null;
  onClose: () => void;
  onNoteChange: (value: string) => void;
  onUpdateStatus: (exceptionId: number, status: string, notes: string | null) => void;
  role: PlanningRole | null;
}

export default function ExceptionDrawer({
  selectedException,
  noteText,
  updatingExcId,
  onClose,
  onNoteChange,
  onUpdateStatus,
  role,
}: ExceptionDrawerProps) {
  const closeButtonRef = useRef<HTMLButtonElement>(null);
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;
  const canWrite = canWriteAudit(role);
  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null;
    closeButtonRef.current?.focus();
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === "Escape") onCloseRef.current();
    };
    document.addEventListener("keydown", closeOnEscape);
    return () => {
      document.removeEventListener("keydown", closeOnEscape);
      previous?.focus();
    };
  }, [selectedException?.id]);

  if (!selectedException) return null;

  return (
    <div className="workpaper-backdrop fixed inset-0 z-50 flex justify-end" role="presentation">
      <div className="w-full max-w-xl bg-slate-900 border-l border-slate-800 h-full flex flex-col p-6 shadow-2xl overflow-y-auto" role="dialog" aria-modal="true" aria-labelledby="exception-drawer-title">
        <div className="flex justify-between items-center pb-4 border-b border-slate-800 mb-6">
          <div>
            <span className="text-xxs font-bold uppercase tracking-wider text-indigo-400 bg-indigo-950 border border-indigo-800/60 px-2.5 py-0.5 rounded-full">
              Audit Workpaper Review
            </span>
            <h3 id="exception-drawer-title" className="text-xl font-bold text-white mt-2 m-0">Exception #{selectedException.id}</h3>
          </div>
          <button
            ref={closeButtonRef}
            type="button"
            onClick={onClose}
            aria-label="Close exception drawer"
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

          {(selectedException.explanation || selectedException.suggested_action || selectedException.professional_reference) && (
            <div className="space-y-3 rounded-xl border border-slate-800 bg-slate-950/60 p-4 text-xs">
              {selectedException.explanation && <p className="m-0 text-slate-200"><span className="font-semibold text-slate-400">Explanation: </span>{selectedException.explanation}</p>}
              {selectedException.suggested_action && <p className="m-0 text-slate-200"><span className="font-semibold text-slate-400">Suggested action: </span>{selectedException.suggested_action}</p>}
              {selectedException.professional_reference && <p className="m-0 text-slate-200"><span className="font-semibold text-slate-400">Reference: </span>{selectedException.professional_reference}</p>}
              {selectedException.fingerprint && <p className="m-0 break-all font-mono text-xxs text-slate-500">Fingerprint: {selectedException.fingerprint}</p>}
            </div>
          )}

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
              disabled={!canWrite}
              aria-readonly={!canWrite}
              placeholder="Enter auditor review notes, justification, or board resolution details..."
              className="w-full bg-slate-950 border border-slate-800 rounded-xl p-3 text-xs text-slate-100 placeholder-slate-600 focus:outline-none focus:border-indigo-500 transition-colors"
            />
          </div>

          {/* REVIEW STATUS ACTION BUTTONS */}
          <div>
            <h4 className="text-xs font-semibold uppercase tracking-wider text-slate-400 mb-2">Update Review State</h4>
            <div className="grid grid-cols-2 gap-3 md:grid-cols-3">
              {canWrite && (selectedException.rule_name.startsWith("FOR-")
                ? [["open", "Open"], ["assigned", "Assign"], ["investigating", "Investigate"], ["client_query", "Client query"], ["resolved", "Resolve"], ["accepted_risk", "Accept risk"], ["false_positive", "False positive"]]
                : [["PENDING", "Set pending"], ["REVIEWED", "Mark reviewed"], ["CLEARED", "Clear exception"]]
              ).map(([state, label]) => (
                <button
                  key={state}
                  onClick={() => onUpdateStatus(selectedException.id, state, noteText)}
                  disabled={updatingExcId === selectedException.id}
                  className={`min-h-11 rounded-xl px-2 py-2.5 text-xs font-bold border transition-all cursor-pointer ${selectedException.status === state ? "bg-indigo-900/80 border-indigo-600 text-indigo-200" : "bg-slate-950 border-slate-800 text-slate-400 hover:bg-indigo-950/40"}`}
                >
                  {label}
                </button>
              ))}
              {!canWrite && <p className="col-span-full m-0 text-xs text-slate-500">Read-only for this role · Current state: {selectedException.status}</p>}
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
