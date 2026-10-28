# Tally Connector — PRD Feature Audit

## Status after implementation

**Read this first.** Sections 1 to 6 below are the audit as written on 2026-10-26, against the prototype. They are kept as history and are no longer the current state. The connector was rebuilt on branch `feat/tally-connector` (base `f63b925`); the prototype files named in this report (`tally_connector_client/`, the mock `/connector/upload`) are superseded.

Operating guides: `docs/tally-connector/RUNBOOK.md` (CA and operator) and `docs/tally-connector/ACCEPTANCE.md` (AC-1 to AC-8 checklist with test names).

### Requirements

| Req | Status now | Where it lives |
|---|---|---|
| FR-1 Connect to Tally | DONE (offline-tested) | `tally_connector/tally.py` (read-only guard, preflight, exact fix text, company list, `verify_company_loaded`), `tally_connector/cli.py` `check` |
| FR-2 Pull reports | DONE, one combined masters + vouchers export per company and period (design option (a) in §4) | `tally_connector/tally.py` `build_ledger_request`, `pull_ledger_vouchers`; request is byte-identical to `backend/app/ingestion/tally_http.py` (parity test). Trial Balance is not pulled |
| FR-3 Authenticate | DONE | `backend/app/auth/connector_auth.py`, `backend/app/routers/connector.py` (mint, list, revoke, whoami), `backend/alembic/versions/20261028_connector_tokens.py`; client `tally_connector/auth.py` (DPAPI) |
| FR-4 Upload raw XML | DONE | `backend/app/ingestion/connector_upload.py` (`POST /connector/uploads`: gzip bound, idempotency key, same parse and validate path as the server pull), `tally_connector/api.py`, `tally_connector/sync.py` |
| FR-5 Reliability | DONE | `tally_connector/api.py` (retry with jitter, `Retry-After`), `tally_connector/spool.py`, `tally_connector/sync.py` (drain first, spool on network failure) |
| FR-6 GUI and CLI | DONE | `tally_connector/cli.py`, `tally_connector/gui.py`, `tally_connector/viewmodel.py`, `tally_connector/config.py`; web app: `frontend/src/components/ConnectorSettings.tsx` |
| FR-7 Windows .exe | CODE DONE, NEVER BUILT | `.github/workflows/build-tally-connector.yml`, `tally_connector/build/` |

### Acceptance criteria

"Offline" means passing against fake Tally and a fake or in-process server. Test names are in `docs/tally-connector/ACCEPTANCE.md`.

| AC | Status now |
|---|---|
| AC-1 `check` | Offline PASS |
| AC-2 `pair`, bad token rejected | Offline PASS |
| AC-3 `sync` for a company and period | Offline PASS |
| AC-4 same parse as manual ingest | Automated PASS on a synthetic fixture (`backend/tests/test_connector_contract.py`). No real Tally export compared yet |
| AC-5 re-run, no duplicate | Offline PASS |
| AC-6 network drop recovers | Offline PASS |
| AC-7 real Tally end to end | NOT RUN |
| AC-8 double-click exe, no Python | NOT RUN (exe not built yet) |

### Still open

1. **Probe 0.3 has not been run on a real Tally.** Undecided: slim voucher fetch, the 30-day month date filter, and UTF-16 requests for the rupee sign (`docs/tally-connector-audit/PROBE_0_3_PLAN.md`). The connector uses the full-period `build_ledger_request` with a UTF-8 request, so none of these is exercised yet.
2. **The Windows CI workflow has never run.** The exes do not exist until the branch is pushed and the workflow succeeds.
3. **DPAPI token storage and the GUI exe are untested on real Windows.** The DPAPI round-trip test only runs on Windows, and the exe smoke tests only run in CI.
4. **The exes are not code-signed.** Windows SmartScreen shows a warning (RUNBOOK A3).
5. **The upload rate limiter is per server process** (30 per 60 s per token). With several workers the real limit is higher.
6. **Spooled XML on the CA machine is not encrypted.** It holds ledger data until uploaded.
7. **Known limitation: the server cannot detect a wrong-company export from a collection reply.** Real TDL collection replies carry no company name or books period, so `parse_tally_xml` falls back to the upload metadata and `validate_parsed_tally` compares the metadata with itself. The only guard is client-side (`verify_company_loaded` plus Tally honouring `SVCURRENTCOMPANY`), which AC-7 must confirm on real Tally. The request is not changed, to keep parity with the probe and `build_ledger_request`. Documented in RUNBOOK A12 and ACCEPTANCE "Wrong company open".
8. **A FAILED import blocks the same export.** A batch left FAILED has the same content hash, so every retry returns 409 `duplicate_inactive_batch` and the connector drops it. Batches are immutable in V1 and there is no API or screen to retire or re-run a FAILED connector batch. Workaround (change the period or data so the hash differs) in RUNBOOK B4. Needs a decision: a retire endpoint or retry-failed behaviour on the connector path.
9. **Real-Tally acceptance (AC-7) is pending**, including the edge cases in `ACCEPTANCE.md`: two companies, 30-day month, large Day Book, rupee sign narration, wrong company open, company not loaded.

