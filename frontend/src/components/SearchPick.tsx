// A type-to-search field over one shared <datalist>. A <select> per row repeated every ledger in every row:
// 45,000 options for the two blank lines of an adjustment, and more to redraw on each keystroke.
import { memo, useState } from "react";
import type { PickList } from "../lib/live/pick-list";

/** Render once per list, anywhere on the page its fields are on. */
export const PickOptions = memo(function PickOptions({ list }: { list: PickList }) {
  return <datalist id={list.id}>{[...list.keys.keys()].map((label) => <option key={label} value={label} />)}</datalist>;
});

/** `value` and what onPick gets are keys of the list, "" for none. */
export function SearchPick({ id, list, value, onPick, placeholder, disabled, className }: { id: string; list: PickList; value: string; onPick: (key: string) => void; placeholder: string; disabled?: boolean; className?: string }) {
  const [typed, setTyped] = useState<string | null>(null);
  return (
    <input
      id={id}
      list={list.id}
      autoComplete="off"
      value={typed ?? list.labels.get(value) ?? ""}
      onChange={(ev) => {
        const text = ev.target.value;
        setTyped(text);
        const key = text.trim() === "" ? "" : list.keys.get(text.trim());
        if (key !== undefined) onPick(key);
      }}
      onBlur={() => setTyped(null)} // back to the real pick, so text that matched nothing never looks chosen
      placeholder={placeholder}
      disabled={disabled}
      className={className}
    />
  );
}
