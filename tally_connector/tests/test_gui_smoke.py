import os
import sys

import pytest

tk = pytest.importorskip("tkinter", reason="tkinter is not installed")

from tally_connector.auth import get_store  # noqa: E402
from tally_connector.viewmodel import ConnectorVM  # noqa: E402

if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
    pytest.skip("no display available", allow_module_level=True)


@pytest.fixture
def root():
    try:
        window = tk.Tk()
    except tk.TclError as exc:  # no display / Tk cannot start
        pytest.skip("Tk cannot open a display: {}".format(exc))
    window.withdraw()
    yield window
    try:
        window.destroy()
    except tk.TclError:
        pass


def _vm(fake_tally, fake_api, make_cfg):
    cfg = make_cfg(fake_tally.port, ingest_base_url=fake_api.url)
    return ConnectorVM(cfg, get_store(cfg.config_dir))


def test_window_builds_and_destroys(root, fake_tally, fake_api, make_cfg):
    from tally_connector.gui import ConnectorApp

    app = ConnectorApp(root, _vm(fake_tally, fake_api, make_cfg), warn=lambda *a: None)
    root.update()
    app._tick()  # the first render normally comes from the 100 ms after() poll; drive it explicitly
    assert str(app.token_entry.cget("show")) == "*"
    assert str(app.log_text.cget("state")) == "disabled"
    assert str(app.sync_button.cget("state")) == "disabled"
    assert app.fy_combo.get() == "FY {}-{:02d}".format(*_expected_fy())
    root.destroy()


def _expected_fy():
    from tally_connector.sync import default_period

    start = default_period()[0].year
    return start, (start + 1) % 100


def test_repair_prompt_shown_once_and_token_entry_cleared(root, fake_tally, fake_api, make_cfg):
    from tally_connector.gui import ConnectorApp

    warned = []
    vm = _vm(fake_tally, fake_api, make_cfg)
    app = ConnectorApp(root, vm, warn=lambda *a: warned.append(a))
    app.token_var.set("tcn_" + "z" * 43)
    app._pair_requested = True
    vm._auth_failed()
    app._tick()
    app._tick()
    assert len(warned) == 1
    assert app.token_var.get() == ""


def test_log_lines_reach_the_text_widget(root, fake_tally, fake_api, make_cfg):
    from tally_connector.gui import ConnectorApp

    vm = _vm(fake_tally, fake_api, make_cfg)
    app = ConnectorApp(root, vm, warn=lambda *a: None)
    vm._log("hello " + "tcn_" + "k" * 40)
    app._tick()
    shown = app.log_text.get("1.0", "end")
    assert "hello" in shown and "k" * 40 not in shown
    assert str(app.log_text.cget("state")) == "disabled"


def test_bad_config_shows_a_dialog_not_just_stdout(monkeypatch):
    from tally_connector import gui
    from tally_connector.config import ConfigError

    def broken():
        raise ConfigError("Cannot read config file x: JSONDecodeError")

    shown = []
    monkeypatch.setattr(gui, "load_config", broken)
    monkeypatch.setattr(gui.messagebox, "showerror", lambda *a, **k: shown.append(a))
    try:
        assert gui.build_app() == 1
    except tk.TclError as exc:
        pytest.skip("Tk cannot open a display: {}".format(exc))
    assert shown and "JSONDecodeError" in shown[0][1]
