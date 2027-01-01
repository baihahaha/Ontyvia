"""Simulated payment and dispatch systems."""

import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from decimal import Decimal

from ontyvia.grounding.deployment import ExecutionAdapter, ExecutionResult


class _Sqlite(ExecutionAdapter):
    file = ""

    def __init__(self, data_dir):
        self.path = data_dir / self.file

    def execute(self, request):
        with closing(sqlite3.connect(self.path, isolation_level=None, timeout=10)) as db:
            db.execute("BEGIN IMMEDIATE")
            result = self.apply(db, request)
            db.execute("COMMIT" if result.status == "succeeded" else "ROLLBACK")
        return result


class PaymentSystem(_Sqlite):
    file = "payments.db"
    guarantees = {"consumer.shared.RequestRefund": {"consumer.shared.WithinRefundableAmount"}}

    def apply(self, db, request):
        done = db.execute("SELECT id FROM refunds WHERE request_key=?", (request.idempotency_key,)).fetchone()
        if done:
            return ExecutionResult("succeeded", output=done[0])
        p = request.parameters
        payment, amount = db.execute("SELECT id, amount FROM payments WHERE order_ref=?", (p["order"].key[0],)).fetchone()
        refunded = sum(Decimal(str(r[0])) for r in db.execute("SELECT amount FROM refunds WHERE payment_id=?", (payment,)))
        if p["amount"] > Decimal(str(amount)) - refunded:
            return ExecutionResult("failed", failure="ExceedsRefundable")
        refund = f"RF-{db.execute('SELECT COUNT(*) FROM refunds').fetchone()[0] + 1}"
        db.execute("INSERT INTO refunds VALUES (?,?,?,?,?)", (refund, payment, str(p["amount"]),
                                                              datetime.now(UTC).isoformat(), request.idempotency_key))
        return ExecutionResult("succeeded", output=refund)


class DispatchSystem(_Sqlite):
    """Guarantees nothing: it does not remember request keys or check whether a ride is still open."""

    file = "ride.db"

    def apply(self, db, request):
        ride, driver = request.parameters["ride"].key[0], request.parameters["driver"].key[0]
        current = db.execute("SELECT driver_id FROM rides WHERE ride_id=?", (ride,)).fetchone()[0]
        if current == driver:
            return ExecutionResult("succeeded")
        if not db.execute("UPDATE drivers SET is_free=0 WHERE driver_id=? AND is_free=1", (driver,)).rowcount:
            return ExecutionResult("failed", failure="DriverUnavailable")
        db.execute("UPDATE drivers SET is_free=1 WHERE driver_id=?", (current,))
        db.execute("UPDATE rides SET driver_id=? WHERE ride_id=?", (driver, ride))
        return ExecutionResult("succeeded")
