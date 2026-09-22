# Audit Platform Expansion Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Extend ledger-scrutiny into a deterministic engagement-to-final-pack audit workflow while retaining its canonical accounting and scrutiny foundations.

**Architecture:** Add engagement-scoped feature modules beside existing ingestion and scrutiny code. Reuse canonical journals, dataset fingerprints, `AuditException`, and `ReviewAction`; use relational workflow/link records plus typed JSON only for variable audit payloads. Deliver each phase as a tested vertical slice.

**Tech Stack:** Python 3.11+, FastAPI, SQLAlchemy 2.x, Alembic, Postgres/SQLite tests, pytest, React 19, TypeScript 6, Vite, openpyxl, stdlib ZIP.

**Spec:** `docs/superpowers/specs/2026-09-18-audit-platform-expansion-design.md`

## Global Constraints

- No LLM/ML decisions for audit conclusions.
- All audit rules must be deterministic, explainable, repeatable, and testable.
- Preserve immutable raw artifacts and source provenance.
- Reuse canonical journals, trial-balance snapshots, dataset readiness, scrutiny, exceptions, and review actions.
- Use Alembic for every schema change.
- Every backend behavior change requires tests first.
- Every organization/entity-owned query must enforce organization isolation and return `404` for foreign records.
- Roles are exactly `admin`, `partner`, `manager`, `preparer`, and `client`.
- Never expose evidence storage paths or log credentials, tax rows, or document contents.
- Locked workpapers are immutable; edits create a new version.
- Do not claim adapters, portal integrations, exports, or workpapers until implemented and tested.
- No speculative services, queues, dependencies, or duplicate accounting model.

---

### Task 1: Restore green migration baseline and add audit module shell

**Files:**
- Create: `backend/app/audit/__init__.py`
- Create: `backend/app/audit/activity.py`
- Modify: `backend/app/db/models.py`
- Modify: `backend/app/main.py`
- Modify: `backend/tests/test_canonical_migration.py`
- Create: `backend/tests/test_audit_activity.py`

**Interfaces:**
- Produces: `append_activity(db, *, actor_id, organization_id, action, object_type, object_id, entity_id=None, engagement_id=None, metadata=None) -> AuditActivity`
- Produces: `require_role(user, *roles) -> None`

- [ ] **Step 1: Write failing tests**

```python
def test_append_activity_is_immutable(session, user):
    row = append_activity(session, actor_id=user.id, organization_id=user.organization_id,
                          action="engagement.created", object_type="engagement", object_id=7)
    session.commit()
    assert row.metadata_json == {}

def test_require_role_rejects_preparer(user):
    user.role = "preparer"
    with pytest.raises(HTTPException) as error:
        require_role(user, "partner")
    assert error.value.status_code == 403
```

- [ ] **Step 2: Run RED checks**

Run: `cd backend && PYTHONPATH=. pytest tests/test_audit_activity.py tests/test_canonical_migration.py -q`

Expected: activity imports fail; existing migration tests fail because `_run_upgrade` invokes `python -m alembic`.

- [ ] **Step 3: Implement minimum shell**

Add `User.role` with default `preparer`, `AuditActivity` with append-only fields from the spec, and helper functions. Import audit models during app startup. Change migration test helper to execute the installed `alembic` console script using `Path(sys.executable).with_name("alembic")`; do not change migration assertions.

- [ ] **Step 4: Run GREEN checks**

Run: `cd backend && PYTHONPATH=. pytest tests/test_audit_activity.py tests/test_canonical_migration.py -q`

Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add backend/app backend/tests
git commit -m "feat: add audit activity foundation"
```

### Task 2: Phase 1 engagement planning backend

**Files:**
- Create: `backend/app/audit/planning.py`
- Create: `backend/app/routers/engagements.py`
- Create: `backend/alembic/versions/20260918_engagement_planning.py`
- Modify: `backend/app/main.py`
- Create: `backend/tests/test_engagement_planning.py`
- Create: `backend/tests/test_engagement_api.py`

**Interfaces:**
- Produces models: `Engagement`, `EngagementMember`, `PlanningChecklist`, `RiskAssessment`, `MaterialityAssessment`, `SamplingPlan`, `AuditTask`
- Produces: `transition_planning(db, engagement, target_status, actor, note=None) -> Engagement`
- Produces endpoints under `/engagements` and `/engagements/{engagement_id}/planning`

- [ ] **Step 1: Write failing workflow and isolation tests**

```python
def test_planning_requires_valid_transition(client, preparer_headers, entity_id):
    engagement = create_engagement(client, preparer_headers, entity_id)
    response = client.post(f"/engagements/{engagement['id']}/planning/approve",
                           headers=preparer_headers, json={"note": "ready"})
    assert response.status_code == 403

