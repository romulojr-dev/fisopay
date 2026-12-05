"""The same request sent 10x in parallel through HTTP moves money exactly once."""

import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from fisopay.config import get_settings
from fisopay.db import SessionFactory
from fisopay.invariants import check
from fisopay.main import app
from fisopay.models import Transaction
from tests.conftest import Api, new_key

pytestmark = [pytest.mark.concurrency, pytest.mark.slow]

PARALLEL = 10


@pytest.fixture(params=["locking", "serializable", "conditional_update"])
def strategy(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setenv("FISOPAY_TRANSFER_STRATEGY", request.param)
    get_settings.cache_clear()
    yield request.param
    get_settings.cache_clear()


def test_parallel_retries_move_money_once(
    api: Api, session_factory: SessionFactory, strategy: str
) -> None:
    a, b = api.account(funded=100_000), api.account()
    key = new_key()
    body = {"from_account_id": a, "to_account_id": b, "amount": 12_345}

    def send(_: int) -> tuple[int, dict, str | None]:
        with TestClient(app) as c:  # one client per thread, like 10 separate retries
            r = c.post("/transfers", json=body, headers={"Idempotency-Key": key})
            return r.status_code, r.json(), r.headers.get("Idempotent-Replayed")

    with ThreadPoolExecutor(PARALLEL) as pool:
        responses = list(pool.map(send, range(PARALLEL)))

    statuses = {status for status, _, _ in responses}
    # Compare as JSON objects: JSONB storage doesn't preserve key order, and clients don't care.
    bodies = {json.dumps(body, sort_keys=True) for _, body, _ in responses}
    replayed = sum(1 for *_, flag in responses if flag == "true")
    assert statuses == {201}
    assert len(bodies) == 1, "every retry must get the identical response"
    assert replayed == PARALLEL - 1
    with session_factory() as s:
        assert s.scalar(select(func.count()).where(Transaction.type == "transfer")) == 1
        assert check(s) == []
    assert (api.balance(a), api.balance(b)) == (100_000 - 12_345, 12_345)
