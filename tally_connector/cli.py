"""Command line interface: python -m tally_connector <command>."""

from __future__ import annotations

import argparse
import getpass
import logging
import sys
from datetime import date, datetime
from typing import List, Optional

from . import __version__, logfile
from .api import ApiClient, ApiError, AuthError, TransientApiError
from .auth import TOKEN_PREFIX, TokenStore, get_store, mask, redact
from .config import Config, ConfigError, load_config, save_config, validate_ingest_url
from .spool import Spool
from .sync import SyncRequest, default_period, run_sync
from .tally import TallyError, list_companies, preflight, verify_company_loaded

EXIT_OK, EXIT_ERROR, EXIT_TALLY, EXIT_AUTH, EXIT_NETWORK = 0, 1, 2, 3, 4
REJECTED_TEXT = "Token rejected by server. Generate a new connector token in the webapp and pair again."
NOT_PAIRED_TEXT = ("Not paired. Open TallyConnector and paste a connector token, "
                   "or run: TallyConnectorCli.exe pair")
log = logging.getLogger("tally_connector.cli")


def _safe_text(text: str, stream=None) -> str:
    """Replace characters the output encoding cannot represent (Windows cp1252 when redirected)."""
    stream = stream if stream is not None else sys.stdout
    encoding = getattr(stream, "encoding", None)
    if not encoding:
        return text
    try:
        return text.encode(encoding, "replace").decode(encoding, "replace")
    except (LookupError, ValueError):
        return text


