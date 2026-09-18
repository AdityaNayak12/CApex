# Audit Platform Expansion Design

## Goal

Extend the existing ledger-scrutiny product into a deterministic, reviewable audit workflow covering engagement planning, evidence, forensic scrutiny, accounting analytics, statutory reconciliation, workpapers, review, and final reporting. Existing canonical ingestion, dataset readiness, trial-balance, scrutiny, exception, and review-action behavior remains authoritative.

## Delivery boundary

The benchmark is implemented as sequential vertical slices, not one cross-cutting rewrite. Each phase must leave a usable API and UI path, migration, authorization checks, and tests. Unsupported source adapters, portal integrations, or audit conclusions must remain visibly unsupported until implemented and tested.

The first release remains synchronous. No queue, microservice, OCR, LLM, ML, or new storage service is introduced. Local evidence storage is acceptable behind a narrow service that validates names, type, size, ownership, and generated storage keys; API responses never reveal filesystem paths.

## Existing foundation retained

- `ImportBatch` remains immutable provenance root for uploaded accounting data.
- `JournalEntry`, `JournalLine`, and `BalanceCheckpoint` remain canonical accounting records.
- `TrialBalanceSnapshot` remains query projection for ready datasets.
- Dataset resolution and fingerprints remain source-selection authority.
- `ScrutinyRun`, `AuditException`, and `ReviewAction` remain forensic execution, finding, and append-only review history foundations.
- Entity access continues to require `Entity.organization_id == current_user.organization_id`.
- Existing FastAPI, SQLAlchemy, Alembic, React, TypeScript, pytest, and Vite patterns stay in use.

## Shared workflow rules

Workflow transitions are explicit service functions validated against fixed transition maps. Approval and locking require role checks and append an immutable activity entry. Locked records cannot mutate; versioned records create a successor version instead.

All phase-owned records carry `organization_id` directly or derive it through a required engagement/entity relationship. API lookups apply organization scope in the query and return `404` for foreign records. Roles are `admin`, `partner`, `manager`, `preparer`, and `client`; least privilege applies per endpoint.

`AuditActivity` is one append-only table for security- and audit-relevant actions across planning, evidence, findings, reconciliations, workpapers, reviews, approvals, locks, and final packs. It stores actor, organization, entity, engagement, action, object type/ID, safe metadata, and timestamp. Sensitive document contents, credentials, and raw tax rows are excluded.

## Phase architecture

### Phase 1: Engagement planning

Add `Engagement`, `EngagementMember`, `PlanningChecklist`, `RiskAssessment`, `MaterialityAssessment`, `SamplingPlan`, and `AuditTask`. `Engagement` binds organization, entity, period, scope, status, letter metadata, and partner-review state. Child records use engagement ownership and named preparer/reviewer/approver user IDs where relevant.

Planning status follows `draft -> prepared -> under_review -> approved -> locked`; rejection returns to `draft` with a required note. Materiality and sampling inputs and calculations are persisted so outputs are reproducible. UI adds engagement dashboard and planning workspace.

### Phase 2: Evidence data room

Add `EvidenceFolder`, `EvidenceFile`, `EvidenceVersion`, `EvidenceRequest`, `EvidenceComment`, and `EvidenceLink`. A file is a logical record; immutable versions own storage key, content hash, original filename, media type, byte size, uploader, and timestamp. Links use typed target fields restricted to supported audit objects.

Request states support `requested -> uploaded -> under_review -> accepted` and `requested -> uploaded -> rejected -> resubmitted`. Upload validation uses an allowlist and fixed size ceiling. Download streams only after organization/entity authorization. UI adds folder, request, upload, review, and link flows.

### Phase 3: Forensic scrutiny

Extend `AuditException` instead of adding a parallel finding table. Add stable rule ID, explanation, suggested action, optional professional reference, journal entry reference, source reference metadata, assignee, resolution metadata, and richer workflow state. Add normalized link rows only where many-to-many evidence or journal references require them.

Forensic rules consume active canonical journal entries and lines. Each rule is a pure deterministic function returning findings with a reproducible fingerprint. Exact duplicate, deterministic near-duplicate, round value, manual, period-end, post-close/backdated, weekend/ configured-holiday, voucher-type, suspense, abnormal balance, high-value, user concentration, account concentration/movement, reversal, and missing narration/reference checks form a versioned pack. Thresholds are explicit engagement/entity settings or documented constants. Existing trial-balance rules continue unchanged.

Finding states are `open`, `assigned`, `investigating`, `client_query`, `resolved`, `accepted_risk`, and `false_positive`. UI evolves current exception workspace into findings inbox while retaining prior behavior.

### Phase 4: Schedule III and analytics

Add account classification fields and review state to the existing ledger account through `AccountMapping`, plus mapping exceptions. Derived services use canonical balances to produce Schedule III groupings, lead schedules, roll-forwards, comparisons, trends, ageing, fixed-asset, bank, related-party, loans/advances, and contingent-liability payloads. No second ledger model is created.

