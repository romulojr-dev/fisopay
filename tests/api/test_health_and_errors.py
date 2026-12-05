from fastapi.testclient import TestClient

from fisopay.db import get_session_factory, make_engine, make_session_factory
from fisopay.main import app


def test_health_ok(client: TestClient) -> None:
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok", "db": "ok"}


def test_health_503_when_db_unreachable() -> None:
    dead = make_engine("postgresql+psycopg://x:x@127.0.0.1:1/nope?connect_timeout=1")
    app.dependency_overrides[get_session_factory] = lambda: make_session_factory(dead)
    try:
        with TestClient(app) as c:
            r = c.get("/health")
    finally:
        app.dependency_overrides.clear()
        dead.dispose()
    assert r.status_code == 503
    assert r.json()["db"] == "unreachable"


def test_unknown_route_uses_error_shape(client: TestClient) -> None:
    r = client.get("/nope")
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "not_found"