---

Audited 2026-10-26 against "Tally Connector Product Requirements" (PRD dated 2026-10-06).
Scope: `tally_connector_client/app.py`, `tally_connector_client/tally_source.py`,
`backend/app/routers/connector.py`, `backend/app/main.py` (all uncommitted on `main`),
plus the existing manual-upload ingest path the connector must match.

Method: three parallel audits (backend contract, client static review, executable test
harness), each spot-checked by re-reading source and re-running the harness.

## 1. Verdict

**About 20% of the PRD is implemented, and it is a prototype rather than a working
pipeline.** The Tally read helpers (`tally_source.py`) are a reasonable start. The product
loop of pull, upload, ingest, retry, and package does not exist yet:

- **Sync never talks to Tally.** GUI and CLI `sync` upload hard-coded dummy XML
  (`app.py:226-232`, `app.py:283-286`). CLI sync uses the hard-coded company "CLI Company"
  (`app.py:278`). Real Tally pulls happen only in the debug `dump` and `show` commands.
- **The server endpoint is a mock.** `POST /connector/upload` accepts any bearer token of
  5 or more characters. It never parses or stores the upload and returns **random**
  voucher and ledger counts (`connector.py:11-25`, `connector.py:66-86`).
- Together these produce a fake success end to end. The CA sees "Success! ... 4,635
  vouchers" while nothing reached the platform.

| Area | PRD | Est. done | Status |
|---|---|---|---|
| Connect to Tally | FR-1 | ~60% | PARTIAL |
| Pull required reports | FR-2 | ~20% | WRONG / PARTIAL |
| Authenticate | FR-3 | ~10% | MISSING (client and server) |
| Upload raw XML | FR-4 | ~25% | PARTIAL (client), MOCK (server) |
| Reliability | FR-5 | ~5% | MISSING |
| Minimal GUI and CLI | FR-6 | ~40% | PARTIAL |
| Windows .exe | FR-7 | 0% | MISSING |
| Integration contract | IV | 0% filled | Filled in below (§4) from real code |

## 2. Requirement-by-requirement status

Legend: DONE / PARTIAL / MISSING / WRONG (exists but implemented incorrectly).

### FR-1 — Connect to Tally
| Requirement | Status | Evidence |
|---|---|---|
| POST XML to host:port, default localhost:9000, configurable | DONE | `tally_source.py:18`, `app.py:154,159`. Env vars only; no config file. |
| Preflight: TCP check | PARTIAL | `ping()` `tally_source.py:10-15`. Used by `dump`/`show` only; **`sync` skips preflight**. |
| Preflight: List of Companies confirms a company is loaded | PARTIAL | `list_companies` `tally_source.py:35-47`. Only `show` calls it, and only checks the list is non-empty, not that the *selected* company is in it. |
| On failure print the exact fix | PARTIAL | Fix text exists in `_post_xml` (`tally_source.py:30-33`), but `list_companies` swallows `TallyError` and returns `[]` (`:46-47`). The CA sees "No companies loaded" for any failure. |
| Read-only: Export only, never Import/Alter/Create | DONE | `tally_source.py:37,57`. Verified by harness: every request to fake Tally is `Export`. |

### FR-2 — Pull the required reports
| Requirement | Status | Evidence |
|---|---|---|
| Masters (ledgers, groups, stock items) via All Masters | WRONG | `tally_source.py:51` requests "List of Accounts", not All Masters. Unverified against real Tally. |
| Day Book for the period | PARTIAL | `tally_source.py:52`. Pulled only by `dump`/`show`, never by `sync`. |
| Trial Balance for the period | MISSING | No mapping. `"trial_balance"` is only a label on the dummy upload (`app.py:226`). |
| SVCURRENTCOMPANY + SVFROMDATE/SVTODATE (YYYYMMDD) | PARTIAL | `tally_source.py:61-62`, XML-escaped. Dates are free text with no validation (`app.py:170-177`). |

