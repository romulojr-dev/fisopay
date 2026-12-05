from sqlalchemy import text
from sqlalchemy.orm import Session

from fisopay.ledger.accounts import create_account
from fisopay.ledger.deposits import deposit
from tests.conftest import Api


def _seed(session: Session, n: int) -> int:
    account = create_account(session, "Statement")
    for i in range(1, n + 1):
        deposit(session, account.id, i)
    session.commit()
    return account.id


def test_pages_through_all_entries_without_gaps(api: Api, session: Session) -> None:
    account = _seed(session, 120)
    seen, cursor, page_sizes = [], None, []
    while True:
        params = {"limit": 50} | ({"cursor": cursor} if cursor else {})
        body = api.client.get(f"/accounts/{account}/statement", params=params).json()
        page_sizes.append(len(body["entries"]))
        seen.extend(e["amount"] for e in body["entries"])
        cursor = body["next_cursor"]
        if cursor is None:
            break
    assert page_sizes == [50, 50, 20]
    assert seen == list(range(120, 0, -1))  # newest first, no duplicates, no gaps


def test_new_entries_do_not_shift_pages(api: Api, session: Session) -> None:
    """Keyset pagination: inserts between page requests don't duplicate or skip rows."""
    account = _seed(session, 10)
    page1 = api.client.get(f"/accounts/{account}/statement", params={"limit": 5}).json()
    api.deposit(account, 999, expect=201)
    page2 = api.client.get(
        f"/accounts/{account}/statement", params={"limit": 5, "cursor": page1["next_cursor"]}
    ).json()
    amounts = [e["amount"] for e in page1["entries"] + page2["entries"]]
    assert amounts == list(range(10, 0, -1))


def test_statement_line_shape(api: Api) -> None:
    account = api.account(funded=700)
    line = api.client.get(f"/accounts/{account}/statement").json()["entries"][0]
    assert line["transaction_type"] == "deposit"
    assert line["amount"] == 700
    assert {"id", "transaction_id", "created_at"} <= line.keys()


def test_empty_statement(api: Api) -> None:
    body = api.client.get(f"/accounts/{api.account()}/statement").json()
    assert body["entries"] == [] and body["next_cursor"] is None


def test_invalid_cursor(api: Api) -> None:
    r = api.client.get(f"/accounts/{api.account()}/statement", params={"cursor": "garbage!"})
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "invalid_cursor"


def test_limit_bounds(api: Api) -> None:
    account = api.account()
    for limit in (0, 101):
        r = api.client.get(f"/accounts/{account}/statement", params={"limit": limit})
        assert r.status_code == 422


def test_unknown_account(api: Api) -> None:
    assert api.client.get("/accounts/999999/statement").status_code == 404


def test_statement_query_uses_index(session: Session) -> None:
    _seed(session, 50)
    session.execute(text("ANALYZE entries"))
    session.execute(text("SET LOCAL enable_seqscan = off"))
    plan = "\n".join(
        session.scalars(
            text(
                "EXPLAIN SELECT id FROM entries WHERE account_id = 2 AND id < 40 "
                "ORDER BY id DESC LIMIT 51"
            )
        )
    )
    assert "ix_entries_account_id_id" in plan
