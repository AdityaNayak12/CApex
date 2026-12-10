// Drop zone and file list shared by the TDS page's challan, 26AS and statement cards.
import { useState } from "react";
import type { ReactNode } from "react";
import { Trash2, Upload } from "lucide-react";
import { cn } from "../lib/utils";
import { acceptedFiles } from "../lib/live/tds";

export function FileDrop({
  accept,
  multiple = true,
  disabled = false,
  hint,
  onFiles,
}: {
  accept: string;
  multiple?: boolean;
  disabled?: boolean;
  hint: ReactNode;
  onFiles: (files: File[], skipped: string[]) => void;
}) {
  const [over, setOver] = useState(false);
  const [inputKey, setInputKey] = useState(0);

  const take = (list: FileList | null) => {
    setInputKey((k) => k + 1); // lets the same files be picked again after a failed upload
    if (disabled || !list?.length) return;
    const { files, skipped } = acceptedFiles(list, accept);
    onFiles(multiple ? files : files.slice(0, 1), skipped);
  };

  return (
    <label
      onDragOver={(e) => {
        e.preventDefault();
        if (!disabled) setOver(true);
      }}
      onDragLeave={() => setOver(false)}
      onDrop={(e) => {
        e.preventDefault();
        setOver(false);
        take(e.dataTransfer.files);
      }}
      className={cn(
        "flex cursor-pointer flex-col items-center justify-center gap-1 rounded-md border border-dashed bg-elevated px-4 py-4 text-center text-[12px] text-muted-foreground transition-colors focus-within:ring-2 focus-within:ring-teal/50 hover:border-teal/60",
        over && "border-teal bg-teal/10",
        disabled && "cursor-not-allowed opacity-60 hover:border-border",
      )}
    >
      <Upload className="size-4" aria-hidden />
      <span className="font-medium text-foreground">{over ? "Drop to upload" : multiple ? "Drop files here or choose files" : "Drop a file here or choose one"}</span>
      <span>{hint}</span>
      <input key={inputKey} type="file" multiple={multiple} accept={accept} className="sr-only" disabled={disabled} onChange={(e) => take(e.target.files)} />
    </label>
  );
}

export type SourceRow = { id: number; name: string; details: ReactNode; muted?: boolean };

export function SourceList({ rows, onRemove, disabled }: { rows: SourceRow[]; onRemove?: (row: SourceRow) => void; disabled?: boolean }) {
  return (
    <ul className="max-h-72 divide-y overflow-y-auto rounded-md border text-[12px]">
      {rows.map((row) => (
        <li key={row.id} className={cn("flex items-center gap-2 px-3 py-1.5", row.muted && "text-muted-foreground")}>
          <span className="min-w-0 flex-1 truncate font-medium" title={row.name}>
            {row.name}
          </span>
          <span className="flex shrink-0 flex-wrap items-center justify-end gap-1.5">{row.details}</span>
          {onRemove && (
            <button
              type="button"
              onClick={() => onRemove(row)}
              disabled={disabled}
              aria-label={`Remove ${row.name}`}
              title="Remove file"
              className="shrink-0 rounded p-1 text-muted-foreground hover:bg-elevated hover:text-critical disabled:opacity-50"
            >
              <Trash2 className="size-3.5" />
            </button>
          )}
        </li>
      ))}
    </ul>
  );
}
