# Wallet Service

A small REST wallet service. All amounts are integer paise (for example, `₹12.50` is `1250` paise).

## Features

- Create an account with a zero balance.
- Deposit money into an account.
- Transfer money between accounts.
- Read an account balance.
- Reject transfers that would make a balance negative.
- Atomic transfers using SQLite write transactions (`BEGIN IMMEDIATE`).
- Idempotency keys: retrying the same transfer request does not move money twice.
- SQLite persistence: balances and transfer records survive process restarts.

## Run locally

Requires Python 3.10+.

```bash
python -m venv .venv
source .venv/bin/activate       # Windows: .venv\\Scripts\\activate
pip install -r requirements.txt
uvicorn app.main:app --reload
```

The API is available at `http://127.0.0.1:8000`; interactive docs are at `/docs`.

By default, the database is `wallet.db` in the project root. Set `WALLET_DB_PATH` to use another location.

## Run tests

```bash
pytest -q
```

The tests cover a successful transfer, an insufficient-funds transfer, idempotent retries, and concurrent transfers. The concurrency test verifies that no account becomes negative and the total money remains unchanged.

## API

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/accounts` | Create account |
| `POST` | `/accounts/{id}/deposit` | Deposit paise |
| `GET` | `/accounts/{id}/balance` | Read balance |
| `POST` | `/transfers` | Transfer between accounts |

### Examples

Create an account:

```bash
curl -X POST http://127.0.0.1:8000/accounts
```

Deposit 10,000 paise (₹100.00):

```bash
curl -X POST http://127.0.0.1:8000/accounts/1/deposit \\
  -H "Content-Type: application/json" \\
  -d '{"amount_paise": 10000}'
```

Transfer 2,500 paise (₹25.00):

```bash
curl -X POST http://127.0.0.1:8000/transfers \\
  -H "Content-Type: application/json" \\
  -d '{
    "from_account_id": 1,
    "to_account_id": 2,
    "amount_paise": 2500,
    "idempotency_key": "transfer-unique-001"
  }'
```

## Design notes

- Integer paise avoids floating-point rounding errors.
- A transfer debits and credits accounts in one database transaction. Either both updates commit or neither does.
- SQLite's `BEGIN IMMEDIATE` obtains the write reservation before reading the source balance. Concurrent writers serialize, so two requests cannot both spend the same funds.
- The unique constraint on `idempotency_key` provides a second line of defense against duplicate processing. Reusing a key with different transfer details returns HTTP `409`.
- Insufficient funds returns HTTP `422`; missing accounts return `404`; invalid amounts are rejected by request validation.

## Scope

This is a compact assessment implementation, not a production banking system. Production use would also require authentication/authorization, audit and reconciliation workflows, rate limits, operational monitoring, and a more extensive ledger model.
