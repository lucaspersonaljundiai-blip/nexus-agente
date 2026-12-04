"""Read-only expiry alarm for the isolated Calendar write policy.

It never renews, approves, writes or calls a provider: it reads only ``valid_until``, ``paused`` and
``revoked`` of the policy row (no ciphertext, no tokens) and returns/logs how long is left, so the owner is
warned before the 24h window closes. Renewal stays a separate, explicitly owner-approved act.
"""
from datetime import datetime, timedelta, timezone

from .v8_calendar_policy_renewal import POLICY, _context, _owner_identity, _database_now, _time

WARN_AT = timedelta(hours=6)


def classify(valid_until, now, paused=False, revoked=False, warn_at=WARN_AT):
    """Pure decision. Returns (status, hours_left or None)."""
    if revoked:
        return 'POLICY_REVOKED', None
    if paused:
        return 'POLICY_PAUSED', None
    left = valid_until - now
    if left <= timedelta(0):
        return 'POLICY_EXPIRED', 0.0
    hours = round(left.total_seconds() / 3600, 1)
    return ('POLICY_EXPIRES_SOON' if left <= warn_at else 'POLICY_VALID'), hours


def check(connect, env, log=print):
    """One read-only look. Never raises: any problem is reported as POLICY_WATCH_UNAVAILABLE."""
    conn = None
    try:
        context = _context(env)
        conn = connect()
        with conn.cursor() as cur:
            cur.execute('SET TRANSACTION READ ONLY')
            _owner_identity(cur)
            cur.execute('SELECT valid_until,paused,revoked FROM ' + POLICY + ' WHERE binding_hash=%s',
                        (context.locator,))
            row = cur.fetchone()
            if row is None:
                result = ('POLICY_MISSING', None)
            else:
                result = classify(_time(row[0]), _database_now(cur), bool(row[1]), bool(row[2]))
        status, hours = result
    except Exception:
        status, hours = 'POLICY_WATCH_UNAVAILABLE', None
    finally:
        if conn is not None:
            try:
                conn.rollback()
            except Exception:
                status, hours = 'POLICY_WATCH_UNAVAILABLE', None
            finally:
                try:
                    conn.close()
                except Exception:
                    status, hours = 'POLICY_WATCH_UNAVAILABLE', None
    try:
        log('V8_%s%s' % (status, '' if hours is None else '_%sH' % hours))
    except Exception:
        # A logging failure must not interrupt the operational worker.
        status, hours = 'POLICY_WATCH_UNAVAILABLE', None
    return dict(status=status, hours_left=hours, writes=0, provider_requests=0)


if __name__ == '__main__':   # python -m scripts.v8_policy_expiry_watch  (run on the worker, read-only)
    import os
    from .v6_private_pilot_runtime import owner_connection
    check(lambda: owner_connection(os.environ), os.environ)
