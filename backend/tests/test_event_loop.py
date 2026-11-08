import inspect

from fastapi.routing import APIRoute

from app.main import app


def _api_routes(routes):
    for route in routes:
        if isinstance(route, APIRoute):
            yield route
        nested = getattr(route, "original_router", None)  # included routers are wrapped in this FastAPI version
        if nested is not None:
            yield from _api_routes(nested.routes)


def test_no_route_runs_on_the_event_loop():
    # Routes do synchronous DB calls and heavy parsing. As `async def` they would run on the event loop and stall
    # every other request; as plain `def` FastAPI runs them in its thread pool.
    routes = list(_api_routes(app.routes))
    assert len(routes) > 100
    async_routes = sorted(f"{sorted(r.methods)[0]} {r.path}" for r in routes if inspect.iscoroutinefunction(r.endpoint))
    assert async_routes == []