### FR-3 — Authenticate
| Requirement | Status | Evidence |
|---|---|---|
| Token issued by webapp, upload-only, org-bound | MISSING | No token model, mint endpoint, or frontend UI. Only per-user JWT exists (`backend/app/auth/security.py:16,63-87`). |
| `Authorization: Bearer` on every upload | DONE | `app.py:43`. |
| Stored in OS credential store (DPAPI / Credential Manager) | WRONG | Plaintext `.tally_token` relative to **CWD**, file mode 0644 (`app.py:17,19-27`). |
| On 401, prompt to re-pair | MISSING | Any non-200 becomes a generic `Exception` (`app.py:55-62`). |
| Server validates token | WRONG | `connector.py:20`: any token of 5+ chars passes. `"Bearer "` with no token raises `IndexError`, giving a 500 (`connector.py:18`). |

### FR-4 — Upload raw XML
| Requirement | Status | Evidence |
|---|---|---|
| gzip-compressed raw XML POST | PARTIAL | gzip mechanics fine (`app.py:36-44`), but the payload is dummy XML. |
| Server parses it | WRONG | `connector.py:66-72`: no decompress, no `parse_tally_xml`, no `ImportBatch`, random counts. |
| Metadata: org/client id, company, report type, period, connector version, idempotency key | PARTIAL | Sends company, report_type, period, key (`app.py:45-51`). **No org/client id, no connector version.** |
| Idempotency key prevents double-ingest on re-run | WRONG | `uuid.uuid4()` per call (`app.py:34`), so every re-run gets a new key. Server ignores the key anyway (`connector.py:74-75,83`). |
| Chunk large Day Book by month | MISSING | — |

### FR-5 — Reliability
| Requirement | Status | Evidence |
|---|---|---|
| Retry with exponential backoff | MISSING | Single `requests.post` (`app.py:53`). |
| Spool to local queue and resume | MISSING | — |
| Atomic per report, partial failures retryable | PARTIAL | The loop continues past a failed report (`app.py:229-235`), but there is no retry state or summary. |
| (implied) network timeouts | WRONG | `requests.post` has **no timeout** (`app.py:53`), so it can hang forever. The Tally side has 60s (`tally_source.py:22`). |

### FR-6 — Minimal GUI and CLI
| Requirement | Status | Evidence |
|---|---|---|
| Paste / clear token | PARTIAL | Paste plus "Pair" (`app.py:139-145`). No Clear button. |
| Company picker populated from Tally | MISSING | Free-text Entry defaulting to "ABC Pvt Ltd" (`app.py:165-168`). |
| Period chooser | PARTIAL | Free-text YYYYMMDD with hard-coded FY25-26 defaults. |
| Sync button + live progress log | DONE | Thread-safe log via queue (`app.py:196-207`). |
| Tkinter, no extra deps | PARTIAL | Uses Tkinter, but also third-party `requests` (`app.py:4`). PRD prefers stdlib (urllib is enough). |
| CLI `pair` / `check` / `sync` | PARTIAL | `pair`, `sync` (hard-coded), `dump`, `show` exist. **No `check`.** Unknown command exits 0 (`app.py:312`). |
| Config via local file + env vars | PARTIAL | Env vars only (`API_BASE_URL`, `TALLY_HOST`, `TALLY_PORT`). No file, no timeout config. |
| Never log token or full XML bodies | WRONG | `show` logs the first 4000 chars of XML (`app.py:114-115`) and writes the full pull to `~/.tally_connector/last_pull.xml` (`app.py:117-122`). |

### FR-7 — Windows .exe
| Requirement | Status | Evidence |
|---|---|---|
| PyInstaller `--onefile --windowed` | MISSING | No spec, build script, requirements file, or CI workflow. |
| Build on Windows / CI runner | MISSING | — |

