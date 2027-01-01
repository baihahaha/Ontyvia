"""Simulated payment and dispatch systems."""

import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation

from ontyvia.grounding.deployment import ExecutionAdapter, ExecutionResult

OPEN = ("requested", "driving")  # rides that have not ended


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
        payments = db.execute("SELECT id, amount FROM payments WHERE order_ref=?", (p["order"].key[0],)).fetchall()
        if len(payments) != 1:
            return ExecutionResult("failed", message="The order does not have exactly one payment.")
        payment, paid = payments[0]
        refunds = db.execute("SELECT amount FROM refunds WHERE payment_id=?", (payment,)).fetchall()
        try:
            paid, *refunded = (Decimal(str(x)) for x in (paid, *(r[0] for r in refunds)))
        except InvalidOperation:
            paid, refunded = Decimal("NaN"), []
        if not all(x.is_finite() for x in (p["amount"], paid, *refunded)):
            return ExecutionResult("failed", message="An amount is not a valid number, so nothing was refunded.")
        if not 0 < p["amount"] <= paid - sum(refunded):
            return ExecutionResult("failed", failure="ExceedsRefundable")
        refund = f"RF-{db.execute('SELECT COUNT(*) FROM refunds').fetchone()[0] + 1}"
        db.execute("INSERT INTO refunds VALUES (?,?,?,?,?)", (refund, payment, str(p["amount"]),
                                                              datetime.now(UTC).isoformat(), request.idempotency_key))
        return ExecutionResult("succeeded", output=refund)


class DispatchSystem(_Sqlite):
    file = "ride.db"
    guarantees = {"consumer.ride.ReassignDriver": {"consumer.ride.RideIsOpen", "consumer.ride.DriverIsAvailable"}}

    def apply(self, db, request):
        ride, driver = request.parameters["ride"].key[0], request.parameters["driver"].key[0]
        db.execute("CREATE TABLE IF NOT EXISTS requests (request_key TEXT PRIMARY KEY)")
        if db.execute("SELECT 1 FROM requests WHERE request_key=?", (request.idempotency_key,)).fetchone():
            return ExecutionResult("succeeded")  # already done, whatever has happened to the ride since
        current, status = db.execute("SELECT driver_id, status FROM rides WHERE ride_id=?", (ride,)).fetchone()
        if status not in OPEN:
            return ExecutionResult("failed", message="This ride has already ended.")
        if not db.execute("UPDATE drivers SET is_free=0 WHERE driver_id=? AND is_free=1", (driver,)).rowcount:
            return ExecutionResult("failed", failure="DriverUnavailable")
        db.execute("UPDATE drivers SET is_free=1 WHERE driver_id=?", (current,))
        db.execute("UPDATE rides SET driver_id=? WHERE ride_id=?", (driver, ride))
        db.execute("INSERT INTO requests VALUES (?)", (request.idempotency_key,))
        return ExecutionResult("succeeded")