def test_foreign_engagement_is_hidden(client, foreign_headers, engagement_id):
    assert client.get(f"/engagements/{engagement_id}", headers=foreign_headers).status_code == 404
```

- [ ] **Step 2: Run RED checks**

Run: `cd backend && PYTHONPATH=. pytest tests/test_engagement_planning.py tests/test_engagement_api.py -q`

Expected: route/model imports fail.

- [ ] **Step 3: Implement models, transitions, CRUD, review, and history**

Use exact states `draft`, `prepared`, `under_review`, `approved`, `locked`. Rejection requires note and returns to `draft`. Store calculation inputs/results for materiality and sampling. Every transition appends `AuditActivity`.

- [ ] **Step 4: Add and run migration test**

Run: `cd backend && PYTHONPATH=. pytest tests/test_engagement_planning.py tests/test_engagement_api.py tests/test_canonical_migration.py -q`

Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add backend
git commit -m "feat: add engagement planning workflow"
```

### Task 3: Phase 1 planning frontend

**Files:**
- Create: `frontend/src/components/EngagementDashboard.tsx`
- Create: `frontend/src/components/PlanningWorkspace.tsx`
- Create: `frontend/src/audit-api.ts`
- Modify: `frontend/src/App.tsx`
- Modify: `frontend/src/types.ts`
- Create: `frontend/audit-planning.test.mjs`
- Modify: `frontend/package.json`

**Interfaces:**
- Consumes: Task 2 engagement and planning JSON contracts.
- Produces: engagement selection, create/edit, planning forms, task assignment, submit/review/approve controls.

- [ ] **Step 1: Write failing deterministic UI/API contract test**

```javascript
test("planning actions expose only allowed next states", () => {
  assert.deepEqual(nextPlanningActions("draft", "preparer"), ["prepared"])
  assert.deepEqual(nextPlanningActions("under_review", "partner"), ["approved", "draft"])
})
```

- [ ] **Step 2: Run RED check**

Run: `cd frontend && npm test -- --run audit-planning.test.mjs`

Expected: missing helper/test script.

- [ ] **Step 3: Implement accessible planning workspace**

Use existing authenticated fetch and styles. Include loading, error, empty, keyboard-labelled forms, narrow layout, and status-dependent actions. Do not add router or form dependencies.

- [ ] **Step 4: Run GREEN checks**

Run: `cd frontend && npm test -- --run audit-planning.test.mjs && npm run build && npm run lint`

Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add frontend
git commit -m "feat: add engagement planning workspace"
```

### Task 4: Phase 2 evidence data room

**Files:**
- Create: `backend/app/audit/evidence.py`
- Create: `backend/app/routers/evidence.py`
- Create: `backend/alembic/versions/20260919_evidence_room.py`
- Modify: `backend/app/main.py`
- Create: `backend/tests/test_evidence_room.py`
- Create: `frontend/src/components/EvidenceWorkspace.tsx`
- Modify: `frontend/src/audit-api.ts`
- Modify: `frontend/src/types.ts`
- Create: `frontend/evidence-workflow.test.mjs`

**Interfaces:**
- Produces models: `EvidenceFolder`, `EvidenceFile`, `EvidenceVersion`, `EvidenceRequest`, `EvidenceComment`, `EvidenceLink`
- Produces: `store_evidence_version(upload, *, organization_id, engagement_id, uploader_id) -> EvidenceVersion`
- Produces endpoints under `/engagements/{engagement_id}/evidence`

- [ ] **Step 1: Write failing upload, lineage, transition, traversal, size/type, and foreign-access tests**

```python
def test_evidence_download_never_returns_storage_path(client, headers, evidence_upload):
    body = client.get(evidence_upload["download_url"], headers=headers).json()
    assert "storage_key" not in body

def test_rejected_request_must_be_resubmitted_before_review(request_record):
    with pytest.raises(ValueError):
        transition_request(request_record, "under_review")
