# TallyPrime HTTP connector

## Scope

Connector reads a running TallyPrime XML-over-HTTP endpoint. It does not read
native `*.1800` company-data files. Endpoint reachability, company selection,
and server configuration belong to the deployment; this document defines the
data contract, not provider-specific UI steps.

## Import request

Existing protected route accepts the following request fields:

```http
POST /entities/{entity_id}/import-from-tally
Content-Type: application/json
Authorization: Bearer <token>

{
  "endpoint": "<EXACT_APPROVED_TALLY_ENDPOINT>",
  "company_name": "<SELECTED_PILOT_COMPANY>",
  "period_start": "<PILOT_FINANCIAL_YEAR_START>",
  "period_end": "<PILOT_FINANCIAL_YEAR_END>"
}
```

`endpoint`, `company_name`, and inclusive period dates identify the source
request. The adapter sends a read-only XML request and retains the raw response
as source provenance. It must not log request bodies, credentials, or raw XML.

The values above are documentation markers, not environment facts. The
backend host, exact Tally hostname and listener port, selected company, and
pilot period are **UNVERIFIED** until the closure runbook records redacted
operator evidence.

## Endpoint safety

The connector accepts global IP literals. Hostnames must be listed exactly in
the comma-separated `TALLY_ALLOWED_HOSTS` deployment setting; validation does
not perform DNS lookups. Loopback endpoints require the explicit
local-development setting `TALLY_ALLOW_LOCAL_ENDPOINTS=1`. Private,
link-local, reserved, and other non-global IP literals remain blocked, and HTTP
redirects are not followed.

## Remote topology decision

The repository has not verified a remote Tally deployment or network path. The
approved decision rule is to use an existing managed private route first. If
one is absent or cannot be confirmed, stop and obtain separate approval before
adding a bridge, agent, public exposure, or network-access change. No topology
is inferred from this repository.

These environment facts remain **UNVERIFIED**: backend host/network, exact
Tally hostname, listener port, network owner, selected company, pilot
financial year, managed private-route availability, and topology approval.
This task adds no bridge, agent, public exposure, network access change, or
silent private-address exception.

At deployment, `TALLY_ALLOWED_HOSTS` must contain only the exact approved Tally
hostname. The hostname is currently **UNVERIFIED** and must not be invented or
committed in this repository. Leave `TALLY_ALLOW_LOCAL_ENDPOINTS` unset for
the pilot unless the pilot is explicitly local.

## Read-only pilot smoke procedure

Record the selected company name and inclusive period dates before running the
test. They are currently **UNVERIFIED** and must come from the approved pilot
record.

1. From the backend deployment, confirm the approved private route reaches the
   exact Tally hostname and configured listener port. Configure
   `TALLY_ALLOWED_HOSTS` with that exact hostname only; do not enable local
   endpoint access for the deployed pilot.
2. Call the protected route with the recorded company, period, and exact
   endpoint:

   ```bash
   curl -sS -X POST "$API_BASE_URL/entities/$ENTITY_ID/import-from-tally" \
     -H "Authorization: Bearer $TOKEN" \
     -H "Content-Type: application/json" \
     -d '{"endpoint":"<EXACT_APPROVED_TALLY_ENDPOINT>","company_name":"<SELECTED_PILOT_COMPANY>","period_start":"<PILOT_FINANCIAL_YEAR_START>","period_end":"<PILOT_FINANCIAL_YEAR_END>"}'
   ```

   Substitute only the confirmed endpoint, company, and period. The shell
   variables and markers above are not credentials or environment facts to
   commit.
3. Save the response metadata, including the returned `import_batch_id`, and
   verify `status=ACTIVE`, the expected readiness state, and the selected
   period. Record
   `validation_report.ledger_count`, `validation_report.document_count`, and
   `validation_report.accepted_rows` as the reported ledger, document, and
   voucher-line counts. Also check that `errors` is empty, dates and source
   identifiers are present, and the returned `source_lineage` identifies the
   active batch.
