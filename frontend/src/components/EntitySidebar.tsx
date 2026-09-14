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
  return (
    <aside className="w-80 bg-slate-950/50 border-r border-slate-800 flex flex-col p-4 overflow-y-auto">
      <div className="flex items-center justify-between mb-4">
        <h2 className="text-sm font-semibold tracking-wider uppercase text-slate-400 m-0">Client Entities</h2>
        <button
          onClick={onAddClient}
          className="bg-indigo-600 hover:bg-indigo-500 text-white rounded-lg px-2.5 py-1 text-xs font-bold transition-all shadow-md shadow-indigo-900/30 flex items-center gap-1 cursor-pointer"
        >
          <svg className="w-3.5 h-3.5" fill="none" viewBox="0 0 24 24" stroke="currentColor">
            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2.5} d="M12 4v16m8-8H4" />
          </svg>
          Add Client
        </button>
      </div>

      {isLoadingEntities ? (
        <div className="flex-1 flex flex-col items-center justify-center text-slate-500 text-sm gap-2">
          <div className="w-6 h-6 border-2 border-indigo-500 border-t-transparent rounded-full animate-spin"></div>
          <span>Loading clients...</span>
        </div>
      ) : entities.length === 0 ? (
        <div className="flex-1 flex flex-col items-center justify-center text-slate-500 text-center text-xs border-2 border-dashed border-slate-800 rounded-xl p-4">
          <svg className="w-8 h-8 text-slate-700 mb-2" fill="none" viewBox="0 0 24 24" stroke="currentColor">
            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.5} d="M19 21V5a2 2 0 00-2-2H7a2 2 0 00-2 2v16m14 0h2m-2 0h-5m-9 0H3m2 0h5M9 7h1m-1 4h1m4-4h1m-1 4h1m-5 10v-5a1 1 0 011-1h2a1 1 0 011 1v5m-4 0h4" />
          </svg>
          <span>No clients registered. Click 'Add Client' to begin.</span>
        </div>
      ) : (
        <div className="flex flex-col gap-2">
          {entities.map((ent) => {
            const isSelected = ent.id === selectedEntityId;
            return (
              <button
                key={ent.id}
                onClick={() => onSelectEntity(ent.id)}
                className={`text-left p-3 rounded-xl border transition-all duration-200 cursor-pointer ${
                  isSelected
                    ? "bg-slate-800/80 border-indigo-500/50 shadow-md shadow-indigo-950/20"
                    : "bg-slate-900/40 border-slate-850 hover:bg-slate-800/30 hover:border-slate-700"
                }`}
              >
                <h3 className="font-bold text-sm text-slate-100 mb-1 tracking-tight truncate">{ent.name}</h3>
                <div className="flex justify-between items-center text-xxs text-slate-400 font-semibold uppercase tracking-wider">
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