```

- [ ] **Step 2: Run RED checks**

Run: `cd backend && PYTHONPATH=. pytest tests/test_evidence_room.py -q`

Expected: imports fail.

- [ ] **Step 3: Implement protected local storage and evidence workflow**

Generate server-owned UUID storage keys; sanitize display names; allow configured PDF, image, CSV, XLSX, and XML media types; enforce fixed byte limit before write; hash content; make versions immutable. Implement exact request paths from spec and activity records.

- [ ] **Step 4: Implement and verify frontend**

Run: `cd frontend && npm test -- --run evidence-workflow.test.mjs && npm run build && npm run lint`

Expected: all pass.

- [ ] **Step 5: Run phase regression and commit**

Run: `cd backend && PYTHONPATH=. pytest -q`

```bash
git add backend frontend
git commit -m "feat: add evidence data room"
```

### Task 5: Phase 3 forensic rule pack and findings workflow

**Files:**
- Create: `backend/app/rules/forensics.py`
- Create: `backend/app/audit/findings.py`
- Create: `backend/app/routers/findings.py`
- Create: `backend/alembic/versions/20260920_forensic_findings.py`
- Modify: `backend/app/db/models.py`
- Modify: `backend/app/routers/scrutiny.py`
- Modify: `backend/app/rules/engine.py`
- Create: `backend/tests/test_forensic_rules.py`
- Create: `backend/tests/test_findings_api.py`
- Modify: `frontend/src/components/ExceptionDrawer.tsx`
- Create: `frontend/src/components/FindingsInbox.tsx`

**Interfaces:**
- Produces: `run_forensic_checks(entity, entries, period_start, period_end, settings) -> list[AuditException]`
- Produces stable rule IDs prefixed `FOR-` and findings endpoints under `/engagements/{engagement_id}/findings`

- [ ] **Step 1: Write one failing table-driven test for all required rules**

```python
@pytest.mark.parametrize("fixture_name,rule_id", [
    ("duplicate", "FOR-DUPLICATE"), ("round", "FOR-ROUND"),
    ("manual", "FOR-MANUAL"), ("period_end", "FOR-PERIOD-END"),
    ("backdated", "FOR-BACKDATED"), ("weekend", "FOR-WEEKEND"),
    ("missing_text", "FOR-MISSING-TEXT"), ("reversal", "FOR-REVERSAL"),
])
def test_forensic_rule_is_reproducible(fixtures, fixture_name, rule_id):
    first = run_case(fixtures[fixture_name])
    second = run_case(fixtures[fixture_name])
    assert rule_id in {row.rule_name for row in first}
    assert [row.fingerprint for row in first] == [row.fingerprint for row in second]
```

- [ ] **Step 2: Run RED checks**

Run: `cd backend && PYTHONPATH=. pytest tests/test_forensic_rules.py tests/test_findings_api.py -q`

Expected: module/routes fail.

- [ ] **Step 3: Implement pure deterministic rules and extend exceptions**

Cover every rule named in Phase 3. Near-duplicate matching uses normalized date, amount, account set, and narration tokens with explicit equality/one-field-difference rules—no fuzzy or ML scoring. Add assignee, journal/source/evidence references, explanation, suggested action, professional reference, and exact states from spec. Preserve existing fingerprint review carry-forward.

- [ ] **Step 4: Verify backend and frontend**

Run: `cd backend && PYTHONPATH=. pytest tests/test_forensic_rules.py tests/test_findings_api.py tests/test_rules_engine.py tests/test_api_integration.py -q`

Run: `cd frontend && npm run build && npm run lint`

- [ ] **Step 5: Commit**

```bash
git add backend frontend
git commit -m "feat: add deterministic forensic findings"
```

### Task 6: Phase 4 Schedule III mapping and accounting analytics

**Files:**
- Create: `backend/app/audit/analytics.py`
- Create: `backend/app/routers/analytics.py`
- Create: `backend/alembic/versions/20260921_account_mapping.py`
- Modify: `backend/app/main.py`
- Create: `backend/tests/test_audit_analytics.py`
- Create: `frontend/src/components/AnalyticsWorkspace.tsx`

**Interfaces:**
- Produces model: `AccountMapping`
- Produces: `build_account_rollforward(...)`, `build_lead_schedule(...)`, `build_ageing(...)`, `build_schedule_iii(...)`
- Produces endpoints under `/engagements/{engagement_id}/analytics`

- [ ] **Step 1: Write failing balance identity, grouping, ageing, variance, and isolation tests**

```python
def test_rollforward_uses_canonical_balance_identity(dataset):
    row = build_account_rollforward(dataset)[0]
    assert row.closing_balance == row.opening_balance + row.period_movement
