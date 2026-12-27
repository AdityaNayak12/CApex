# Tally Connector runbook

Two audiences: the CA who runs the connector on the Tally machine (part A), and the operator who runs the CAPEX server (part B). Developer reference: `tally_connector/README.md`.

The connector only reads from Tally. It sends Tally `Export` requests and never Import, Alter, Create or Delete. It uploads one gzip-compressed XML export per company and period to the server.

## Part A: for the CA

### A1. Turn on Tally's data port (one time)

1. Open TallyPrime.
2. Press F1 (Help) > Settings > Connectivity.
3. Set "TallyPrime acts as" to Server or Both.
4. Set the port to 9000.
5. Restart Tally.
6. Open the company you want to export. Keep Tally open while the connector runs.

If the connector cannot reach Tally it prints this same fix. Use a different port only if you also set `tally_port` in `config.json` or the `TALLY_PORT` environment variable (see A9).

### A2. Get the connector

Ask your administrator for `TallyConnector.exe`. It comes from the CI artifact `TallyConnector-windows`, which holds `TallyConnector.exe` (the window), `TallyConnectorCli.exe` (command line) and a README.

No Python is needed. Copy the exe to any folder and double-click it.

### A3. SmartScreen warning

The exe is not code-signed yet. Windows may show a blue "Windows protected your PC" box. Click **More info**, then **Run anyway**. This is expected until the exe is signed. Only do this for an exe your administrator gave you.

### A4. Generate a connector token in the web app

You need the role admin, partner or manager. Other roles do not see the token list.

1. Sign in to the web app and open **Settings**; the **Tally connector** panel is at the bottom (admin, partner and manager only).
2. Type a token name (for example the machine name) and click **Create token**.
3. Click **Copy token**. The token starts with `tcn_`. It is shown once and cannot be retrieved later. If you lose it, revoke it and create another.

The token acts as the user who created it. If that user is removed, moves organisation or loses the auditor role, uploads fail with `token_owner_invalid`.

### A5. Pair

1. Run `TallyConnector.exe`.
2. In **Server URL**, enter the base URL of your CAPEX server (for example `https://scrutiny.example.com`). Plain `http://` is accepted only for `localhost`, `127.0.0.1` and `::1`.
3. In **Connector token**, paste the token.
4. Click **Pair**. The status line changes to "Paired with <organisation> (token <masked>)".

A bad or revoked token shows "Token rejected by server. Generate a new connector token in the webapp and pair again." (command line) or the "Pair the connector again" dialog (window). The URL is saved in `config.json`.

The window's **Clear** button removes the stored token.

Command-line equivalent: `TallyConnectorCli.exe pair --url https://scrutiny.example.com` (prompts for the token; `--token` is visible in process lists).

### A6. Map a Tally company to a client (entity)

In the window:

1. Click **Refresh** to load the companies open in Tally.
2. Pick the **Tally company**. If only one is open it is selected for you.
3. Pick the **Entity** (the client). If the company is already bound to an entity, the entity is chosen for you and locked.

The first successful sync binds the company to the entity on the server. An entity bound to one Tally company cannot take another. A company already bound to one entity cannot be bound to a second.

Command line:

    TallyConnectorCli.exe companies
    TallyConnectorCli.exe entities
    TallyConnectorCli.exe map --company "<GUID or name>" --entity <ID>

Add `--rebind` to `map` to replace an existing binding on the entity.

### A7. Sync

In the window:

1. Pick the **Period**: one of the last five financial years ("FY 2025-26" style, April to March) or **Custom**. For Custom, fill From and To as `YYYY-MM-DD`.
2. Click **Check** if unsure. It tests Tally, the server and the token.
3. Click **Sync**. The browser opens **Import data** for that client (sign in if asked), which shows a loading bar while the sync runs and the reason if it fails. Keep the connector and Tally open until the bar passes 75%; the server finishes the import on its own. **Cancel** stops after the current step.

Command line:

    TallyConnectorCli.exe check
    TallyConnectorCli.exe sync --company "<GUID or name>" [--entity <ID>] [--from YYYY-MM-DD] [--to YYYY-MM-DD]

Without `--from`/`--to`, the last completed Indian financial year is used. `--entity` is needed only the first time a company is synced.

Running the same sync again with unchanged Tally data does not create a second import. The server recognises the identical export and returns the existing one.

### A8. Read the summary and exit codes

Each company gets one line: uploaded (voucher and ledger counts and the import batch number), already uploaded (replay), spooled, skipped (no vouchers) or failed with the reason. If the server permanently rejects an export (for example `invalid_tally_data`), the line says "Server rejected the upload" and the export is dropped from the spool, because retrying cannot help. Fix the cause and sync again.

