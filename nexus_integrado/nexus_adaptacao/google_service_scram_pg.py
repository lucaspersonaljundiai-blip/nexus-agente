"""Per-connection SCRAM evidence for the trusted application composition.

No request-level proof flags, historic diagnostic cache, credentials lookup or
connection on import. The private registry binds evidence to concrete live
connections; it is not a sandbox against hostile code in this Python process.
"""
from weakref import WeakKeyDictionary
import psycopg
from psycopg.conninfo import conninfo_to_dict

_live = WeakKeyDictionary()


class _ScramConnection(psycopg.Connection):
    def close(self):
        _live.pop(self, None)
        return super().close()

    def __repr__(self):
        return '_ScramConnection(<protected custody>)'


def connect_service(dsn, **options):
    """Fresh connection, explicit configured user, no authentication fallback.

    Trusted host options retain existing TLS/timeout/transaction policy. URI or
    option values cannot relax require_auth. libpq enforces the full challenge
    before a connection can be registered or returned.
    """
    conn = None
    try:
        if psycopg.pq.version() < 160000:
            raise ValueError()
        psycopg.pq.Conninfo.parse(b'require_auth=scram-sha-256')
        expected = conninfo_to_dict(dsn, **options).get('user')
        if type(expected) is not str or not expected:
            raise ValueError()
        conn = _ScramConnection.connect(dsn, **dict(options, require_auth='scram-sha-256'))
        if type(conn) is not _ScramConnection or conn.closed or conn.info.user != expected:
            raise ValueError()
        _live[conn] = expected
        return conn
    except Exception:
        if conn is not None:
            conn.close()
        raise PermissionError('SCRAM service connection unavailable') from None


def _expected_scram_role(cursor):
    """Only the factory's live concrete connection supplies md5-HBA evidence."""
    if type(cursor) is not psycopg.Cursor or cursor.closed:
        return None
    conn = cursor.connection
    if type(conn) is not _ScramConnection or conn.closed:
        return None
    return _live.get(conn)
