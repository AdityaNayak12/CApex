import { useEffect, useRef, useState } from "react";
import { AlertTriangle, CheckCircle2 } from "lucide-react";
import { previewTrialBalance, type AuthFetch } from "../audit-api";
import { columnLetter, columnRoles, toDraft, toMapping } from "../lib/live/trial-balance";
import type { BalanceDraft, MappingDraft, TrialBalanceMapping, TrialBalancePreview } from "../lib/live/trial-balance";
import { inr } from "../lib/format";
import { cn } from "@/lib/utils";
import { BASE_URL, requestErrorMessage } from "../utils";

const selectCls = "mt-1 w-full rounded-md border bg-background px-3 py-2 text-sm outline-none focus:ring-2 focus:ring-teal/50";

const originNote: Record<TrialBalancePreview["origin"], string> = {
  saved: "Columns filled in from this client's last trial balance with the same headers.",
  detected: "Columns read from the headers. Check them before importing.",
  none: "The headers were not recognised. Choose the header row and the columns.",
  chosen: "",
};

/** Asks which sheet to read when the workbook has several, then shows its top rows and columns for the user to correct before importing. */
export default function TrialBalanceColumns({ authFetch, entityId, file, initial, initialSheet, onImport, onCancel }: {
  authFetch: AuthFetch;
  entityId: number;
  file: File;
  initial: TrialBalanceMapping | null;
  initialSheet: string | null;
  onImport: (mapping: TrialBalanceMapping, sheet: string | null) => void;
  onCancel: () => void;
}) {
  const [sheet, setSheet] = useState(initialSheet);
  const [draft, setDraft] = useState<MappingDraft | null>(null);
  const [preview, setPreview] = useState<TrialBalancePreview | null>(null);
  const [note, setNote] = useState("");
  const [hierarchy, setHierarchy] = useState<number[]>([]);
  const [checking, setChecking] = useState(true);
  const [failure, setFailure] = useState<string | null>(null);
  const latest = useRef(0);

  const check = async (mapping: TrialBalanceMapping | null, first = false, from = sheet) => {
    const request = ++latest.current;
    setChecking(true);
    setFailure(null);
    try {
      const result = await previewTrialBalance(BASE_URL, authFetch, entityId, file, mapping, from);
      if (request !== latest.current) return; // a later choice is already being checked
      setPreview(result);
      const unread = result.sheet === null && result.sheets.length > 1; // waiting for the user to choose a sheet
      if (first && !unread) {
        setDraft(toDraft(result.mapping));
        setNote(originNote[result.origin]);
        setHierarchy(result.mapping && result.mapping.groups.length > 1 ? result.mapping.groups : []);
      }
    } catch (error) {
      if (request === latest.current) setFailure(requestErrorMessage(error));
    } finally {
      if (request === latest.current) setChecking(false);
    }
  };

  useEffect(() => {
    void check(initial, true);
    return () => {
      latest.current += 1; // drop the answer of a check still running
    };
    // The parent remounts this for another file or client.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const change = (patch: Partial<MappingDraft>) => {
    if (!draft) return;
    const next = { ...draft, ...patch };
    setDraft(next);
    const mapping = toMapping(next);
    if (mapping) {
      void check(mapping);
    } else {
      latest.current += 1;
      setChecking(false);
      setFailure(null);
    }
  };

  const chooseSheet = (name: string) => {
    setSheet(name);
    setDraft(null);
    void check(null, true, name);
  };
  const sheetPicker = preview && preview.sheets.length > 1 && (
    <label className="block text-[12px]">
      <span className="caps">Sheet to read</span>
      <select value={sheet ?? ""} onChange={(e) => chooseSheet(e.target.value)} className={selectCls}>
        <option value="" disabled>Choose a sheet</option>
        {preview.sheets.map(({ name, hidden }) => <option key={name} value={name}>{name}{hidden ? " (hidden in Excel)" : ""}</option>)}
      </select>
    </label>
  );

  const cancel = <button type="button" onClick={onCancel} className="rounded-md border px-3 py-2 text-sm hover:bg-elevated">Choose another file</button>;

  if (!draft || !preview) {
    const asking = !checking && !failure && preview !== null;
    return (
      <div className="space-y-3 rounded-lg border p-4 text-[13px]">
        <div className="mono font-semibold">{file.name}</div>
        {sheetPicker}
        <div role={failure ? "alert" : "status"} className={failure ? "text-high" : "text-muted-foreground"}>
          {failure ?? (asking ? `This workbook has ${preview.sheets.length} sheets. Choose the one with the trial balance. Only that sheet is read.` : "Reading the file…")}
        </div>
        {(failure || asking) && cancel}
      </div>
    );
  }

  const mapping = toMapping(draft);
  const labels = preview.labels[draft.header_row - 1] ?? [];
  const roles = columnRoles(draft);
  const width = preview.rows[0]?.length ?? 0;
  const options = Array.from({ length: width }, (_, index) => (
    <option key={index} value={index}>{columnLetter(index)}{labels[index] ? ` · ${labels[index]}` : ""}</option>
  ));
  const column = (label: string, value: number | null, set: (index: number | null) => void, empty = "Choose a column") => (
    <label className="block text-[12px]">
      <span className="caps">{label}</span>
      <select value={value ?? ""} onChange={(e) => set(e.target.value === "" ? null : Number(e.target.value))} className={selectCls}>
        <option value="">{empty}</option>
        {options}
      </select>
    </label>
  );
  const balance = (label: string, key: "opening" | "closing" | "movement") => {
    const value = draft[key];
    const set = (patch: Partial<BalanceDraft>) => change({ [key]: { ...value, ...patch } });
    return (
      <fieldset className="grid gap-3 rounded-md border p-3 @lg:grid-cols-3">
        <legend className="px-1 text-[12px] font-semibold">{label}</legend>
        <label className="block text-[12px]">
          <span className="caps">Shown as</span>
          <select value={value.layout} onChange={(e) => set({ layout: e.target.value as BalanceDraft["layout"] })} className={selectCls}>
            {key !== "closing" && <option value="none">Not in this file</option>}
            {key !== "movement" && <option value="net">One column (signed or Dr/Cr)</option>}
            <option value="split">Debit and Credit columns</option>
          </select>
        </label>
        {value.layout === "net" && column(`${label} column`, value.net, (net) => set({ net }))}
        {value.layout === "split" && column(`${label} debit`, value.dr, (dr) => set({ dr }))}
        {value.layout === "split" && column(`${label} credit`, value.cr, (cr) => set({ cr }))}
      </fieldset>
    );
  };
  // The last answer describes these columns only when they are complete and nothing is being checked.
  const settled = mapping !== null && !checking && failure === null;
  const problem = failure ?? (settled ? preview.error : null);
  const warning = settled && !problem ? preview.warning : null;
  const result = settled ? preview.check : null;

  return (
    <div className="space-y-4 rounded-lg border p-4">
      <div>
        <div className="mono text-[13px] font-semibold">{file.name}</div>
        {note && <p className="mt-1 text-[12px] text-muted-foreground">{note}</p>}
      </div>

      {sheetPicker}
      <div className="grid gap-3 @lg:grid-cols-2">
        <label className="block text-[12px]">
          <span className="caps">Header row</span>
          <select value={draft.header_row} onChange={(e) => change({ header_row: Number(e.target.value) })} className={selectCls}>
            {preview.rows.map((row, index) => (
              <option key={index} value={index + 1}>Row {index + 1}{row.some(Boolean) ? ` · ${row.filter(Boolean).join(" | ").slice(0, 60)}` : ""}</option>
            ))}
          </select>
        </label>
        {column("Ledger name", draft.name, (name) => change({ name }))}
        <label className="block text-[12px]">
          <span className="caps">Group</span>
          <select
            value={draft.groups.length > 1 ? "levels" : (draft.groups[0] ?? "")}
            onChange={(e) => change({ groups: e.target.value === "levels" ? hierarchy : e.target.value === "" ? [] : [Number(e.target.value)] })}
            className={selectCls}
          >
            <option value="">No column (use heading rows)</option>
            {hierarchy.length > 1 && <option value="levels">Deepest level of {hierarchy.map(columnLetter).join(", ")}</option>}
            {options}
          </select>
        </label>
        {column("Account code", draft.code, (code) => change({ code }), "Not in this file")}
      </div>
      {balance("Closing balance", "closing")}
      {balance("Opening balance", "opening")}
      {balance("During the year", "movement")}

      <div className="max-h-80 overflow-auto rounded-md border" tabIndex={0} role="region" aria-label="First rows of the file">
        <table className="w-full text-[12px]">
          <thead>
            <tr className="border-b">
              <th className="sticky top-0 bg-card px-2 py-1.5 text-left text-muted-foreground">Row</th>
              {Array.from({ length: width }, (_, index) => (
                <th key={index} className={cn("sticky top-0 bg-card px-2 py-1.5 text-left whitespace-nowrap", roles.has(index) ? "text-teal" : "text-muted-foreground")}>
                  {columnLetter(index)}{roles.has(index) && ` · ${roles.get(index)}`}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {preview.rows.map((row, index) => (
              <tr key={index} className={cn("border-b last:border-0", index + 1 === draft.header_row && "bg-teal/10 font-semibold", index + 1 < draft.header_row && "text-muted-foreground")}>
                <td className="mono px-2 py-1 text-muted-foreground">{index + 1}</td>
                {row.map((cell, at) => (
                  <td key={at} className={cn("max-w-60 truncate px-2 py-1", roles.has(at) && "bg-teal/5")} title={cell}>{cell}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <div role="status" className="space-y-2 text-[12px]">
        {mapping === null && <p className="text-muted-foreground">Choose the ledger name and closing balance columns to check the file.</p>}
        {checking && <p className="text-muted-foreground">Checking…</p>}
        {result && (
          <p className="flex items-start gap-1.5">
            {!problem && !warning && <CheckCircle2 className="mt-0.5 size-3.5 shrink-0 text-success" />}
            <span>
              {result.ledgers.toLocaleString("en-IN")} ledgers ({result.new_ledgers.toLocaleString("en-IN")} new) · closing debit {inr(Number(result.debit))} · credit {inr(Number(result.credit))}
            </span>
          </p>
        )}
        {result && result.skipped.length > 0 && (
          <details>
            <summary className="cursor-pointer text-muted-foreground">{result.skipped.length.toLocaleString("en-IN")} rows will not be imported (group totals, repeated nil rows or no group)</summary>
            <ul className="mt-1 max-h-40 overflow-auto pl-4">
              {result.skipped.map((row) => <li key={row.row}>Row {row.row}: {row.name}</li>)}
            </ul>
          </details>
        )}
        {warning && <p className="flex items-start gap-1.5 text-high"><AlertTriangle className="mt-0.5 size-3.5 shrink-0" /><span>{warning} You can still import it. Scrutiny will raise the difference as a finding.</span></p>}
        {problem && <p className="flex items-start gap-1.5 text-high"><AlertTriangle className="mt-0.5 size-3.5 shrink-0" /><span>{problem}</span></p>}
      </div>

      <div className="flex flex-wrap gap-2">
        <button
          type="button"
          onClick={() => mapping && onImport(mapping, preview.sheet)}
          disabled={!settled || problem !== null}
          className="rounded-md bg-teal px-3 py-2 text-sm font-semibold text-ink-900 hover:bg-teal/90 disabled:opacity-50"
        >
          Import with these columns
        </button>
        {cancel}
      </div>
    </div>
  );
}
