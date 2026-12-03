# Audit platform workflows

This document describes the implemented, synchronous workflow. It is a
contract for the current release, not a promise of provider connectors or
automatic audit conclusions.

## Verified journey

`backend/tests/test_audit_journey.py` drives one organization through the
public HTTP API:

1. Upload a canonical Tally XML export and verify an `ACTIVE`, `READY` dataset.
2. Create an engagement and move planning from `draft` through `approved`.
3. Create a controls questionnaire, control, passing control test, and
   remediable deficiency through the public controls API.
4. Create a blocking review point, prove that it blocks engagement approval,
   transition it through `in_progress` to `resolved` with a resolution, and
   complete partner engagement sign-off.
5. Create an evidence request, upload a PDF, and accept it.
6. Run the deterministic `forensic_v1` scrutiny pack, resolve every returned
   finding, and link accepted evidence to a finding.
7. Import and match a GST 2B purchase reconciliation, review it, and approve
   it as a partner.
8. Generate a findings-summary workpaper and move it through prepared,
   manager review, partner review, and approved.
9. Build a pack, author a partner opinion, approve it, issue it, and lock it.
   Finally lock the approved engagement; manager and admin pack/sign-off
   attempts are rejected by the same public API role guards.

The test also asserts that preparers and managers cannot perform partner-only
actions and that a foreign organization receives `404` for engagement,
evidence, and pack lookups. The checked-in XML fixture is normalized by the
existing strict canonical test helper because it omits closing-balance tags.

Run it with:

```bash
cd backend
PYTHONPATH=. .venv/bin/pytest tests/test_audit_journey.py -q
```

## Roles and authorization

The only roles are `admin`, `partner`, `manager`, `preparer`, and `client`.
Every engagement-owned query scopes by organization and engagement/entity;
foreign records are intentionally indistinguishable from missing records and
return `404`.

| Role | Implemented responsibility |
| --- | --- |
| `admin` | Organization-wide operational access; engagement controls approval and lock are admin-equivalent, but final-pack opinion, approval, issuance, and lock remain partner-only. |
| `partner` | Planning/engagement approval and lock, reconciliation approval, partner workpaper/final-pack approval, opinion authorship, issuance, and lock. |
| `manager` | Planning preparation/review, findings and reconciliation review, workpaper manager/partner review, controls, and review queue. |
| `preparer` | Engagement setup, planning preparation/submission, evidence upload, deterministic finding updates, reconciliation preparation/review, and workpaper preparation. |
| `client` | Evidence upload/review participation where permitted; no planning, finding, reconciliation, workpaper, or final-pack approval. |

There is no separate `evidence-only` role in the backend contract. The
frontend treats `client` as the least-privilege evidence participant: it can
read engagement-scoped planning, findings, analytics, reconciliations,
workpapers, controls, and packs; upload evidence or upload a requested
evidence version; add evidence comments; and download evidence. It cannot
create or edit planning/engagement records, update findings, import or review
reconciliations, generate workpapers or packs, create evidence folders or
requests, create evidence links, or author/approve/issue/lock a final pack.
The UI hides or disables those write and pack-export affordances, while the
API remains authoritative for every authorization decision. Operational roles
(`admin`, `partner`, `manager`, and `preparer`) retain the write controls
allowed by their route-level guards; final-pack opinion and transitions remain
partner-only.

Approval and lock operations append an immutable `AuditActivity` row. Activity
metadata is safe operational metadata only; credentials, document contents,
and raw tax rows are not copied into the activity table.

## Workflow states

| Resource | States and legal direction |
| --- | --- |
| Planning | `draft → prepared → under_review → approved → locked`; review rejection returns to `draft` and requires a note. |
| Evidence request | `requested → uploaded → under_review → accepted`; review can go to `rejected → resubmitted → under_review`. A new version is required after rejection. |
| Finding | `open → assigned → investigating → client_query → resolved`, `accepted_risk`, or `false_positive`; resolved/accepted/false-positive rows may be reopened for investigation. Legacy `PENDING`, `REVIEWED`, and `CLEARED` values are exposed through their equivalent finding states. |
| Reconciliation | `not_started → imported → matched` or `exceptions → reviewed → approved`. Approved rows and exceptions are immutable. |
| Workpaper | `draft → prepared → manager_review → partner_review → approved → issued → locked`; a locked workpaper is edited by creating a successor version. The existing `PATCH /engagements/{id}/workpapers/{workpaper_id}` accepts a status-only payload for these transitions. |
| Review point | `open → in_progress → resolved` or `waived`; waiving requires a resolution. |
| Engagement controls/sign-off | `under_review → approved → locked`; partner/admin approval and lock are allowed, and unresolved blocking review points prevent approval. Review points use `open → in_progress → resolved` or `waived`; waiving requires a resolution. |
| Audit pack | `draft → approved → issued → locked`; pack generation is available to operational roles, while a partner-authored opinion and partner approval are required before partner-only issuance and lock. |

## API surface

All routes require the existing bearer-token authentication unless noted.

### Import and scrutiny