### Acceptance criteria
| AC | Status | Why |
|---|---|---|
| AC-1 `check` reports Tally reachable + company loaded, or a clear fix | MISSING | No `check`. `show` covers part of it, but the fix text is swallowed. |
| AC-2 `pair` stores token; bad token rejected clearly | FAIL | `pair` never contacts the server. Server accepts any 5-char token. |
| AC-3 `sync` pulls the required reports | FAIL | Sync sends 0 requests to Tally (harness-verified). |
| AC-4 Uploaded XML parses identically to manual upload | FAIL today, feasible | The dummy payload is rejected by the real parser ("omitted the company/entity name"). The `build_consolidated` output **does** parse with the real parser on fake data, so the path is viable once wired. |
| AC-5 Re-run does not duplicate | FAIL | uuid4 keys, server ignores the key, `idempotent_replay` hard-coded `False`. |
| AC-6 Network drop recovers via retry/spool | FAIL | No retry, no spool, no timeout. |
| AC-7 E2E on a real Tally install | NOT RUN | Blocked by AC-3/AC-4. |
| AC-8 Double-click .exe, no Python | FAIL | No build. |

### Constraints and edge cases
| Item | Status | Evidence |
|---|---|---|
| Python 3.9+ | DONE | `list[str]` needs 3.9 (`tally_source.py:35`). |
| No inbound listener; read-only against Tally | DONE | — |
| Outbound TLS only | MISSING | `API_BASE_URL` defaults to `http://localhost:8000` (`app.py:16`). No https enforcement. |
| Token in OS keychain | MISSING | See FR-3. |
| Company not loaded / wrong company: don't upload empty data | MISSING | Sync uploads regardless (harness-verified). `build_consolidated` silently yields an empty `REQUESTDATA` if no blocks match. |
| Multi-company tagging | PARTIAL | Company name only; no client/entity id. |
| Large Day Book | MISSING | No chunking. Server cap is 32 MiB (`ingestion/limits.py:9`). |
| Tally version differences | UNTESTED | No real Tally export in the fixtures from the connector path. |

## 3. Bugs and errors (by severity)

### Critical
1. **Sync uploads dummy XML and reports success.** `app.py:217-237` (GUI) and `app.py:277-289` (CLI).
   Fix: preflight, then `build_consolidated` (or per-report fetch), abort if 0 vouchers,
   then upload. CLI must take company, period, host, and port arguments.
2. **Server returns fabricated results.** `connector.py:66-86`. This is worse than an error
   because it hides the gap from users. Fix: wire it to the real ingest (§5), or return 501.
3. **No real token auth.** `connector.py:11-25`. Any 5-character string passes. Nothing
   persists today, so the risk is latent. Do not wire ingest until real token validation exists.
4. **Idempotency broken.** `app.py:34` uuid4. Fix: key = `sha256(company|report|from|to|sha256(xml))`.
   Server side: dedupe on the *decompressed* XML hash, because gzip headers embed an mtime
   and change the bytes.
5. **No timeout, retry, or spool.** `app.py:53`. Fix: `timeout=(10,120)`, exponential backoff
   on 5xx and connection errors, spool to `%APPDATA%\TallyConnector\spool\`.
6. **Token in plaintext, CWD-relative.** `app.py:17-27`. Fix: `keyring` (Windows Credential
   Manager) or DPAPI via `ctypes`. Reject non-https URLs except localhost.

### Important
7. **UTF-16 responses crash.** `tally_source.py:23` does a strict `utf-8` decode, and many Tally
   installs reply in UTF-16 (harness: `UnicodeDecodeError`). Fix: sniff the BOM and charset,
   then strip invalid XML control characters (`&#4;`, `\x00-\x08` etc.).
8. **Wrong masters report and no Trial Balance.** `tally_source.py:50-52`.
9. **Regex XML handling.** `tally_source.py:44` (`<NAME>` regex, no DOTALL, misses
   `NAME` attributes) and `:74-79`. The `TALLYMESSAGE` rewrap can drop `xmlns:UDF`
   declarations, which leaves unbound prefixes and invalid XML. Fix: use `xml.etree` / iterparse.
10. **Swallowed preflight error.** `tally_source.py:46-47`. A connection failure is shown as
    "no companies loaded" (`app.py:99`).
11. **`socket.timeout` / `TimeoutError` not caught** in `_post_xml` (`tally_source.py:22-33`),
    so the CA sees a raw traceback string.
12. **`file.filename` may be `None`**, giving `AttributeError` and a 500. `connector.py:60`
    (the same latent bug exists in `scrutiny.py:845`).
