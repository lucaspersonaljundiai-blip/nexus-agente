"""Explicit family-pilot schema migration; NOT a startup/request hook.

The authorized operator owns the transaction and commits only after success.
This module never opens connections, imports credentials or runs on import.
Contact enrollment and optional confirmation-capture schema remain separate.
"""
def install_schema(cur) -> None:
    """Idempotently provision the base runtime schema and legacy offer columns.

    Call only during an authorized maintenance window with runtime workers
    stopped. Caller must roll back the whole transaction on any error.
    """
    from .family_pilot_pg import (
        _SESSION_SQL, _BOOKING_SQL, _EVENTS_SQL, _META_STATUS_SQL,
        _OFFER_SCHEMA_UPGRADE_SQL, _REPLY_SCHEMA_UPGRADE_SQL,
    )
    from .family_pilot_window import bootstrap
    from .family_pilot_receipts import install_schema as install_receipts

    for statement in (_SESSION_SQL, _BOOKING_SQL, _EVENTS_SQL, _META_STATUS_SQL,
                      _OFFER_SCHEMA_UPGRADE_SQL, _REPLY_SCHEMA_UPGRADE_SQL):
        cur.execute(statement)
    bootstrap(cur)
    install_receipts(cur)
