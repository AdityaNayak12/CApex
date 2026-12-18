import datetime as dt
import io
import json

import pytest

from tally_connector import cli
from tally_connector.auth import get_store
from tally_connector.spool import Spool
from tally_connector.sync import default_period
from tally_connector.tests import fake_tally as ft

GUID_A = "a64a1111-2222-3333-4444-555566667777"
FIX = "F1 (Help) > Settings > Connectivity"


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for name in ("TALLY_CONNECTOR_INGEST_URL", "TALLY_HOST", "TALLY_PORT", "TALLY_CONNECTOR_HOME",
                 "TALLY_CONNECTOR_TALLY_TIMEOUT", "TALLY_CONNECTOR_API_TIMEOUT"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def world(tmp_path, fake_tally, fake_api, capsys):
    fake_tally.ledger_reply = ft.voucher_xml(2)
    config_path = tmp_path / "cfg" / "config.json"
    config_path.parent.mkdir()
    config_path.write_text(json.dumps({"ingest_base_url": fake_api.url, "tally_port": fake_tally.port,
                                       "max_retries": 0}))

    class World:
        tally, api = fake_tally, fake_api
        path = str(config_path)
        # Same store the CLI uses: DPAPI on Windows, a 0600 file elsewhere.
        store = get_store(str(tmp_path / "cfg"))
        spool = Spool(str(tmp_path / "cfg" / "spool"))

        def run(self, *argv):
            code = cli.main(["--config", self.path] + list(argv))
            out = capsys.readouterr()
            self.last = out.out + out.err
            return code

    return World()


def test_no_args_prints_help_exit_0(capsys):
    assert cli.main([]) == 0
    out = capsys.readouterr().out
    assert "pair" in out and "sync" in out and "--config" in out


def test_pair_good_token_saves_and_never_prints_it(world):
    code = world.run("pair", "--token", world.api.token)
    assert code == 0
    assert "Test Firm" in world.last and world.api.token not in world.last
    assert world.store.load() == world.api.token


def test_pair_with_url_persists_config(world):
    cfg_file = world.path
    with open(cfg_file, "w") as handle:
        json.dump({"tally_port": world.tally.port}, handle)
    assert world.run("pair", "--token", world.api.token, "--url", world.api.url) == 0
    assert json.load(open(cfg_file))["ingest_base_url"] == world.api.url


def test_pair_bad_token_exit_3_with_exact_message(world):
    bad = "tcn_" + "b" * 43
    assert world.run("pair", "--token", bad) == 3
    assert ("Token rejected by server. Generate a new connector token in the webapp and pair again."
            in world.last)
    assert bad not in world.last
    assert world.store.load() is None


def test_pair_reads_token_from_stdin_when_not_a_tty(world, monkeypatch):
    monkeypatch.setattr("sys.stdin", io.StringIO(world.api.token + "\n"))
    assert world.run("pair") == 0
    assert world.store.load() == world.api.token and world.api.token not in world.last


def test_pair_prompts_with_getpass_on_a_tty(world, monkeypatch):
    class Tty(io.StringIO):
        def isatty(self):
            return True

    monkeypatch.setattr("sys.stdin", Tty())
    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt: world.api.token)
    assert world.run("pair") == 0
    assert world.store.load() == world.api.token


def test_pair_rejects_non_token_input_without_echo(world):
    assert world.run("pair", "--token", "hunter2-not-a-token") == 1
    assert "hunter2" not in world.last and world.store.load() is None


def test_check_tally_down_exit_2_with_fix(world, free_port):
    with open(world.path, "w") as handle:
        json.dump({"ingest_base_url": world.api.url, "tally_port": free_port}, handle)
    world.store.save(world.api.token)
    assert world.run("check") == 2
    assert FIX in world.last and "not reachable" in world.last
    assert world.api.token not in world.last


def test_check_all_good(world):
    world.store.save(world.api.token)
    assert world.run("check") == 0
    assert "TallyPrime Server is Running" in world.last and "ABC & Sons Pvt Ltd" in world.last
    assert "Test Firm" in world.last and world.api.token not in world.last


def test_check_unpaired_exit_3(world):
    assert world.run("check") == 3
    assert "Not paired" in world.last


