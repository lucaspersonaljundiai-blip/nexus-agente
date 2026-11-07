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
CREATE TABLE IF NOT EXISTS nia_budget_confirmations (
    operation_id TEXT PRIMARY KEY REFERENCES nia_budget_reservations(operation_id),
    amount_micro BIGINT NOT NULL CHECK (amount_micro >= 0),
    evidence_ref TEXT NOT NULL,
    confirmed_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
"""

class BudgetExceeded(RuntimeError):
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

def reserve_postgres_atomic(connection_factory, *, operation_id, amount_micro_usd, limit_micro_usd):
    """Own the transaction lifecycle: commit success, rollback errors, close.

    The factory must return a dedicated connection with autocommit=False.
    Do not retry an ambiguous COMMIT blindly; reconcile by operation_id first.
    """
    connection = connection_factory()
    try:
        result = reserve_postgres(connection, operation_id=operation_id,
                                  amount_micro_usd=amount_micro_usd,
                                  limit_micro_usd=limit_micro_usd)
        connection.commit()
        return result
    except BaseException:
        try:
            connection.rollback()
        except Exception:
            pass
        raise
    finally:
        connection.close()
