from fastapi.testclient import TestClient

from tests.conftest import Api


def test_create_account(client: TestClient) -> None:
    r = client.post("/accounts", json={"owner_name": "  Juan dela Cruz "})
    assert r.status_code == 201
    body = r.json()
    assert body["owner_name"] == "Juan dela Cruz"
    assert body["balance"] == 0
    assert body["currency"] == "PHP"
    assert isinstance(body["id"], int)


def test_create_account_validation_error_shape(client: TestClient) -> None:
    r = client.post("/accounts", json={"owner_name": ""})
    assert r.status_code == 422
    error = r.json()["error"]
    assert error["code"] == "validation_error"
    assert error["details"][0]["loc"] == ["body", "owner_name"]


def test_balance(api: Api) -> None:
    account = api.account(funded=15075)
    assert api.balance(account) == 15075


def test_unknown_account_404(client: TestClient) -> None:
    r = client.get("/accounts/999999/balance")
    assert r.status_code == 404
    assert r.json() == {"error": {"code": "account_not_found", "message": "Account not found."}}


def test_system_account_is_not_addressable(client: TestClient) -> None:
    # cash_in is account 1 after reset; it must look like it doesn't exist.
    assert client.get("/accounts/1/balance").status_code == 404