def test_check_rejected_token_exit_3(world):
    world.store.save("tcn_" + "c" * 43)
    assert world.run("check") == 3
    assert "Token rejected" in world.last and "ccccc" not in world.last


def test_check_server_down_exit_4(world, free_port):
    with open(world.path, "w") as handle:
        json.dump({"ingest_base_url": "http://127.0.0.1:{}".format(free_port), "tally_port": world.tally.port,
                   "max_retries": 0}, handle)
    world.store.save(world.api.token)
    assert world.run("check") == 4


def test_companies_lists_guid_and_name(world):
    assert world.run("companies") == 0
    assert GUID_A in world.last and "Zed Traders" in world.last


def test_companies_tally_down_exit_2(world, free_port):
    with open(world.path, "w") as handle:
        json.dump({"ingest_base_url": world.api.url, "tally_port": free_port}, handle)
    assert world.run("companies") == 2 and FIX in world.last


def test_entities_and_map(world):
    world.store.save(world.api.token)
    assert world.run("entities") == 0
    assert "Synthetic Traders" in world.last and "not bound" in world.last
    assert world.run("map", "--company", GUID_A, "--entity", "1") == 0
    assert world.api.requests[-1]["json"] == {"company_guid": GUID_A, "company_name": "ABC & Sons Pvt Ltd"}
    assert world.run("entities") == 0
    assert "bound to ABC & Sons Pvt Ltd" in world.last


def test_map_by_name_and_company_not_open(world):
    world.store.save(world.api.token)
    assert world.run("map", "--company", "Zed Traders", "--entity", "1") == 0
    assert world.api.requests[-1]["json"]["company_guid"] == "b77b0000-aaaa-bbbb-cccc-ddddeeeeffff"
    assert world.run("map", "--company", "Nope", "--entity", "1") == 2
    assert "not open in Tally" in world.last


def test_map_conflict_is_exit_1_with_server_message(world):
    world.store.save(world.api.token)
    assert world.run("map", "--company", GUID_A, "--entity", "1") == 0
    assert world.run("map", "--company", "Zed Traders", "--entity", "1") == 1
    assert "another company" in world.last
    assert world.run("map", "--company", "Zed Traders", "--entity", "1", "--rebind") == 0


def test_map_unknown_entity_exit_1(world):
    world.store.save(world.api.token)
    assert world.run("map", "--company", GUID_A, "--entity", "99") == 1


def test_sync_uploads_with_default_period(world):
    world.store.save(world.api.token)
    assert world.run("sync", "--company", GUID_A, "--entity", "1") == 0
    assert "uploaded" in world.last and world.api.token not in world.last
    start, end = default_period()
    meta = next(iter(world.api.batches.values()))["metadata"]
    assert (meta["period_start"], meta["period_end"], meta["entity_id"]) == (start.isoformat(), end.isoformat(), 1)


def test_sync_explicit_dates_and_replay(world):
    world.store.save(world.api.token)
    args = ["sync", "--company", GUID_A, "--from", "2025-04-01", "--to", "2026-03-31"]
    assert world.run(*args) == 0
    meta = next(iter(world.api.batches.values()))["metadata"]
    assert (meta["period_start"], meta["period_end"]) == ("2025-04-01", "2026-03-31")
    assert any("1-Apr-2025" in b and "31-Mar-2026" in b for b in world.tally.bodies)
    assert world.run(*args) == 0 and "replay" in world.last


def test_sync_refuses_part_of_a_year(world):
    world.store.save(world.api.token)
    assert world.run("sync", "--company", GUID_A, "--from", "2025-04-01", "--to", "2025-06-30") == 1
    assert "whole financial year" in world.last and world.api.uploads() == []


def test_sync_validation_and_unpaired(world):
    assert world.run("sync", "--company", GUID_A) == 3
    world.store.save(world.api.token)
    assert world.run("sync", "--company", GUID_A, "--from", "2026-01-01", "--to", "2025-01-01") == 1
    with pytest.raises(SystemExit) as info:
        world.run("sync", "--company", GUID_A, "--from", "01/02/2025")
    assert info.value.code == 2


def test_sync_empty_exit_5_and_tally_down_exit_2(world, free_port):
    world.store.save(world.api.token)
    world.tally.ledger_reply = ft.voucher_xml(0)
    assert world.run("sync", "--company", GUID_A) == 5
    with open(world.path, "w") as handle:
        json.dump({"ingest_base_url": world.api.url, "tally_port": free_port}, handle)
    assert world.run("sync", "--company", GUID_A) == 2


