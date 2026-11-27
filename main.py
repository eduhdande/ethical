from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Literal, Optional

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from database import get_connection, initialize_database


FRONTEND_DIR = Path(__file__).parent / "frontend"

app = FastAPI(title="Personal Expense & Budget Tracker API")
app.mount("/static", StaticFiles(directory=FRONTEND_DIR), name="static")
initialize_database()


class TransactionCreate(BaseModel):
    kind: Literal["expense", "income"]
    amount: Decimal = Field(gt=0)
    category: str = Field(min_length=1, max_length=50)
    description: str = Field(default="", max_length=200)
    transaction_date: date


class BudgetCreate(BaseModel):
    month: str
    category: str = Field(min_length=1, max_length=50)
    amount: Decimal = Field(gt=0)


def parse_month(month: Optional[str]) -> str:
    value = month or date.today().strftime("%Y-%m")
    try:
        parsed = datetime.strptime(value, "%Y-%m")
        if parsed.strftime("%Y-%m") != value:
            raise ValueError("Month must be zero-padded")
        return value
    except ValueError as exc:
        raise HTTPException(
            status_code=422, detail="Month must be in YYYY-MM format"
        ) from exc


def to_cents(amount: Decimal) -> int:
    if not amount.is_finite() or amount <= 0 or amount > Decimal("999999999.99"):
        raise HTTPException(status_code=422, detail="Amount is outside the supported range")
    rounded = amount.quantize(Decimal("0.01"))
    if amount != rounded:
        raise HTTPException(status_code=422, detail="Amount can have at most 2 decimal places")
    return int(rounded * 100)


def clean_category(category: str) -> str:
    value = category.strip()
    if not value:
        raise HTTPException(status_code=422, detail="Category cannot be blank")
    return value


def money(cents: int) -> float:
    return float(Decimal(cents) / 100)


def transaction_result(row) -> dict:
    return {
        "id": row["id"],
        "kind": row["kind"],
        "amount": money(row["amount_cents"]),
        "category": row["category"],
        "description": row["description"],
        "transaction_date": row["transaction_date"],
    }


@app.get("/")
def root():
    return FileResponse(FRONTEND_DIR / "index.html")


@app.get("/api/health")
def health():
    return {
        "status": "online",
        "message": "Budget Tracker API is running",
        "server_time": datetime.now().isoformat(),
    }


@app.get("/api/transactions")
def list_transactions(month: Optional[str] = None):
    month_value = parse_month(month)
    with get_connection() as connection:
        rows = connection.execute(
            """
            SELECT id, kind, amount_cents, category, description, transaction_date
            FROM transactions
            WHERE substr(transaction_date, 1, 7) = ?
            ORDER BY transaction_date DESC, id DESC
            """,
            (month_value,),
        ).fetchall()
    return [transaction_result(row) for row in rows]


@app.post("/api/transactions", status_code=201)
def create_transaction(transaction: TransactionCreate):
    category = clean_category(transaction.category)
    amount_cents = to_cents(transaction.amount)
    description = transaction.description.strip()
    with get_connection() as connection:
        cursor = connection.execute(
            """
            INSERT INTO transactions
                (kind, amount_cents, category, description, transaction_date)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                transaction.kind,
                amount_cents,
                category,
                description,
                transaction.transaction_date.isoformat(),
            ),
        )
        row = connection.execute(
            """
            SELECT id, kind, amount_cents, category, description, transaction_date
            FROM transactions WHERE id = ?
            """,
            (cursor.lastrowid,),
        ).fetchone()
    return transaction_result(row)


@app.delete("/api/transactions/{transaction_id}", status_code=204)
def delete_transaction(transaction_id: int):
    with get_connection() as connection:
        cursor = connection.execute(
            "DELETE FROM transactions WHERE id = ?", (transaction_id,)
        )
        if cursor.rowcount == 0:
            raise HTTPException(status_code=404, detail="Transaction not found")
    return None


@app.get("/api/budgets")
def list_budgets(month: Optional[str] = None):
    month_value = parse_month(month)
    with get_connection() as connection:
        rows = connection.execute(
            """
            SELECT category, amount_cents
            FROM budgets
            WHERE month = ?
            ORDER BY category COLLATE NOCASE
            """,
            (month_value,),
        ).fetchall()
    return [
        {"month": month_value, "category": row["category"], "amount": money(row["amount_cents"])}
        for row in rows
    ]


@app.put("/api/budgets")
def save_budget(budget: BudgetCreate):
    month_value = parse_month(budget.month)
    category = clean_category(budget.category)
    amount_cents = to_cents(budget.amount)
    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO budgets (month, category, amount_cents)
            VALUES (?, ?, ?)
            ON CONFLICT(month, category)
            DO UPDATE SET amount_cents = excluded.amount_cents
            """,
            (month_value, category, amount_cents),
        )
    return {"month": month_value, "category": category, "amount": money(amount_cents)}


@app.get("/api/summary")
def monthly_summary(month: Optional[str] = None):
    month_value = parse_month(month)
    with get_connection() as connection:
        totals = connection.execute(
            """
            SELECT
                COALESCE(SUM(CASE WHEN kind = 'income' THEN amount_cents ELSE 0 END), 0)
                    AS income_cents,
                COALESCE(SUM(CASE WHEN kind = 'expense' THEN amount_cents ELSE 0 END), 0)
                    AS expense_cents
            FROM transactions
            WHERE substr(transaction_date, 1, 7) = ?
            """,
            (month_value,),
        ).fetchone()
        expenses = connection.execute(
            """
            SELECT category, SUM(amount_cents) AS spent_cents
            FROM transactions
            WHERE substr(transaction_date, 1, 7) = ? AND kind = 'expense'
            GROUP BY category
            """,
            (month_value,),
        ).fetchall()
        budgets = connection.execute(
            "SELECT category, amount_cents FROM budgets WHERE month = ?",
            (month_value,),
        ).fetchall()
        categories = connection.execute(
            """
            SELECT category FROM transactions
            WHERE substr(transaction_date, 1, 7) = ? AND kind = 'expense'
            UNION
            SELECT category FROM budgets WHERE month = ?
            ORDER BY category COLLATE NOCASE
            """,
            (month_value, month_value),
        ).fetchall()

    spent_by_category = {row["category"]: row["spent_cents"] for row in expenses}
    budget_by_category = {row["category"]: row["amount_cents"] for row in budgets}
    category_summary = [
        {
            "category": row["category"],
            "spent": money(spent_by_category.get(row["category"], 0)),
            "budget": money(budget_by_category.get(row["category"], 0)),
        }
        for row in categories
    ]
    income_cents = totals["income_cents"]
    expense_cents = totals["expense_cents"]
    return {
        "month": month_value,
        "income": money(income_cents),
        "expenses": money(expense_cents),
        "balance": money(income_cents - expense_cents),
        "categories": category_summary,
    }
