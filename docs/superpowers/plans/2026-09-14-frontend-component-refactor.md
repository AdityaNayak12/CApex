# Frontend Component Separation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Split the frontend's monolithic `App.tsx` into focused components without changing user-visible behavior or API behavior.

**Architecture:** Keep `App.tsx` as the authenticated application container: state, effects, request handlers, and composition stay there. Move cohesive view responsibilities into `frontend/src/components`, with typed props carrying state and callbacks. Keep the existing `XlsxUploadModal` in place and reuse existing CSS classes and dependencies.

**Tech Stack:** React 19, TypeScript, Vite, Tailwind utility classes, existing frontend dependencies only.

**Spec:** Approved chat design on 2026-09-14; no separate design document.

## Global Constraints

- Preserve existing authentication, upload, scrutiny, review, filtering, sorting, and modal behavior.
- Use the existing `frontend/src/components` directory for extracted components.
- Keep API state and request orchestration in `App.tsx`; extracted components receive typed props and callbacks.
- Do not add dependencies, redesign styles, or modify backend files.
- Preserve unrelated existing working-tree changes.
- Verify with `npm run build` and `npm run lint` from `frontend`.

---

### Task 1: Extract focused frontend components

**Files:**
- Create: `frontend/src/components/AuthScreen.tsx`
- Create: `frontend/src/components/AppHeader.tsx`
- Create: `frontend/src/components/EntitySidebar.tsx`
- Create: `frontend/src/components/ScrutinyWorkspace.tsx`
- Create: `frontend/src/components/AddEntityModal.tsx`
- Create: `frontend/src/components/AddPeriodModal.tsx`
- Create: `frontend/src/components/ExceptionDrawer.tsx`
- Create: `frontend/src/types.ts`
- Create: `frontend/src/utils.ts`
- Modify: `frontend/src/App.tsx`
- Test: `frontend` build and lint checks

**Interfaces:**
- `types.ts` exports the existing `Entity`, `Exception`, `IngestionResult`, period, auth-user, and upload-source shapes used across components.
- `utils.ts` exports existing pure helpers: `ruleLabel`, `responseError`, `requestErrorMessage`, and `formatPeriodLabel`.
- `AuthScreen` owns login/register/Google screen state and accepts `baseUrl` plus `onSuccess`.
- `AppHeader` accepts the current user and `onLogout`.
- `EntitySidebar` accepts entity list, selected entity id, loading state, add-client callback, and selection callback.
- `ScrutinyWorkspace` renders selected-entity state, periods, import status, exception filters/table, and action callbacks; it owns no API state.
- `AddEntityModal`, `AddPeriodModal`, and `ExceptionDrawer` render their existing modal/drawer flows from typed props and callbacks.
- `App.tsx` composes these components and remains the only owner of cross-screen state and API calls.

- [ ] **Step 1: Inventory current App responsibilities and define shared types/interfaces.**

  Use current `App.tsx` behavior as source of truth. Move only types and pure helpers needed by multiple components; do not alter endpoint strings, payloads, labels, or state transitions.

- [ ] **Step 2: Extract authentication and shell components.**

  Move `AuthScreen` and the repeated brand/session header markup into `AuthScreen.tsx` and `AppHeader.tsx`. Keep Google GIS initialization behavior unchanged and keep logout handling in `App.tsx`.

- [ ] **Step 3: Extract authenticated workspace views.**

  Move entity list markup into `EntitySidebar.tsx`. Move selected-entity summary, period controls, import result, empty state, filters, summary cards, and exception table into `ScrutinyWorkspace.tsx`. Keep callbacks in `App.tsx`; pass all values explicitly.

- [ ] **Step 4: Extract modal and drawer markup.**

  Move client creation form to `AddEntityModal.tsx`, financial-period/source chooser to `AddPeriodModal.tsx`, and workpaper review UI to `ExceptionDrawer.tsx`. Preserve file input refs, opener behavior, status buttons, and existing conditional rendering.

- [ ] **Step 5: Replace inline JSX and remove obsolete local declarations.**

  Compose extracted components from `App.tsx`, remove moved JSX/types/helpers/imports, and keep `XlsxUploadModal` integration unchanged. Confirm `App.tsx` contains orchestration rather than duplicated presentation markup.

- [ ] **Step 6: Run verification and commit.**

  Run `npm run build` and `npm run lint` from `frontend`. Fix only refactor-caused errors. Commit frontend source and plan-related files without staging unrelated backend changes.

