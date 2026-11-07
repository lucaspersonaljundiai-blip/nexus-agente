"""PostgreSQL budget ledger proposal: SQL contract only, never connects to a DB.

All amounts use integer micro-USD. One ledger row is locked with FOR UPDATE
before accepting a new reservation. Schema is for a disposable test database,
not a production migration. Caller must enforce one authoritative database.
"""
SCHEMA = """
CREATE TABLE IF NOT EXISTS nia_budget_config (
    id SMALLINT PRIMARY KEY CHECK (id = 1),
    limit_micro BIGINT NOT NULL CHECK (limit_micro > 0)
);
CREATE TABLE IF NOT EXISTS nia_budget_reservations (
    operation_id TEXT PRIMARY KEY,
    amount_micro BIGINT NOT NULL CHECK (amount_micro > 0),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE TABLE IF NOT EXISTS nia_budget_dispatches (
    operation_id TEXT PRIMARY KEY REFERENCES nia_budget_reservations(operation_id),
    claimed_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE TABLE IF NOT EXISTS nia_budget_confirmations (
    operation_id TEXT PRIMARY KEY REFERENCES nia_budget_reservations(operation_id),
    amount_micro BIGINT NOT NULL CHECK (amount_micro >= 0),
    evidence_ref TEXT NOT NULL,
    confirmed_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
"""

class BudgetExceeded(RuntimeError):
    pass

class CommitOutcomeUnknown(RuntimeError):
    """COMMIT failed without proof of rollback; reconcile on a fresh connection."""
    pass

def reserve_postgres(connection, *, operation_id, amount_micro_usd, limit_micro_usd):
    """DB-API cursor contract; caller owns transaction and must commit on success.

    Requires a pre-provisioned config row. On any failure caller MUST rollback.
    No network connection is opened here. Do not use autocommit.
    """
    if not isinstance(operation_id, str) or not operation_id or len(operation_id)>128:
        raise ValueError("Invalid operation ID")
    if type(amount_micro_usd) is not int or amount_micro_usd <= 0:
        raise ValueError("Invalid amount")
    if type(limit_micro_usd) is not int or limit_micro_usd <= 0:
        raise ValueError("Invalid budget limit")
    if getattr(connection, "autocommit", None) is not False:
        raise ValueError("Explicit transaction required")
    with connection.cursor() as cur:
        cur.execute("SELECT limit_micro FROM nia_budget_config WHERE id=1 FOR UPDATE")
        row=cur.fetchone()
        if row is None or row[0] != limit_micro_usd:
            raise ValueError("Missing or mismatched global budget")
        cur.execute("SELECT amount_micro FROM nia_budget_reservations WHERE operation_id=%s", (operation_id,))
        existing=cur.fetchone()
        if existing is not None:
            if existing[0] != amount_micro_usd:
                raise ValueError("Conflicting reservation")
            return operation_id
        cur.execute("SELECT COALESCE(SUM(amount_micro),0) FROM nia_budget_reservations")
        total=cur.fetchone()[0]
        if total + amount_micro_usd > limit_micro_usd:
            raise BudgetExceeded("Budget exhausted")
        cur.execute("INSERT INTO nia_budget_reservations (operation_id,amount_micro) VALUES (%s,%s)",
                    (operation_id,amount_micro_usd))
    return operation_id

def inspect_reservation(connection_factory, *, operation_id):
    """Read committed state using a fresh connection; does not retry writes."""
    if not isinstance(operation_id, str) or not operation_id or len(operation_id) > 128:
        raise ValueError("Invalid operation ID")
    connection = connection_factory()
    try:
        if getattr(connection, "autocommit", None) is not False:
            raise ValueError("Explicit transaction required")
        with connection.cursor() as cur:
            cur.execute(
                "SELECT amount_micro FROM nia_budget_reservations WHERE operation_id=%s",
                (operation_id,))
            row = cur.fetchone()
        connection.rollback()  # Close the read transaction without changing data.
        return None if row is None else row[0]
    finally:
        connection.close()


def reserve_postgres_atomic(connection_factory, *, operation_id, amount_micro_usd, limit_micro_usd):
    """Commit on success; rollback on pre-commit failure.

    Any exception *during* COMMIT is ambiguous: never retry the reservation
    automatically. Reconcile via inspect_reservation using a fresh connection.
    """
    connection = connection_factory()
    commit_started = False
    try:
        result = reserve_postgres(connection, operation_id=operation_id,
                                  amount_micro_usd=amount_micro_usd,
                                  limit_micro_usd=limit_micro_usd)
        commit_started = True
        connection.commit()
        return result
    except BaseException as error:
        if commit_started:
            # Even a subsequent rollback cannot prove whether COMMIT succeeded.
            raise CommitOutcomeUnknown(
                "COMMIT outcome unknown; inspect reservation before retry"
            ) from error
        try:
            connection.rollback()
        except Exception:
            pass
        raise
    finally:
        connection.close()

