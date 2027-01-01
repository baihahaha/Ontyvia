"""Simulated external systems. Ontyvia calls them; it does not contain them."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from ontyvia.core.expr import UNKNOWN
from ontyvia.grounding.deployment import ExecutionAdapter, ExecutionRequest, ExecutionResult

HIGH_RISK = {"KP", "IR", "SY"}


class RiskSystem(ExecutionAdapter):
    """Owns risk cases. Enforces 'one open case per customer' in its own transaction."""

    guarantees = {"banking.risk.CreateRiskCase": {"banking.risk.NoOpenCase"}}

    def __init__(self, data_dir: Path):
        self.path = data_dir / "risk_system.db"

    def execute(self, request: ExecutionRequest) -> ExecutionResult:
        customer = request.parameters["customer"].key[0]
        with closing(sqlite3.connect(self.path, isolation_level=None, timeout=10)) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                done = db.execute("SELECT case_no FROM requests WHERE request_key=?", (request.idempotency_key,)).fetchone()
                if done:
                    db.execute("COMMIT")
                    return ExecutionResult("succeeded", output=done[0])
                if db.execute("SELECT 1 FROM cases WHERE customer_id=? AND status<>'closed'", (customer,)).fetchone():
                    db.execute("ROLLBACK")
                    return ExecutionResult("failed", failure="DuplicateCase", message="An open case already exists.")
                number = db.execute("SELECT COUNT(*) FROM cases").fetchone()[0] + 1
                case = f"RC-{number:04d}"
                db.execute("INSERT INTO cases VALUES (?,?,?,?,?)",
                           (case, customer, request.parameters["reason"], "open", datetime.now(UTC).isoformat()))
                db.executemany("INSERT INTO case_transactions VALUES (?,?)",
                               [(case, t.key[0]) for t in request.parameters["transactions"]])
                db.execute("INSERT INTO requests VALUES (?,?)", (request.idempotency_key, case))
                db.execute("COMMIT")
            except BaseException:
                if db.in_transaction:
                    db.execute("ROLLBACK")
                raise
        return ExecutionResult("succeeded", output=case)


class InvestmentSystem(ExecutionAdapter):
    guarantees = {"banking.investment.SubmitInvestmentOrder": {"banking.investment.PositiveAmount"}}

    def __init__(self, data_dir: Path):
        self.path = data_dir / "investment_system.db"

    def execute(self, request: ExecutionRequest) -> ExecutionResult:
        p = request.parameters
        if not p["amount"].is_finite() or p["amount"] <= 0:
            return ExecutionResult("failed", failure="InvalidAmount")
        with closing(sqlite3.connect(self.path, isolation_level=None, timeout=10)) as db:
            db.execute("BEGIN IMMEDIATE")
            done = db.execute("SELECT order_no FROM orders WHERE request_key=?", (request.idempotency_key,)).fetchone()
            order = done[0] if done else f"IO-{db.execute('SELECT COUNT(*) FROM orders').fetchone()[0] + 1:04d}"
            if not done:
                db.execute("INSERT INTO orders VALUES (?,?,?,?,?,?)",
                           (order, p["customer"].key[0], p["product"].key[0], str(p["amount"]), "submitted",
                            request.idempotency_key))
            db.execute("COMMIT")
        return ExecutionResult("succeeded", output=order)


def score_customer_risk(ctx, customer):
    """Stand-in for an external scoring model."""
    accounts = ctx.traverse([customer], "banking.shared.Customer", "owns")
    transactions = ctx.traverse(list(accounts), "banking.shared.Account", "contains")
    if not accounts.complete or not transactions.complete:
        return UNKNOWN
    ctx.prefetch(list(transactions))
    score = 0
    for t in transactions:
        amount = ctx.property(t, t.type, "amount")
        country = ctx.property(t, t.type, "counterpartyCountry")
        if amount is UNKNOWN or country is UNKNOWN:
            return UNKNOWN
        score += (40 if country in HIGH_RISK else 0) + (15 if amount >= 10_000 else 0)
    return min(score, 100)
