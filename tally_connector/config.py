"""Connector configuration: defaults, config.json, environment overrides."""

from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass, field
from typing import Mapping
from urllib.parse import urlsplit

CONFIG_FILE_NAME = "config.json"
ENV_HOME = "TALLY_CONNECTOR_HOME"
ENV_INGEST_URL = "TALLY_CONNECTOR_INGEST_URL"
ENV_TALLY_HOST = "TALLY_HOST"
ENV_TALLY_PORT = "TALLY_PORT"
ENV_TALLY_TIMEOUT = "TALLY_CONNECTOR_TALLY_TIMEOUT"
ENV_API_TIMEOUT = "TALLY_CONNECTOR_API_TIMEOUT"
LEGACY_TALLY_TIMEOUT_S = 300.0
ENV_ALLOW_INSECURE = "TALLY_CONNECTOR_ALLOW_INSECURE"
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


class ConfigError(Exception):
    pass


def default_config_dir(env: Mapping[str, str] = os.environ) -> str:
    override = env.get(ENV_HOME)
    if override:
        return override
    if sys.platform == "win32":
        appdata = env.get("APPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Roaming")
        return os.path.join(appdata, "TallyConnector")
    return os.path.join(os.path.expanduser("~"), ".config", "tally_connector")


@dataclass
class Config:
    ingest_base_url: str
    tally_host: str = "127.0.0.1"
    tally_port: int = 9000
    tally_timeout_s: float = 1800.0  # large companies take more than 300 s to export a year of vouchers
    api_timeout_s: float = 60.0
    max_retries: int = 6
    config_dir: str = field(default_factory=default_config_dir)

    @property
    def spool_dir(self) -> str:
        return os.path.join(self.config_dir, "spool")

    @property
    def config_path(self) -> str:
        return os.path.join(self.config_dir, CONFIG_FILE_NAME)


_PERSISTED = ("ingest_base_url", "tally_host", "tally_port", "tally_timeout_s", "api_timeout_s", "max_retries")


def _coerce(name: str, value: object, kind: type, source: str) -> object:
    try:
        return kind(value)  # type: ignore[call-arg]
    except (TypeError, ValueError):
        raise ConfigError("{} must be a {} (from {}), got {!r}.".format(name, kind.__name__, source, value)) from None


def load_config(path: str | None = None, env: Mapping[str, str] = os.environ) -> Config:
    """Defaults, then config.json, then environment variables (highest precedence)."""
    config_dir = os.path.dirname(os.path.abspath(path)) if path else default_config_dir(env)
    file_path = path or os.path.join(config_dir, CONFIG_FILE_NAME)
    cfg = Config(ingest_base_url="", config_dir=config_dir)

    if os.path.isfile(file_path):
        try:
            with open(file_path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError) as exc:
            raise ConfigError("Cannot read config file {}: {}".format(file_path, type(exc).__name__)) from None
        if not isinstance(data, dict):
            raise ConfigError("Config file {} must contain a JSON object.".format(file_path))
        kinds = {"ingest_base_url": str, "tally_host": str, "tally_port": int,
                 "tally_timeout_s": float, "api_timeout_s": float, "max_retries": int}
        for name, kind in kinds.items():
            if name in data and data[name] is not None:
                setattr(cfg, name, _coerce(name, data[name], kind, "config file"))
        # Every save wrote the old 300 s default to config.json, and no screen sets it, so 300 means "default".
        if cfg.tally_timeout_s == LEGACY_TALLY_TIMEOUT_S:
            cfg.tally_timeout_s = Config.tally_timeout_s

    if env.get(ENV_INGEST_URL):
        cfg.ingest_base_url = env[ENV_INGEST_URL].strip()
    if env.get(ENV_TALLY_HOST):
        cfg.tally_host = env[ENV_TALLY_HOST].strip()
    if env.get(ENV_TALLY_PORT):
        cfg.tally_port = _coerce(ENV_TALLY_PORT, env[ENV_TALLY_PORT], int, "environment")  # type: ignore[assignment]
    if env.get(ENV_TALLY_TIMEOUT):
        cfg.tally_timeout_s = _coerce(ENV_TALLY_TIMEOUT, env[ENV_TALLY_TIMEOUT], float, "environment")  # type: ignore[assignment]
    if env.get(ENV_API_TIMEOUT):
        cfg.api_timeout_s = _coerce(ENV_API_TIMEOUT, env[ENV_API_TIMEOUT], float, "environment")  # type: ignore[assignment]
    cfg.ingest_base_url = cfg.ingest_base_url.strip()
    return cfg


def save_config(cfg: Config) -> str:
    """Write the persisted fields to <config_dir>/config.json. Returns the path."""
    os.makedirs(cfg.config_dir, exist_ok=True)
    data = {name: getattr(cfg, name) for name in _PERSISTED}
    target = cfg.config_path
    tmp = target + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2)
    os.replace(tmp, target)
    return target


def validate_ingest_url(url: str, env: Mapping[str, str] = os.environ) -> str:
    """Return the normalized URL or raise ConfigError. Remote HTTP needs the insecure opt-in."""
    text = (url or "").strip()
    if not text:
        raise ConfigError("Ingest URL is not set. Set {} or run the pairing step.".format(ENV_INGEST_URL))
    try:
        parsed = urlsplit(text)
        hostname = (parsed.hostname or "").lower()
        parsed.port  # noqa: B018 - raises ValueError on a bad port
    except ValueError:
        raise ConfigError("Ingest URL is not a valid URL.") from None
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https") or not hostname:
        raise ConfigError("Ingest URL must be an http(s) URL with a host.")
    if scheme == "http" and hostname not in LOCAL_HOSTS and env.get(ENV_ALLOW_INSECURE) != "1":
        raise ConfigError(
            "Ingest URL must use HTTPS (plain HTTP is only allowed for localhost). "
            "Set {}=1 to override on a trusted network.".format(ENV_ALLOW_INSECURE))
    return text.rstrip("/")
