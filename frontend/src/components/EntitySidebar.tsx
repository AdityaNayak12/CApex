import { useState } from "react";
import type { Entity } from "../types";

interface EntitySidebarProps {
  entities: Entity[];
  selectedEntityId: number | null;
  isLoadingEntities: boolean;
  onAddClient: () => void;
  onSelectEntity: (entityId: number) => void;
}

export default function EntitySidebar({
  entities,
  selectedEntityId,
  isLoadingEntities,
  onAddClient,
  onSelectEntity,
}: EntitySidebarProps) {
  const [isExpanded, setIsExpanded] = useState(true);

  return (
    <aside
      aria-label="Client entities"
      className={`entity-sidebar w-80 bg-slate-950/50 border-r border-slate-800 flex flex-col p-4 overflow-y-auto ${
        isExpanded ? "" : "entity-sidebar--collapsed"
      }`}
    >
      <div className={`flex items-center justify-between mb-4 gap-2 ${isExpanded ? "" : "flex-col"}`}>
        <h2 className={`text-sm font-semibold tracking-wider uppercase text-slate-400 m-0 ${isExpanded ? "" : "sr-only"}`}>
          Client Entities
        </h2>
        <div className={`flex items-center gap-1 ${isExpanded ? "" : "flex-col"}`}>
          <button
            type="button"
            onClick={() => setIsExpanded((expanded) => !expanded)}
            aria-label={`${isExpanded ? "Collapse" : "Expand"} client entities sidebar`}
            aria-expanded={isExpanded}
            title={`${isExpanded ? "Collapse" : "Expand"} client entities sidebar`}
            className="min-h-11 min-w-11 rounded-lg p-2 text-slate-400 hover:bg-slate-800/60 hover:text-slate-100 transition-colors cursor-pointer"
          >
            <svg aria-hidden="true" className="w-4 h-4" fill="none" viewBox="0 0 24 24" stroke="currentColor">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d={isExpanded ? "M15 18l-6-6 6-6" : "M9 18l6-6-6-6"} />
            </svg>
          </button>
          <button
            type="button"
            onClick={onAddClient}
            aria-label="Add client"
            title="Add client"
            className={`bg-indigo-600 hover:bg-indigo-500 text-white rounded-lg text-xs font-bold transition-all shadow-md shadow-indigo-900/30 flex items-center gap-1 cursor-pointer ${
              isExpanded ? "px-2.5 py-1" : "min-h-11 min-w-11 justify-center p-2"
            }`}
          >
            <svg aria-hidden="true" className="w-3.5 h-3.5" fill="none" viewBox="0 0 24 24" stroke="currentColor">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2.5} d="M12 4v16m8-8H4" />
            </svg>
            {isExpanded && "Add Client"}
          </button>
        </div>
      </div>

      {isLoadingEntities ? (
        <div className="flex-1 flex flex-col items-center justify-center text-slate-500 text-sm gap-2">
          <div className="w-6 h-6 border-2 border-indigo-500 border-t-transparent rounded-full animate-spin" aria-hidden="true"></div>
          <span className={isExpanded ? "" : "sr-only"}>Loading clients...</span>
        </div>
      ) : entities.length === 0 ? (
        <div className={`flex-1 flex flex-col items-center justify-center text-slate-500 text-center text-xs border-2 border-dashed border-slate-800 rounded-xl p-4 ${isExpanded ? "" : "border-0 p-0"}`}>
          <svg aria-hidden="true" className="w-8 h-8 text-slate-700 mb-2" fill="none" viewBox="0 0 24 24" stroke="currentColor">
            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.5} d="M19 21V5a2 2 0 00-2-2H7a2 2 0 00-2 2v16m14 0h2m-2 0h-5m-9 0H3m2 0h5M9 7h1m-1 4h1m4-4h1m-1 4h1m-5 10v-5a1 1 0 011-1h2a1 1 0 011 1v5m-4 0h4" />
          </svg>
          <span className={isExpanded ? "" : "sr-only"}>No clients registered. Click 'Add Client' to begin.</span>
        </div>
      ) : (
        <div className="flex flex-col gap-2">
          {entities.map((ent) => {
            const isSelected = ent.id === selectedEntityId;
            return (
              <button
                type="button"
                key={ent.id}
                onClick={() => onSelectEntity(ent.id)}
                aria-label={`${ent.name}${isSelected ? ", selected" : ""}`}
                aria-pressed={isSelected}
                title={isExpanded ? undefined : ent.name}
                className={`flex w-full rounded-xl border transition-all duration-200 cursor-pointer ${isExpanded ? "flex-col items-stretch text-left p-3" : "min-h-11 items-center justify-center p-2"} ${
                  isSelected
                    ? "bg-slate-800/80 border-indigo-500/50 shadow-md shadow-indigo-950/20"
                    : "bg-slate-900/40 border-slate-850 hover:bg-slate-800/30 hover:border-slate-700"
                }`}
              >
                {!isExpanded && (
                  <span aria-hidden="true" className="font-bold text-sm text-slate-100 tracking-tight">
                    {ent.name.trim().slice(0, 2).toUpperCase() || "?"}
                  </span>
                )}
                <h3 className={`font-bold text-sm text-slate-100 mb-1 tracking-tight truncate ${isExpanded ? "" : "sr-only"}`}>{ent.name}</h3>
                <div className={`flex justify-between items-center text-xxs text-slate-400 font-semibold uppercase tracking-wider ${isExpanded ? "" : "sr-only"}`}>
                  <span>Materiality: ₹{ent.materiality_threshold.toLocaleString()}</span>
                </div>
              </button>
            );
          })}
        </div>
      )}
    </aside>
  );
}
