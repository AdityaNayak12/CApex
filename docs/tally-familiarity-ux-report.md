# Tally-familiar UX for CA users: research and recommendations

Date: 2026-11-25. Scope: which Tally conventions to borrow, and where in the app each one goes.

## Summary

CA users spend most of their day in TallyPrime. Their muscle memory is keyboard-first, report-centric and drill-down-driven. Our app is mouse-first, card-centric and has one keyboard shortcut (the search palette). The cheapest big win is not to copy Tally's look. It is to copy Tally's navigation model: a Go To box, a period/company switcher on function keys, Enter to drill down, Esc to go back, and a right-edge action rail on every report. Most of this reuses code we already have.

Recommendation: do five things in this order (details below).

1. Keyboard layer: Alt+G / Ctrl+G Go To, F2 period, F3 company, Esc back, Enter drill-down.
2. Top context bar: company, period and "Go To" always visible, in the Tally positions.
3. Tally-style report table: Particulars / Debit / Credit / Closing with Dr/Cr suffix, total row, Enter to drill.
4. Right-edge action rail on report screens: Export, Print, Filter, Configure, with the key shown on each button.
5. Voucher-style data entry for the Adjustments form (journal entry), tab-through, Ctrl+A to accept.

## What Tally does (sources)

Official TallyHelp keyboard shortcut page (help.tallysolutions.com/keyboard-shortcuts-tally-prime, modified 2026-09-24). Verified items:

| Action | Key |
|---|---|
| Go To (open report or create master/voucher) | Alt+G, Ctrl+G |
| Change period | F2 |
| Change company | F3; Alt+F3 opens another company from disk |
| Back one screen / clear field | Esc |
| Drill down into voucher or master | Enter; Ctrl+Enter opens voucher for display |
| Find bar | Alt+F |
| Filter report | Ctrl+F (TallyPrime 3.0 and later) |
| Configure report | F12 |
| Detailed / condensed view | Alt+F5 |
| Change view of same report | Ctrl+H |
| Print / Export / Share by email or WhatsApp | Alt+P / Alt+E / Alt+M (menus); Ctrl+P / Ctrl+E / Ctrl+M (current item) |
| Accept a screen | Ctrl+A |
| Delete / Cancel voucher | Alt+D / Alt+X |
| Voucher types | F4 Contra, F5 Payment, F6 Receipt, F7 Journal, F8 Sales, F9 Purchase, F10 list |
| Create master on the fly | Alt+C |
| Calculator panel | Ctrl+N |

Pattern worth noting: every report screen shows its extra actions as buttons on the right edge, each labelled with its key (for example Bank Reconciliation: F5 view reconciled, F8 reconcile, Alt+S potential matches). Users learn keys by reading the buttons.

Not verified against a source (from general knowledge of TallyPrime, confirm before copying): the top bar shows company (K), data (Y), exchange (Z), Go To (G), import (O), export (E), share (M), print (P), help (F1); the left of the top bar shows current period and date; the Gateway of Tally is a short centred menu of Masters / Transactions / Reports. I could not load the official "user interface" help page (404), so layout details above are unconfirmed.

## What the app has today

- Sidebar (240px, collapsible) with three groups: Engagement, Audit workspaces, Organisation. See [nav.ts](frontend/src/components/nav.ts).
- Header: breadcrumb firm / entity / FY, dataset pill, search box, role, bell, theme toggle, Audit pack button. See [shell.tsx](frontend/src/components/shell.tsx).
- Engagement switcher at the top of the sidebar ([shell.tsx:30](frontend/src/components/shell.tsx:30)). It combines Tally's company and period into one dropdown.
- Command palette on Cmd/Ctrl+K: page jump plus search across findings, workpapers, evidence ([CommandPalette.tsx](frontend/src/components/CommandPalette.tsx), [search.ts](frontend/src/lib/live/search.ts)). This is already close to Tally's Go To.
- Shared primitives in [bits.tsx](frontend/src/components/ui/bits.tsx): PageHeader, SegTabs, Th, Td, Stat, Card.
- Indian currency format helper `inr` in [format.ts](frontend/src/lib/format.ts).
- Page-level tables with sticky headers in findings, reconciliations, TDS, financials, workpapers.
- Keyboard handling exists only in shell, palette, user menu, account dialog, notification bell and session provider. No page has shortcuts, no row navigation by arrow keys, no Enter drill-down.
- Debit/Credit appears only in the finding detail and adjustments form. Closing balances use "Closing (Dr +)" in column headers rather than Tally's "1,23,456.00 Dr" suffix.

