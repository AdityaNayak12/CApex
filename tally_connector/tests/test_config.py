import json
import os
import sys

import pytest

from tally_connector.config import (Config, ConfigError, default_config_dir, load_config, save_config,
                                    validate_ingest_url)


def write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as handle:
        json.dump(data, handle)


def test_defaults_without_file_or_env(tmp_path):
    cfg = load_config(env={"TALLY_CONNECTOR_HOME": str(tmp_path)})
    assert cfg.ingest_base_url == ""
    assert (cfg.tally_host, cfg.tally_port) == ("127.0.0.1", 9000)
    assert (cfg.tally_timeout_s, cfg.api_timeout_s, cfg.max_retries) == (1800.0, 60.0, 6)
    assert cfg.config_dir == str(tmp_path)
    assert cfg.spool_dir == os.path.join(str(tmp_path), "spool")


def test_file_overrides_defaults(tmp_path):
    write(str(tmp_path / "config.json"), {"ingest_base_url": "https://a.test", "tally_port": 9100,
                                           "api_timeout_s": 5})
    cfg = load_config(env={"TALLY_CONNECTOR_HOME": str(tmp_path)})
    assert cfg.ingest_base_url == "https://a.test"
    assert cfg.tally_port == 9100
    assert cfg.api_timeout_s == 5.0
    assert cfg.tally_host == "127.0.0.1"


def test_saved_legacy_300s_timeout_becomes_the_new_default(tmp_path):
    write(str(tmp_path / "config.json"), {"ingest_base_url": "https://a.test", "tally_timeout_s": 300.0})
    assert load_config(env={"TALLY_CONNECTOR_HOME": str(tmp_path)}).tally_timeout_s == 1800.0
    write(str(tmp_path / "config.json"), {"ingest_base_url": "https://a.test", "tally_timeout_s": 900})
    assert load_config(env={"TALLY_CONNECTOR_HOME": str(tmp_path)}).tally_timeout_s == 900.0


def test_env_overrides_file(tmp_path):
    write(str(tmp_path / "config.json"), {"ingest_base_url": "https://file.test", "tally_port": 9100,
                                           "tally_host": "10.0.0.5"})
    env = {"TALLY_CONNECTOR_HOME": str(tmp_path), "TALLY_CONNECTOR_INGEST_URL": "https://env.test",
           "TALLY_PORT": "9200", "TALLY_HOST": "localhost",
           "TALLY_CONNECTOR_TALLY_TIMEOUT": "12.5", "TALLY_CONNECTOR_API_TIMEOUT": "7"}
    cfg = load_config(env=env)
    assert cfg.ingest_base_url == "https://env.test"
    assert cfg.tally_port == 9200
    assert cfg.tally_host == "localhost"
    assert cfg.tally_timeout_s == 12.5
    assert cfg.api_timeout_s == 7.0


def test_explicit_path_sets_config_dir(tmp_path):
    path = str(tmp_path / "sub" / "config.json")
    write(path, {"ingest_base_url": "https://p.test"})
    cfg = load_config(path, env={})
    assert cfg.config_dir == str(tmp_path / "sub")
    assert cfg.ingest_base_url == "https://p.test"


def test_bad_port_and_bad_json_raise(tmp_path):
    with pytest.raises(ConfigError):
        load_config(env={"TALLY_CONNECTOR_HOME": str(tmp_path), "TALLY_PORT": "abc"})
    (tmp_path / "config.json").write_text("{nope")
    with pytest.raises(ConfigError):
        load_config(env={"TALLY_CONNECTOR_HOME": str(tmp_path)})


def test_save_then_load_round_trip(tmp_path):
    cfg = Config(ingest_base_url="https://r.test", tally_port=9300, config_dir=str(tmp_path / "d"))
    save_config(cfg)
    again = load_config(env={"TALLY_CONNECTOR_HOME": str(tmp_path / "d")})
    assert again == cfg


def test_default_config_dir_platform_and_override():
    assert default_config_dir({"TALLY_CONNECTOR_HOME": "/x/y"}) == "/x/y"
    if sys.platform == "win32":
        assert default_config_dir({"APPDATA": "C:\\Users\\a\\AppData\\Roaming"}).endswith("TallyConnector")
    else:
        assert default_config_dir({}).endswith(os.path.join(".config", "tally_connector"))


@pytest.mark.parametrize("url", ["https://ledger.example.com", "https://ledger.example.com/",
                                 "http://localhost:8000", "http://127.0.0.1:8000", "http://[::1]:8000"])
def test_accepted_urls(url):
    assert validate_ingest_url(url, {}) == url.rstrip("/")


@pytest.mark.parametrize("url", ["http://ledger.example.com", "http://10.1.2.3:8000", "ftp://x.test",
                                 "", "not a url", "https://"])
def test_rejected_urls(url):
    with pytest.raises(ConfigError):
        validate_ingest_url(url, {})


def test_insecure_env_allows_remote_http():
    assert validate_ingest_url("http://ledger.example.com", {"TALLY_CONNECTOR_ALLOW_INSECURE": "1"})
    with pytest.raises(ConfigError):
        validate_ingest_url("http://ledger.example.com", {"TALLY_CONNECTOR_ALLOW_INSECURE": "0"})
