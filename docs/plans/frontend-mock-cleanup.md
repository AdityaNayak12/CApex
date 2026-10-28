# Frontend mock-data cleanup — plan

Branch: `feat/capex-frontend` (worktree `/Users/adinayak18/Desktop/ledger-scrutiny-capex`, PR AdityaNayak12/CApex#4).

## Goal

The frontend was copied from the CAPEX prototype and wired to the real backend. Remove everything that only existed for the prototype: mock data, the demo role system, mock-only screens and "prototype"/"demo"/"sample data" wording. Keep the visual design and every live, backend-backed flow.

## Global Constraints

1. **Delete, don't hide.** Mock-only screens, mock data files and the demo role system are removed, not stubbed. User decision: delete the 11 compliance-module pages, the modules index and Confidentiality; keep the flow map (reworded); Settings shows only real session data.
2. **No mock values anywhere in `frontend/src` after Task 3.** `src/lib/mock.ts`, `mock-tax.ts`, `mock-gst.ts`, `mock-docs.ts` are deleted. Hard-coded sample entities/people/numbers in page copy (e.g. "Arvind Precision", "ENG-0001", "Rohit", mock GSTIN/PAN/FRN, sample amounts, "WP-12", "IB-0412") are removed. Where a real value is unavailable, show "—" or drop the element. Cards whose only content was sample data (with a "Sample data" chip) are removed.
3. **Roles are the backend's.** Display the real role from `user.role` (`admin|partner|manager|preparer|client`, title-cased). Permissions stay in `src/permissions.ts`. No Partner/Manager/Article mapping, no masking, no consent, no local audit log.
4. **Design unchanged** for everything kept: same layout, classes, components, tokens, fonts, logos, brand name "CAPEX".
5. **Backend untouched.** Never edit `backend/`.
6. **Ponytail:** smallest complete change. Deletion beats addition. No new abstractions. Formatters needed by live pages (`inr`, `crore`, `lakh`) move to `src/lib/format.ts` unchanged.
7. **Gates** in `frontend/`: `npm run build`, `npm test`, `npm run lint` (no new warnings in touched files). Tests that referenced deleted code are deleted or retargeted; list each in the report.
8. **Commits** end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`; subject `refactor(frontend): ...` or `chore(frontend): ...`.
9. Never dispatch subagents. Use codebase-memory graph tools (project `Users-adinayak18-Desktop-ledger-scrutiny-capex`) or grep to find every importer before deleting a file/symbol.

---

### Task 1: Delete mock-only screens and the demo role system

- Delete pages: `tds-applicability`, `tds-challans`, `gst-details`, `gst-recon`, `gst-booked`, `income-tax`, `income-tax-fetch`, `tb-documents`, `pf-esic`, `customs`, `modules`, `confidentiality` (all `src/pages/*.tsx`), their routes and imports in `src/App.tsx`.
- Delete `src/lib/mock-tax.ts`, `mock-gst.ts`, `mock-docs.ts`.
- Move `SegTabs` (the only `components/module.tsx` export live pages use) into `src/components/ui/bits.tsx` unchanged; update its 6 importers; delete `src/components/module.tsx`.
- Delete `src/components/role.tsx`; remove `RoleProvider` from `provider.tsx`. In `shell.tsx`: remove `moduleLinks`, the "Compliance modules" sidebar section, the Confidentiality link(s) and footer link, `inModules` logic; `RoleSwitcher` becomes a plain role label showing the real `user.role` (no chevron/hover/"switch" affordance); user name/initials come from the session (`displayNameFromEmail`/`initialsFromUser` in `lib/live/session.ts`).
- `lib/live/session.ts`: delete `toCapexRole`/`CapexRole` and their tests; keep anything still used.
- `overview.tsx`: remove the compliance-module card and the "Compliance flags" stat (and any other `moduleLinks` use).
- `flow.tsx`: remove nodes/links pointing at deleted routes.
- Update tests (`*.test.mjs`) and `frontend/README.md` routes/roles sections for the removed screens.

### Task 2: Remove remaining mock data from live pages

- Create `src/lib/format.ts` with `inr`, `crore`, `lakh` moved verbatim from `lib/mock.ts`; repoint importers (pages and `lib/live/*.ts`).
- Strip every other `lib/mock` import:
  - `overview.tsx`: remove the Activity and Team sample cards/tabs (`activity`, `users`).
  - `review.tsx`: remove the "Controls testing summary" and "Audit activity trail" sample cards (`controls`, `activity`).
  - `analytics.tsx`: remove the sample trend chart (`monthlyTrend`) and the sample Ratios tiles; keep the real monthly net movement list.
  - `dataset.tsx` / `lib/live/dataset.ts`: readiness shows only checks derived from real ingestion; drop the mock check list and "unknown" filler rows (update tests).
  - `setup.tsx`: no mock `entity`/`firm`/`users`; placeholders become generic (e.g. "Legal name", "15-character GSTIN"); remove setup steps/fields that only displayed mock data and are never posted (keep the step flow for what is posted).
  - `planning.tsx`: remove `entity` mock use.
  - `settings.tsx`: show only the signed-in user's email/role and firm (organization name) from `useSession()`; remove every mock field.
- Delete `src/lib/mock.ts`. Sweep `src/` for remaining hard-coded sample values per Global Constraint 2 and remove them.
- Update tests and README.

### Task 3: Remove prototype wording

- `AuthScreen.tsx`: drop "Prototype build" footer text and the fake version string; marketing stats on the login hero that are claims, not data ("100% of transactions tested", "0 LLM decisions", "SHA-256 on every file and pack") — keep only if true for this product per backend code, else remove the stat strip.
- `flow.tsx`: eyebrow/desc no longer say "Prototype map" / "live screen in this prototype".
- Remove "demo", "prototype", "sample data", "illustrative", "CAPEX sample" from UI copy and code comments in `src/`, `index.html`, `frontend/README.md` (README: describe the app as the product frontend; no "replica"/"prototype" framing).
- Final grep in `frontend/` (excluding node_modules, dist) for `prototype|demo|mock|sample data|illustrative|runable` must return nothing user-facing; report the grep output.