4. Using a read-only administrative/database connection, query only the
   selected batch's `id`, `content_sha256`, `status`, and raw-byte length; for
   example:

   ```sql
   SELECT id, content_sha256, status, length(raw_source_bytes) AS raw_byte_count
   FROM import_batches
   WHERE id = <import_batch_id>;
   ```

   Verify the ID and active status match the API response, record the batch ID,
   lowercase SHA-256 hash, and byte count in the smoke record, and confirm the
   hash is present and the byte count is non-zero. Do not select, print, or
   expose `raw_source_bytes` or raw XML; if the administrative tooling can
   hash the blob in place, compare that result without returning the blob.
5. Confirm the stored batch retains the raw response bytes and safe endpoint
   metadata only; do not put credentials, request bodies, or raw XML into
   logs or screenshots.
6. Run one deliberate unavailable-endpoint check using the exact allowlisted
   Tally hostname with a separately confirmed stopped/unused listener port. Expect a
   structured HTTP 400 with a safe actionable message, no endpoint credentials
   or source payload in the response, and no active-data replacement. Treat
   this as a failure-path check, not a compatibility result.

The mock-based connector and integration tests are evidence for these
contracts only. Mark live Tally compatibility **unverified** until the smoke
run records the selected company/period, reported counts, and unavailable
endpoint result.

## Phase 2 closure evidence — 2026-09-14

Local endpoint-policy verification passed: `backend/tests/test_tally_http.py`
reported 34 passed with mocked HTTP calls. This verifies URL validation,
allowlisting, loopback opt-in, redirect disabling, and safe errors; it does
not verify a deployed network path.

| Gate | Status | Evidence or remaining owner |
| --- | --- | --- |
| Tally endpoint policy | `verified` | `backend/tests/test_tally_http.py`; local mocked tests. |
| Tally topology and network path | `unverified` | Network owner must provide exact hostname/port, backend network, managed route, and approval. |
| Live Tally compatibility | `unverified` | Pilot operator must provide approved company/period and redacted smoke evidence. |

No live endpoint was contacted during closure work. No credentials, request
bodies, raw XML, or provider responses were recorded.

## Normalized response contract

The adapter returns `(parsed_data, raw_xml)`. `parsed_data` uses this shape:

```python
{
    "entity": {
        "name": str,
        "financial_year_start": date,
        "financial_year_end": date,
    },
    "ledgers": [
        {
            "name": str,
            "external_id": str | None,
            "group_name": str,
            "group_hierarchy": list[str],
            "group_hierarchy_records": [
                {"name": str, "external_id": str | None, "parent_name": str | None},
            ],
            "opening_balance": Decimal,
            "closing_balance": Decimal,
        },
    ],
    "vouchers": [
        {
            "date": date,
            "document_date": date | None,
            "voucher_type": str,
            "voucher_number": str | None,
            "source_voucher_id": str,
            "narration": str | None,
            "entries": [
                {
                    "ledger_name": str,
                    "type": "debit" | "credit",
                    "amount": Decimal,
                    "source_row_number": int,
                    "source_line_id": str | None,
                },
            ],
        },
    ],
}
```

Adapter output must include account master/group hierarchy, opening and
closing balances, voucher headers, every voucher ledger line, and stable Tally
identifiers when available. The shared pipeline converts entries to canonical
`Decimal` amounts: debit-positive, credit-negative. It preserves document and
source-line provenance and validates each voucher to zero within `₹0.01`.

## Failure behavior

Network, HTTP, invalid XML, rejected Tally status, missing balances, and empty
account responses become `TallyConnectorError` with an actionable message.
Failure during replacement leaves the prior active dataset unchanged. The
connector remains independent of FastAPI and SQLAlchemy; persistence and
lifecycle activation happen in the shared ingestion pipeline.

## Fixture

`backend/tests/fixtures/golden_tally.xml` is a compact response fixture with
three balanced documents, five accounts, opening/closing balances, and six
voucher lines. Tests assert document and account counts plus zero-balance
invariants. It is not a claim about any particular Tally deployment.
