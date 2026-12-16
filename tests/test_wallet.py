from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient
from app.main import app


def create_account(client):
    response = client.post("/accounts")
    assert response.status_code == 201
    return response.json()["account_id"]


def test_transfer_succeeds_and_moves_exact_amount(client):
    source = create_account(client)
    destination = create_account(client)
    client.post(f"/accounts/{source}/deposit", json={"amount_paise": 5000})

    response = client.post("/transfers", json={
        "from_account_id": source,
        "to_account_id": destination,
        "amount_paise": 1750,
        "idempotency_key": "success-1",
    })

    assert response.status_code == 200
    assert client.get(f"/accounts/{source}/balance").json()["balance_paise"] == 3250
    assert client.get(f"/accounts/{destination}/balance").json()["balance_paise"] == 1750


def test_transfer_is_refused_when_funds_are_insufficient(client):
    source = create_account(client)
    destination = create_account(client)
    client.post(f"/accounts/{source}/deposit", json={"amount_paise": 1000})

    response = client.post("/transfers", json={
        "from_account_id": source,
        "to_account_id": destination,
        "amount_paise": 1001,
        "idempotency_key": "refused-1",
    })

    assert response.status_code == 422
    assert client.get(f"/accounts/{source}/balance").json()["balance_paise"] == 1000
    assert client.get(f"/accounts/{destination}/balance").json()["balance_paise"] == 0


def test_same_idempotency_key_does_not_transfer_twice(client):
    source = create_account(client)
    destination = create_account(client)
    client.post(f"/accounts/{source}/deposit", json={"amount_paise": 3000})
    payload = {
        "from_account_id": source,
        "to_account_id": destination,
        "amount_paise": 1000,
        "idempotency_key": "retry-key",
    }

    first = client.post("/transfers", json=payload)
    second = client.post("/transfers", json=payload)

    assert first.status_code == second.status_code == 200
    assert first.json()["transfer_id"] == second.json()["transfer_id"]
    assert client.get(f"/accounts/{source}/balance").json()["balance_paise"] == 2000
    assert client.get(f"/accounts/{destination}/balance").json()["balance_paise"] == 1000


def test_concurrent_transfers_never_overdraw_or_change_total(client, monkeypatch):
    source = create_account(client)
    destination_a = create_account(client)
    destination_b = create_account(client)
    client.post(f"/accounts/{source}/deposit", json={"amount_paise": 1000})

    payloads = [
        {
            "from_account_id": source,
            "to_account_id": destination_a,
            "amount_paise": 700,
            "idempotency_key": "parallel-a",
        },
        {
            "from_account_id": source,
            "to_account_id": destination_b,
            "amount_paise": 700,
            "idempotency_key": "parallel-b",
        },
    ]

    def send(payload):
        # Each worker gets its own client/connection, as independent requests would.
        with TestClient(app) as worker:
            return worker.post("/transfers", json=payload).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = list(pool.map(send, payloads))

    assert sorted(statuses) == [200, 422]
    balances = [
        client.get(f"/accounts/{account_id}/balance").json()["balance_paise"]
        for account_id in (source, destination_a, destination_b)
    ]
    assert min(balances) >= 0
    assert sum(balances) == 1000
