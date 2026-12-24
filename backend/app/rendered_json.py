"""The large reports as ready-to-send JSON, kept gzipped so a repeat visit neither rebuilds nor re-encodes them."""

import gzip
import threading
from collections import OrderedDict
from collections.abc import Callable
from typing import Any

from fastapi import Request, Response, status
from fastapi.responses import JSONResponse

# Bodies by stamp, least recently used first. A full year's report is 1-3 MB gzipped.
_BODIES: OrderedDict[str, bytes] = OrderedDict()
_BODIES_HELD = 12
_LOCK = threading.Lock()


def cached_json(request: Request, read_stamp: Callable[[], str], build: Callable[[], Any]) -> Response:
    """The JSON of `build()`, reused while `read_stamp()`, the identity of everything it reads, is unchanged.

    Call it from a sync route, after the access check: encoding then runs in a worker thread. FastAPI encodes a
    returned dict on the event loop, where a large report holds up every other request.
    """
    stamp = read_stamp()
    # no-cache: the browser keeps the report but asks each time; an unchanged one comes back as an empty 304.
    headers = {"ETag": f'"{stamp}"', "Cache-Control": "private, no-cache", "Vary": "Accept-Encoding"}
    if stamp in request.headers.get("if-none-match", ""):
        return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers=headers)
    with _LOCK:
        body = _BODIES.get(stamp)
        if body is not None:
            _BODIES.move_to_end(stamp)
    if body is None:
        body = gzip.compress(JSONResponse(build()).body, compresslevel=6)
        if read_stamp() == stamp:
            with _LOCK:
                _BODIES[stamp] = body
                while len(_BODIES) > _BODIES_HELD:
                    _BODIES.popitem(last=False)
        else:  # an input changed mid-build: undoing that change would bring this stamp back, so nobody may keep this body
            headers = {"Cache-Control": "no-store", "Vary": "Accept-Encoding"}
    if "gzip" not in request.headers.get("accept-encoding", ""):
        return Response(gzip.decompress(body), media_type="application/json", headers=headers)
    return Response(body, media_type="application/json", headers={**headers, "Content-Encoding": "gzip"})