```

- [ ] **Step 2: Run RED check**

Run: `cd backend && PYTHONPATH=. pytest tests/test_audit_analytics.py -q`

- [ ] **Step 3: Implement required reports from canonical records**

Implement Schedule III mapping/review/exceptions, BS/P&L lead schedules, roll-forward, prior comparison, monthly/quarterly trends, receivables/payables ageing, fixed assets, bank, related party, loans/advances, and contingent liabilities. Missing source dimensions produce explicit unsupported/missing-input responses, never invented schedules.

- [ ] **Step 4: Implement workspace and verify**

Run: `cd backend && PYTHONPATH=. pytest tests/test_audit_analytics.py -q`

Run: `cd frontend && npm run build && npm run lint`

- [ ] **Step 5: Commit**

```bash
git add backend frontend
git commit -m "feat: add schedule iii analytics"
```

### Task 7: Phase 5 statutory reconciliation engine

**Files:**
- Create: `backend/app/audit/reconciliations.py`
- Create: `backend/app/routers/reconciliations.py`
- Create: `backend/alembic/versions/20260922_reconciliations.py`
- Create: `backend/tests/test_reconciliations.py`
- Create: `backend/tests/test_reconciliation_api.py`
- Create: `frontend/src/components/ReconciliationWorkspace.tsx`

**Interfaces:**
- Produces models: `Reconciliation`, `ReconciliationSource`, `ReconciliationMatch`, `ReconciliationException`
- Produces: `match_gst(...)`, `match_tds(...)`, `match_payroll_challan(...)`
- Produces endpoints under `/engagements/{engagement_id}/reconciliations`

- [ ] **Step 1: Write failing exact/tolerance/missing/duplicate/rate/timing/PAN/GSTIN/payroll mismatch tests**

```python
def test_reconciliation_totals_are_conserved(result):
    assert result.source_total == result.matched_total + result.exception_total
    assert all(item.source_row_ids and item.rule_explanation for item in result.exceptions)
```

- [ ] **Step 2: Run RED checks**

Run: `cd backend && PYTHONPATH=. pytest tests/test_reconciliations.py tests/test_reconciliation_api.py -q`

- [ ] **Step 3: Implement shared persistence and deterministic kind-specific matchers**

Support GST 2B/purchases, GSTR-1/sales, GSTR-3B/books, TDS deductor/deductee, and PF/PT/ESI imports. Use exact normalized identifiers first and explicit amount/date tolerances second. Persist source rows, book lines, evidence, explanation, resolution, reviewer, timestamp, and exact lifecycle.

- [ ] **Step 4: Implement workspace and run phase tests**

Run: `cd backend && PYTHONPATH=. pytest tests/test_reconciliations.py tests/test_reconciliation_api.py -q`

Run: `cd frontend && npm run build && npm run lint`

- [ ] **Step 5: Commit**

```bash
git add backend frontend
git commit -m "feat: add statutory reconciliations"
```

### Task 8: Phase 6 workpaper engine and exports

**Files:**
- Create: `backend/app/audit/workpapers.py`
- Create: `backend/app/audit/exports.py`
- Create: `backend/app/routers/workpapers.py`
- Create: `backend/alembic/versions/20260923_workpapers.py`
- Modify: `backend/requirements.txt`
- Create: `backend/tests/test_workpapers.py`
- Create: `backend/tests/test_workpaper_exports.py`
- Create: `frontend/src/components/WorkpaperWorkspace.tsx`

**Interfaces:**
- Produces models: `Workpaper`, `WorkpaperVersion`, `WorkpaperEvidenceLink`, `WorkpaperFindingLink`, `WorkpaperReviewNote`
- Produces exactly 32 registered workpaper type keys from Phase 6.
- Produces: `generate_workpaper(...)`, `export_pdf(...)`, `export_xlsx(...)`, `export_evidence_zip(...)`

- [ ] **Step 1: Write failing registry, missing-source, lineage, version, and export tests**

```python
def test_every_registered_workpaper_has_real_sources(registry, engagement):
    for workpaper_type in registry:
        result = generate_workpaper(engagement, workpaper_type)
        assert result.source_references or result.status == "missing_inputs"

