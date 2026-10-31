"""Read driver state without SQL. Never repair or commit a supplied connection.

The caller must dedicate the connection exclusively to this maintenance attempt;
IDLE at public transaction boundaries rejects pre-existing caller transactions.
This is not proof against hostile/concurrent use of the same Python connection.
"""
from enum import IntEnum


def require_transactional(conn, *, idle=False):
    try:
        if conn.autocommit is not False or conn.closed is not False:
            raise ValueError()
        status = conn.info.transaction_status
        allowed = {(0, 'IDLE')} if idle else {(0, 'IDLE'), (2, 'INTRANS')}
        if not isinstance(status, IntEnum) or (int(status), status.name) not in allowed:
            raise ValueError()
    except Exception:
        raise PermissionError('Dedicated transactional connection required; no SQL attempted') from None
