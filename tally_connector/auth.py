"""Connector token storage. The token is never part of any repr() or log line."""

from __future__ import annotations

import logging
import os
import re
import sys
from typing import Optional

log = logging.getLogger("tally_connector.auth")

TOKEN_PREFIX = "tcn_"
CRYPTPROTECT_UI_FORBIDDEN = 0x1
_TOKEN_PATTERN = re.compile(r"tcn_[A-Za-z0-9_\-]{20,}")
_warned_plaintext = False


def mask(token: str) -> str:
    """tcn_****<last4>; safe to log."""
    return "{}****{}".format(TOKEN_PREFIX, (token or "")[-4:])


def redact(text: str, token: Optional[str] = None) -> str:
    """Replace the given token (and anything shaped like a connector token) in text."""
    if token:
        text = text.replace(token, mask(token))
    return _TOKEN_PATTERN.sub(lambda m: mask(m.group(0)), text)


class TokenStore:
    """Persists the one connector token for this machine."""

    def __init__(self, path: str):
        self.path = path

    def save(self, token: str) -> None:
        raise NotImplementedError

    def load(self) -> Optional[str]:
        raise NotImplementedError

    def clear(self) -> None:
        try:
            os.remove(self.path)
        except FileNotFoundError:
            pass

    def __repr__(self) -> str:
        return "{}(path={!r})".format(type(self).__name__, self.path)


def _ensure_parent(path: str) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)


class FileStore(TokenStore):
    """Plaintext file with 0600 permissions. Fallback for non-Windows machines."""

    def save(self, token: str) -> None:
        global _warned_plaintext
        _ensure_parent(self.path)
        tmp = self.path + ".tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(token)
            os.replace(tmp, self.path)
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)
        if not _warned_plaintext:
            _warned_plaintext = True
            log.warning("Connector token stored in a plaintext file (%s); this platform has no DPAPI.", self.path)

    def load(self) -> Optional[str]:
        try:
            with open(self.path, "r", encoding="utf-8") as handle:
                return handle.read().strip() or None
        except FileNotFoundError:
            return None


class DpapiStore(TokenStore):
    """Windows DPAPI (current-user scope) via crypt32; the blob is useless on another account."""

    def save(self, token: str) -> None:
        blob = _dpapi_call(token.encode("utf-8"), protect=True)
        _ensure_parent(self.path)
        tmp = self.path + ".tmp"
        with open(tmp, "wb") as handle:
            handle.write(blob)
        os.replace(tmp, self.path)

    def load(self) -> Optional[str]:
        try:
            with open(self.path, "rb") as handle:
                blob = handle.read()
        except FileNotFoundError:
            return None
        if not blob:
            return None
        try:
            return _dpapi_call(blob, protect=False).decode("utf-8") or None
        except OSError:
            log.warning("Stored connector token could not be decrypted; pair the connector again.")
            return None


def _dpapi_call(data: bytes, protect: bool) -> bytes:
    import ctypes
    from ctypes import wintypes

    class DATA_BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    crypt32 = ctypes.windll.crypt32  # type: ignore[attr-defined]
    kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    function = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    function.argtypes = [
        ctypes.POINTER(DATA_BLOB), ctypes.c_void_p, ctypes.POINTER(DATA_BLOB),
        ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(DATA_BLOB)]
    function.restype = wintypes.BOOL

    buffer = ctypes.create_string_buffer(data, len(data))
    blob_in = DATA_BLOB(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char)))
    blob_out = DATA_BLOB()
    if not function(ctypes.byref(blob_in), None, None, None, None,
                    CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(blob_out)):
        raise ctypes.WinError()  # type: ignore[attr-defined]
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(ctypes.cast(blob_out.pbData, ctypes.c_void_p))


def get_store(config_dir: str) -> TokenStore:
    if sys.platform == "win32":
        return DpapiStore(os.path.join(config_dir, "token.bin"))
    return FileStore(os.path.join(config_dir, "token.txt"))
