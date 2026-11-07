"""Offline SQLite budget reservations for future NIA pilot; no API transport.

Amounts are integer micro-USD. The ledger reserves worst-case cost BEFORE an
external call, so a crash leaves a conservative reservation, never a refund.
Not yet connected to any paid transport. No multi-host guarantees.
"""
from __future__ import annotations
import sqlite3
import os
import time
import uuid

MICRO_USD = 1_000_000

class BudgetExceeded(RuntimeError):
    pass

class PilotBudget:
    def __init__(self, path, *, limit_micro_usd=5 * MICRO_USD):
        if not isinstance(path, str) or not path or path == ":memory:":
            raise ValueError("A durable SQLite file path is required")
        if type(limit_micro_usd) is not int or limit_micro_usd <= 0:
            raise ValueError("Invalid budget limit")
        self.path = path
        self.limit = limit_micro_usd
        self._file_identity = None
        if not os.path.isfile(path):
            raise FileNotFoundError("Budget ledger missing; automatic recreation forbidden")
        with self._connect() as db:
            integrity = db.execute("PRAGMA quick_check").fetchone()
            if integrity is None or integrity[0] != "ok":
                raise ValueError("Budget ledger integrity check failed")
            required = {"budget_config", "reservations", "confirmed_costs"}
            existing = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if not required.issubset(existing):
                raise ValueError("Budget ledger schema missing")
            row = db.execute("SELECT limit_micro FROM budget_config WHERE id=1").fetchone()
            if row is None:
                raise ValueError("Budget ledger not initialized")
            stored = row[0]
            if stored != self.limit:
                raise ValueError("Budget mismatch; refuse silent reset")
            total = db.execute("SELECT COALESCE(SUM(amount_micro), 0) FROM reservations").fetchone()[0]
            if type(total) is not int or total < 0 or total > self.limit:
                raise ValueError("Budget ledger over limit or invalid")
            invalid_cost = db.execute(
                "SELECT COUNT(*) FROM confirmed_costs c "
                "LEFT JOIN reservations r ON r.id=c.id "
                "WHERE r.id IS NULL OR c.amount_micro > r.amount_micro"
            ).fetchone()[0]
            if invalid_cost:
                raise ValueError("Budget ledger cost evidence inconsistent")
        stat = os.stat(self.path, follow_symlinks=False)
        if not os.path.isfile(self.path) or os.path.islink(self.path):
            raise ValueError("Budget ledger must be a regular file, not a symlink")
        self._file_identity = (stat.st_dev, stat.st_ino)

    @classmethod
    def provision_new(cls, path, *, limit_micro_usd=5 * MICRO_USD):
        """Explicit one-time OFFLINE provisioning; never called by runtime startup."""
        if not isinstance(path, str) or not path or path == ":memory:":
            raise ValueError("A durable SQLite file path is required")
        if type(limit_micro_usd) is not int or limit_micro_usd <= 0:
            raise ValueError("Invalid budget limit")
        # Exclusive creation: refuse an existing file, including an old ledger.
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600)
        os.close(fd)
        try:
            with sqlite3.connect(path) as db:
                db.execute("CREATE TABLE budget_config (id INTEGER PRIMARY KEY CHECK(id=1), limit_micro INTEGER NOT NULL)")
                db.execute("CREATE TABLE reservations (id TEXT PRIMARY KEY, amount_micro INTEGER NOT NULL CHECK(amount_micro>0), created_at INTEGER NOT NULL)")
                db.execute("CREATE TABLE confirmed_costs (id TEXT PRIMARY KEY REFERENCES reservations(id), amount_micro INTEGER NOT NULL CHECK(amount_micro>=0), evidence_ref TEXT NOT NULL, confirmed_at INTEGER NOT NULL)")
                db.execute("INSERT INTO budget_config VALUES (1, ?)", (limit_micro_usd,))
            return cls(path, limit_micro_usd=limit_micro_usd)
        except BaseException:
            # Keep the file for manual investigation instead of silently retrying.
            raise

    def _connect(self):
        if not os.path.isfile(self.path):
            raise FileNotFoundError("Budget ledger missing; automatic recreation forbidden")
        if os.path.islink(self.path):
            raise ValueError("Symlink ledger forbidden")
        stat = os.stat(self.path, follow_symlinks=False)
        if self._file_identity is not None and (stat.st_dev, stat.st_ino) != self._file_identity:
            raise RuntimeError("Budget ledger file replaced; fail closed")
        from urllib.parse import quote
        uri = "file:" + quote(os.path.abspath(self.path), safe="/") + "?mode=rw"
        db = sqlite3.connect(uri, uri=True, timeout=5, isolation_level=None)
        db.execute("PRAGMA busy_timeout=5000")
        db.execute("PRAGMA synchronous=FULL")
        # Recheck after opening: detect a path swap during sqlite3.connect.
        # This narrows, but does not eliminate, filesystem TOCTOU races.
        try:
            after = os.stat(self.path, follow_symlinks=False)
            if os.path.islink(self.path) or (
                self._file_identity is not None and
                (after.st_dev, after.st_ino) != self._file_identity
            ) or (after.st_dev, after.st_ino) != (stat.st_dev, stat.st_ino):
                raise RuntimeError("Budget ledger changed during connect; fail closed")
        except BaseException:
            db.close()
            raise
        return db

    def pending_reservations(self):
        """Read-only list for manual reconciliation; never releases money."""
        with self._connect() as db:
            rows = db.execute(
                "SELECT r.id, r.amount_micro, r.created_at, c.amount_micro FROM reservations r LEFT JOIN confirmed_costs c ON c.id=r.id ORDER BY r.created_at, r.id"
            ).fetchall()
        return [{"operation_id": operation_id, "reserved_micro_usd": amount,
                 "created_at": created_at, "status": "unreconciled" if confirmed is None else "cost_recorded",
                 "recorded_cost_micro_usd": confirmed}
                for operation_id, amount, created_at, confirmed in rows]

    def confirm_cost(self, operation_id, amount_micro_usd, *, evidence_ref):
        """Record externally verified cost without releasing reservation capacity.

        Evidence is supplied by the operator; this method cannot verify provider
        billing and deliberately never refunds or frees reserved budget.
        """
        if not isinstance(operation_id, str) or not operation_id:
            raise ValueError("Invalid operation ID")
        if type(amount_micro_usd) is not int or amount_micro_usd < 0:
            raise ValueError("Invalid confirmed cost")
        if not isinstance(evidence_ref, str) or not evidence_ref.strip() or len(evidence_ref) > 256:
            raise ValueError("Evidence reference required")
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                reservation = db.execute("SELECT amount_micro FROM reservations WHERE id=?", (operation_id,)).fetchone()
                if reservation is None:
                    raise ValueError("Unknown reservation")
                if amount_micro_usd > reservation[0]:
                    raise ValueError("Cost exceeds reservation; reconciliation required")
                existing = db.execute("SELECT amount_micro, evidence_ref FROM confirmed_costs WHERE id=?", (operation_id,)).fetchone()
                if existing is not None:
                    if existing != (amount_micro_usd, evidence_ref):
                        raise ValueError("Conflicting cost evidence")
                else:
                    db.execute("INSERT INTO confirmed_costs VALUES (?,?,?,?)",
                               (operation_id, amount_micro_usd, evidence_ref, int(time.time())))
                db.execute("COMMIT")
            except BaseException:
                db.execute("ROLLBACK")
                raise

    def cost_summary(self):
        """Local evidence summary; not an OpenAI billing statement."""
        with self._connect() as db:
            confirmed = db.execute("SELECT COALESCE(SUM(amount_micro),0) FROM confirmed_costs").fetchone()[0]
            pending = db.execute("SELECT COUNT(*) FROM reservations WHERE id NOT IN (SELECT id FROM confirmed_costs)").fetchone()[0]
            reserved = db.execute("SELECT COALESCE(SUM(amount_micro),0) FROM reservations").fetchone()[0]
        return {"confirmed_micro_usd": confirmed,
                "reserved_micro_usd": reserved,
                "unreconciled_operations": pending}

    def reserved_micro_usd(self):
        with self._connect() as db:
            return db.execute("SELECT COALESCE(SUM(amount_micro),0) FROM reservations").fetchone()[0]

    def reserve(self, amount_micro_usd, *, operation_id=None):
        if type(amount_micro_usd) is not int or amount_micro_usd <= 0:
            raise ValueError("Reservation must be positive integer micro-USD")
        if amount_micro_usd > self.limit:
            raise BudgetExceeded("Reservation exceeds budget")
        operation_id = operation_id or str(uuid.uuid4())
        if not isinstance(operation_id, str) or not operation_id or len(operation_id) > 128:
            raise ValueError("Invalid operation ID")
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                existing = db.execute("SELECT amount_micro FROM reservations WHERE id=?", (operation_id,)).fetchone()
                if existing is not None:
                    if existing[0] != amount_micro_usd:
                        raise ValueError("Conflicting reservation ID")
                    db.execute("COMMIT")
                    return operation_id
                spent = db.execute("SELECT COALESCE(SUM(amount_micro),0) FROM reservations").fetchone()[0]
                if spent + amount_micro_usd > self.limit:
                    raise BudgetExceeded("Budget exhausted")
                db.execute("INSERT INTO reservations VALUES (?,?,?)", (operation_id, amount_micro_usd, int(time.time())))
                db.execute("COMMIT")
                return operation_id
            except BaseException:
                db.execute("ROLLBACK")
                raise
