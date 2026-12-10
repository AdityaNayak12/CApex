// Books-ledger multi-select for the AIS category table: a compact summary in the cell, editing in a dialog.
import { useEffect, useRef, useState } from "react";
import { cn } from "../lib/utils";

export type PickerLedger = { id: number; name: string; group_name: string | null };

const NO_GROUP = "No group";

function byGroup(ledgers: PickerLedger[]) {
  const groups = new Map<string, PickerLedger[]>();
  for (const l of ledgers) {
    const key = l.group_name || NO_GROUP;
    groups.set(key, [...(groups.get(key) ?? []), l]);
  }
  return groups;
}

function GroupBox({ checked, mixed, disabled, label, onChange }: { checked: boolean; mixed: boolean; disabled: boolean; label: string; onChange: (on: boolean) => void }) {
  const ref = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (ref.current) ref.current.indeterminate = mixed;
  }, [mixed]);
  return <input ref={ref} type="checkbox" aria-label={label} checked={checked} disabled={disabled} onChange={(ev) => onChange(ev.target.checked)} />;
}

/** Picked ledgers summarised by Tally group; "Edit" opens a searchable list grouped the same way, with select-all per group. */
export function LedgerPicker({ label, ledgers, picked, disabled, onChange }: { label: string; ledgers: PickerLedger[]; picked: number[]; disabled: boolean; onChange: (ids: number[]) => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [query, setQuery] = useState("");
  const pickedSet = new Set(picked);
  const chosen = ledgers.filter((l) => pickedSet.has(l.id));
  const q = query.trim().toLowerCase();
  const shown = q ? ledgers.filter((l) => l.name.toLowerCase().includes(q) || (l.group_name ?? "").toLowerCase().includes(q)) : ledgers;
  // Groups with a pick first, so the current choice is at the top when the dialog opens.
  const groups = [...byGroup(shown)].sort(([a, la], [b, lb]) => Number(lb.some((l) => pickedSet.has(l.id))) - Number(la.some((l) => pickedSet.has(l.id))) || a.localeCompare(b));
  const set = (ids: number[], on: boolean) => onChange(on ? [...new Set([...picked, ...ids])] : picked.filter((id) => !ids.includes(id)));

  return (
    <div className="min-w-56 text-[12px]">
      {chosen.length === 0 ? (
        <div className="text-muted-foreground">None selected</div>
      ) : chosen.length <= 3 ? (
        <ul className="space-y-0.5">
          {chosen.map((l) => (
            <li key={l.id}>
              {l.name} <span className="text-muted-foreground">· {l.group_name || NO_GROUP}</span>
            </li>
          ))}
        </ul>
      ) : (
        <ul className="flex flex-wrap gap-1">
          {[...byGroup(chosen)].map(([group, list]) => (
            <li key={group} title={list.map((l) => l.name).join("\n")} className="rounded-md border bg-elevated px-2 py-0.5">
              {group} <span className="mono text-muted-foreground">· {list.length}</span>
            </li>
          ))}
        </ul>
      )}
      <button type="button" onClick={() => dialog.current?.showModal()} className="mt-1 font-medium text-teal hover:underline">
        {disabled ? "View ledgers" : chosen.length ? `Edit ${chosen.length} ledger${chosen.length === 1 ? "" : "s"}` : "Choose ledgers"}
      </button>

      <dialog
        ref={dialog}
        aria-label={`Books ledgers for ${label}`}
        onClose={() => setQuery("")}
        onClick={(e) => e.target === dialog.current && dialog.current.close()}
        className="m-auto h-[min(720px,88vh)] w-[min(720px,94vw)] rounded-lg border bg-card p-0 text-foreground backdrop:bg-black/50"
      >
        <div className="flex h-full flex-col">
          <div className="space-y-2 border-b p-4">
            <div className="flex items-baseline justify-between gap-3">
              <h2 className="text-sm font-semibold">{label}</h2>
              <span className="text-[12px] text-muted-foreground">{chosen.length} of {ledgers.length} ledgers selected</span>
            </div>
            <input
              autoFocus
              value={query}
              onChange={(ev) => setQuery(ev.target.value)}
              placeholder="Search ledgers or groups"
              aria-label="Search ledgers or groups"
              className="w-full rounded-md border bg-elevated px-2 py-1.5 text-[12px] outline-none placeholder:text-muted-foreground focus:ring-2 focus:ring-teal/50"
            />
          </div>
          <div className="flex-1 overflow-y-auto px-4 py-2 text-[12px]">
            {groups.length === 0 && <div className="py-6 text-center text-muted-foreground">No ledger matches "{query}".</div>}
            {groups.map(([group, list]) => {
              const on = list.filter((l) => pickedSet.has(l.id)).length;
              return (
                <section key={group} className="border-b py-2 last:border-0">
                  <label className="flex items-center gap-2 font-medium">
                    <GroupBox checked={on === list.length} mixed={on > 0 && on < list.length} disabled={disabled} label={`All of ${group}`} onChange={(v) => set(list.map((l) => l.id), v)} />
                    {group}
                    <span className="mono font-normal text-muted-foreground">{on}/{list.length}</span>
                  </label>
                  <div className="mt-1 grid grid-cols-1 gap-x-4 pl-6 sm:grid-cols-2">
                    {list.map((l) => (
                      <label key={l.id} className={cn("flex items-center gap-2 py-0.5", pickedSet.has(l.id) ? "text-foreground" : "text-muted-foreground")}>
                        <input type="checkbox" checked={pickedSet.has(l.id)} disabled={disabled} onChange={(ev) => set([l.id], ev.target.checked)} />
                        <span className="truncate" title={l.name}>{l.name}</span>
                      </label>
                    ))}
                  </div>
                </section>
              );
            })}
          </div>
          <div className="flex items-center justify-between gap-2 border-t p-3 text-[12px]">
            <span className="text-muted-foreground">{disabled ? "Read only." : "Changes apply to the draft; confirm the categories to save them."}</span>
            <button type="button" onClick={() => dialog.current?.close()} className="rounded-md bg-teal px-3 py-1.5 font-semibold text-ink-900 hover:bg-teal/90">Done</button>
          </div>
        </div>
      </dialog>
    </div>
  );
}
