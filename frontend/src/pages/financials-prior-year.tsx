import { useCallback, useEffect, useState } from "react";
import { deleteFsPriorYear, downloadFsPriorYearTemplate, getFsPriorYear, uploadFsPriorYear } from "../audit-api";
import type { AuthFetch, FsPriorYear } from "../audit-api";
import { Card } from "../components/ui/bits";
import { saveBlob } from "../lib/download";
import { BASE_URL } from "../utils";

// Last year's signed figures for clients whose previous year was not drafted here; the comparatives check uses them.
export function PriorYearFigures({ engagementId, authFetch, canWrite, busy, act }: { engagementId: number; authFetch: AuthFetch; canWrite: boolean; busy: boolean; act: (label: string, fn: () => Promise<unknown>) => Promise<boolean> }) {
  const [state, setState] = useState<FsPriorYear | null>(null);
  const refresh = useCallback(() => getFsPriorYear(BASE_URL, authFetch, engagementId).then(setState).catch(() => setState(null)), [authFetch, engagementId]);
  useEffect(() => {
    void refresh();
  }, [refresh]);

  if (!state) return null;
  if (state.prior_release_version !== null) {
    return (
      <Card className="mt-4" title="Last year's figures">
        <p className="text-[12px] text-muted-foreground">Checked against last year's released draft v{state.prior_release_version}.</p>
      </Card>
    );
  }
  const run = (label: string, fn: () => Promise<unknown>) => void act(label, fn).then(() => refresh());
  return (
    <Card className="mt-4" title="Last year's signed figures">
      <p className="text-[12px] text-muted-foreground">
        Last year was not drafted here. Upload last year's signed balance sheet and profit and loss on the template, and the previous-year check compares against them.
      </p>
      {state.uploaded && (
        <p className="mt-2 text-[12px]">
          Using {state.uploaded.filename || "the uploaded file"}: {state.uploaded.lines} lines
          {state.uploaded.uploaded_at ? `, uploaded ${new Date(state.uploaded.uploaded_at).toLocaleString()}` : ""}.
        </p>
      )}
      <div className="mt-3 flex flex-wrap items-center gap-3 text-[12px]">
        <button onClick={() => run("Template downloaded", async () => saveBlob(await downloadFsPriorYearTemplate(BASE_URL, authFetch, engagementId), "last-year-figures-template.xlsx"))} disabled={busy} className="font-semibold text-teal disabled:opacity-50">Download template</button>
        {canWrite && (
          <label className="cursor-pointer font-semibold text-teal">
            {state.uploaded ? "Replace with a new file" : "Upload filled template"}
            <input
              type="file"
              accept=".xlsx"
              className="sr-only"
              disabled={busy}
              onChange={(e) => {
                const file = e.target.files?.[0];
                e.target.value = "";
                if (file) run("Last year's figures uploaded", () => uploadFsPriorYear(BASE_URL, authFetch, engagementId, file));
              }}
            />
          </label>
        )}
        {canWrite && state.uploaded && (
          <button onClick={() => run("Last year's figures removed", () => deleteFsPriorYear(BASE_URL, authFetch, engagementId))} disabled={busy} className="text-muted-foreground hover:text-critical">Remove</button>
        )}
      </div>
    </Card>
  );
}
