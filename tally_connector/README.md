# Tally Connector

Windows-first desktop and command-line client that reads ledger data from a local
TallyPrime (read-only) and uploads it to the CAPEX server. Standard library
only, Python 3.9+.

Tally is only ever sent `<TALLYREQUEST>Export</TALLYREQUEST>` requests. The connector
never sends Import, Alter, Create or Delete.

## Install and run (developers)

No dependencies to install. From the repo root:

    python -m tally_connector              # opens the window (needs tkinter)
    python -m tally_connector --selftest   # builds the window, exits 0 after 500 ms
    python -m tally_connector <command>    # command line, see below
    python -m tally_connector --help

Tests (pytest only; the end-to-end test needs the backend dependencies and skips itself without them):

    python -m pytest -q tally_connector/tests

## Windows executables

CI (`.github/workflows/build-tally-connector.yml`) builds two one-file executables with
PyInstaller 6.11.1 and uploads them as artifact `TallyConnector-windows`:

- `TallyConnector.exe`: the window (`--windowed`). `--selftest` builds the window and exits 0.
- `TallyConnectorCli.exe`: the command line (`--console`). With no arguments it prints help.

On `main` the workflow also uploads both files to the GitHub release tagged `tally-connector`. Users
download the GUI from the app (Import data > Tally Connector), which the backend serves from that release
when `CONNECTOR_GITHUB_TOKEN` is set (see docs/deployment.md).

Local build, from the repo root (the `--paths .` makes the package importable):

    pyinstaller --onefile --windowed --paths . --name TallyConnector tally_connector/build/entry_gui.py
    pyinstaller --onefile --console  --paths . --name TallyConnectorCli tally_connector/build/entry_cli.py

Smoke test of the CLI against in-process fake Tally and fake server (pair, then sync, one upload expected):

    python tally_connector/build/smoke.py                                  # python -m tally_connector
    python tally_connector/build/smoke.py --exe dist\TallyConnectorCli.exe

## Tally setup

In TallyPrime: F1 (Help) > Settings > Connectivity, set "TallyPrime acts as" to Server or
Both, port 9000, restart Tally and open the company to export. `check` prints this fix
when Tally is not reachable.

## Configuration

Config directory: `%APPDATA%\TallyConnector\` on Windows, `~/.config/tally_connector/`
elsewhere. It holds `config.json`, the token, the spool and work files.

Precedence: defaults, then `config.json`, then environment variables.

| config.json key / default | Environment variable |
| --- | --- |
| `ingest_base_url` (none) | `TALLY_CONNECTOR_INGEST_URL` |
| `tally_host` `127.0.0.1` | `TALLY_HOST` |
| `tally_port` `9000` | `TALLY_PORT` |
| `tally_timeout_s` `1800` | `TALLY_CONNECTOR_TALLY_TIMEOUT` |
| `api_timeout_s` `60` | `TALLY_CONNECTOR_API_TIMEOUT` |
| `max_retries` `6` | none |

Other variables:

- `TALLY_CONNECTOR_HOME`: use this folder as the config directory.
- `TALLY_CONNECTOR_ALLOW_INSECURE=1`: allow a plain `http://` ingest URL to a non-local host.
  Without it, only `localhost`, `127.0.0.1` and `::1` may use HTTP.

The token is stored with Windows DPAPI (`token.bin`). On other platforms it is a plaintext
file (`token.txt`) and a warning is printed. Tokens are never logged; output is redacted.

## Debug log

Both executables append to `connector.log` in the config directory
(`%APPDATA%\TallyConnector\connector.log`), rotating at 2 MB and keeping 3 old files. The window
shows the path as its first log line; `TallyConnectorCli.exe check` prints it too. Besides the
lines the window shows, the file holds each failed Tally request's real cause, elapsed time and
bytes received, and full tracebacks for unexpected errors. For a failed pull, ask the user for
`connector.log` and the `connector.log.1`..`.3` backups.

## CLI reference

    python -m tally_connector [--config PATH] <command> [options]

| Command | What it does |
| --- | --- |
| `pair [--token T] [--url URL]` | Verify a connector token with the server and store it. Prompts if `--token` is omitted. `--url` is saved to config.json. |
| `check` | Test Tally, the server and the token. |
| `companies` | List companies open in Tally. |
| `entities` | List entities on the server and their Tally bindings. |
| `map --company GUID_OR_NAME --entity ID [--rebind]` | Bind a Tally company to an entity. |
| `sync --company GUID_OR_NAME [--entity ID] [--from YYYY-MM-DD] [--to YYYY-MM-DD]` | Pull the company from Tally and upload it. `--entity` binds on first upload. |
| `status` | Show exports waiting in the spool. |
| `forget` | Delete the stored token. |

Exit codes:

| Code | Meaning |
| --- | --- |
| 0 | OK |
| 1 | Other error |
| 2 | Tally problem (not reachable, no company open) |
| 3 | Auth problem; pair again |
| 4 | Network problem; the export is spooled and retried on the next run |
| 5 | Nothing uploaded because the data was empty or skipped |

## Layout

- `__main__.py`: entry point; no arguments opens the window, other arguments go to `cli.py`.
- `cli.py`, `gui.py`, `viewmodel.py`: front ends. `sync.py`: pull, compress, upload orchestration.
- `tally.py`: Tally HTTP transport and request building. `api.py`: server client. `spool.py`: offline queue.
- `config.py`, `auth.py`: settings and token storage.
- `build/`: PyInstaller entry scripts and `smoke.py`.
- `tests/`: unit tests, fake Tally and fake server helpers, end-to-end test.