def _harden_streams() -> None:
    """Make stdout/stderr never raise UnicodeEncodeError (company names can hold any script)."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(errors="replace")
        except (ValueError, OSError):
            pass


class _Out:
    """print() that redacts any connector token, so no code path can leak one."""

    def __init__(self, token: Optional[str] = None):
        self.token = token

    def __call__(self, text: str = "") -> None:
        text = redact(str(text), self.token)
        log.info(text)
        print(_safe_text(text))
        sys.stdout.flush()


def _parse_date(value: str) -> date:
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError:
        raise argparse.ArgumentTypeError("{!r} is not a date in YYYY-MM-DD form.".format(value))


def _build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--config", metavar="PATH", default=argparse.SUPPRESS,
                        help="path to config.json (its folder holds the token, spool and work files)")
    parser = argparse.ArgumentParser(prog="tally_connector", parents=[common],
                                     description="Pull TallyPrime ledger data (read-only) and upload it to CAPEX.")
    parser.add_argument("--version", action="version", version="tally_connector " + __version__)
    sub = parser.add_subparsers(dest="command", metavar="command")

    pair = sub.add_parser("pair", parents=[common], help="store a connector token and verify it with the server")
    pair.add_argument("--token", help="connector token (visible in process lists; omit to be prompted)")
    pair.add_argument("--url", help="ingest server URL; saved to config.json")
    sub.add_parser("check", parents=[common], help="test Tally, the server and the token")
    sub.add_parser("companies", parents=[common], help="list companies open in Tally")
    sub.add_parser("entities", parents=[common], help="list entities on the server")
    mapper = sub.add_parser("map", parents=[common], help="bind a Tally company to an entity")
    mapper.add_argument("--company", required=True, metavar="GUID_OR_NAME")
    mapper.add_argument("--entity", required=True, type=int, metavar="ID")
    mapper.add_argument("--rebind", action="store_true", help="replace an existing binding on the entity")
    sync = sub.add_parser("sync", parents=[common], help="pull a company from Tally and upload it")
    sync.add_argument("--company", required=True, metavar="GUID_OR_NAME")
    sync.add_argument("--entity", type=int, metavar="ID", help="entity to bind on first upload")
    sync.add_argument("--from", dest="date_from", type=_parse_date, metavar="YYYY-MM-DD")
    sync.add_argument("--to", dest="date_to", type=_parse_date, metavar="YYYY-MM-DD")
    sub.add_parser("status", parents=[common], help="show exports waiting to upload")
    sub.add_parser("forget", parents=[common], help="delete the stored token")
    return parser


class _Context:
    def __init__(self, args: argparse.Namespace):
        self.cfg: Config = load_config(getattr(args, "config", None))
        self.log_path = logfile.setup(self.cfg.config_dir)
        log.info("command: %s", args.command)
        self.store: TokenStore = get_store(self.cfg.config_dir)
        self.token: Optional[str] = None
        self.out = _Out()

    def load_token(self) -> Optional[str]:
        self.token = self.store.load()
        self.out.token = self.token
        return self.token

    def api(self) -> ApiClient:
        validate_ingest_url(self.cfg.ingest_base_url)
        return ApiClient(self.cfg.ingest_base_url, self.token or "", self.cfg.api_timeout_s)


def _api_message(exc: ApiError) -> str:
    if isinstance(exc, AuthError):
        return REJECTED_TEXT if exc.status == 401 else "{} Generate a new connector token and pair again.".format(exc)
    return str(exc)


def _api_code(exc: ApiError) -> int:
    if isinstance(exc, AuthError):
        return EXIT_AUTH
    return EXIT_NETWORK if isinstance(exc, TransientApiError) else EXIT_ERROR


def _read_token_from_input() -> str:
    if sys.stdin is not None and sys.stdin.isatty():
        return getpass.getpass("Paste connector token: ").strip()
    return sys.stdin.readline().strip()


# --- commands ---------------------------------------------------------------------

def cmd_pair(ctx: _Context, args: argparse.Namespace) -> int:
    token = (args.token or _read_token_from_input()).strip()
    ctx.out.token = token
    if not token.startswith(TOKEN_PREFIX):
        ctx.out("That does not look like a connector token (it should start with {}).".format(TOKEN_PREFIX))
        return EXIT_ERROR
    if args.url:
        ctx.cfg.ingest_base_url = validate_ingest_url(args.url)
    ctx.token = token
    info = ctx.api().whoami()
    if args.url:
        save_config(ctx.cfg)
    ctx.store.save(token)
    ctx.out("Paired with {} (token {}, saved as {}).".format(
        info.get("organization_name", "?"), info.get("token_name", "?"), mask(token)))
    return EXIT_OK


def cmd_check(ctx: _Context, args: argparse.Namespace) -> int:
    out = ctx.out
    code = EXIT_OK
    result = preflight(ctx.cfg)
    if not result.reachable:
        out("Tally: not reachable on {}:{}.".format(ctx.cfg.tally_host, ctx.cfg.tally_port))
        out(result.fix_hint)
        code = EXIT_TALLY
    else:
        out("Tally: reachable on {}:{} ({}).".format(ctx.cfg.tally_host, ctx.cfg.tally_port, result.banner))
        if result.companies:
            for company in result.companies:
                out("  company: {} [{}]".format(company.name, company.guid or "no GUID"))
        else:
            out("  no company open. {}".format(result.fix_hint))
            code = EXIT_TALLY
    out("Debug log: {}".format(ctx.log_path or "not writable"))
    if not ctx.load_token():
        out("Server: " + NOT_PAIRED_TEXT)
        return code or EXIT_AUTH
    try:
        info = ctx.api().whoami()
        out("Server: reachable at {}; token valid for {}.".format(ctx.cfg.ingest_base_url, info.get("organization_name", "?")))
    except ConfigError as exc:
        out("Server: {}".format(exc))
        return code or EXIT_ERROR
    except ApiError as exc:
        out("Server: " + _api_message(exc))
        return code or _api_code(exc)
    return code


def cmd_companies(ctx: _Context, args: argparse.Namespace) -> int:
    try:
        companies = list_companies(ctx.cfg)
    except TallyError as exc:
        ctx.out(str(exc))
        return EXIT_TALLY
    if not companies:
        ctx.out("No company is open in Tally.")
        return EXIT_TALLY
    for company in companies:
        ctx.out("{}\t{}\tbooks from {}".format(company.guid or "-", company.name, company.books_from or "?"))
    return EXIT_OK


def cmd_entities(ctx: _Context, args: argparse.Namespace) -> int:
    if not ctx.load_token():
        ctx.out(NOT_PAIRED_TEXT)
        return EXIT_AUTH
    for row in ctx.api().entities():
        bound = row.get("tally_company_name")
        ctx.out("{}\t{}\t{}".format(row.get("id"), row.get("name"),
                                    "bound to {} [{}]".format(bound, row.get("tally_company_guid")) if bound else "not bound"))
    return EXIT_OK


def cmd_map(ctx: _Context, args: argparse.Namespace) -> int:
    if not ctx.load_token():
        ctx.out(NOT_PAIRED_TEXT)
        return EXIT_AUTH
    try:
        company = verify_company_loaded(ctx.cfg, args.company)
    except TallyError as exc:
        ctx.out(str(exc))
        return EXIT_TALLY
    if not company.guid:
        ctx.out("Tally did not report a GUID for {}.".format(company.name))
        return EXIT_TALLY
    row = ctx.api().bind_company(args.entity, company.guid, company.name, rebind=args.rebind)
    ctx.out("Entity {} ({}) is bound to Tally company {} [{}].".format(
        row.get("id"), row.get("name"), row.get("tally_company_name"), row.get("tally_company_guid")))
    return EXIT_OK


def cmd_sync(ctx: _Context, args: argparse.Namespace) -> int:
    token = ctx.load_token()
    if not token:
        ctx.out(NOT_PAIRED_TEXT)
        return EXIT_AUTH
    start, end = default_period()
    start = args.date_from or start
    end = args.date_to or end
    if start > end:
        ctx.out("--from must be on or before --to.")
        return EXIT_ERROR
    request = SyncRequest(company_guid=args.company, period_start=start, period_end=end, entity_id=args.entity)
    summary = run_sync(ctx.cfg, token, [request], ctx.out)
    return summary.exit_code


def cmd_status(ctx: _Context, args: argparse.Namespace) -> int:
    items = Spool(ctx.cfg.spool_dir).pending()
    if not items:
        ctx.out("Nothing waiting to upload.")
        return EXIT_OK
    ctx.out("{} export(s) waiting to upload:".format(len(items)))
    for item in items:
        ctx.out("  {} {} to {} (attempts: {}){}".format(
            item.metadata.get("company_name", "?"), item.metadata.get("period_start", "?"),
            item.metadata.get("period_end", "?"), item.attempts,
            "; last error: {}".format(item.last_error) if item.last_error else ""))
    return EXIT_OK


def cmd_forget(ctx: _Context, args: argparse.Namespace) -> int:
    ctx.store.clear()
    ctx.out("Stored token removed.")
    return EXIT_OK


COMMANDS = {
    "pair": cmd_pair, "check": cmd_check, "companies": cmd_companies, "entities": cmd_entities,
    "map": cmd_map, "sync": cmd_sync, "status": cmd_status, "forget": cmd_forget,
}


def main(argv: Optional[List[str]] = None) -> int:
    _harden_streams()
    parser = _build_parser()
    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help()
        return EXIT_OK
    ctx: Optional[_Context] = None
    try:
        ctx = _Context(args)
        return COMMANDS[args.command](ctx, args)
    except ConfigError as exc:
        print(_safe_text(str(exc)))
        return EXIT_ERROR
    except ApiError as exc:
        text = redact(_api_message(exc), ctx.token if ctx else None)
        log.error("%s (HTTP %s, %s)", text, exc.status, exc.code)
        print(_safe_text(text))
        return _api_code(exc)
    except TallyError as exc:
        text = redact(str(exc), ctx.token if ctx else None)
        log.error(text)
        print(_safe_text(text))
        return EXIT_TALLY
    except KeyboardInterrupt:
        log.warning("Interrupted.")
        print("Interrupted.")
        return EXIT_ERROR
    except Exception as exc:
        text = redact("Unexpected error: {}: {}".format(type(exc).__name__, exc), ctx.token if ctx else None)
        log.exception(text)
        print(_safe_text(text))
        return EXIT_ERROR
