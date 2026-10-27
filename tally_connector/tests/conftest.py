import os
import socket
import sys

import pytest

# Make `import tally_connector` work however pytest is launched.
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

from tally_connector.config import Config  # noqa: E402
from tally_connector.tests.fake_api import FakeApi  # noqa: E402
from tally_connector.tests.fake_tally import FakeTallyServer  # noqa: E402


def _free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture
def free_port():
    return _free_port()


@pytest.fixture
def fake_tally():
    server = FakeTallyServer()
    yield server
    server.stop()


@pytest.fixture
def fake_api():
    server = FakeApi()
    yield server
    server.stop()


@pytest.fixture
def make_cfg(tmp_path):
    def build(port, **overrides):
        values = dict(ingest_base_url="https://example.test", tally_port=port,
                      tally_timeout_s=30.0, config_dir=str(tmp_path / "cfg"))
        values.update(overrides)
        return Config(**values)
    return build
