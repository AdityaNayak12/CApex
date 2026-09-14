import React from "react";
import { PeriodDates, UploadSource } from "../types";

interface AddPeriodModalProps {
  isOpen: boolean;
  entityName: string;
  uploadSource: UploadSource;
  newPeriodDates: PeriodDates;
  onClose: () => void;
  onSelectSource: (source: UploadSource) => void;
  onPeriodDatesChange: (dates: PeriodDates) => void;
  onSubmitFile: (file: File) => void;
  onChooseXlsx: () => void;
}

export default function AddPeriodModal({
  isOpen,
  entityName,
  uploadSource,
  newPeriodDates,
  onClose,
  onSelectSource,
  onPeriodDatesChange,
  onSubmitFile,
  onChooseXlsx,
}: AddPeriodModalProps) {
  if (!isOpen) return null;

  return (
    <div className="fixed inset-0 bg-slate-950/80 backdrop-blur-sm flex items-center justify-center p-4 z-50">
      <div className="bg-slate-900 border border-slate-800 rounded-2xl max-w-md w-full p-6 shadow-2xl">
        <div className="flex justify-between items-center mb-4">
          <h3 className="text-lg font-bold text-white m-0">Add Financial Period for {entityName}</h3>
          <button onClick={onClose} className="text-slate-400 hover:text-slate-200 font-bold text-xl cursor-pointer">
            &times;
          </button>
        </div>

        {uploadSource === null ? (
          <div className="space-y-3">
            <p className="text-xs text-slate-400 mb-3">Select the data source to import ledger data:</p>
            
            <button
              onClick={() => onSelectSource("tally_xml")}
              className="w-full flex items-center gap-3 p-4 rounded-xl bg-slate-800 hover:bg-slate-700 border border-slate-700 transition-colors cursor-pointer text-left"
            >
              <div className="p-2 bg-indigo-500/20 text-indigo-400 rounded-lg">
                <svg className="w-5 h-5" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M10 20l4-16m4 4l4 4-4 4M6 16l-4-4 4-4" />
                </svg>
              </div>
              <div>
                <div className="font-bold text-slate-200 text-sm">Tally XML Export</div>
                <div className="text-xs text-slate-500">Import structured XML exported directly from Tally</div>
              </div>
            </button>
            
            <button
              onClick={onChooseXlsx}
              className="w-full flex items-center gap-3 p-4 rounded-xl bg-slate-800 hover:bg-slate-700 border border-slate-700 transition-colors cursor-pointer text-left"
            >
              <div className="p-2 bg-emerald-500/20 text-emerald-400 rounded-lg">
                <svg className="w-5 h-5" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M9 17v-2m3 2v-4m3 4v-6m2 10H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z" />
                </svg>
              </div>
              <div>
                <div className="font-bold text-slate-200 text-sm">Excel General Ledger (XLSX)</div>
                <div className="text-xs text-slate-500">Import a fixed canonical general-ledger spreadsheet</div>
              </div>
            </button>
            
          </div>
        ) : uploadSource === "tally_xml" ? (
          <div className="space-y-4">
            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="block text-xs font-semibold text-slate-300 mb-1">Period Start</label>
                <input
                  type="date"
                  value={newPeriodDates.start}
                  onChange={(e) => onPeriodDatesChange({ ...newPeriodDates, start: e.target.value })}
                  className="w-full bg-slate-950 border border-slate-800 rounded-xl px-3 py-2 text-xs text-slate-100 focus:outline-none focus:border-indigo-500"
                />
              </div>
              <div>
                <label className="block text-xs font-semibold text-slate-300 mb-1">Period End</label>
                <input
                  type="date"
                  value={newPeriodDates.end}
                  onChange={(e) => onPeriodDatesChange({ ...newPeriodDates, end: e.target.value })}
                  className="w-full bg-slate-950 border border-slate-800 rounded-xl px-3 py-2 text-xs text-slate-100 focus:outline-none focus:border-indigo-500"
                />
              </div>
            </div>

            <div>
              <label className="block text-xs font-semibold text-slate-300 mb-1">Tally XML Export File *</label>
              <input
                type="file"
                accept=".xml"
                onChange={(e) => {
                  const f = e.target.files?.[0];
                  if (f) {
                    onSubmitFile(f);
                    onSelectSource(null);
                  }
                }}
                className="w-full bg-slate-950 border border-slate-800 rounded-xl p-2 text-xs text-slate-300 file:mr-3 file:py-1.5 file:px-3 file:rounded-lg file:border-0 file:text-xs file:font-semibold file:bg-indigo-600 file:text-white hover:file:bg-indigo-500 cursor-pointer"
              />
            </div>

            <div className="flex justify-between items-center pt-2">
              <button
                type="button"
                onClick={() => onSelectSource(null)}
                className="px-4 py-2 text-xs font-semibold text-slate-400 hover:text-slate-200 transition-colors cursor-pointer"
              >
                &larr; Back
              </button>
              <button
                type="button"
                onClick={onClose}
                className="px-4 py-2 text-xs font-semibold text-slate-400 hover:text-slate-200 bg-slate-800 rounded-xl transition-all cursor-pointer"
              >
                Cancel
              </button>
            </div>
          </div>
        ) : null}
      </div>
    </div>
  );
}
