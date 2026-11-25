import { useEffect } from "react";
import { X } from "lucide-react";
import { SHORTCUT_GROUPS } from "../lib/live/shortcuts";

/** Cheat sheet of the keyboard shortcuts, with the matching Tally key beside ours. */
export function ShortcutsDialog({ onClose }: { onClose: () => void }) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [onClose]);
  return (
    <div className="fixed inset-0 z-50 overflow-y-auto bg-black/50 py-[8vh]" onMouseDown={onClose}>
      <div role="dialog" aria-modal="true" aria-label="Keyboard shortcuts" className="card mx-auto w-[560px] max-w-[92vw] p-0 shadow-2xl" onMouseDown={(e) => e.stopPropagation()}>
        <div className="flex items-center justify-between border-b px-4 py-3">
          <h2 className="text-[15px] font-bold">Keyboard shortcuts</h2>
          <button onClick={onClose} aria-label="Close" className="rounded-md p-1.5 text-muted-foreground hover:bg-elevated hover:text-foreground">
            <X className="size-4" />
          </button>
        </div>
        <div className="space-y-4 p-4">
          {SHORTCUT_GROUPS.map((g) => (
            <section key={g.title}>
              <div className="caps pb-1 text-[10px]">{g.title}</div>
              <table className="w-full">
                <tbody>
                  {g.rows.map((r) => (
                    <tr key={r.keys + r.action} className="border-b last:border-0">
                      <td className="w-40 py-2 pr-3 align-top"><kbd className="mono rounded border px-1.5 py-0.5 text-[11px]">{r.keys}</kbd></td>
                      <td className="py-2 text-[13px]">{r.action}</td>
                      <td className="mono w-28 py-2 text-right text-[11px] text-muted-foreground">{r.tally ? `Tally ${r.tally}` : ""}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </section>
          ))}
        </div>
      </div>
    </div>
  );
}
