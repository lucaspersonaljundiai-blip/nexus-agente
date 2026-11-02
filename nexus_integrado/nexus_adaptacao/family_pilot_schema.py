"""Read-only runtime schema boundary. No connections, commits or migrations."""
from functools import wraps


class PilotSchemaUnavailable(RuntimeError):
    """Deployment schema is absent/incompatible; never acknowledge success."""


def schema_boundary(function):
    """Translate only PostgreSQL missing table/column errors.

    Does not swallow failures or repair the database. Transaction owners must
    roll back on this exception, exactly as for the original database error.
    """
    @wraps(function)
    def checked(*args, **kwargs):
        try:
            return function(*args, **kwargs)
        except Exception as error:
            if getattr(error, "sqlstate", None) in ("42P01", "42703"):
                raise PilotSchemaUnavailable(
                    "Family pilot schema unavailable; explicit migration required"
                ) from error
            raise
    return checked


@schema_boundary
def require_runtime_schema(cur, *, capture_confirmation=False, episodes_enabled=False):
    """Check required relations/columns read-only, before any ACK or mutation.

    WHERE FALSE avoids reading participant data. PostgreSQL resolves every
    relation/column and retains its normal access-share locks to transaction
    end. This is NOT a certification of types, constraints or privileges;
    those remain migration/isolated-PostgreSQL acceptance responsibilities.
    """
    cur.execute("""SELECT
        s.clinic_id,s.contact_digest,s.stage,s.motive,s.visit_kind,s.exams,
        s.exam_kind,s.selected_slot,s.offer_snapshot,
        b.clinic_id,b.slot_id,b.contact_digest,b.role,b.motive,b.visit_kind,
        b.exams,b.exam_kind,
        e.clinic_id,e.event_digest,e.sender_digest,e.reply_text,e.reply_payload,
        e.delivery_state,
        m.clinic_id,m.event_digest,m.provider_state,
        w.clinic_id,w.opens_at,w.closes_at,
        a.clinic_id,a.event_digest,a.role,a.event_kind,a.outcome,
        r.clinic_id,r.provider_ref,r.event_digest,
        d.clinic_id,d.provider_ref,d.provider_state,
        c.clinic_id,c.contact_digest,c.role,c.consent_confirmed
        FROM nexus_family_pilot_sessions s
        CROSS JOIN nexus_family_pilot_bookings b
        CROSS JOIN nexus_family_pilot_events e
        CROSS JOIN nexus_family_pilot_meta_statuses m
        CROSS JOIN nexus_family_pilot_window w
        CROSS JOIN nexus_family_pilot_audit a
        CROSS JOIN nexus_family_reply_refs r
        CROSS JOIN nexus_family_reply_receipts d
        CROSS JOIN nexus_family_pilot_contacts c
        WHERE FALSE""")
    if capture_confirmation:
        cur.execute("""SELECT confirmation_event_digest,confirmation_offer_snapshot
            FROM nexus_family_pilot_bookings WHERE FALSE""")


    if episodes_enabled:
        cur.execute("SELECT episode_id FROM nexus_family_pilot_bookings WHERE FALSE")
        cur.execute("SELECT booking_id FROM nexus_family_cancel_confirmations WHERE FALSE")