def reconcile_commit_outcome(connection_factory, *, operation_id, amount_micro_usd):
    """Classify ambiguous COMMIT using a fresh committed-state read.

    'committed': exact reservation exists. 'absent': not visible *at read time*;
    never auto-retry because a delayed COMMIT may still finish. 'conflict':
    another amount is stored. Errors propagate and remain fail-closed.
    """
    if type(amount_micro_usd) is not int or amount_micro_usd <= 0:
        raise ValueError("Invalid amount")
    recorded = inspect_reservation(connection_factory, operation_id=operation_id)
    if recorded is None:
        return "absent"
    if recorded != amount_micro_usd:
        return "conflict"
    return "committed"

def claim_draft_once(connection_factory, *, operation_id):
    """Durable at-most-once claim, committed before invoking draft adapter.

    On ambiguous COMMIT, never invoke adapter or retry the claim.
    """
    if not isinstance(operation_id, str) or not operation_id or len(operation_id) > 128:
        raise ValueError("Invalid operation ID")
    connection = connection_factory()
    commit_started = False
    try:
        if getattr(connection, "autocommit", None) is not False:
            raise ValueError("Explicit transaction required")
        with connection.cursor() as cur:
            cur.execute(
                "INSERT INTO nia_budget_dispatches (operation_id) "
                "SELECT operation_id FROM nia_budget_reservations WHERE operation_id=%s "
                "ON CONFLICT (operation_id) DO NOTHING RETURNING operation_id",
                (operation_id,))
            claimed = cur.fetchone()
        if claimed is None:
            raise RuntimeError("Draft already claimed or reservation missing")
        commit_started = True
        connection.commit()
        return operation_id
    except BaseException as error:
        if commit_started:
            raise CommitOutcomeUnknown(
                "Draft claim COMMIT outcome unknown; never dispatch automatically"
            ) from error
        try:
            connection.rollback()
        except Exception:
            pass
        raise
    finally:
        connection.close()

def record_verified_cost(connection_factory, *, operation_id, amount_micro_usd, evidence_ref):
    """Store operator-verified external billing evidence; never release budget.

    Evidence authenticity is an operator responsibility; this does not query
    OpenAI billing. All changes use a single PostgreSQL transaction.
    """
    if not isinstance(operation_id, str) or not operation_id or len(operation_id)>128:
        raise ValueError("Invalid operation ID")
    if type(amount_micro_usd) is not int or amount_micro_usd < 0:
        raise ValueError("Invalid cost")
    if not isinstance(evidence_ref, str) or not evidence_ref.strip() or len(evidence_ref)>256:
        raise ValueError("External billing evidence reference required")
    connection=connection_factory()
    commit_started=False
    try:
        if getattr(connection,"autocommit",None) is not False:
            raise ValueError("Explicit transaction required")
        with connection.cursor() as cur:
            cur.execute("SELECT amount_micro FROM nia_budget_reservations WHERE operation_id=%s FOR UPDATE",
                        (operation_id,))
            reservation=cur.fetchone()
            if reservation is None:
                raise ValueError("Unknown reservation")
            if amount_micro_usd > reservation[0]:
                raise ValueError("Actual cost exceeds reserved ceiling; halt and investigate")
            cur.execute("SELECT amount_micro,evidence_ref FROM nia_budget_confirmations WHERE operation_id=%s",
                        (operation_id,))
            existing=cur.fetchone()
            if existing is not None:
                if existing != (amount_micro_usd,evidence_ref):
                    raise ValueError("Conflicting billing evidence")
            else:
                cur.execute("INSERT INTO nia_budget_confirmations (operation_id,amount_micro,evidence_ref) VALUES (%s,%s,%s)",
                            (operation_id,amount_micro_usd,evidence_ref))
        commit_started=True
        connection.commit()
        return operation_id
    except BaseException as error:
        if commit_started:
            raise CommitOutcomeUnknown("Billing evidence COMMIT uncertain; reconcile manually") from error
        try:
            connection.rollback()
        except Exception:
            pass
        raise
    finally:
        connection.close()

