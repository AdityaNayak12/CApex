# Tally Connector runbook

Two audiences: the CA who runs the connector on the Tally machine (part A), and the operator who runs the Ledger Scrutiny server (part B). Developer reference: `tally_connector/README.md`.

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

1. Sign in to Ledger Scrutiny and open the Tally connector settings.
2. Type a token name (for example the machine name) and click **Create token**.
3. Click **Copy token**. The token starts with `tcn_`. It is shown once and cannot be retrieved later. If you lose it, revoke it and create another.

The token acts as the user who created it. If that user is removed, moves organisation or loses the auditor role, uploads fail with `token_owner_invalid`.

### A5. Pair

1. Run `TallyConnector.exe`.
2. In **Server URL**, enter the base URL of your Ledger Scrutiny server (for example `https://scrutiny.example.com`). Plain `http://` is accepted only for `localhost`, `127.0.0.1` and `::1`.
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
3. Click **Sync**. Progress appears in the log. **Cancel** stops after the current step.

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

`config.json` keys: `ingest_base_url`, `tally_host` (default `127.0.0.1`), `tally_port` (`9000`), `tally_timeout_s` (`300`), `api_timeout_s` (`60`), `max_retries` (`6`). Environment variables override the file:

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
| `invalid_tally_data` | The server could not read the export (for example the export names a different company). Check the right company is open. |
| `payload_too_large` | Export exceeds the server limit. Use a shorter period, or ask the operator to raise `MAX_CONNECTOR_XML_BYTES` (B1). |
| `rate_limited` | Wait a minute. The connector retries by itself. |
| `duplicate_inactive_batch` | An identical export exists but is no longer active. Ask an administrator. |
| `token_owner_invalid` | The token's creator can no longer upload. Create a new token as a current auditor-level user. |

## Part B: for the operator

### B1. Server settings

| Variable | Default | Effect |
| --- | --- | --- |
| `MAX_CONNECTOR_XML_BYTES` | 33554432 (32 MiB, the Tally pull limit) | Maximum size of the decompressed XML per upload. Must be a positive integer; anything else falls back to the default. Exceeding it returns 413 `payload_too_large`. |

Fixed limits (code constants, not settings):

| Limit | Value |
| --- | --- |
| Compressed upload | 32 MiB (`MAX_UPLOAD_BYTES`) |
| Decompression ratio | 200:1 |
| Upload rate | 30 uploads per 60 seconds per token. The counter is per server process, so with several workers the effective limit is higher. |

The connector token needs no other server setting. Apply the migration `backend/alembic/versions/20261028_connector_tokens.py` (connector tokens and the entity Tally binding columns) before first use, for example `cd backend && alembic upgrade head`.

### B2. Tokens

Admins, partners and managers manage tokens in the web app (Tally connector settings): create, list (name, prefix, created, last used) and revoke. Revoking asks for confirmation.

- Only a SHA-256 hash and an 8-character prefix are stored. Plaintext is shown once at creation.
- An unknown token and a revoked token give the same HTTP 401 `token_invalid`, so the connector cannot tell them apart.
- Revoke when a laptop is lost, an employee leaves, or a token was pasted somewhere it should not be. The connector then needs a new token (A10).
- Uploads run as the token's creator. Check that user is still active, in the same organisation, with the auditor role.
- The server logs the token id or prefix, never the token or the XML.

### B3. Building and giving out the exe

Run the workflow "Build Tally Connector (Windows)" (`.github/workflows/build-tally-connector.yml`) from GitHub Actions (manual run or push touching `tally_connector/`). Download the artifact `TallyConnector-windows`. Give CAs `TallyConnector.exe` and, if wanted, `TallyConnectorCli.exe`.
