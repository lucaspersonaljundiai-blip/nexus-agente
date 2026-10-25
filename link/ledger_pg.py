"""Isolated PostgreSQL ledger adapter; no DB connections on import.

Requires reviewed dedicated schema, psycopg 3 and authenticated transport.
"""
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import Callable

from worker_contract import Lease, WorkerEvent

def unix_seconds(value: datetime) -> int:
    if value is None or value.tzinfo is None:
        raise ValueError("timezone_required")
    return int(value.timestamp())

@dataclass
class PgTransaction:
    conn: object

    def receipt(self, event_id: str) -> str | None:
        row = self.conn.execute(
            "SELECT digest FROM link_event_receipts WHERE event_id=%s FOR UPDATE",
            (event_id,)).fetchone()
        return row[0] if row else None

    def lease(self, task_id: str) -> Lease | None:
        row = self.conn.execute(
            """SELECT task_id,agent_id,attempt,lease_until,state,last_timestamp
               FROM link_tasks WHERE task_id=%s FOR UPDATE""",
            (task_id,)).fetchone()
        if row is None:
            return None
        task_id, agent_id, attempt, until, state, last_timestamp = row
        return Lease(task_id, agent_id, attempt, unix_seconds(until),
                     state, last_timestamp)

    def record(self, event: WorkerEvent, lease: Lease) -> None:
        result = self.conn.execute(
            """UPDATE link_tasks SET state=%s,lease_until=to_timestamp(%s),
                      last_timestamp=%s,updated_at=clock_timestamp()
               WHERE task_id=%s AND agent_id=%s AND attempt=%s
                 AND state IN ('claimed','running')""",
            (lease.status, lease.lease_until, lease.last_timestamp,
             lease.task_id, lease.agent_id, lease.attempt))
        if result.rowcount != 1:
            raise RuntimeError("lease_update_conflict")
        self.conn.execute(
            """INSERT INTO link_event_receipts(event_id,digest,task_id)
               VALUES (%s,%s,%s)""",
            (event.event_id, event.digest(), event.task_id))

class PgLedger:
    def __init__(self, connect: Callable):
        self.connect = connect

    @contextmanager
    def transaction(self):
        with self.connect() as conn:
            with conn.transaction():
                yield PgTransaction(conn)
