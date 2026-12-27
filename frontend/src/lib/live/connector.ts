// What a CA does on the Tally machine to pair the connector; shown in Settings and on the import page.
export const setupSteps = [
  "On the PC where TallyPrime runs, click Download TallyConnector.exe and open it. If Windows shows \"Windows protected your PC\", click More info > Run anyway.",
  "In TallyPrime press F1 (Help) > Settings > Connectivity, set \"TallyPrime acts as\" to Server or Both, port 9000, restart Tally and open the company.",
  "Run TallyConnector.exe, paste the server URL and a connector token, click Pair.",
  "Pick the Tally company and the client it belongs to, choose the financial year, click Sync. This page opens and shows the progress.",
];

type SyncState = { id: string; status: "running" | "succeeded" | "failed" };
export type SyncLink = { entityId: number; from: string; to: string };

/** The connector opens /app/import?sync=<entity id>&from=<date>&to=<date>. Null for any other query string. */
export function parseSyncLink(search: string): SyncLink | null {
  const params = new URLSearchParams(search);
  const id = params.get("sync") ?? "";
  return /^[1-9]\d*$/.test(id) ? { entityId: Number(id), from: params.get("from") ?? "", to: params.get("to") ?? "" } : null;
}

/** The engagement to show for a synced client: the synced year's, else any of the client's, else null. */
export function engagementForSync(engagements: ReadonlyArray<{ id: number; entity_id: number; period_start: string | null; period_end: string | null }>, link: SyncLink): number | null {
  const own = engagements.filter((e) => e.entity_id === link.entityId);
  return (own.find((e) => e.period_start === link.from && e.period_end === link.to) ?? own[0])?.id ?? null;
}

/** True when a sync ended since the last look. The first look (undefined) never counts: the page loaded after it ended. */
export function syncJustEnded(before: SyncState | null | undefined, now: SyncState | null): boolean {
  if (before === undefined || now === null || now.status === "running") return false;
  return before?.id !== now.id || before.status === "running";
}
