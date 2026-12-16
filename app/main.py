from contextlib import asynccontextmanager
from pathlib import Path
import os
import sqlite3
from typing import Annotated

from fastapi import FastAPI, HTTPException, status
from pydantic import BaseModel, Field

DB_PATH = os.getenv("WALLET_DB_PATH", str(Path(__file__).resolve().parent.parent / "wallet.db"))


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=10, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 10000")
    return conn


def initialize_database() -> None:
    Path(DB_PATH).parent.mkdir(parents=True, exist_ok=True)
    with connect() as conn:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS accounts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                balance_paise INTEGER NOT NULL DEFAULT 0 CHECK (balance_paise >= 0)
            );
            CREATE TABLE IF NOT EXISTS transfers (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                idempotency_key TEXT NOT NULL UNIQUE,
                from_account_id INTEGER NOT NULL REFERENCES accounts(id),
                to_account_id INTEGER NOT NULL REFERENCES accounts(id),
                amount_paise INTEGER NOT NULL CHECK (amount_paise > 0),
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
        """)


@asynccontextmanager
async def lifespan(_: FastAPI):
    initialize_database()
    yield


app = FastAPI(title="Wallet Service", version="1.0.0", lifespan=lifespan)


class AmountRequest(BaseModel):
    amount_paise: Annotated[int, Field(gt=0)]


class TransferRequest(BaseModel):
    from_account_id: Annotated[int, Field(gt=0)]
    to_account_id: Annotated[int, Field(gt=0)]
    amount_paise: Annotated[int, Field(gt=0)]
    idempotency_key: Annotated[str, Field(min_length=1, max_length=128)]


class AccountResponse(BaseModel):
    account_id: int
    balance_paise: int


class TransferResponse(BaseModel):
    transfer_id: int
    from_account_id: int
    to_account_id: int
    amount_paise: int
    status: str


@app.post("/accounts", response_model=AccountResponse, status_code=status.HTTP_201_CREATED)
def create_account():
    with connect() as conn:
        cursor = conn.execute("INSERT INTO accounts DEFAULT VALUES")
        account_id = cursor.lastrowid
    return AccountResponse(account_id=account_id, balance_paise=0)


@app.get("/accounts/{account_id}/balance", response_model=AccountResponse)
def get_balance(account_id: int):
    with connect() as conn:
        row = conn.execute(
            "SELECT id, balance_paise FROM accounts WHERE id = ?", (account_id,)
        ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Account not found")
    return AccountResponse(account_id=row["id"], balance_paise=row["balance_paise"])


@app.post("/accounts/{account_id}/deposit", response_model=AccountResponse)
def deposit(account_id: int, request: AmountRequest):
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.execute(
            "UPDATE accounts SET balance_paise = balance_paise + ? WHERE id = ?",
            (request.amount_paise, account_id),
        )
        if cursor.rowcount == 0:
            conn.rollback()
            raise HTTPException(status_code=404, detail="Account not found")
        row = conn.execute(
            "SELECT id, balance_paise FROM accounts WHERE id = ?", (account_id,)
        ).fetchone()
        conn.commit()
    return AccountResponse(account_id=row["id"], balance_paise=row["balance_paise"])


@app.post("/transfers", response_model=TransferResponse)
def transfer(request: TransferRequest):
    if request.from_account_id == request.to_account_id:
        raise HTTPException(status_code=400, detail="Source and destination must differ")

    with connect() as conn:
        # BEGIN IMMEDIATE serializes writers. The balance check and both updates
        # therefore happen atomically, preventing overspending under concurrency.
        conn.execute("BEGIN IMMEDIATE")

        existing = conn.execute(
            "SELECT * FROM transfers WHERE idempotency_key = ?",
            (request.idempotency_key,),
        ).fetchone()
        if existing:
            same_request = (
                existing["from_account_id"] == request.from_account_id
                and existing["to_account_id"] == request.to_account_id
                and existing["amount_paise"] == request.amount_paise
            )
            if not same_request:
                conn.rollback()
                raise HTTPException(
                    status_code=409,
                    detail="Idempotency key was already used for a different request",
                )
            conn.commit()
            return TransferResponse(
                transfer_id=existing["id"],
                from_account_id=existing["from_account_id"],
                to_account_id=existing["to_account_id"],
                amount_paise=existing["amount_paise"],
                status="already_processed",
            )

        source = conn.execute(
            "SELECT balance_paise FROM accounts WHERE id = ?",
            (request.from_account_id,),
        ).fetchone()
        destination = conn.execute(
            "SELECT id FROM accounts WHERE id = ?", (request.to_account_id,)
        ).fetchone()

        if source is None or destination is None:
            conn.rollback()
            raise HTTPException(status_code=404, detail="Source or destination account not found")
        if source["balance_paise"] < request.amount_paise:
            conn.rollback()
            raise HTTPException(status_code=422, detail="Insufficient funds")

        conn.execute(
            "UPDATE accounts SET balance_paise = balance_paise - ? WHERE id = ?",
            (request.amount_paise, request.from_account_id),
        )
        conn.execute(
            "UPDATE accounts SET balance_paise = balance_paise + ? WHERE id = ?",
            (request.amount_paise, request.to_account_id),
        )
        cursor = conn.execute(
            """INSERT INTO transfers
               (idempotency_key, from_account_id, to_account_id, amount_paise)
               VALUES (?, ?, ?, ?)""",
            (
                request.idempotency_key,
                request.from_account_id,
                request.to_account_id,
                request.amount_paise,
            ),
        )
        conn.commit()

    return TransferResponse(
        transfer_id=cursor.lastrowid,
        from_account_id=request.from_account_id,
        to_account_id=request.to_account_id,
        amount_paise=request.amount_paise,
        status="completed",
    )
