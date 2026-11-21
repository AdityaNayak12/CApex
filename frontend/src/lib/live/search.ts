// Pure helpers behind the search palette. No React / browser imports so node --test can load this file.

export type SearchKind = "finding" | "workpaper" | "evidence_request" | "evidence_file" | "review_point" | "reconciliation";

export interface SearchResult {
  kind: SearchKind;
  id: number;
  title: string;
  detail: string;
}

export const MIN_QUERY = 2;

// Where a result opens. Findings and reconciliations have their own detail pages; the rest open their list.
export function searchRoute(result: Pick<SearchResult, "kind" | "id">): string {
  switch (result.kind) {
    case "finding":
      return `/app/findings/${result.id}`;
    case "reconciliation":
      return `/app/reconciliations/${result.id}`;
    case "workpaper":
      return "/app/workpapers";
    case "review_point":
      return "/app/review";
    default:
      return "/app/evidence";
  }
}

export const KIND_LABELS: Record<SearchKind, string> = {
  finding: "Findings",
  workpaper: "Workpapers",
  evidence_request: "Evidence",
  evidence_file: "Evidence",
  review_point: "Review points",
  reconciliation: "Reconciliations",
};

// Pages whose name contains every word typed; an empty query lists them all.
export function matchPages<T extends { label: string }>(query: string, pages: readonly T[]): T[] {
  const words = query.toLowerCase().split(/\s+/).filter(Boolean);
  return pages.filter((p) => words.every((w) => p.label.toLowerCase().includes(w)));
}

// Cmd+K on a Mac, Ctrl+K elsewhere. The other modifier alone does not count, so Ctrl+K on a Mac still reaches the page.
export function isPaletteShortcut(event: { key: string; metaKey: boolean; ctrlKey: boolean; altKey?: boolean; shiftKey?: boolean }, mac: boolean): boolean {
  return event.key.toLowerCase() === "k" && (mac ? event.metaKey && !event.ctrlKey : event.ctrlKey && !event.metaKey) && !event.altKey && !event.shiftKey;
}

export const shortcutLabel = (mac: boolean) => (mac ? "⌘K" : "Ctrl K");

// Keep the highlighted row inside the list as results change or arrows wrap.
export const stepIndex = (current: number, delta: number, length: number) => (length === 0 ? 0 : (current + delta + length) % length);