def budget_reconciliation_report(connection_factory, *, limit_micro_usd):
    """Read-only conservative summary; not a provider billing statement."""
    if type(limit_micro_usd) is not int or limit_micro_usd <= 0:
        raise ValueError("Invalid limit")
    connection=connection_factory()
    try:
        if getattr(connection,"autocommit",None) is not False:
            raise ValueError("Explicit transaction required")
        with connection.cursor() as cur:
            cur.execute("SELECT limit_micro FROM nia_budget_config WHERE id=1")
            config=cur.fetchone()
            if config is None or config[0] != limit_micro_usd:
                raise ValueError("Global budget mismatch")
            cur.execute(
                "SELECT COALESCE(SUM(r.amount_micro),0), "
                "COALESCE(SUM(c.amount_micro),0), "
                "COUNT(*) FILTER (WHERE c.operation_id IS NULL) "
                "FROM nia_budget_reservations r "
                "LEFT JOIN nia_budget_confirmations c ON c.operation_id=r.operation_id"
            )
            reserved, confirmed, pending=cur.fetchone()
        connection.rollback()
        if reserved > limit_micro_usd or confirmed > reserved:
            raise ValueError("Inconsistent budget evidence")
        return {
            "reserved_micro_usd":reserved,
            "confirmed_micro_usd":confirmed,
            "unreconciled_operations":pending,
            "remaining_capacity_micro_usd":limit_micro_usd-reserved,
            "provider_billing_verified":False,
        }
    finally:
        connection.close()

def list_unreconciled_operations(connection_factory, *, limit=100):
    """Read-only queue for manual evidence verification; no provider access."""
    if type(limit) is not int or limit < 1 or limit > 1000:
        raise ValueError("Invalid page limit")
    connection=connection_factory()
    try:
        if getattr(connection,"autocommit",None) is not False:
            raise ValueError("Explicit transaction required")
        with connection.cursor() as cur:
            cur.execute(
                "SELECT r.operation_id,r.amount_micro "
                "FROM nia_budget_reservations r "
                "LEFT JOIN nia_budget_confirmations c ON c.operation_id=r.operation_id "
                "WHERE c.operation_id IS NULL "
                "ORDER BY r.created_at,r.operation_id LIMIT %s", (limit,))
            rows=cur.fetchall()
        connection.rollback()
        return [{"operation_id":op,"reserved_micro_usd":amount} for op,amount in rows]
    finally:
        connection.close()

def audit_budget_integrity(connection_factory, *, limit_micro_usd):
    """Read-only integrity gate; any mismatch blocks external transport."""
    if type(limit_micro_usd) is not int or limit_micro_usd <= 0:
        raise ValueError("Invalid limit")
    connection=connection_factory()
    try:
        if getattr(connection,"autocommit",None) is not False:
            raise ValueError("Explicit transaction required")
        with connection.cursor() as cur:
            cur.execute("SELECT limit_micro FROM nia_budget_config WHERE id=1 FOR SHARE")
            config=cur.fetchone()
            if config is None or config[0] != limit_micro_usd:
                raise ValueError("Global budget mismatch")
            cur.execute("SELECT COALESCE(SUM(amount_micro),0) FROM nia_budget_reservations")
            reserved=cur.fetchone()[0]
            cur.execute(
                "SELECT COUNT(*) FROM nia_budget_confirmations c "
                "JOIN nia_budget_reservations r ON r.operation_id=c.operation_id "
                "WHERE c.amount_micro>r.amount_micro"
            )
            invalid_costs=cur.fetchone()[0]
            cur.execute(
                "SELECT COUNT(*) FROM nia_budget_dispatches d "
                "LEFT JOIN nia_budget_reservations r ON r.operation_id=d.operation_id "
                "WHERE r.operation_id IS NULL"
            )
            orphan_dispatches=cur.fetchone()[0]
        connection.rollback()
        if reserved < 0 or reserved > limit_micro_usd or invalid_costs or orphan_dispatches:
            raise ValueError("Budget ledger integrity failed")
        return {"valid":True,"reserved_micro_usd":reserved,
                "remaining_capacity_micro_usd":limit_micro_usd-reserved}
    finally:
        connection.close()

def preview_budget_stop(connection_factory, *, next_reservation_micro_usd,
                        limit_micro_usd=5_000_000):
    """Read-only preflight for operator notice; never authorizes a paid call.

    Authoritative enforcement remains reserve_postgres_atomic under FOR UPDATE.
    """
    if type(next_reservation_micro_usd) is not int or next_reservation_micro_usd <= 0:
        raise ValueError("Invalid next reservation")
    summary = budget_reconciliation_report(
        connection_factory, limit_micro_usd=limit_micro_usd)
    summary["next_reservation_micro_usd"] = next_reservation_micro_usd
    summary["stop_new_paid_calls"] = (
        next_reservation_micro_usd > summary["remaining_capacity_micro_usd"])
    summary["additional_authorization_required"] = summary["stop_new_paid_calls"]
    return summary
