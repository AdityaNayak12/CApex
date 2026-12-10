import datetime as dt
import logging

import pytest

from tally_connector import __version__, logfile
from tally_connector.tally import TallyError, pull_ledger_vouchers

TOKEN = "tcn_" + "A" * 40


@pytest.fixture
def log_dir(tmp_path):
    yield tmp_path
    for handler in [h for h in logfile.log.handlers if getattr(h, "_connector_log", False)]:
        logfile.log.removeHandler(handler)
        handler.close()


def _read(path):
    for handler in logfile.log.handlers:
        handler.flush()
    with open(path, encoding="utf-8") as handle:
        return handle.read()


def test_setup_writes_file_once_and_redacts_tokens(log_dir):
    path = logfile.setup(str(log_dir))
    assert logfile.setup(str(log_dir)) == path  # a second call must not add a second handler
    logging.getLogger("tally_connector.cli").info("pair with %s", TOKEN)
    try:
        raise ValueError("bad " + TOKEN)
    except ValueError:
        logging.getLogger("tally_connector.gui").exception("worker thread failed")
    text = _read(path)
    assert text.count("connector {} started".format(__version__)) == 1
    assert "worker thread failed" in text and "Traceback" in text and "ValueError" in text
    assert TOKEN not in text and "tcn_****AAAA" in text


def test_setup_unwritable_folder_returns_none(log_dir):
    blocker = log_dir / "file"
    blocker.write_text("x")
    assert logfile.setup(str(blocker / "sub")) is None


def test_failed_pull_logs_real_cause_and_elapsed(log_dir, make_cfg, free_port, tmp_path):
    path = logfile.setup(str(log_dir))
    with pytest.raises(TallyError):
        pull_ledger_vouchers(make_cfg(free_port), "Co", dt.date(2025, 4, 1), dt.date(2025, 4, 30),
                             str(tmp_path / "x.xml"))
    text = _read(path)
    assert "Tally export failed after" in text and "0 bytes received" in text
    assert "ConnectionRefusedError" in text