## Components to add, with placement

Ordered by value over effort.

### 1. Go To (rename and extend the palette)
- Where: existing palette in [CommandPalette.tsx](frontend/src/components/CommandPalette.tsx), opened from the header search box.
- Change: also open on Alt+G and Ctrl+G (Ctrl+G is free in browsers; Alt+G is the Tally primary). Label the header button "Go To" with the key shown. Add action rows ("Create adjustment entry", "Import data", "Export trial balance") next to pages and search hits, because Tally's Go To creates things as well as opens reports.
- Effort: small. `isPaletteShortcut` in [search.ts](frontend/src/lib/live/search.ts) is the single place to extend.
- Risk: Ctrl+G is "find next" in some browsers while the page has focus; `preventDefault` handles it, same as Cmd/Ctrl+K today.

### 2. Context bar: company, period, Go To
- Where: top of [shell.tsx](frontend/src/components/shell.tsx) header, left side, replacing the breadcrumb.
- Content: "Current company: <entity>" with F3 hint; "Current period: 1-Apr-2025 to 31-Mar-2026" with F2 hint; dataset pill stays. Clicking either opens the existing engagement dropdown, moved out of the sidebar.
- Why: Tally users read the company and period at the same spot on every screen. They will look there first.
- Effort: small to medium. The switcher logic exists; split it into Company (entity) and Period (engagement or period) controls if the data model allows. Check how `activeEngagement` maps to entity plus FY before splitting; today one engagement equals one entity and one FY.

### 3. Global keys
- Where: one `useEffect` in Shell next to the palette handler.
- Keys: F2 open period picker, F3 open company picker, Esc go back (history.back) when no dialog is open, Alt+F opens find/search focus. Skip F1 and F5 to avoid fighting browser help and reload.
- Caveat: browsers own some function keys (F5 reload, F11 fullscreen, F12 devtools). Do not bind F12 for Configure; use Ctrl+Shift+C or a visible button. F2 and F3 are safe in Chrome; F3 is "find next" in Firefox, so call `preventDefault` and test.
- Mac: Alt+letter produces special characters on macOS; detect with `e.code` rather than `e.key`.

### 4. Report table in Tally layout
- Where: statements tab in [financials.tsx](frontend/src/pages/financials.tsx), mapping table, TDS tables, analytics ledger views. Implement once as a shared `ReportTable` beside Th/Td in bits.tsx.
- Content: columns Particulars / Debit / Credit / Closing Balance. Amounts right-aligned, Indian grouping, two decimals, `Dr`/`Cr` suffix on closing. Bold group rows with indented ledgers beneath. Grand-total row pinned at the bottom. Row highlight bar that follows ArrowUp/ArrowDown.
- Enter on a row drills down: group to ledgers, ledger to vouchers, voucher to voucher view. Esc returns. This is the single most Tally-like behaviour and most trusted by CAs, who verify numbers by drilling.
- Effort: medium. Needs drill-down endpoints; check which exist in [audit-api.ts](frontend/src/audit-api.ts) before promising voucher-level drill. Findings and finding-detail already link to ledger entries, so the voucher level may be partly there.

