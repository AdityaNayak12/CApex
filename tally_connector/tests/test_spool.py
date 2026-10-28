import hashlib
import json
import os
import time

import pytest

from tally_connector.spool import Spool


def _make(tmp_path, name, payload=b"gz-bytes"):
    src = tmp_path / (name + ".gz")
    src.write_bytes(payload)
    key = hashlib.sha256(name.encode()).hexdigest()
    return str(src), {"company_guid": "g", "company_name": name, "idempotency_key": key}


def test_add_copies_atomically_and_lists(tmp_path):
    spool = Spool(str(tmp_path / "spool"))
    src, meta = _make(tmp_path, "a")
    item = spool.add(src, meta)
    assert open(item.gz_path, "rb").read() == b"gz-bytes"
    assert os.path.basename(item.gz_path) == meta["idempotency_key"] + ".xml.gz"
    assert sorted(os.listdir(spool.dir)) == sorted([meta["idempotency_key"] + ".xml.gz", meta["idempotency_key"] + ".json"])
    pending = spool.pending()
    assert [p.key for p in pending] == [meta["idempotency_key"]]
    assert pending[0].metadata == meta and pending[0].attempts == 0 and pending[0].last_error is None


def test_add_is_idempotent_per_key(tmp_path):
    spool = Spool(str(tmp_path / "spool"))
    src, meta = _make(tmp_path, "a")
    first = spool.add(src, meta)
    spool.mark_failed(first, "boom")
    src2 = tmp_path / "other.gz"
    src2.write_bytes(b"different")
    again = spool.add(str(src2), meta)
    assert open(again.gz_path, "rb").read() == b"gz-bytes"  # original kept
    assert again.attempts == 1  # bookkeeping kept
    assert len(spool.pending()) == 1


def test_pending_is_ordered_by_mtime(tmp_path):
    spool = Spool(str(tmp_path / "spool"))
    items = []
    for index, name in enumerate(["c", "a", "b"]):
        src, meta = _make(tmp_path, name)
        item = spool.add(src, meta)
        os.utime(item.meta_path, (1000 + index, 1000 + index))
        items.append(item)
    assert [p.metadata["company_name"] for p in spool.pending()] == ["c", "a", "b"]


def test_mark_done_deletes_both_files(tmp_path):
    spool = Spool(str(tmp_path / "spool"))
    src, meta = _make(tmp_path, "a")
    item = spool.add(src, meta)
    spool.mark_done(item)
    assert os.listdir(spool.dir) == []
    spool.mark_done(item)  # second call is harmless
    assert spool.pending() == []


def test_mark_failed_records_attempts_and_redacted_error(tmp_path):
    spool = Spool(str(tmp_path / "spool"))
    src, meta = _make(tmp_path, "a")
    item = spool.add(src, meta)
    secret = "tcn_" + "s" * 43
    spool.mark_failed(item, "server said no for " + secret)
    spool.mark_failed(item, "again")
    reloaded = spool.pending()[0]
    assert reloaded.attempts == 2 and reloaded.last_error == "again"
    spool.mark_failed(item, "leak " + secret)
    assert secret not in open(item.meta_path).read()
    assert "attempts" not in spool.pending()[0].metadata  # bookkeeping is not upload metadata


def test_items_without_metadata_or_data_are_ignored(tmp_path):
    spool = Spool(str(tmp_path / "spool"))
    src, meta = _make(tmp_path, "a")
    item = spool.add(src, meta)
    orphan_key = hashlib.sha256(b"orphan").hexdigest()
    with open(os.path.join(spool.dir, orphan_key + ".xml.gz"), "wb") as handle:
        handle.write(b"x")  # data, no metadata: crash between the two writes
    with open(os.path.join(spool.dir, "junk.json"), "w") as handle:
        handle.write("{not json")
    stale = hashlib.sha256(b"stale").hexdigest()
    with open(os.path.join(spool.dir, stale + ".json"), "w") as handle:
        json.dump({"idempotency_key": stale}, handle)  # metadata, data missing
    with open(os.path.join(spool.dir, "z.xml.gz.tmp"), "wb") as handle:
        handle.write(b"partial")
    assert [p.key for p in spool.pending()] == [item.key]


def test_pending_on_missing_dir_and_bad_key(tmp_path):
    spool = Spool(str(tmp_path / "nope"))
    assert spool.pending() == []
    src, _ = _make(tmp_path, "a")
    with pytest.raises(ValueError):
        spool.add(src, {"idempotency_key": "../../evil"})
