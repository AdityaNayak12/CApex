import React from "react";
import type { NewEntityForm } from "../types";

interface AddEntityModalProps {
  isOpen: boolean;
  newEntity: NewEntityForm;
  onChange: (field: keyof NewEntityForm, value: string) => void;
  onClose: () => void;
  onSubmit: (event: React.FormEvent) => void;
}

export default function AddEntityModal({ isOpen, newEntity, onChange, onClose, onSubmit }: AddEntityModalProps) {
  if (!isOpen) return null;

  return (
    <div className="fixed inset-0 bg-slate-950/80 backdrop-blur-sm flex items-center justify-center p-4 z-50">
      <div className="bg-slate-900 border border-slate-800 rounded-2xl max-w-lg w-full p-6 shadow-2xl max-h-[90vh] overflow-y-auto">
        <div className="flex justify-between items-center mb-4">
          <h3 className="text-lg font-bold text-white m-0">Register Client Entity</h3>
          <button onClick={onClose} className="text-slate-400 hover:text-slate-200 font-bold text-xl cursor-pointer">
            &times;
          </button>
        </div>

        <form onSubmit={onSubmit} className="space-y-4">
          <div>
            <label className="block text-xs font-semibold text-slate-300 mb-1">Entity Name *</label>
            <input
              type="text"
              required
              value={newEntity.name}
              onChange={(e) => onChange("name", e.target.value)}
              placeholder="Acme Industrial Pvt Ltd"
              className="w-full bg-slate-950 border border-slate-800 rounded-xl px-3 py-2.5 text-xs text-slate-100 focus:outline-none focus:border-indigo-500"
            />
          </div>

          <div>
            <label className="block text-xs font-semibold text-slate-300 mb-1">Materiality Threshold (₹)</label>
            <input
              type="number"
              value={newEntity.materiality_threshold}
              onChange={(e) => onChange("materiality_threshold", e.target.value)}
              placeholder="15000"
              className="w-full bg-slate-950 border border-slate-800 rounded-xl px-3 py-2.5 text-xs text-slate-100 focus:outline-none focus:border-indigo-500"
            />
          </div>

          <div>
            <label className="block text-xs font-semibold text-slate-300 mb-1">GSTIN</label>
            <input
              type="text"
              value={newEntity.gstin}
              onChange={(e) => onChange("gstin", e.target.value.toUpperCase())}
              maxLength={15}
              className="w-full bg-slate-950 border border-slate-800 rounded-xl px-3 py-2.5 text-xs text-slate-100 font-mono focus:outline-none focus:border-indigo-500"
            />
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="block text-xs font-semibold text-slate-300 mb-1">Sector</label>
              <input
                type="text"
                value={newEntity.sector}
                onChange={(e) => onChange("sector", e.target.value)}
                placeholder="manufacturing"
                className="w-full bg-slate-950 border border-slate-800 rounded-xl px-3 py-2.5 text-xs text-slate-100 focus:outline-none focus:border-indigo-500"
              />
            </div>
            <div>
              <label className="block text-xs font-semibold text-slate-300 mb-1">Rule Pack</label>
              <select
                value={newEntity.rule_pack}
                onChange={(e) => onChange("rule_pack", e.target.value)}
                className="w-full bg-slate-950 border border-slate-800 rounded-xl px-3 py-2.5 text-xs text-slate-100 focus:outline-none focus:border-indigo-500"
              >
                <option value="">Default</option>
                <option value="compliance_v1">Compliance v1</option>
                <option value="manufacturing_v1">Manufacturing v1</option>
              </select>
            </div>
          </div>

          <div className="flex justify-end gap-3 pt-2">
            <button
              type="button"
              onClick={onClose}
              className="px-4 py-2 text-xs font-semibold text-slate-400 hover:text-slate-200 bg-slate-800 rounded-xl transition-all cursor-pointer"
            >
              Cancel
            </button>
            <button
              type="submit"
              className="px-4 py-2 text-xs font-bold text-white bg-indigo-600 hover:bg-indigo-500 disabled:bg-slate-700 disabled:text-slate-500 rounded-xl transition-all shadow-md shadow-indigo-950/50 cursor-pointer"
            >
              Create Client
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
