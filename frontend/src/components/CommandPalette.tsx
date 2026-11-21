import { useEffect, useMemo, useRef, useState } from "react";
import { useLocation } from "wouter";
import { Search } from "lucide-react";
import { cn } from "@/lib/utils";
import { useSession } from "./session";
import { navGroups } from "./nav";
import { searchEngagement } from "../audit-api";
import { KIND_LABELS, MIN_QUERY, matchPages, searchRoute, stepIndex } from "../lib/live/search";
import type { SearchResult } from "../lib/live/search";
import { BASE_URL } from "../utils";

const PAGES = navGroups.flatMap((g) => g.items.map((i) => ({ to: i.to, label: i.label, icon: i.icon })));
const DEBOUNCE_MS = 200;

type Row = { key: string; group: string; label: string; detail?: string; to: string; icon?: (typeof PAGES)[number]["icon"] };

export function CommandPalette({ open, onClose }: { open: boolean; onClose: () => void }) {
  const { authFetch, activeEngagement } = useSession();
  const [, navigate] = useLocation();
  const engagementId = activeEngagement?.id ?? null;
  const [query, setQuery] = useState("");
  const [results, setResults] = useState<SearchResult[]>([]);
  const [status, setStatus] = useState<"idle" | "loading" | "failed">("idle");
  const [active, setActive] = useState(0);
  const inputRef = useRef<HTMLInputElement>(null);
  const sequence = useRef(0);
  const text = query.trim();
  const searching = engagementId !== null && text.length >= MIN_QUERY;

  useEffect(() => {
    if (!open) return;
    setQuery("");
    setResults([]);
    setStatus("idle");
    setActive(0);
    inputRef.current?.focus();
  }, [open]);

  useEffect(() => {
    const requestId = ++sequence.current;
    if (!open || !searching) {
      setResults([]);
      setStatus("idle");
      return;
    }
    setStatus("loading");
    const timer = setTimeout(() => {
      searchEngagement(BASE_URL, authFetch, engagementId, text).then(
        (page) => {
          if (requestId !== sequence.current) return;
          setResults(page.results);
          setStatus("idle");
        },
        () => {
          if (requestId !== sequence.current) return;
          setResults([]);
          setStatus("failed");
        },
      );
    }, DEBOUNCE_MS);
    return () => clearTimeout(timer);
  }, [open, searching, engagementId, text, authFetch]);

  const rows: Row[] = useMemo(() => {
    const pages: Row[] = matchPages(text, PAGES).map((p) => ({ key: `page:${p.to}`, group: "Pages", label: p.label, to: p.to, icon: p.icon }));
    const found: Row[] = results.map((r) => ({ key: `${r.kind}:${r.id}`, group: KIND_LABELS[r.kind], label: r.title, detail: r.detail, to: searchRoute(r) }));
    // Results first once the user has typed enough to search, pages first for the empty jump list.
    return searching ? [...found, ...pages] : pages;
  }, [text, results, searching]);

  useEffect(() => setActive(0), [rows.length, text]);
  useEffect(() => {
    document.getElementById(`palette-option-${active}`)?.scrollIntoView({ block: "nearest" });
  }, [active]);

  if (!open) return null;

  const choose = (row: Row | undefined) => {
    if (!row) return;
    onClose();
    navigate(row.to);
  };
  const onKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      setActive((i) => stepIndex(i, e.key === "ArrowDown" ? 1 : -1, rows.length));
    } else if (e.key === "Enter") {
      e.preventDefault();
      choose(rows[active]);
    } else if (e.key === "Escape") {
      e.preventDefault();
      onClose();
    }
  };

  let lastGroup = "";
  return (
    <div className="fixed inset-0 z-50 bg-black/50" onMouseDown={onClose}>
      <div role="dialog" aria-modal="true" aria-label="Search" className="card mx-auto mt-[12vh] w-[560px] max-w-[92vw] overflow-hidden p-0 shadow-2xl" onMouseDown={(e) => e.stopPropagation()}>
        <div className="flex items-center gap-2 border-b px-3">
          <Search className="size-4 shrink-0 text-muted-foreground" />
          <input
            ref={inputRef}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={onKeyDown}
            role="combobox"
            aria-expanded="true"
            aria-controls="palette-listbox"
            aria-activedescendant={rows.length ? `palette-option-${active}` : undefined}
            aria-label="Search findings, workpapers, evidence and pages"
            placeholder={engagementId === null ? "Jump to a page…" : "Search findings, workpapers, evidence, review points…"}
            className="h-12 w-full bg-transparent text-[14px] outline-none placeholder:text-muted-foreground"
          />
          <kbd className="mono rounded border px-1 text-[10px] text-muted-foreground">Esc</kbd>
        </div>
        <ul id="palette-listbox" role="listbox" className="max-h-[360px] overflow-y-auto p-1.5">
          {rows.map((row, i) => {
            const header = row.group !== lastGroup ? row.group : null;
            lastGroup = row.group;
            return (
              <li key={row.key} role="presentation">
                {header && <div className="caps px-2 pb-1 pt-2 text-[10px]">{header}</div>}
                <div
                  id={`palette-option-${i}`}
                  role="option"
                  aria-selected={i === active}
                  onMouseEnter={() => setActive(i)}
                  onClick={() => choose(row)}
                  className={cn("flex cursor-pointer items-center gap-2.5 rounded-md px-2 py-2 text-[13px]", i === active && "bg-teal/15")}
                >
                  {row.icon && <row.icon className="size-4 shrink-0 text-muted-foreground" />}
                  <span className="min-w-0 flex-1">
                    <span className="block truncate">{row.label}</span>
                    {row.detail && <span className="mono block truncate text-[11px] text-muted-foreground">{row.detail}</span>}
                  </span>
                </div>
              </li>
            );
          })}
          {rows.length === 0 && status !== "loading" && <li className="px-3 py-6 text-center text-[12px] text-muted-foreground">{status === "failed" ? "Search failed. Try again." : `Nothing matches “${text}”.`}</li>}
          {status === "loading" && <li className="px-3 py-2 text-[12px] text-muted-foreground">Searching…</li>}
        </ul>
        <div className="border-t px-3 py-2 text-[11px] text-muted-foreground">
          {engagementId === null ? "No engagement selected, so only pages are listed." : `Searching ${activeEngagement?.name ?? "this engagement"} only. ↑↓ to move, Enter to open.`}
        </div>
      </div>
    </div>
  );
}