def test_locked_workpaper_edit_creates_version(workpaper_service, locked_workpaper):
    updated = workpaper_service.update(locked_workpaper.id, {"commentary": "changed"})
    assert updated.version == locked_workpaper.version + 1
```

- [ ] **Step 2: Run RED checks**

Run: `cd backend && PYTHONPATH=. pytest tests/test_workpapers.py tests/test_workpaper_exports.py -q`

- [ ] **Step 3: Implement one typed registry and source-backed generators**

Implement all 32 type keys. Generators may return `missing_inputs` but never empty fake payloads. Use JSON payloads for variable schedules, relational links for evidence/findings/review. Add `reportlab` for PDF generation; retain installed `openpyxl` for XLSX and stdlib `zipfile` for ZIP. PDF must show source data, links, status, preparer, reviewer, and audit trail; XLSX must preserve numeric cells; ZIP manifest includes SHA-256 hashes.

- [ ] **Step 4: Implement UI and verify**

Run: `cd backend && PYTHONPATH=. pytest tests/test_workpapers.py tests/test_workpaper_exports.py -q`

Run: `cd frontend && npm run build && npm run lint`

- [ ] **Step 5: Commit**

```bash
git add backend frontend
git commit -m "feat: add source-backed workpapers"
```

### Task 9: Phase 7 controls, review queue, and partner lock

**Files:**
- Create: `backend/app/audit/controls.py`
- Create: `backend/app/routers/controls.py`
- Create: `backend/alembic/versions/20260924_controls_review.py`
- Create: `backend/tests/test_controls_review.py`
- Create: `frontend/src/components/ReviewQueue.tsx`
- Create: `frontend/src/components/PartnerApproval.tsx`

**Interfaces:**
- Produces models: `ControlQuestionnaire`, `Control`, `ControlTest`, `ControlDeficiency`, `ReviewPoint`
- Produces workpaper lifecycle `draft`, `prepared`, `manager_review`, `partner_review`, `approved`, `issued`

- [ ] **Step 1: Write failing role, transition, immutable-log, locked-version tests**

```python
def test_only_partner_can_lock_engagement(client, manager_headers, engagement_id):
    response = client.post(f"/engagements/{engagement_id}/lock", headers=manager_headers)
    assert response.status_code == 403
```

- [ ] **Step 2: Run RED check**

Run: `cd backend && PYTHONPATH=. pytest tests/test_controls_review.py -q`

- [ ] **Step 3: Implement controls, review points, queues, sign-off, lock**

Model assertions, risks, controls, tests, deficiencies, remediation, assignments, due dates, reviewer decisions, and activity records. Partner approval requires resolved blocking review points. Engagement lock blocks mutable children except successor workpaper versions.

- [ ] **Step 4: Implement UI and verify**

Run: `cd backend && PYTHONPATH=. pytest tests/test_controls_review.py -q`

Run: `cd frontend && npm run build && npm run lint`

- [ ] **Step 5: Commit**

```bash
git add backend frontend
git commit -m "feat: add controls and partner signoff"
```

### Task 10: Phase 8 final audit pack

**Files:**
- Create: `backend/app/audit/packs.py`
- Create: `backend/app/routers/audit_packs.py`
- Create: `backend/alembic/versions/20260925_audit_packs.py`
- Create: `backend/tests/test_audit_packs.py`
- Create: `frontend/src/components/AuditPackWorkspace.tsx`

**Interfaces:**
- Produces model: `AuditPack`
- Produces: `build_audit_pack(engagement_id, actor) -> AuditPack`
- Produces endpoints under `/engagements/{engagement_id}/audit-packs`

- [ ] **Step 1: Write failing completeness, unresolved-item, opinion-approval, evidence-index tests**

```python
def test_pack_never_defaults_to_unmodified_opinion(pack_service, engagement):
    pack = pack_service.build(engagement.id)
    assert pack.opinion_type is None
    assert pack.partner_approved_at is None
