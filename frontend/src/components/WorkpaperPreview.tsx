import { useEffect, useRef, useState } from "react";
import { Download, FileSpreadsheet, FileText, X } from "lucide-react";
import { cn } from "@/lib/utils";
import { canEmbedPdf, formatCell, type PreviewSheet } from "../lib/preview";
import { requestErrorMessage } from "../utils";

type Props = {
  title: string;
  loadPdf: () => Promise<Blob>;
  loadSheets: () => Promise<PreviewSheet[]>;
  onDownload: (kind: "pdf" | "xlsx") => void;
  onClose: () => void;
};

/** Preview of what the PDF and Excel exports hold, so the user can check a workpaper before downloading it. */
export function WorkpaperPreview({ title, loadPdf, loadSheets, onDownload, onClose }: Props) {
  const [tab, setTab] = useState<"pdf" | "xlsx">("pdf");
  const [pdfUrl, setPdfUrl] = useState<string | null>(null);
  const [sheets, setSheets] = useState<PreviewSheet[] | null>(null);
  const [sheetIdx, setSheetIdx] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const embeddable = canEmbedPdf(navigator);
  // Loaders are read through a ref so a re-render with new closures cannot cancel a fetch in flight.
  const loaders = useRef({ loadPdf, loadSheets });
  loaders.current = { loadPdf, loadSheets };

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [onClose]);

  useEffect(() => {
    if (tab !== "pdf" || !embeddable || pdfUrl) return;
    let cancelled = false;
    loaders.current.loadPdf().then(
      (blob) => !cancelled && setPdfUrl(URL.createObjectURL(blob)),
      (err) => !cancelled && setError(requestErrorMessage(err)),
    );
    return () => { cancelled = true; };
  }, [tab, embeddable, pdfUrl]);

  useEffect(() => () => { if (pdfUrl) URL.revokeObjectURL(pdfUrl); }, [pdfUrl]);

  useEffect(() => {
    if (tab !== "xlsx" || sheets) return;
    let cancelled = false;
    loaders.current.loadSheets().then(
      (loaded) => !cancelled && setSheets(loaded),
      (err) => !cancelled && setError(requestErrorMessage(err)),
    );
    return () => { cancelled = true; };
  }, [tab, sheets]);

  const sheet = sheets?.[sheetIdx];
  const tabCls = (active: boolean) => cn("flex items-center gap-1.5 rounded-md border px-3 py-1.5 text-[12px]", active ? "border-teal/50 bg-teal/10 text-teal" : "hover:bg-elevated");

  return (
    <div className="fixed inset-0 z-50 bg-black/50 p-[3vh]" onMouseDown={onClose}>
      <div role="dialog" aria-modal="true" aria-label={`Preview of ${title}`} className="card mx-auto flex h-full w-[1100px] max-w-[96vw] flex-col p-0 shadow-2xl" onMouseDown={(e) => e.stopPropagation()}>
        <div className="flex items-center justify-between gap-3 border-b px-4 py-3">
          <h2 className="truncate text-[15px] font-bold">{title}</h2>
          <div className="flex items-center gap-2">
            <button onClick={() => onDownload(tab)} className="flex items-center gap-1.5 rounded-md border px-3 py-1.5 text-[12px] hover:bg-elevated">
              <Download className="size-3.5" /> Download {tab.toUpperCase()}
            </button>
            <button onClick={onClose} aria-label="Close preview" className="rounded-md p-1.5 text-muted-foreground hover:bg-elevated hover:text-foreground">
              <X className="size-4" />
            </button>
          </div>
        </div>
        <div className="flex gap-2 border-b px-4 py-2">
          <button onClick={() => { setError(null); setTab("pdf"); }} className={tabCls(tab === "pdf")}><FileText className="size-3.5" /> PDF</button>
          <button onClick={() => { setError(null); setTab("xlsx"); }} className={tabCls(tab === "xlsx")}><FileSpreadsheet className="size-3.5" /> Excel</button>
        </div>
        <div className="min-h-0 flex-1 overflow-hidden">
          {error ? (
            <p role="alert" className="p-6 text-[13px] text-high">Could not load the preview: {error}</p>
          ) : tab === "pdf" ? (
            !embeddable ? (
              <p className="p-6 text-[13px] text-muted-foreground">This browser cannot show a PDF inline. Use Download PDF above.</p>
            ) : pdfUrl ? (
              // No sandbox attribute: browsers' built-in PDF viewers do not run inside a sandboxed frame.
              <iframe title={`PDF preview of ${title}`} src={pdfUrl} className="size-full border-0" />
            ) : (
              <p className="p-6 text-[13px] text-muted-foreground">Preparing PDF…</p>
            )
          ) : !sheets || !sheet ? (
            <p className="p-6 text-[13px] text-muted-foreground">Preparing sheets…</p>
          ) : (
            <div className="flex h-full flex-col">
              <div className="flex flex-wrap gap-1 border-b px-4 py-2">
                {sheets.map((s, i) => (
                  <button key={s.name} onClick={() => setSheetIdx(i)} className={tabCls(i === sheetIdx)}>{s.name}</button>
                ))}
              </div>
              <div className="min-h-0 flex-1 overflow-auto">
                <table className="w-full border-collapse text-[12px]">
                  {sheet.has_header && (
                    <thead className="sticky top-0 bg-elevated">
                      <tr>
                        {(sheet.rows[0] ?? []).map((h, c) => <th key={c} className="whitespace-nowrap border-b px-3 py-1.5 text-left font-semibold">{formatCell(h)}</th>)}
                      </tr>
                    </thead>
                  )}
                  <tbody>
                    {sheet.rows.slice(sheet.has_header ? 1 : 0).map((row, r) => (
                      <tr key={r} className="border-b last:border-0">
                        {row.map((cell, c) => <td key={c} className={cn("px-3 py-1.5 align-top", typeof cell === "number" && sheet.has_header && "mono whitespace-nowrap text-right", !sheet.has_header && c === 0 && "w-56 font-semibold")}>{formatCell(cell)}</td>)}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              {sheet.truncated && (
                <p className="border-t px-4 py-2 text-[11px] text-muted-foreground">Showing the first {sheet.rows.length - (sheet.has_header ? 1 : 0)} of {sheet.total_rows} rows. Download the Excel file for the rest.</p>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
