# CAPEX frontend replica — implementation plan

Branch: `feat/capex-frontend` (worktree `/Users/adinayak18/Desktop/ledger-scrutiny-capex`, based on `main` f94136d).

## Goal

Replace the ledger-scrutiny React frontend (`frontend/`) with an exact visual and
flow replica of the CAPEX reference frontend at
`/Users/adinayak18/Downloads/capex-frontend` (read its `README.md` and `DESIGN.md`).
Screens that the ledger-scrutiny backend already supports are wired to the real
API; screens with no backend stay on the CAPEX mock data.

## Global Constraints

1. **Exact replica.** Routes, page structure, JSX markup, Tailwind classNames, copy
   text, icons, theme tokens, fonts, logos, sidebar/top-bar chrome and the
   login → setup → app flow must match the reference files. Copy reference files
   verbatim first, then change only what data wiring requires. Never restyle.
2. **Reference is read-only.** Never modify anything under
   `/Users/adinayak18/Downloads/capex-frontend`.
3. **Backend is untouched.** Do not edit anything under `backend/`. Use the existing
   data layer: `frontend/src/audit-api.ts`, `frontend/src/types.ts`,
   `frontend/src/utils.ts` (`BASE_URL`, `responseError`, `requestErrorMessage`),
   `frontend/src/permissions.ts`. You may add functions to `audit-api.ts` for
   endpoints that exist in the backend but lack a client function.
4. **Live-data pattern.** For each wired screen put pure mapping functions
   (API type → the view shape the CAPEX page renders) in
   `frontend/src/lib/live/<area>.ts`, with `node --test` tests in
   `frontend/live-<area>.test.mjs` importing the `.ts` file directly (Node 26 strips
   types, same as the existing tests). Pages call `audit-api.ts` through the session
   context, show the CAPEX `Empty` component (from `components/ui/bits.tsx`) for
   empty data, a muted loading line while fetching, and `useToast()` for errors
   (`requestErrorMessage(err)`). Keep the CAPEX mock file for anything the backend
   cannot supply on that page (e.g. charts with no API field) — do not invent API
   fields.
5. **Backend is authoritative for roles.** Real user role (`admin|partner|manager|preparer|client`)
   drives permissions via `permissions.ts`. CAPEX demo roles map:
   `partner → Partner`, `admin|manager → Manager`, `preparer|client → Article`.
6. **Toolchain.** npm only (keep `package-lock.json` in sync; no bun/pnpm). Tailwind
   CSS 4 via `@tailwindcss/vite`, `wouter` router, `lucide-react`, `clsx`,
   `tailwind-merge`, `class-variance-authority`, `@radix-ui/react-slot`,
   `tw-animate-css` — same versions as the reference `package.json`. Keep the existing
   React 19 / Vite / TypeScript versions unless a reference dependency requires a change.
   `@` alias → `./src` in `vite.config.ts` and `tsconfig`.
7. **Green gates per task.** In `frontend/`: `npm run build`, `npm test`,
   `npm run lint` all pass before each commit.
