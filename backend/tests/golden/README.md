# Golden set

One folder per client. `tests/test_golden_set.py` drafts each folder through
`engine.build` and compares every face line (top-level, group and line codes,
current and prior year) with the signed statements, to the rupee. With no folders
the test is skipped.

- `input.json`: `pack`, `ledgers` (name, reviewed `line_code`, `prior_closing`, `opening`, `closing`; debit positive; `prior_closing` null if the ledger did not exist last year) and optional agreed `adjustments` and `disclosures` (the engine's `{form: {status, payload, reason}}`, needed for ratios or notes that depend on them).
- `expected.json`: `balance_sheet` and `profit_and_loss`, each `{code: {current, prior}}`. List every line the signed statements show; a line the draft adds or drops fails the test. Zero lines the draft omits are not listed. Optional, and compared only for what you list: `notes` (`{note code: {total, prior_total}}`), `cash_flow` (`operating`, `investing`, `financing`, `net_change`, `opening_cash`, `closing_cash`) and `ratios` (`{ratio code: {current, prior}}` as the statements print them).
- Anonymise before committing: ledger names, no party names, GSTINs or PANs.

`synthetic_pvt_ltd` is made-up and only shows the format. A pack gets `approved_by` only after its real clients pass: a test fails if a pack is signed off with no golden client other than a `synthetic_*` one.