def test_sync_network_drop_then_status_then_next_sync_drains(world):
    world.store.save(world.api.token)
    world.api.script.append(("drop_before",))
    assert world.run("sync", "--company", GUID_A) == 4
    assert world.run("status") == 0
    assert "2 export(s) waiting" in world.last and "ABC & Sons Pvt Ltd" in world.last
    assert world.run("sync", "--company", GUID_A) == 0
    assert len(world.api.batches) == 2
    assert world.run("status") == 0 and "Nothing waiting" in world.last


def test_forget_clears_token(world):
    world.store.save(world.api.token)
    assert world.run("forget") == 0
    assert world.store.load() is None and world.api.token not in world.last


def test_output_never_contains_token_across_commands(world):
    commands = [["pair", "--token", world.api.token], ["check"], ["companies"], ["entities"],
                ["map", "--company", GUID_A, "--entity", "1"], ["sync", "--company", GUID_A], ["status"], ["forget"]]
    for argv in commands:
        world.run(*argv)
        assert world.api.token not in world.last, argv


def test_unexpected_exception_is_redacted_exit_1(world, monkeypatch):
    world.store.save(world.api.token)
    secret = world.api.token

    def boom(ctx, args):
        raise RuntimeError("blew up with " + secret)

    monkeypatch.setitem(cli.COMMANDS, "status", boom)
    assert world.run("status") == 1
    assert secret not in world.last and "RuntimeError" in world.last


# --- final review: I3 output encoding, M1 not-paired text ---

RUPEE_NAME = "\u20b9 \u091f\u0948\u0932\u0940 Traders"


def _cp1252_stdout():
    """Windows redirected stdout: cp1252 with strict errors."""
    return io.TextIOWrapper(io.BytesIO(), encoding="cp1252", errors="strict")


class _NoReconfigure:
    """A stream that cannot be reconfigured and encodes strictly, to exercise the per-write fallback."""

    encoding = "cp1252"

    def __init__(self):
        self.buffer = io.BytesIO()

    def write(self, text):
        self.buffer.write(text.encode(self.encoding))  # strict: raises on unencodable text
        return len(text)

    def flush(self):
        pass


def test_companies_with_non_ascii_name_survive_cp1252_stdout(world, monkeypatch):
    company = ft.COMPANY_A.replace("ABC &amp; Sons Pvt Ltd", RUPEE_NAME)
    world.tally.companies = ft.COMPANY_REPLY_TEMPLATE.format(companies=company).encode("utf-8")
    stream = _cp1252_stdout()
    monkeypatch.setattr(cli.sys, "stdout", stream)
    assert cli.main(["--config", world.path, "companies"]) == 0  # exit code unaffected
    stream.flush()
    text = stream.buffer.getvalue().decode("cp1252")
    assert "Traders" in text and "?" in text


def test_out_falls_back_when_stream_cannot_be_reconfigured(monkeypatch):
    stream = _NoReconfigure()
    monkeypatch.setattr(cli.sys, "stdout", stream)
    cli._Out()("Company " + RUPEE_NAME)  # must not raise
    assert b"Traders" in stream.buffer.getvalue()


def test_main_error_path_survives_cp1252(world, monkeypatch):
    stream = _NoReconfigure()
    monkeypatch.setattr(cli.sys, "stdout", stream)
    monkeypatch.setattr(cli, "COMMANDS", dict(cli.COMMANDS, forget=lambda ctx, args: (_ for _ in ()).throw(
        cli.TallyError("bad " + RUPEE_NAME))))
    assert cli.main(["--config", world.path, "forget"]) == 2
    assert b"bad" in stream.buffer.getvalue()


def test_harden_streams_tolerates_missing_stream(monkeypatch):
    monkeypatch.setattr(cli.sys, "stdout", None)
    monkeypatch.setattr(cli.sys, "stderr", None)
    cli._harden_streams()  # no exception
    assert cli._safe_text("x") == "x"


def test_not_paired_text_is_exe_friendly(world):
    assert world.run("sync", "--company", "x") == 3
    assert "TallyConnectorCli.exe pair" in world.last and "python -m" not in world.last
