// Pure helpers behind the Tally-style keyboard layer. No React / browser imports so node --test can load this file.

type KeyLike = { key: string; code?: string; metaKey: boolean; ctrlKey: boolean; altKey: boolean; shiftKey: boolean };

// Alt+G or Ctrl+G, the Tally "Go To" keys. Matched on `code` because Option+G types a character on a Mac.
// Ctrl and Alt together is AltGr on many Windows layouts, so it does not count.
export function isGoToShortcut(e: Pick<KeyLike, "code" | "metaKey" | "ctrlKey" | "altKey" | "shiftKey">): boolean {
  return e.code === "KeyG" && !e.metaKey && !e.shiftKey && e.ctrlKey !== e.altKey;
}

export type GlobalKeyAction = "switch-engagement" | "back" | "help";

export interface KeyContext {
  /** Focus is in a text field, so plain keys belong to it. */
  editing: boolean;
  /** A dialog, menu or dropdown is open and owns Esc and the other keys. */
  overlayOpen: boolean;
  canGoBack: boolean;
}

// F2 (period) and F3 (company) both open the engagement switcher: one engagement is one entity and one FY today.
export function globalKeyAction(e: KeyLike, ctx: KeyContext): GlobalKeyAction | null {
  if (ctx.overlayOpen || e.metaKey || e.ctrlKey || e.altKey) return null;
  if ((e.key === "F2" || e.key === "F3") && !e.shiftKey) return "switch-engagement";
  if (ctx.editing) return null;
  if (e.key === "Escape" && !e.shiftKey) return ctx.canGoBack ? "back" : null;
  if (e.key === "?") return "help";
  return null;
}

export interface ShortcutGroup {
  title: string;
  rows: { keys: string; action: string; tally?: string }[];
}

// Shown in the cheat sheet. `tally` is the TallyPrime key for the same action, where one exists.
export const SHORTCUT_GROUPS: ShortcutGroup[] = [
  {
    title: "Go and switch",
    rows: [
      { keys: "Alt G or Ctrl G", action: "Go To: jump to a page or search the engagement", tally: "Alt+G / Ctrl+G" },
      { keys: "Ctrl K or ⌘K", action: "Same box, search shortcut" },
      { keys: "F2", action: "Change period (opens the engagement list)", tally: "F2" },
      { keys: "F3", action: "Change company (opens the engagement list)", tally: "F3" },
      { keys: "Esc", action: "Back to the previous screen", tally: "Esc" },
    ],
  },
  {
    title: "In the Go To box",
    rows: [
      { keys: "↑ ↓", action: "Move through results" },
      { keys: "Enter", action: "Open the highlighted result", tally: "Enter" },
      { keys: "Esc", action: "Close", tally: "Esc" },
    ],
  },
  {
    title: "Help",
    rows: [{ keys: "?", action: "Show this list" }],
  },
];
