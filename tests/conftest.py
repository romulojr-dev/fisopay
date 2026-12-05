"""Test setup: a real Postgres database (never SQLite or mocks: locking is what's under test).

The test DB URL must be in the environment before fisopay's settings are first read, so it's
set at import time here. Every test starts from empty tables plus the cash_in account.
"""

import os
import uuid
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from hypothesis import settings as hypothesis_settings

TEST_DATABASE_URL = os.environ.get(
    "FISOPAY_TEST_DATABASE_URL",
    "postgresql+psycopg://fisopay:fisopay@localhost:5432/fisopay_test",
)
os.environ["FISOPAY_DATABASE_URL"] = TEST_DATABASE_URL
os.environ.setdefault("FISOPAY_DB_POOL_SIZE", "40")
os.environ.setdefault("FISOPAY_DB_MAX_OVERFLOW", "10")

hypothesis_settings.register_profile("ci", max_examples=50, stateful_step_count=25, deadline=None)
hypothesis_settings.register_profile(
    "deep", max_examples=500, stateful_step_count=40, deadline=None
)
hypothesis_settings.load_profile(os.environ.get("HYPOTHESIS_PROFILE", "ci"))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import Engine  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from fisopay import admin  # noqa: E402
from fisopay.db import SessionFactory, get_engine, get_session_factory  # noqa: E402
from fisopay.invariants import check  # noqa: E402
from fisopay.main import app  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def _database() -> None:
    admin.ensure_database(TEST_DATABASE_URL)
    admin.migrate(TEST_DATABASE_URL)


@pytest.fixture(scope="session")
def engine(_database: None) -> Engine:
    return get_engine()


@pytest.fixture(scope="session")
def session_factory(engine: Engine) -> SessionFactory:
    return get_session_factory()


@pytest.fixture(autouse=True)
def _clean_db(engine: Engine) -> None:
    admin.reset(engine)


@pytest.fixture
def session(session_factory: SessionFactory) -> Iterator[Session]:
    with session_factory() as s:
        yield s


@pytest.fixture
def client() -> Iterator[TestClient]:
    with TestClient(app) as c:
        yield c


@pytest.fixture
def assert_invariants(session_factory: SessionFactory) -> Callable[[], None]:
    def _assert() -> None:
        with session_factory() as s:
            violations = check(s)
        assert violations == [], violations

    return _assert


def new_key() -> str:
    return str(uuid.uuid4())


@pytest.fixture
def api(client: TestClient) -> "Api":
    return Api(client)


class Api:
    """Small helpers so API tests read as intent, not plumbing."""

    def __init__(self, client: TestClient) -> None:
        self.client = client

    def account(self, owner: str = "Juan dela Cruz", funded: int = 0) -> int:
        r = self.client.post("/accounts", json={"owner_name": owner})
        assert r.status_code == 201, r.text
        account_id = r.json()["id"]
        if funded:
            self.deposit(account_id, funded, expect=201)
        return account_id

    def deposit(
        self, account_id: int, amount: Any, *, key: str | None = None, expect: int | None = None
    ):
        r = self.client.post(
            "/deposits",
            json={"account_id": account_id, "amount": amount},
            headers={"Idempotency-Key": key or new_key()},
        )
        if expect is not None:
            assert r.status_code == expect, r.text
        return r

    def transfer(
        self, src: int, dst: int, amount: Any, *, key: str | None = None, expect: int | None = None
    ):
        r = self.client.post(
            "/transfers",
            json={"from_account_id": src, "to_account_id": dst, "amount": amount},
            headers={"Idempotency-Key": key or new_key()},
        )
        if expect is not None:
            assert r.status_code == expect, r.text
        return r

    def reverse(self, txn_id: int, *, key: str | None = None, expect: int | None = None):
        r = self.client.post(
            f"/transactions/{txn_id}/reverse", headers={"Idempotency-Key": key or new_key()}
        )
        if expect is not None:
            assert r.status_code == expect, r.text
        return r

    def balance(self, account_id: int) -> int:
        r = self.client.get(f"/accounts/{account_id}/balance")
        assert r.status_code == 200, r.text
        return r.json()["balance"]