```

- [ ] **Step 2: Run RED check**

Run: `cd backend && PYTHONPATH=. pytest tests/test_audit_packs.py -q`

- [ ] **Step 3: Implement versioned final pack and UI**

Include every Phase 8 section, explicit unresolved items, evidence index, hashes, review status, sign-off, UDIN integration field, and partner-authored SA 700/705/706 metadata. Refuse issuance without partner approval; never infer opinion.

- [ ] **Step 4: Verify and commit**

Run: `cd backend && PYTHONPATH=. pytest tests/test_audit_packs.py -q`

Run: `cd frontend && npm run build && npm run lint`

```bash
git add backend frontend
git commit -m "feat: add final audit packs"
```

### Task 11: Phase 9 canonical source adapters

**Files:**
- Create: `backend/app/ingestion/zoho.py`
- Create: `backend/app/ingestion/sap.py`
- Create: `backend/app/ingestion/bank_statement.py`
- Create: `backend/app/ingestion/challan.py`
- Modify: `backend/app/routers/scrutiny.py`
- Create: `backend/tests/test_additional_adapters.py`

**Interfaces:**
- Each adapter produces existing normalized journal/checkpoint or reconciliation-source contracts.
- No rule function accepts a source-adapter discriminator.

- [ ] **Step 1: Write failing contract, idempotency, provenance, malformed-row tests**

```python
@pytest.mark.parametrize("adapter", [parse_zoho, parse_sap, parse_bank_statement, parse_challan])
def test_adapter_preserves_source_rows_and_rejects_partial_acceptance(adapter, fixture_bytes):
    result = adapter(fixture_bytes[adapter.__name__])
    assert result.input_rows == result.accepted_rows + result.rejected_rows + result.skipped_rows
    assert all(row.source_row_number for row in result.rows)
```

- [ ] **Step 2: Run RED check**

Run: `cd backend && PYTHONPATH=. pytest tests/test_additional_adapters.py -q`

- [ ] **Step 3: Implement validated import contracts**

Zoho and SAP accept documented CSV/XLSX exports, map to canonical journals, and preserve raw `ImportBatch`. Bank statement and challan adapters produce typed reconciliation sources. Do not add live portal/API claims.

- [ ] **Step 4: Run ingestion regressions and commit**

Run: `cd backend && PYTHONPATH=. pytest tests/test_additional_adapters.py tests/test_tally_ingestion.py tests/test_xlsx_ingestion.py tests/test_baseline_ingestion.py -q`

```bash
git add backend
git commit -m "feat: add canonical audit source adapters"
```

### Task 12: End-to-end workflow, documentation, and release verification

**Files:**
- Create: `backend/tests/test_audit_journey.py`
- Create: `docs/audit-platform-workflows.md`
- Modify: `docs/architecture.md`
- Modify: `frontend/README.md`

**Interfaces:**
- Consumes every prior task.
- Produces one tested journey from import through issued audit pack and a support matrix listing implemented versus unsupported claims.

- [ ] **Step 1: Write failing journey test**

```python
def test_complete_audit_journey(client, role_headers, canonical_dataset):
    engagement = create_and_approve_planning(client, role_headers, canonical_dataset.entity_id)
    evidence = request_upload_and_accept_evidence(client, role_headers, engagement)
    finding = run_and_resolve_forensics(client, role_headers, engagement)
    reconciliation = import_match_and_approve_reconciliation(client, role_headers, engagement)
    workpaper = prepare_review_and_approve_workpaper(client, role_headers, engagement)
    pack = approve_and_issue_pack(client, role_headers, engagement)
    assert evidence and finding and reconciliation and workpaper
    assert pack["status"] == "issued"
```

- [ ] **Step 2: Run RED then implement only missing integration glue**

Run: `cd backend && PYTHONPATH=. pytest tests/test_audit_journey.py -q`

Expected before glue: specific integration failure; after glue: pass.

- [ ] **Step 3: Document real support and deliberate gaps**

Document endpoints, states, roles, storage, workpaper types, adapters, export formats, and unsupported live portal/PDF extraction claims. Include phase-by-phase changed files, migrations, endpoints, screens, tests, and simplifications.

- [ ] **Step 4: Run release gates**

Run: `cd backend && PYTHONPATH=. pytest -q`

Run: `cd backend && alembic upgrade head`

Run: `cd frontend && npm test && npm run build && npm run lint`

Expected: all pass with no new warnings.

- [ ] **Step 5: Commit**

```bash
git add backend frontend docs
git commit -m "test: verify complete audit workflow"
```