### 5. Right-edge action rail
- Where: right side of every report-like page (findings, reconciliation detail, TDS run, statements). Replaces the scattered Download buttons now inside PageHeader `actions`.
- Content: vertical stack of buttons, each with its key label: Export (Ctrl+E), Print (Ctrl+P), Filter (Ctrl+F), View (Ctrl+H switches tabs), Configure. Reuse the existing Button component.
- Tally parity: this is the right-hand button bar. Keeping it in the same position matters more than its exact style.
- Effort: small once the key handlers exist. Keep it collapsible on narrow screens.

### 6. Voucher-style entry for adjustments
- Where: adjustment form in [financials.tsx](frontend/src/pages/financials.tsx) (around line 421; it already has Dr/Cr columns and totals).
- Change: Particulars / Debit / Credit grid, "Dr"/"Cr" toggle by typing D or C, Tab moves across cells and adds a row at the end, live difference shown, Ctrl+A accepts, Esc cancels with a confirm if dirty. Narration at the bottom. Voucher date at top right, as in Tally.
- Effort: medium. Logic and validation exist; this is mostly interaction.

### 7. Home screen as a Gateway
- Where: [overview.tsx](frontend/src/pages/overview.tsx).
- Change: add a compact centred list at the top: Import data, Pre-audit scrutiny, Reconciliations, TDS, Financial statements, Workpapers, Audit pack, each with a number-key or first-letter shortcut. Keep existing stat cards below.
- Optional, since the sidebar already covers this. Value is mostly familiarity for first-time users.

### 8. Shortcut cheat sheet
- Where: "?" key or Help in the user menu ([UserMenu.tsx](frontend/src/components/UserMenu.tsx)).
- Content: one modal listing every key above. Show the Tally key next to ours where they match, so users see the mapping.

### 9. Smaller touches
- Show amounts as `1,23,456.00 Dr` everywhere closing balances appear. Today `inr` drops decimals and `₹`; decide per screen, and keep the sign convention in one place.
- Date format `1-Apr-2025` (Tally style) in report headers and period labels.
- Terminology: use Tally words where the meaning is identical (Particulars, Voucher, Ledger, Day Book, Narration, Group). Do not rename audit-specific terms (finding, workpaper).
- Tally connector integration: [EntityTallyBinding.tsx](frontend/src/components/EntityTallyBinding.tsx) already binds an entity to a Tally company. Show the Tally company name and GUID status in the context bar so users see the link.

## What not to copy

- Tally's look. TallyPrime is a dense, single-pane, keyboard-only screen. Our users also review evidence, comments and approvals with a mouse. Copy position and key, keep the current visual system.
- Function keys F5, F11, F12: browser-owned.
- Tally's modal Gateway as the only navigation. Keep the sidebar.
- Features that need Tally's data model (Alt+C master-on-the-fly, post-dated cheques, bank reconciliation keys) until the matching feature exists here.

## Suggested rollout

| Phase | Items | Size |
|---|---|---|
| A | Go To keys, global keys F2/F3/Esc, cheat sheet | 2-3 days |
| B | Context bar, Dr/Cr format, date format | 2 days |
| C | ReportTable with arrow/Enter/Esc, action rail | 4-6 days, depends on drill-down API |
| D | Voucher-style adjustments entry | 3 days |
| E | Gateway block on Overview | 1 day, optional |

Estimates are rough and unvalidated.

## Open questions for the product owner

1. Do target users work on Windows with an external keyboard? If many are on laptops without function keys, Alt+G and Ctrl+ combos matter more than F2/F3.
2. Should period be separate from engagement? Today one engagement is one entity and one FY.
3. Is voucher-level drill-down in scope? It decides whether phase C delivers the full Tally feel.
4. Should we ask 5-10 CA users to rank these before building? A short test of phase A and B would show whether keys or layout matter more.

## Limits of this research

- Shortcut list is from the official TallyHelp page. Layout claims marked unverified come from general knowledge.
- No user interviews or usability data. Priority order is judgment, not measurement.
- I read the shell, nav, palette, search helpers, shared table primitives, and the structure of the findings, reconciliations, TDS, financials, workpapers pages. I did not read the backend or check which drill-down endpoints exist.