13. **No size limit or decompression-bomb guard** on the connector upload. Reuse
    `read_upload_limited` plus a bounded `zlib.decompressobj`.
14. **No entity/org binding.** The server cannot map "company" to an `Entity` (`connector.py:49-52`).
15. **`pair` never validates** the token (`app.py:209-215`, `app.py:271-275`).
16. **Logs and saves XML bodies** in `show` (`app.py:114-122`). This violates FR-6.
17. **No `_tkinter` in the repo `.venv`.** `python app.py` fails with
    `ModuleNotFoundError: No module named '_tkinter'` (Homebrew Python without `python-tk`).
    The import is at module level, so the CLI fails too.

### Minor
18. Unused `PeriodInfo`, `ParsedInfo`, `uuid`, `date` (`connector.py:5-6,27-33`).
19. Bare `except:` (`app.py:60`). `result['message']` can raise `KeyError` (`app.py:233`).
    Unused `json` import.
20. Unknown CLI command exits 0 (`app.py:312`). The server error body is echoed in the
    exception text (`app.py:62`).
21. Coloured `bg=` buttons do not render on macOS (`app.py:184,187`). Cosmetic.
22. Stray `backend/app/main.py.bak` (untracked). Delete it.
23. `tally_http._tally_date` uses `%-d` (`tally_http.py:16`), which fails on Windows. Do not copy it into the client.
24. Naming hazard: client `app.py` shadows the backend `app` package if both dirs are on `sys.path`.
25. PRD §I.3 says to reuse `work/tally_audit/client.py` + `requests_xml.py`. **That
    package is not in the repo.** Either locate it or update the PRD.

## 4. Integration contract (PRD §IV) — filled from real code

| Field | Value today |
|---|---|
| Ingest URL / route | Manual: `POST /entities/{entity_id}/upload` (`scrutiny.py:830`). Connector mock: `POST /connector/upload`. There is no `/v1/ingest`. |
| Auth | Manual path: user JWT via `HTTPBearer` + `require_auditor`, org-scoped through `Entity.organization_id`. **No machine/connector token exists.** |
| Payload | multipart, single field `file`, `.xml` only, ≤ 32 MiB (`limits.py:9`), **no gzip support**. |
| Report types parser accepts | Any root. Reads `COMPANY`/`STATICVARIABLES`, `GROUP`, `LEDGER`, `VOUCHER` + `ALLLEDGERENTRIES.LIST` by local name (`tally_parser.py:346-392`). Requires **≥1 voucher** (`tally_normalizer.py:720`), balanced vouchers, and no duplicate vouchers. A masters-only or TB-only file is rejected on its own, so masters + Day Book must arrive **combined** (like `sample_tally_export.xml`, "All Ledger Entries") or the server must merge them. |
| Dedupe | `sha256(content)` per entity (`scrutiny.py:191-198`) + DB unique constraint `uq_import_batch_entity_content_sha256` (`models.py:127-131`). |
| Token issuance | None. Needs to be built (§5). |
| Success shape | `IngestionResponse` (`scrutiny.py:112-128`): `message`, `entity_id`, `import_batch_id`, `status`, `validation_report`, `dataset_fingerprint`, `warnings`, `errors`, … |
| Error shape | `HTTPException` 400/404/413/500, `detail` = dict from `_ingestion_failure_detail` (sanitised by `_safe_tally_error`), or a plain string for the filename/entity errors. |

Key design consequence: the parser wants one combined masters+vouchers document per
entity and period. Uploading "masters", "day_book", and "trial_balance" as three
independent ingests (the current client design) will not work. The day_book-only file
lacks groups/ledgers, and the masters-only file fails "at least one voucher". Pick one:
(a) the client sends the `build_consolidated` document as a single ingest, plus an optional
TB as a separate *reconciliation* artifact; or (b) the server stages per-report parts under
one sync id and ingests them when complete. (a) is the smallest change. The existing
server pull (`tally_http.build_ledger_request`, `tally_http.py:74-104`) already requests
exactly this combined collection, so the client can copy that request body.

## 5. Minimal path to "working V1"

Backend:
1. `ConnectorToken` model + Alembic migration: `organization_id`, optional `entity_id`,
   `created_by_user_id`, `token_hash` (sha256), `prefix`, `scope="ingest"`, `last_used_at`,
   `revoked_at`, `expires_at`.