- `POST /entities`, `GET /entities`, `GET /entities/{entity_id}/periods`
- `POST /entities/{entity_id}/upload` for canonical Tally XML
- `POST /entities/{entity_id}/upload-xlsx/confirm` for the fixed canonical GL XLSX profile
- `POST /entities/{entity_id}/upload-xlsx/baseline` for a signed structured opening TB
- `POST /entities/{entity_id}/upload-source` for validated Zoho/SAP CSV/XLSX exports
- `POST /entities/{entity_id}/scrutiny-run?period_start=...&period_end=...&engagement_id=...`
- Existing entity exception routes remain available for compatibility.

### Planning and evidence

- `POST /engagements`, `GET/PATCH /engagements/{id}`
- `GET /engagements/{id}/planning`; planning child routes cover members,
  checklist, risks, materiality, sampling, tasks, and history.
- `POST /engagements/{id}/planning/{prepare|submit|approve|reject|lock}`
- `GET/POST /engagements/{id}/evidence`, `/folders`, `/files`, `/requests`
- Evidence request upload/transition routes, versioned downloads, comments,
  and typed links are under `/engagements/{id}/evidence/...`.

### Findings, analytics, and reconciliation

- `GET/PATCH /engagements/{id}/findings[/{finding_id}]`
- `GET /engagements/{id}/analytics`, `/schedule-iii`, `/rollforward`,
  `/lead-schedule`, `/ageing`, `/mapping-exceptions`, and `/variance-findings`
- Account mappings are created/updated under
  `/engagements/{id}/analytics/mappings`.
- Reconciliation create/import/read/run/transition routes are under
  `/engagements/{id}/reconciliations`; exception review is nested below a
  reconciliation. A file import whose source has rows (CSV/XLSX) needs a
  `book_file`; only a PDF source, kept as evidence, may be imported alone. A
  reconciliation created without books takes them later, once, through
  `POST /engagements/{id}/reconciliations/{reconciliation_id}/books`, which
  re-matches it.
  A mistaken reconciliation (wrong file, wrong kind, duplicate) is set aside
  with `POST /engagements/{id}/reconciliations/{reconciliation_id}/discard`
  and a reason, until it is reviewed. Nothing is deleted: the sources,
  matches and exceptions stay in the audit-pack lineage, but a discarded
  reconciliation no longer blocks the pack, is hidden from the list unless
  `include_discarded=true`, and frees its idempotency key.

### Workpapers, controls, and packs

- `GET/POST /engagements/{id}/workpapers`, `GET/PATCH /.../{workpaper_id}`,
  evidence/finding links, review notes, and `/export/{pdf|xlsx|zip}`.
- Controls and review queue routes are under `/engagements/{id}/controls` and
  `/review-queue`; questionnaire, control, test, and deficiency routes are
  nested below `/controls`, deficiency status uses PATCH, and review points
  use GET/POST/PATCH on `/review-queue`. Engagement approval and lock are
  `POST /engagements/{id}/approve` and `/lock` (admin or partner).
- Audit packs use `GET/POST /engagements/{id}/audit-packs`, an opinion PATCH
  (partner only), partner-only `approve`, `issue`, and `lock`, and
  `/export/{pdf|xlsx|zip}`. Pack generation itself accepts the operational
  pack-write roles.

## Storage and lineage

- Accounting imports retain immutable raw bytes, SHA-256, parser/source family,
  coverage, validation report, and lifecycle on `ImportBatch`.
- Canonical `JournalEntry`, `JournalLine`, `BalanceCheckpoint`, and
  `TrialBalanceSnapshot` remain the accounting source of truth. Rules do not
  branch on adapter name.
- Evidence is a logical `EvidenceFile` with immutable `EvidenceVersion` rows.
  Files are written below `EVIDENCE_STORAGE_ROOT` (default `.evidence-storage`)
  under generated UUID keys; API responses never expose storage paths or keys.
  The default evidence/upload ceiling is 32 MiB and media types are allowlisted
  to PDF, BMP/GIF/JPEG/PNG/SVG/TIFF/WEBP images, CSV, legacy XLS, XLSX, and
  XML media types. Filename and content type are normalized before storage;
  unsupported MIME types are rejected and raw bytes are retained only as the
  immutable evidence version behind the generated key.
- Reconciliation imports accept UTF-8 CSV, XLSX, or signed PDF evidence. PDF
  uploads require a `%PDF-` signature, are retained as evidence, and produce no
  synthetic rows. A GSTR-3B or GSTR-1 PDF downloaded from the GST portal has its
  return tables read into the evidence reference (`extraction: gstr3b` /
  `gstr1`, or `failed` with the reason when the layout is not recognised); any
  other PDF records `extraction: not_performed`. A GSTR-2B Excel downloaded
  from the portal is recognised by its sheets and becomes one row per B2B
  invoice, credit/debit note and IMS-rejected invoice; the file is rejected if
  a column is missing, another section holds rows, or the invoices do not add
  up to the portal's own ITC Available summary. XLSM is rejected;
  the frontend does not advertise it. CSV/XLSX parsing applies the backend
  row, cell, field, and aggregate limits before validated rows are persisted.
