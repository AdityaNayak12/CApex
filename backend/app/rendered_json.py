"""The large reports as ready-to-send JSON, kept gzipped so a repeat visit neither rebuilds nor re-encodes them."""

import gzip
import json
import threading
from collections import OrderedDict
from collections.abc import Callable
from typing import Any
from weakref import WeakValueDictionary

from fastapi import Request, Response, status
from fastapi.responses import JSONResponse

# Bodies by stamp, least recently used first. A full year's report is 1-3 MB gzipped, a small client's a few KB, so the
# limit is their size: a count would let a few small clients push out a large one.
_BODIES: OrderedDict[str, bytes] = OrderedDict()
_BODIES_BYTES = 100_000_000
_LOCK = threading.Lock()
# One lock per report being built, gone once nobody holds it.
_BUILDING: WeakValueDictionary[str, Any] = WeakValueDictionary()


def encode(payload: Any) -> bytes:
    return gzip.compress(JSONResponse(payload).body, compresslevel=6)


def cached_json(request: Request, read_stamp: Callable[[], str], build: Callable[[], bytes]) -> Response:
    """The `encode`d body from `build()`, reused while `read_stamp()`, the identity of everything it reads, is unchanged.

    Call it from a sync route, after the access check: encoding then stays off the event loop. FastAPI encodes a
    returned dict on the loop, where a large report holds up every other request.
    """
    stamp = read_stamp()
    # no-cache: the browser keeps the report but asks each time; an unchanged one comes back as an empty 304.
    headers = {"ETag": f'"{stamp}"', "Cache-Control": "private, no-cache", "Vary": "Accept-Encoding"}
    if stamp in request.headers.get("if-none-match", ""):
        return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers=headers)
    body, current = _body(stamp, read_stamp, build)
    if not current:
        headers = {"Cache-Control": "no-store", "Vary": "Accept-Encoding"}
    if "gzip" not in request.headers.get("accept-encoding", ""):
        return Response(gzip.decompress(body), media_type="application/json", headers=headers)
    return Response(body, media_type="application/json", headers={**headers, "Content-Encoding": "gzip"})


def cached_value(read_stamp: Callable[[], str], build: Callable[[], bytes]) -> Any:
    """The same report parsed, for a route that answers with one part of it."""
    return json.loads(gzip.decompress(_body(read_stamp(), read_stamp, build)[0]))


def prepare(read_stamp: Callable[[], str], build: Callable[[], bytes]) -> None:
    """Build and keep the body now, for whoever asks for it later."""
    _body(read_stamp(), read_stamp, build)


def _body(stamp: str, read_stamp: Callable[[], str], build: Callable[[], bytes]) -> tuple[bytes, bool]:
    """The body, and whether it still matches the stamp."""
    with _LOCK:
        building = _BUILDING.setdefault(stamp, threading.Lock())
    with building:  # a second request for the same report waits for the first instead of building it again
        with _LOCK:
            body = _BODIES.get(stamp)
            if body is not None:
                _BODIES.move_to_end(stamp)
                return body, True
        body = build()
        if read_stamp() != stamp:  # an input changed mid-build: undoing that change would bring this stamp back, so nobody may keep this body
            return body, False
        with _LOCK:
            _BODIES[stamp] = body
            while len(_BODIES) > 1 and sum(map(len, _BODIES.values())) > _BODIES_BYTES:
                _BODIES.popitem(last=False)
        return body, True
