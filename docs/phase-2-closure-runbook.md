# Phase 2 operational closure runbook

> **Superseded for Tally (2026-11-07):** the server-pull route `import-from-tally` and the
> `TALLY_ALLOWED_HOSTS` / `TALLY_ALLOW_LOCAL_ENDPOINTS` settings were removed. Tally data
> arrives only through the Tally Connector; see `docs/tally-connector/RUNBOOK.md`.

## Closure status

This runbook records the locked resource limits and the approved decision rule
for the Tally pilot. It does not claim that the deployment environment,
network path, live Tally compatibility, or browser acceptance has been
verified.

| Gate | Status | Evidence required before it can be marked verified |
| --- | --- | --- |
| Resource limits | `unverified` | Defaults are locked; focused local limit tests pass, but deployment configuration evidence is absent. |
| Tally topology | `unverified` | Redacted backend/network and listener evidence |
| Live Tally pilot | `unverified` | One approved company/period smoke run and safe failure run |
| Browser acceptance | `unverified` | Redacted notes or screenshots for the required workflows |

No secret, credential, request body, raw XML, or full uploaded artifact belongs
in this repository or in the closure evidence.

## Locked resource limits

These are the initial limits already implemented at the relevant trust
boundaries. Do not duplicate or change the implementation as part of this
documentation task. Change a limit only for an explicit pilot requirement and
with corresponding focused tests.

| Input or boundary | Initial limit | Enforcement contract |
| --- | ---: | --- |
| Uploaded XML, per file | 32 MiB | Read at most a `limit + 1` sentinel byte, then reject; no excess bytes are retained or staged |
| Uploaded XLSX, per file | 32 MiB | Read at most a `limit + 1` sentinel byte, then reject before parsing; no excess bytes are retained or staged |
| Signed PDF, per file | 16 MiB | Read at most a `limit + 1` sentinel byte, then reject before parsing; no excess bytes are retained or staged |
| Tally HTTP response | 32 MiB | Reject a declared or streamed response over the limit without retaining it |
| XLSX ZIP uncompressed contents | 128 MiB maximum | Reject before `openpyxl` reads workbook rows |
| XLSX ZIP expansion ratio | 10× compressed-to-uncompressed maximum | Reject a member or archive over the ratio |

**Limit decision:** defaults are locked for the pilot. Approval owner,
approval reference, and any pilot-specific exception are **UNVERIFIED**. No
exception is active.

## Environment fact record

The following facts are deployment inputs, not repository-derived values. They
are intentionally recorded as **UNVERIFIED** until supplied by the approved
operator or network owner.

| Fact | Recorded value | Required evidence |
| --- | --- | --- |
| Backend host and execution network | **UNVERIFIED** | Redacted runtime/deployment record |
| Tally host | **UNVERIFIED** | Exact approved hostname from the operator |
| Tally listener port | **UNVERIFIED** | Listener configuration or redacted connectivity record |
| Network owner | **UNVERIFIED** | Named owner and approval reference |
| Selected Tally company | **UNVERIFIED** | Pilot operator record; do not guess from fixtures |
| Pilot financial year | **UNVERIFIED** | Approved inclusive start/end dates |
| Managed private route already exists | **UNVERIFIED** | Network evidence for the backend-to-Tally path |
| Exact hostname approved for the pilot | **UNVERIFIED** | Network-owner confirmation |
| Topology approval | **UNVERIFIED** | Separate approval record if a new network component is needed |

Until every required fact is filled with redacted evidence, the live Tally
gate remains **UNVERIFIED**.

## Network decision

**Selected topology policy:** use an existing managed private route first. The
actual route selection is **UNVERIFIED** until the network owner confirms it.
The decision rule is:

1. Use an existing managed private route first, if one is confirmed by the
   network owner.
2. If that route is absent or cannot be confirmed, stop the pilot. Obtain
   separate approval before adding any bridge, agent, public exposure, or
   network-access change.
3. Do not infer a route, host, port, owner, company, financial year, or
   approval from this repository, fixtures, examples, or local development
   settings.

This repository makes no bridge, agent, public-exposure, or network-policy
change.

## Pilot deployment policy

At deployment time, set `TALLY_ALLOWED_HOSTS` to exactly the one approved Tally
hostname, with no additional hosts. The actual hostname is **UNVERIFIED** and
must not be invented or committed here. The configuration shape is:

```text
TALLY_ALLOWED_HOSTS=<EXACT_APPROVED_TALLY_HOSTNAME>
```

`TALLY_ALLOW_LOCAL_ENDPOINTS` must remain unset for the pilot unless the pilot
is explicitly approved as local. A local opt-in does not substitute for a
remote topology decision.

The connector must continue to reject non-global IP literals, unallowlisted
hostnames, redirects, and unsafe endpoint forms. Do not add a broad private
address exception.

## Preflight checklist

- [ ] Record every environment fact above as supplied by the operator; keep
      unknown values **UNVERIFIED**.
- [ ] Confirm the existing managed private route and its network owner.
- [ ] If no managed route exists, stop and obtain separate approval before any
      bridge, agent, public exposure, or network change.
- [ ] Confirm the exact Tally hostname and listener port without recording
      credentials or raw payloads.
- [ ] Configure only that exact hostname in `TALLY_ALLOWED_HOSTS`.
- [ ] Leave `TALLY_ALLOW_LOCAL_ENDPOINTS` unset unless the pilot is explicitly
      local.
- [ ] Record the approved company and inclusive pilot financial-year dates.
- [ ] Confirm the pilot will use the existing read-only Tally import route and
      canonical ingestion contracts.

