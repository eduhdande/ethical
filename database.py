import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Generator


configured_path = os.environ.get("EXPENSE_TRACKER_DB")
DATABASE_PATH = (
    Path(configured_path).expanduser()
    if configured_path
    else Path(__file__).with_name("expenses.db")
)


@contextmanager
def get_connection() -> Generator[sqlite3.Connection, None, None]:
    DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(DATABASE_PATH, timeout=10)
    connection.row_factory = sqlite3.Row
    try:
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def initialize_database() -> None:
    with get_connection() as connection:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS transactions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                kind TEXT NOT NULL CHECK (kind IN ('expense', 'income')),
                amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
                category TEXT NOT NULL CHECK (length(trim(category)) > 0),
                description TEXT NOT NULL DEFAULT '',
                transaction_date TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            CREATE INDEX IF NOT EXISTS idx_transactions_date
                ON transactions(transaction_date);

            CREATE TABLE IF NOT EXISTS budgets (
                month TEXT NOT NULL,
                category TEXT NOT NULL CHECK (length(trim(category)) > 0),
                amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
                PRIMARY KEY (month, category)
            );
            """
        )