Outputs become typed workpaper payloads once Phase 6 lands; before then, endpoints return deterministic report contracts. Variance thresholds create reviewable `AuditException` records with report lineage.

### Phase 5: Statutory reconciliations

Use shared `Reconciliation`, `ReconciliationSource`, `ReconciliationMatch`, and `ReconciliationException` tables with a typed reconciliation kind. Imported CSV/XLSX/PDF metadata is validated and versioned; structured rows retain source row IDs and hashes. PDF support initially retains evidence and accepts only explicitly supported structured extraction contracts—no claim of arbitrary PDF parsing.

GST, TDS, PF, PT, and ESI matching functions are deterministic and kind-specific. Each exception links source row IDs, journal lines, evidence, rule explanation, resolution, reviewer, and timestamp. Status follows `not_started -> imported -> matched -> exceptions -> reviewed -> approved`. UI uses one reconciliation workspace filtered by kind.

### Phase 6: Workpapers

Add one `Workpaper` model plus `WorkpaperVersion`, `WorkpaperEvidenceLink`, `WorkpaperFindingLink`, and `WorkpaperReviewNote`. Type registry defines the 32 supported workpaper generators and their payload validators without 32 tables. A version stores structured payload, source dataset fingerprint, source references, professional references, authorship, status, and lock timestamp.

Generators query existing phase data and refuse generation when required sources are absent. PDF and XLSX exports use existing Python libraries where sufficient; ZIP uses stdlib. Export manifests contain hashes and evidence indexes. No empty workpaper is generated.

### Phase 7: Controls and sign-off

Add `ControlQuestionnaire`, `Control`, `ControlTest`, `ControlDeficiency`, and generalized `ReviewPoint`. Workpaper lifecycle is `draft -> prepared -> manager_review -> partner_review -> approved -> issued`. Approval and engagement lock require partner role. Editing a locked workpaper creates a new version.

### Phase 8: Final audit pack

Add `AuditPack` and versioned generated manifests referencing findings, exceptions, misstatements, management-letter data, Form 3CD data, Schedule III reports, reconciliations, evidence index, review status, partner sign-off, UDIN metadata, and SA 700/705/706 opinion metadata. Opinion remains partner-authored and partner-approved; no automatic unmodified opinion.

### Phase 9: Adapters

Add Zoho, SAP, bank-statement CSV/XLSX, and generic challan adapters behind existing ingestion normalization contracts. Adapters produce canonical records and immutable raw `ImportBatch` provenance. Rules never branch on source adapter.

## API shape

New routers are grouped by bounded resources rather than extending the existing large scrutiny router:

- `/engagements` and `/engagements/{id}/planning`
- `/engagements/{id}/evidence`
- `/engagements/{id}/findings`
- `/engagements/{id}/analytics`
- `/engagements/{id}/reconciliations`
- `/engagements/{id}/workpapers`
- `/engagements/{id}/controls` and `/review-queue`
- `/engagements/{id}/audit-packs`

Pydantic request/response schemas stay next to each router or in a focused schema module when reused. Services own transition, generation, and matching logic; routers own validation, authorization lookup, transaction boundary, and serialization.

## Frontend shape

Keep one React application and existing styles. Add route-like workspace state without adding a routing dependency unless navigation complexity proves native state insufficient. Split the current `App` orchestration incrementally into engagement-scoped workspaces. Shared accessible primitives remain plain React components. Every screen includes loading, error, empty, keyboard, and narrow-layout states.

## Testing and migration

Every backend behavior begins with a failing pytest. Each phase includes model, service/rule, API authorization, cross-organization isolation, migration, idempotency where relevant, lineage, and lock tests. Important frontend workflows receive deterministic component/helper coverage or API integration coverage; frontend build and lint remain gates.

Each schema phase gets one ordered Alembic revision with upgrade and downgrade. Full backend regression, frontend build/lint/tests, and migration upgrade checks run at phase end. The final gate exercises import through final audit pack.

Current baseline has 271 passing tests and 7 migration-test failures caused by the existing helper invoking `python -m alembic`, unsupported by the installed Alembic package. This environmental baseline defect is tracked separately and must not mask new failures.

## Deliberate simplifications

- Synchronous jobs until measured runtime requires background execution.
- Local protected evidence storage until deployment needs object storage.
- Typed JSON for variable workpaper/report payloads; relational tables only for identity, workflow, links, and query-critical fields.
- Configured holiday dates; no external holiday API.
- Import contracts before government portal connectors.
- Existing exceptions extended into findings; no duplicate finding aggregate.

## Success criteria

Each phase is independently usable and reviewed. Same input yields same finding, reconciliation, and workpaper output. Every conclusion traces to canonical rows and evidence. Cross-organization access fails. Approval and lock actions are immutable. Product text claims only workflows covered by passing tests.
