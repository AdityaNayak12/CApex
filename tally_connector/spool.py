"""On-disk queue of exports waiting for upload. Files are the source of truth."""

from __future__ import annotations

import json
import os
import re
import shutil
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from .auth import redact

_KEY = re.compile(r"^[0-9a-f]{64}$")
_BOOKKEEPING = ("attempts", "last_error")


@dataclass
class SpoolItem:
    key: str
    gz_path: str
    meta_path: str
    metadata: Dict[str, Any]
    attempts: int = 0
    last_error: Optional[str] = None


class Spool:
    def __init__(self, directory: str):
        self.dir = directory

    def _paths(self, key: str):
        if not _KEY.match(key or ""):
            raise ValueError("Spool key must be a lowercase sha256 hex string.")
        return (os.path.join(self.dir, key + ".xml.gz"), os.path.join(self.dir, key + ".json"))

    def add(self, gz_src_path: str, metadata: Dict[str, Any], key: Optional[str] = None) -> SpoolItem:
        """Queue a gzip export under `key` (default: its idempotency key). Adding the same key twice is a no-op."""
        key = key or str(metadata.get("idempotency_key", ""))
        gz_dest, meta_dest = self._paths(key)
        os.makedirs(self.dir, exist_ok=True)
        existing = self._load(meta_dest)
        if existing is not None:
            return existing
        tmp_gz = gz_dest + ".tmp"
        with open(gz_src_path, "rb") as src, open(tmp_gz, "wb") as dst:
            shutil.copyfileobj(src, dst, 1024 * 1024)
            dst.flush()
            os.fsync(dst.fileno())
        os.replace(tmp_gz, gz_dest)
        self._write_meta(meta_dest, dict(metadata))  # metadata last: its presence marks the item as complete
        return SpoolItem(key=key, gz_path=gz_dest, meta_path=meta_dest, metadata=dict(metadata))

    def pending(self) -> List[SpoolItem]:
        try:
            names = [n for n in os.listdir(self.dir) if n.endswith(".json")]
        except FileNotFoundError:
            return []
        found = []
        for name in names:
            path = os.path.join(self.dir, name)
            item = self._load(path)
            if item is None:
                continue
            try:
                found.append((os.path.getmtime(path), name, item))
            except OSError:
                continue
        found.sort(key=lambda entry: (entry[0], entry[1]))
        return [entry[2] for entry in found]

    def mark_done(self, item: SpoolItem) -> None:
        for path in (item.meta_path, item.gz_path):  # metadata first: a half-deleted item must not look pending
            try:
                os.remove(path)
            except FileNotFoundError:
                pass

    def mark_failed(self, item: SpoolItem, error: str) -> None:
        item.attempts += 1
        item.last_error = redact(str(error))[:500]
        data = dict(item.metadata)
        data["attempts"] = item.attempts
        data["last_error"] = item.last_error
        queued_at = os.path.getmtime(item.meta_path)
        self._write_meta(item.meta_path, data)
        os.utime(item.meta_path, (queued_at, queued_at))  # keep its place: parts of an upload go up in order

    # --- internals ---

    def _write_meta(self, path: str, data: Dict[str, Any]) -> None:
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)

    def _load(self, meta_path: str) -> Optional[SpoolItem]:
        try:
            with open(meta_path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError):
            return None
        if not isinstance(data, dict):
            return None
        key = os.path.basename(meta_path)[:-len(".json")]  # the idempotency key, or upload + part for 0.3 parts
        if not _KEY.match(key) or not _KEY.match(str(data.get("idempotency_key", ""))):
            return None
        gz_path = os.path.join(self.dir, key + ".xml.gz")
        if not os.path.isfile(gz_path):
            return None
        attempts = data.get("attempts", 0)
        metadata = {k: v for k, v in data.items() if k not in _BOOKKEEPING}
        return SpoolItem(key=key, gz_path=gz_path, meta_path=meta_path, metadata=metadata,
                         attempts=attempts if isinstance(attempts, int) else 0,
                         last_error=data.get("last_error"))