2. `POST/GET/DELETE /connector/tokens` (JWT, `require_auditor`). The plaintext token is shown once.
3. Replace `verify_connector_token` with a hash lookup, constant-time compare, and revoked/expiry checks.
4. `/connector/upload`: null-safe filename, `read_upload_limited`, bounded gunzip,
   `parse_tally_xml`, resolve entity (token-bound or org + company name), then
   `_ingest_tally_batch(..., source="tally_connector", source_metadata={idempotency_key, connector_version, report_type})`.
   Return `IngestionResponse` + `idempotent_replay`. Hoist shared logic out of `scrutiny.py`
   so the code is not duplicated.
5. Frontend: "Connector tokens" settings page (mint / list / revoke).

Client:
6. `sync` = preflight (TCP + company in list) → pull combined collection (+ TB) → reject 0 vouchers → gzip → upload with deterministic key → backoff retry → spool on failure → per-report summary with `import_batch_id`.
7. Add `check`. Company dropdown from `list_companies`. FY picker. Clear-token button. Config file at `%APPDATA%`.
8. Swap `requests` for `urllib`. Use `keyring` or DPAPI for the token. Handle UTF-16 and invalid characters. Parse with ElementTree.
9. PyInstaller spec + GitHub Actions `windows-latest` job producing `TallyConnector.exe`.

## 6. How to test this feature

Executable harness (built during this audit), saved at
`docs/tally-connector-audit/harness/`. It starts a stdlib fake Tally server (normal,
UTF-16, LINEERROR, and closed-port modes) and a real uvicorn backend on random ports,
then drives the client functions, CLI subprocess, and `/connector/upload`. Each test is
named after its PRD id. Tests that encode PRD-required behaviour currently **fail on
purpose**, so the failure list is the gap list.

```bash
cd /Users/adinayak18/Desktop/ledger-scrutiny/docs/tally-connector-audit/harness && ../../../.venv/bin/pytest -q -rA -p no:cacheprovider test_connector_harness.py
```

Current result: **19 passed, 28 failed** (re-run and confirmed). One passing test,
`test_FR_log_never_prints_token_or_xml_body`, covers only CLI `sync`, and that path
uploads dummy XML. The `show` path does log XML (bug 16).

Baseline backend suite: **457 passed, 1 failed**. The failure is unrelated to the connector:
`test_compliance_rules.py::test_compliance_preserves_tds_evidence[101-0-100-1]` (`assert 2 == 1`).
The suite has no connector tests.

```bash
cd /Users/adinayak18/Desktop/ledger-scrutiny/backend && env PYTHONPATH=. SECRET_KEY=test GOOGLE_CLIENT_ID=test ../.venv/bin/pytest -q -p no:cacheprovider
```

Recommended layers, in order:
1. **Unit (client, fast):** fake Tally server fixtures for each Tally quirk (UTF-16,
   `&#4;` control characters, LINEERROR, empty company list, timeouts). Assert request
   bodies are Export-only and carry company and dates.
2. **Contract (golden file):** capture *one real* Tally export per supported Tally version
   (TallyPrime 3.x/4.x, ERP 9) into `backend/tests/fixtures/`. Assert
   `parse_tally_xml(connector_output) == parse_tally_xml(manual_export)` for AC-4.
3. **API integration:** `TestClient` tests for `/connector/upload`: bad, revoked, and
   wrong-org tokens (AC-2); gzip round trip; gzip bomb gives 413; same payload twice gives
   `idempotent_replay=true` and one `ImportBatch` (AC-5).
4. **Fault injection:** a proxy or fake server that drops the connection mid-upload or
   returns 503 N times. Assert backoff, spool file written, resume on next run, no
   duplicate batch (AC-6).
5. **Windows build smoke:** CI `windows-latest` builds the .exe, then runs
   `TallyConnector.exe check` against fake Tally on a clean runner with no Python on PATH (AC-8).
6. **Manual, friend's laptop (AC-7):** Tally F1 → Settings → Connectivity → Server, port
   9000, company loaded. Run `check`, `pair` with a bad then a good token, `sync` one FY.
   Compare the dashboard voucher/ledger counts with Tally's Day Book and List of Accounts.
   Re-run `sync` and expect no new batch. Pull the network mid-sync and confirm it recovers.
   Record the Tally edition and version.