## Read-only Tally smoke checklist

- [ ] From the approved backend network, reach only the exact approved Tally
      hostname and confirmed listener port through the selected route.
- [ ] Submit the existing import request for the recorded company and period.
- [ ] Record only safe response metadata: import batch ID, status/readiness,
      reported ledger/document/line counts, dates, source identifiers, and
      fingerprints or hashes.
- [ ] Confirm the active batch lineage, raw-byte hash, and non-zero raw-byte
      count using an administrative query that does not return raw source bytes.
- [ ] Confirm the response preserves account masters, closing balances, voucher
      headers, voucher ledger lines, dates, and stable identifiers where
      supplied.
- [ ] Run one deliberate unavailable-endpoint check against the approved
      hostname and a confirmed stopped or unused listener port. Record the
      safe structured error and confirm the prior active dataset is unchanged.
- [ ] Repeat the same response hash once and confirm duplicate replay does not
      create a second accounting import.
- [ ] Keep live compatibility **UNVERIFIED** until all evidence above is
      recorded and reviewed.

## Browser acceptance checklist

Run this only with the approved local or pilot configuration. Record redacted
notes or screenshots; never capture credentials, raw XML, request bodies, or
full uploaded artifacts.

- [ ] Tally success displays the API readiness/status and safe counts.
- [ ] Tally failure displays the API safe error without raw XML or credentials.
- [ ] GL upload with a warning displays the API warning and counts.
- [ ] Missing baseline/coverage and a valid baseline display the API readiness
      and errors accurately.
- [ ] A corrected replacement that fails validation leaves the prior active
      dataset visible and reports the failed replacement.
- [ ] File-picker, loading, duplicate, and retry states behave as expected.
- [ ] Mark browser acceptance **UNVERIFIED** until the redacted evidence exists.

## Local-browser recovery evidence

**Evidence status:** partial; browser acceptance remains **UNVERIFIED**.

Recovery inspection on 2026-09-14 found the following safe, local evidence:

- A redacted capture observed the CApex **Sign In to Firm Workspace** page. The
  generated screenshot was not retained; no credentials, request bodies, raw
  XML, or uploaded artifacts are recorded here.
- The saved accessibility snapshots show the initial sign-in surface and a
  later **Register Your CA Firm** surface. Registration was not submitted.
- The Codex in-app browser inventory contained zero open tabs at inspection
  time. A bounded local listener check showed no identifiable project
  frontend/backend listener, so an authenticated acceptance surface was not
  available.
- No external Tally host was contacted, and no credentials were entered.

| Flow | Status | Exact blocker |
| --- | --- | --- |
| Tally success and failure | **UNVERIFIED** | No authenticated workspace; approved Tally host/port and credentials were not supplied; external Tally use is out of scope for this recovery. |
| GL warning, missing baseline/coverage, and valid baseline | **UNVERIFIED** | No authenticated workspace or safe local acceptance session was available for file selection. |
| Failed corrected replacement preserves the prior active dataset | **UNVERIFIED** | No authenticated workspace was available; no replacement was submitted. |
| File-picker, loading, duplicate, and retry states | **UNVERIFIED** | No project frontend/backend listener or open browser tab was available to exercise these states. |
| Reproducible browser defect | **NOT PROVEN** | Only the sign-in/register surfaces were observed; no frontend change is justified. |

All unexecuted flows remain **UNVERIFIED**. Re-run them only with the approved
local or pilot configuration and authorized non-production test data, keeping
credentials, raw XML, request bodies, and full artifacts out of evidence.

## Contract and scope guardrails

The fixed GL headers, signed amount convention, canonical journal persistence,
source-family isolation, immutable batch lineage, failed-replacement
atomicity, and Tally raw-response provenance remain unchanged. GST/provider
work remains deferred; this closure task adds no GST behavior or integration.

The closure commit contains documentation only and is separate from any code
or deployment change. Review must confirm that it contains no secret, raw XML,
or invented environment fact.

## Execution record — 2026-09-14

Phase 2 closure work ran in isolated branch `codex/phase-2-operational-closure`.

| Gate | Status | Evidence |
| --- | --- | --- |
| Resource limits | `unverified` | Local evidence: `backend/tests/test_resource_limits.py` and `backend/tests/test_api_integration.py`; Task 2 reports 46 focused passes, plus fix commit `6fcd9bf`. Deployment configuration evidence is absent, so deployment enforcement remains unverified. |
| Tally endpoint policy | `verified` | `backend/tests/test_tally_http.py`; Task 3 reports 34 local mocked passes. Deployment path is tracked separately. |
| Tally topology | `unverified` | Environment fact table in this runbook and `docs/tally-connector.md`; exact host, route, owner, and approval absent. |
| Live Tally pilot | `unverified` | Requires approved hostname/port, backend network, managed route, network-owner approval, company, and pilot period. |
| Browser acceptance | `unverified` | Task 5 report: login surface only; all accounting flows remain unexecuted. |

Final verification commands and results (run from the repository root, with the
project Python environment available on `PATH`):

```text
(cd backend && PYTHONPATH=. python -m pytest -q)
273 passed, 4 warnings

(cd frontend && npm run lint && npm run build)
passed

git diff --check
passed
```

Review scope covers raw artifact retention, hash/idempotence, failed
replacement atomicity, source-family and tenant isolation, resource limits,
and unrelated changes.

Phase 2 is **not operationally closed**. Network owner must supply topology
facts and approve the pilot before live Tally or full browser gates can be
verified.