- Identity, state, scope, links, and query-critical fields are relational.
  Variable analytics, report, workpaper, and pack payloads are typed JSON.
- Every final pack carries source references, source dataset fingerprints,
  workpaper/finding/reconciliation sections, an evidence index of linked
  evidence versions, evidence hashes, audit activity, a canonical manifest,
  and a manifest SHA-256. The pack is a lineage snapshot; it does not copy
  hidden storage paths or infer unsupported schedules/opinions.

## Workpaper registry (33 supported keys)

The single registry is source-backed. A generator returns `missing_inputs`
instead of inventing an empty schedule when the required source is absent.

```text
engagement_planning, risk_assessment, materiality_assessment, sampling_plan,
schedule_iii_balance_sheet, schedule_iii_profit_loss, lead_schedule,
account_rollforward, prior_period_comparison, monthly_trends, quarterly_trends,
receivables_ageing, payables_ageing, fixed_assets, bank_reconciliation,
related_party, loans_advances, contingent_liabilities, findings_summary,
exception_register, journal_entry_testing, gst_2b_purchases, gstr1_sales,
gstr3b_books, tds_26as, tds_deductor_deductee, tds_clause34, pf_reconciliation,
pt_reconciliation, esi_reconciliation, evidence_index, audit_trail,
workpaper_summary
```

## Adapters and exports

| Capability | Current support |
| --- | --- |
| Tally | Canonical XML file upload and the existing configured Tally HTTP connector. |
| Fixed GL | Canonical XLSX journal plus structured account-level baseline. |
| Zoho/SAP | Validated CSV/XLSX file exports mapped to canonical journals; raw import provenance is retained and exact replay is idempotent. |
| Bank statements/challans | Validated CSV/XLSX reconciliation sources; these are not promoted to ledger journals. |
| GST/TDS/PF/PT/ESI | Deterministic reconciliation contracts and kind-specific matchers. |
| Workpaper/final-pack exports | Deterministic PDF, XLSX, and evidence ZIP; ZIP includes a manifest and SHA-256 hashes. PDF uses the installed reportlab path; XLSX uses openpyxl; ZIP uses the standard library. |

## Explicit unsupported claims

- Zoho, SAP, government, GST, income-tax, PF, PT, and ESI live portal/API
  integrations and background sync are not implemented. Use the documented
  file contracts.
- Arbitrary PDF table extraction/OCR is not implemented. Only text-based
  GSTR-3B and GSTR-1 portal PDFs are read, and only into the evidence
  reference; scanned PDFs and every other PDF stay opaque evidence with no
  synthetic rows.
- The system does not use LLM/ML decisions, infer an unmodified opinion, or
  fabricate missing schedules. Opinion text and statutory metadata are
  explicitly authored and approved by a partner.
- Jobs are synchronous; no queue, microservice, or external object store is
  claimed.

## Phase delivery ledger

| Phase | Backend files and migration | Screen(s) | Verification |
| --- | --- | --- | --- |
| Foundation | `app/audit/activity.py`, model additions; `20260918_audit_activity.py` | Existing shell | `test_audit_activity.py`, canonical migration tests |
| Planning | `audit/planning.py`, `routers/engagements.py`; `20260918_engagement_planning.py` | EngagementDashboard, PlanningWorkspace | planning/service/API tests, `audit-planning.test.mjs` |
| Evidence | `audit/evidence.py`, `routers/evidence.py`; `20260919_evidence_room.py` | EvidenceWorkspace | evidence-room tests, evidence workflow test |
| Findings | `rules/forensics.py`, `audit/findings.py`, `routers/findings.py`; `20260920_forensic_findings.py` | ExceptionDrawer, FindingsInbox | forensic rules, findings API, ingestion integration tests |
| Analytics | `audit/analytics.py`, `routers/analytics.py`; `20260921_account_mapping.py` | AnalyticsWorkspace | analytics tests |
| Reconciliations | `audit/reconciliations.py`, `routers/reconciliations.py`; `20260922_reconciliations.py` | ReconciliationWorkspace | matcher and API tests |
| Workpapers | `audit/workpapers.py`, `audit/exports.py`, `routers/workpapers.py`; `20260923_workpapers.py` | WorkpaperWorkspace | workpaper and export tests |
| Controls/sign-off | `audit/controls.py`, `routers/controls.py`; `20260924_controls_review.py` | ReviewQueue, PartnerApproval | controls/review tests |
| Final pack | `audit/packs.py`, `routers/audit_packs.py`; `20260925_audit_packs.py` | AuditPackWorkspace | pack/export tests |
| Adapters | `ingestion/zoho.py`, `sap.py`, `bank_statement.py`, `challan.py`; no new migration | Existing import/reconciliation screens | adapter, ingestion, and reconciliation tests |
| Release journey | `tests/test_audit_journey.py` and this documentation | No new screen | end-to-end journey plus backend/frontend release gates |

## Deliberate simplifications

The release uses one synchronous process, local protected evidence storage,
typed JSON for variable report payloads, configured holiday dates, deterministic
file contracts before portal connectors, and the existing exception aggregate
instead of a second finding model. These are boundaries, not hidden support.
