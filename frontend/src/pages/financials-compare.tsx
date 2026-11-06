import { useEffect, useState } from "react";
import { compareFsDrafts } from "../audit-api";
import type { AuthFetch } from "../audit-api";
import { Card, Pill, Th, Td } from "../components/ui/bits";
import { inr } from "../lib/format";
import { defaultComparison } from "../lib/live/financials";
import type { FsDraft, FsDraftComparison } from "../lib/live/financials";
import { BASE_URL, requestErrorMessage } from "../utils";

const inputCls = "rounded-md border bg-elevated px-2 py-1.5 text-[12px] outline-none focus:ring-2 focus:ring-teal/50";
const amount = (value: string | null | undefined) => (value === null || value === undefined ? "—" : inr(Number(value)));
const CHANGE_LABELS = { added: "new note", removed: "removed", total: "total changed", inputs: "inputs changed" } as const;

// What changed between two released versions: face lines, profit, notes and checks.
export function DraftComparison({ drafts, engagementId, authFetch }: { drafts: FsDraft[]; engagementId: number; authFetch: AuthFetch }) {
  const [pair, setPair] = useState(() => defaultComparison(drafts));
  const [result, setResult] = useState<FsDraftComparison | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => setPair(defaultComparison(drafts)), [drafts]);
  useEffect(() => {
    if (!pair || pair.from === pair.to) return setResult(null);
    let live = true;
    compareFsDrafts(BASE_URL, authFetch, engagementId, pair.from, pair.to)
      .then((r) => live && (setResult(r), setError(null)))
      .catch((err: unknown) => live && setError(requestErrorMessage(err)));
    return () => {
      live = false;
    };
  }, [pair, engagementId, authFetch]);

  if (!pair) return null;
  const versions = [...drafts].sort((a, b) => a.version - b.version);
  const picker = (key: "from" | "to") => (
    <>
      <label htmlFor={`compare-${key}`} className="sr-only">{key === "from" ? "Earlier version" : "Later version"}</label>
      <select id={`compare-${key}`} value={pair[key]} onChange={(e) => setPair({ ...pair, [key]: Number(e.target.value) })} className={inputCls}>
        {versions.map((d) => <option key={d.id} value={d.id}>v{d.version}</option>)}
      </select>
    </>
  );

  return (
    <Card className="mt-4" title="Compare released drafts" pad={false} action={<div className="flex items-center gap-2 text-[12px]">{picker("from")}<span className="text-muted-foreground">to</span>{picker("to")}</div>}>
      {error && <p className="p-4 text-[12px] text-critical">{error}</p>}
      {pair.from === pair.to && <p className="p-4 text-[12px] text-muted-foreground">Pick two different versions.</p>}
      {result && (
        <div className="space-y-3 p-4 text-[12px]">
          <p>
            Profit for the year {amount(result.profit.before)} → {amount(result.profit.after)}.
            {result.same_figures && " The figures on the face are the same."}
          </p>
          {result.lines.length > 0 && (
            <div className="overflow-x-auto rounded-md border">
              <table className="w-full">
                <thead><tr className="border-b"><Th>Line</Th><Th right>v{result.from.version}</Th><Th right>v{result.to.version}</Th><Th right>Change</Th></tr></thead>
                <tbody>
                  {result.lines.map((line) => (
                    <tr key={line.code} className="border-b last:border-0">
                      <Td>{line.label}<div className="text-[11px] text-muted-foreground">{line.statement}</div></Td>
                      <Td right mono>{amount(line.before)}</Td>
                      <Td right mono>{amount(line.after)}</Td>
                      <Td right mono>{amount(line.difference)}</Td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {result.notes.length > 0 && (
            <ul className="space-y-1">
              {result.notes.map((note) => (
                <li key={note.code}>
                  <span className="font-medium">{note.title}</span>: {note.changes.map((c) => CHANGE_LABELS[c]).join(", ")}
                  {note.changes.includes("total") && ` (${amount(note.before)} → ${amount(note.after)})`}
                </li>
              ))}
            </ul>
          )}
          {result.checks.length > 0 && (
            <ul className="space-y-1">
              {result.checks.map((check) => (
                <li key={check.code} className="flex flex-wrap items-center gap-2">
                  <span>{check.label}:</span>
                  <Pill state={check.before ?? "draft"}>{check.before ?? "new"}</Pill>→<Pill state={check.after}>{check.after}</Pill>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </Card>
  );
}