8. **Commits** end with the trailer `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
   Conventional subject prefix `feat(frontend):` / `test(frontend):` / `chore(frontend):`.
9. **Case-insensitive filesystem (macOS).** The router file stays `src/App.tsx`
   (the reference names it `app.tsx`); `main.tsx` imports `./App`.
10. Old ledger-scrutiny components can be read from git at any time:
    `git show main:frontend/src/components/<Name>.tsx` — use them to learn how each
    API call and state machine is driven today.

## Screen → backend map

| CAPEX route / page | Backend source (see old component on `main`) |
|---|---|
| `/` login | `POST /auth/login`, `/auth/register`, `/auth/google` — `AuthScreen.tsx` |
| `/setup` | `POST /entities`, `createEngagement` — `AddEntityModal.tsx`, `EngagementDashboard.tsx` |
| top-bar entity/engagement switcher | `GET /entities`, `listEngagements` — `EntitySidebar.tsx`, `AppHeader.tsx` |
| `/app` overview | engagement + findings/evidence/recons/workpapers counts — `EngagementDashboard.tsx` |
| `/app/planning` | `getPlanning`, `transitionPlanning`, checklist/risk/materiality/sampling/tasks — `PlanningWorkspace.tsx` |
| `/app/import`, `/app/dataset` | periods, `/upload`, `/upload-source`, `/upload-xlsx/*`, `/import-from-tally` — `XlsxUploadModal.tsx`, `AddPeriodModal.tsx`, `App.tsx` |
| `/app/scrutiny` | `POST /entities/{id}/scrutiny-run`, `GET /entities/{id}/exceptions` — `ScrutinyWorkspace.tsx` |
| `/app/findings`, `/app/findings/:id` | `listFindings`, `updateFinding`, exceptions PATCH — `FindingsInbox.tsx`, `ExceptionDrawer.tsx` |
| `/app/evidence` | evidence API — `EvidenceWorkspace.tsx` |
| `/app/analytics` | `getAnalytics`, account mappings — `AnalyticsWorkspace.tsx` |
| `/app/reconciliations`, `/:id` | reconciliations API — `ReconciliationWorkspace.tsx` |
| `/app/workpapers` | `listWorkpapers`, `createWorkpaper` — `WorkpaperWorkspace.tsx` |
| `/app/review` | `listReviewPoints`, `transitionReviewPoint`, approve/lock engagement — `ReviewQueue.tsx`, `PartnerApproval.tsx` |
| `/app/audit-pack` | audit-pack API + exports — `AuditPackWorkspace.tsx` |
| `/flow`, `/app/settings`, `/app/modules/*`, `/app/confidentiality` | none — stay mock |

---

### Task 1: Toolchain and verbatim CAPEX scaffold

Files: `frontend/package.json`, `package-lock.json`, `vite.config.ts`, `tsconfig*.json`,
`index.html`, delete `tailwind.config.js` + `postcss.config.js` (and `autoprefixer`
/ tailwind 3 deps), `src/main.tsx`, `src/App.tsx`, `src/styles.css` (replaces
`index.css`/`App.css` usage), new `src/components/{shell,role,theme,module,toast,provider}.tsx`,
`src/components/ui/{bits,button}.tsx`, `src/lib/{utils,mock,mock-tax,mock-gst,mock-docs}.ts`,
`src/pages/*.tsx` (all 31 reference pages), `public/` (copy reference `public/images`,
`favicon.ico`, `og-image.png`).

Steps:
1. Add the reference dependencies (Global Constraint 6) and wire Tailwind 4 in
   `vite.config.ts` with the `@` alias; keep the existing `server`/`preview`
   `Cross-Origin-Opener-Policy` headers (Google sign-in needs them).
2. Copy every reference `src/` file verbatim to the same relative path under
   `frontend/src/`, except `app.tsx` → `App.tsx` (Constraint 9). Copy `index.html`
   from the reference. Copy reference `public/` assets in; leave existing
   `public/` files in place.
3. `src/main.tsx` mounts exactly as the reference does (wouter `<Router>` + `App`).
   The new `App.tsx` is the reference router verbatim — mock-only for now.
4. Do not delete the old `src/components/*.tsx` ledger-scrutiny components or
   `audit-api.ts`/`types.ts`/`utils.ts`/`permissions.ts` yet; they must still compile.
   Name collision: reference has `src/lib/utils.ts`; the old `src/utils.ts` stays at its path.
5. The old source-grep tests that read the old `App.tsx`
   (`audit-platform-accessibility.test.mjs`, `auth-gis-lifecycle.test.mjs`, others —
   check each) will fail now. For each failing assertion: delete assertions that only
   check the old `App.tsx` layout; keep every assertion about `audit-api.ts`,
   `permissions.ts` and `AuthScreen.tsx` logic. Record in the report which assertions
   were removed and why.
6. Gates: `npm run build`, `npm test`, `npm run lint` pass. `npm run dev` renders `/`
   and `/app` identically to the reference (spot-check by running both dev servers).

### Task 2: Session layer, real login, route guard, engagement context

Files: new `src/components/session.tsx`, `src/components/provider.tsx`,
`src/components/role.tsx`, `src/components/shell.tsx`, `src/pages/login.tsx`,
`src/pages/setup.tsx`, `src/App.tsx`, `src/components/AuthScreen.tsx`,
`src/lib/live/session.ts`, `live-session.test.mjs`.

Steps:
1. `session.tsx`: `SessionProvider` holding `token`/`user` (same localStorage keys
   `ledger_scrutiny_token` / `ledger_scrutiny_user` as old `App.tsx`), `authFetch`
   (Bearer header, 401 → logout, identical to old `App.tsx`), `logout()`,
   `entities`, `engagements`, `activeEngagement`, `activeEntity`,
   `setActiveEngagementId` (persist id in localStorage `capex-engagement`), `refresh()`.
   Export `useSession()`. Mount it inside `provider.tsx` above `RoleProvider`.
2. `role.tsx`: role comes from `user.role` mapped per Constraint 5
   (mapping function in `lib/live/session.ts`, tested). Keep `permissionMatrix`,
   masking helpers and `can()`. The top-bar `RoleSwitcher` keeps its exact markup but
   is display-only (shows the mapped role; no switching).
3. Login: `pages/login.tsx` keeps the reference look. Its form posts to
   `/auth/login` (and register/Google via the logic in `AuthScreen.tsx`). Keep the
   Google GIS module-level singleton logic of `AuthScreen.tsx` intact (its test
   `auth-gis-lifecycle.test.mjs` asserts it); restructure only as far as needed for
   the login page to reuse it. On success → `/setup` if the org has no engagement,
   else `/app`.
4. Route guard in `App.tsx`: unauthenticated users on any route except `/` and
   `/login` are redirected to `/`.
5. `setup.tsx`: the reference steps stay; the firm/client step submits `POST /entities`
   then `createEngagement` with real values; on finish set the new engagement active
   and go to `/app`.
6. `shell.tsx`: entity/engagement switcher lists real engagements from the session;
   user avatar/name/email from `user`; sign-out calls `logout()`. Dataset status pill
   stays mock until Task 4.

### Task 3: Overview and Planning wired

Files: `src/pages/overview.tsx`, `src/pages/planning.tsx`, `src/lib/live/overview.ts`,
`src/lib/live/planning.ts`, tests.
Overview: engagement name/FY/status from the active engagement; finding, evidence,
recon and workpaper counts from their list endpoints; keep the compliance-module card mock.
Planning: render `getPlanning` (status, checklist, risks, materiality, sampling,
tasks) in the reference layout; wire the transitions and saves exactly as
`PlanningWorkspace.tsx` on `main` does, gated by `nextPlanningActions(status, role)`.

### Task 4: Import and Dataset wired

Files: `src/pages/import.tsx`, `src/pages/dataset.tsx`, `src/lib/live/dataset.ts`, tests;
`shell.tsx` dataset pill.
Import: reference look; Tally XML / Excel GL / baseline upload and Tally import call the
same endpoints as old `App.tsx` + `XlsxUploadModal.tsx` (including the XLSX
preview→confirm flow and period creation from `AddPeriodModal.tsx`). Import batch
list from real ingestion results/periods. Dataset: readiness from real periods/ingestion
results. Shell dataset status pill reflects the real state.

### Task 5: Scrutiny, Findings, Finding detail wired

Files: `src/pages/scrutiny.tsx`, `src/pages/findings.tsx`, `src/pages/finding-detail.tsx`,
`src/lib/live/findings.ts`, tests.
Scrutiny run button → `scrutiny-run`, progress bar per reference, results from the run
summary + exceptions. Findings list from `listFindings` (and entity exceptions where
the old `ScrutinyWorkspace.tsx` uses them), severity via `formatSeverity`, rule codes
via `ruleLabel`. Detail page: status changes and notes via `updateFinding` / exception
PATCH as `ExceptionDrawer.tsx` does; writes gated by `canWriteAudit`.

### Task 6: Evidence wired

Files: `src/pages/evidence.tsx`, `src/lib/live/evidence.ts`, tests.
Requests, folders, uploads, versions, links, comments, review transitions and download —
all as `EvidenceWorkspace.tsx` on `main`, in the reference layout. Gate with
`canWriteEvidence` / `canStartEvidenceReview` / `nextEvidenceRequestActions`.

### Task 7: Analytics and Reconciliations wired

Files: `src/pages/analytics.tsx`, `src/pages/reconciliations.tsx`,
`src/lib/live/{analytics,reconciliations}.ts`, tests.
Analytics: Schedule III, ageing, roll-forward, lead schedule from `getAnalytics`;
mappings via account-mapping functions. Reconciliations list/detail from
`listReconciliations`; import/create/transition as `ReconciliationWorkspace.tsx`.

### Task 8: Workpapers, Review, Audit pack wired

Files: `src/pages/{workpapers,review,audit-pack}.tsx`,
`src/lib/live/{workpapers,review,audit-pack}.ts`, tests.
As `WorkpaperWorkspace.tsx`, `ReviewQueue.tsx`, `PartnerApproval.tsx`,
`AuditPackWorkspace.tsx` on `main`: create workpaper, review-point transitions,
engagement approve/lock (`canApproveEngagement`), pack build/opinion/approve/issue/lock
(`canApproveFinalPack`) and PDF/XLSX/ZIP export via `exportAuditPack` (real download,
replacing the mock `ExportButton` toast on this page only).

### Task 9: Remove legacy UI, docs

Delete the old ledger-scrutiny `src/components/*.tsx` files no longer imported,
`src/App.css`, `src/index.css`, `src/assets/` if unused. Update remaining tests that
read deleted files: rewrite assertions that protected behaviour so they target the new
file holding that behaviour; delete assertions about removed layout only. Update
`frontend/README.md` (run, routes table, live vs mock screens). Gates pass; `npm run dev`
against the backend works end to end (login → setup → app).
