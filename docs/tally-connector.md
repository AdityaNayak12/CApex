# TallyPrime XML contract

## Scope

The server no longer pulls from TallyPrime. The `POST /entities/{entity_id}/import-from-tally`
route was removed (2026-11-07) because it let any auditor make the backend POST to an
arbitrary public address, and a cloud backend cannot reach a client's Tally anyway. Tally
data now arrives only through the Tally Connector (`POST /connector/uploads`); see
`docs/tally-connector/RUNBOOK.md`. The `TALLY_ALLOWED_HOSTS` and
`TALLY_ALLOW_LOCAL_ENDPOINTS` settings no longer exist.

`backend/app/ingestion/tally_http.py` keeps the canonical XML request
(`build_ledger_request`, which the connector must match byte for byte) and the post-parse
checks (`validate_parsed_tally`) the connector upload runs.

## Normalized response contract

`parse_tally_xml` returns `parsed_data` in this shape:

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

Invalid XML, rejected Tally status, missing balances, and empty
account responses become `TallyConnectorError` with an actionable message.
Failure during replacement leaves the prior active dataset unchanged. The
connector remains independent of FastAPI and SQLAlchemy; persistence and
lifecycle activation happen in the shared ingestion pipeline.

## Fixture

`backend/tests/fixtures/golden_tally.xml` is a compact response fixture with
three balanced documents, five accounts, opening/closing balances, and six
voucher lines. Tests assert document and account counts plus zero-balance
invariants. It is not a claim about any particular Tally deployment.