| Exit code | Meaning | What to do |
| --- | --- | --- |
| 0 | OK | Nothing. |
| 1 | Other error (bad dates, bad URL, server rejected the data, entity conflict) | Read the message printed. |
| 2 | Tally problem: not reachable, company not open, Tally error reply | Follow A1, open the company, run `check`. |
| 3 | Auth problem | Re-pair (A10). Queued exports are kept. |
| 4 | Network problem; export saved in the spool | Fix the connection and run `sync` again, or just run any `sync`. The queue is sent first. |
| 5 | Nothing uploaded because there were no vouchers in the period | Check the period and that the right company is open. |

`TallyConnectorCli.exe status` lists exports waiting in the spool, with attempt counts and last error.

### A9. Where files live

| Item | Location |
| --- | --- |
| Config folder | `%APPDATA%\TallyConnector\` (elsewhere `~/.config/tally_connector/`). Override with `TALLY_CONNECTOR_HOME`. |
| Settings | `config.json` |
| Token | `token.bin` (encrypted with Windows DPAPI for your Windows account). Non-Windows: plaintext `token.txt`. |
| Spool (exports waiting to upload) | `spool\` (each export is `<key>.xml.gz` plus `<key>.json`) |
| Temporary pulls | `work\` |

`config.json` keys: `ingest_base_url`, `tally_host` (default `127.0.0.1`), `tally_port` (`9000`), `tally_timeout_s` (`1800`; a saved `300`, the old default, is read as `1800`), `api_timeout_s` (`60`), `max_retries` (`6`). Environment variables override the file:

| Setting | Environment variable |
| --- | --- |
| `ingest_base_url` | `TALLY_CONNECTOR_INGEST_URL` |
| `tally_host` | `TALLY_HOST` |
| `tally_port` | `TALLY_PORT` |
| `tally_timeout_s` | `TALLY_CONNECTOR_TALLY_TIMEOUT` |
| `api_timeout_s` | `TALLY_CONNECTOR_API_TIMEOUT` |

`TALLY_CONNECTOR_ALLOW_INSECURE=1` allows plain `http://` to a non-local host. Use it only on a trusted network.

The spool holds unencrypted ledger data until it is uploaded. Keep the machine's disk protected (for example BitLocker), and do not copy the folder.

### A10. Re-pair

Needed when the token was revoked, or the status shows "Token rejected - pair the connector again."

1. In the web app, create a new token (A4).
2. In the window, paste it and click **Pair**. Command line: `TallyConnectorCli.exe pair`.
3. Run Sync again. Exports queued while the token was bad are uploaded first.

### A11. Uninstall or forget

1. Click **Clear** in the window, or run `TallyConnectorCli.exe forget`, to delete the stored token.
2. Ask your administrator to revoke the token in the web app (part B).
3. Delete the exe.
4. To remove all local data, delete the config folder (A9). This also deletes any queued exports that were never uploaded.

### A12. Troubleshooting

| Message or symptom | Fix |
| --- | --- |
| "Tally: not reachable on 127.0.0.1:9000" | Do A1, then run `check`. |
| "no company open" | Open the company in Tally, click Refresh or run `check` again. |
| "Company ... is not open in Tally" | The name or GUID you chose is not among the open companies. Run `companies` and use the exact value. |
| "Tally reply was incomplete" | Try again. If it repeats, use a shorter Custom period. |
| `company_not_mapped` | Choose an entity (first sync of a company needs one). |
| `entity_bound_to_other_company` / `guid_bound_elsewhere` | The entity or company is already bound. Pick the right entity, or use `map ... --rebind` if the binding is wrong. |
| `invalid_tally_data` | The server could not read the export (for example it has no vouchers, or the export itself names a different company or period than the one sent). The server can only compare the company when the export names one; the ledger-and-voucher collection exports the connector pulls usually do not. For those, the check that the right company is open happens in the connector before it pulls ("Company ... is not open in Tally"). Always confirm in Tally that the company you mean to sync is open, and check the entity afterwards. |
| `payload_too_large` | One upload exceeds the server limit. The connector sends exports over 24 MiB in parts, so this means the server limit was set below 24 MiB: ask the operator to raise `MAX_CONNECTOR_XML_BYTES` (B1). |
| "part N of M sent; the server imports once all parts arrive" | A large export goes up in parts. Nothing is imported until the last part arrives; that line carries the batch number. A part that could not be sent stays queued and goes on the next sync. Parts of an export that never completes are dropped by the server after 24 hours. |
| `part_mismatch` | A part does not match the other parts of the same export. Sync the period again. |
| `rate_limited` | Wait a minute. The connector retries by itself. |
| `duplicate_inactive_batch` | The server already holds an identical export for this client, but that earlier import failed (the message gives its batch number and status, usually FAILED), so it is not active. The server will not re-import the same data over a failed record, so syncing the same period again gives the same answer. The connector drops the export from its queue. Do not keep retrying: contact your administrator with the batch number and the company and period you synced. They can follow B4. |
| `redirect_refused` | The server URL redirects somewhere else (often http to https, or a changed address). The connector will not follow redirects, so the token is never sent to another address. Fix the server URL in the connector (pair again with `--url`, or the Server URL box) to the final address. |
| `token_owner_invalid` | The token's creator can no longer upload. Create a new token as a current auditor-level user. |

## Part B: for the operator

### B1. Server settings

| Variable | Default | Effect |
| --- | --- | --- |
| `MAX_CONNECTOR_XML_BYTES` | 33554432 (32 MiB, the Tally pull limit) | Maximum size of the decompressed XML per upload (per part, for a multi-part upload). Must be a positive integer; anything else falls back to the default. Exceeding it returns 413 `payload_too_large`. Keep it at 24 MiB or more: the connector cuts parts at 24 MiB. |

Fixed limits (code constants, not settings):

| Limit | Value |
| --- | --- |
| Compressed upload | 32 MiB (`MAX_UPLOAD_BYTES`) |
| Decompression ratio | 200:1 |
| Parts in one multi-part upload | 32 (`MAX_UPLOAD_PARTS`). When the last part arrives the server parses the parts one at a time and imports in chunks of 2,000 vouchers, so memory stays flat as exports grow; the cap bounds storage and import time. Parts wait in `connector_upload_parts` for up to 24 hours. |
| Upload rate | 30 uploads per 60 seconds per token. The counter is per server process, so with several workers the effective limit is higher. |

The connector token needs no other server setting. Apply the migration `backend/alembic/versions/20261028_connector_tokens.py` (connector tokens and the entity Tally binding columns) before first use, for example `cd backend && alembic upgrade head`.

### B2. Tokens

Admins, partners and managers manage tokens in the web app (Settings > Tally connector panel): create, list (name, prefix, created, last used) and revoke. Revoking asks for confirmation.

- Only a SHA-256 hash and an 8-character prefix are stored. Plaintext is shown once at creation.
- An unknown token and a revoked token give the same HTTP 401 `token_invalid`, so the connector cannot tell them apart.
- Revoke when a laptop is lost, an employee leaves, or a token was pasted somewhere it should not be. The connector then needs a new token (A10).
- Uploads run as the token's creator. Check that user is still active, in the same organisation, with the auditor role.
- The server logs the token id or prefix, never the token or the XML.

### B3. Building and giving out the exe

Run the workflow "Build Tally Connector (Windows)" (`.github/workflows/build-tally-connector.yml`) from GitHub Actions (manual run or push touching `tally_connector/`). Download the artifact `TallyConnector-windows`. Give CAs `TallyConnector.exe` and, if wanted, `TallyConnectorCli.exe`.

### B4. A failed import blocks the same export (`duplicate_inactive_batch`)

Import batches are immutable audit records. If an upload passes parsing but the ingest then fails, the batch is saved with status FAILED. Its content hash (SHA-256 of the XML) is unique per entity, so every later upload of byte-identical data answers 409 `duplicate_inactive_batch` and the connector drops it. A retry cannot succeed until something changes.

To investigate, take the batch number from the message and look it up (admin SQL access, read only): `SELECT id, entity_id, status, source, content_sha256, validation_report FROM import_batches WHERE id = <batch>;`. The `validation_report` shows why it failed. Fix that cause first (for example the entity period or data problem).

Recovery: there is no supported way to retire, delete or re-run a FAILED Tally connector batch in V1. No API endpoint or screen exists for it: the failed-batch retry that exists for the file upload endpoints does not apply to connector uploads. Options, in order of preference:

1. Sync a different period (for example the same financial year split in two, or one day shorter). A different export normally has a different hash and is imported as a new batch (not guaranteed if the new period holds exactly the same data).
2. If the data changed in Tally since the failed attempt (a corrected voucher), the new export also has a different hash and imports normally.
3. Removing the FAILED row by hand in the database is outside the supported procedure, discards an audit record, and is not recommended. If you must, do it only with a database backup and a written reason.

This is listed under open items in `docs/tally-connector-audit/REPORT.md`.

### B5. Proxy, request size and Windows versions

- Set a request-body size cap on the reverse proxy in front of the server for `/connector/uploads` (for example `client_max_body_size 40m;` in nginx). The application caps the compressed upload at 32 MiB, but the multipart body is read and spooled by the web framework before the token is checked, so the proxy is the first place to refuse oversized bodies.
- Client machines need Windows 10 or later. The exes are built with Python 3.11 on a current Windows runner and are not tested on older Windows, so Windows 7 and 8 are not supported.
