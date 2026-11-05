"""Create a fresh local rehearsal DB; never clean rows in the persistent pilot DB."""
from contextlib import contextmanager
from pathlib import Path
import re
import subprocess
import uuid
from urllib.parse import parse_qsl, urlsplit

PREFIX = 'nexus_rehearsal_'
ROLE = 'nexus_pilot_runtime_v1'


def exclusive_name(database):
    if not isinstance(database, str) or not re.fullmatch(PREFIX + r'[0-9a-f]{32}', database):
        raise ValueError('Not an exclusive rehearsal database')


def checked_dsn(dsn, database):
    """Reject libpq query overrides as well as remote/admin/wrong-database URLs."""
    try:
        url = urlsplit(dsn)
        pairs = parse_qsl(url.query, strict_parsing=True)
        params = dict(pairs)
        valid = (url.scheme in ('postgres', 'postgresql')
                 and url.hostname == '127.0.0.1' and url.port in (None, 5432)
                 and url.username == ROLE and url.path == '/' + database
                 and not url.fragment and len(pairs) == len(params)
                 and set(params) <= {'sslmode', 'require_auth', 'connect_timeout'}
                 and params.get('sslmode') == 'require'
                 and params.get('require_auth') == 'scram-sha-256')
    except (TypeError, ValueError):
        valid = False
    if not valid:
        raise ValueError('Expected local restricted TLS/SCRAM configuration')
    return url


def maintenance(query, database='postgres'):
    if database != 'postgres':
        exclusive_name(database)
    result = subprocess.run(
        ['runuser', '-u', 'postgres', '--', 'psql', '-X', '-q', '-At',
         '-v', 'ON_ERROR_STOP=1', '-d', database],
        input=query, text=True, capture_output=True)
    if result.returncode:
        raise RuntimeError('Isolated database maintenance failed; no forced cleanup')
    return result.stdout.strip()


def drop_owned(database, oid):
    exclusive_name(database)
    if type(oid) is not int or oid <= 0:
        raise ValueError('Unsafe cleanup identity')
    observed = maintenance("SELECT oid,pg_get_userbyid(datdba) FROM pg_database WHERE datname='" + database + "';")
    if observed != str(oid) + '|postgres':
        raise RuntimeError('Rehearsal identity changed; database retained')
    # Never FORCE: an unexpected active connection leaves the DB for inspection.
    maintenance('DROP DATABASE ' + database + ';')


@contextmanager
def ephemeral_database(private_dsn):
    url = checked_dsn(private_dsn, 'nexus_pilot_local')
    database = PREFIX + uuid.uuid4().hex
    maintenance('CREATE DATABASE ' + database + ' WITH OWNER postgres TEMPLATE template0;')
    identity = maintenance("SELECT oid,pg_get_userbyid(datdba) FROM pg_database WHERE datname='" + database + "';")
    match = re.fullmatch(r'([0-9]+)\|postgres', identity)
    if not match:
        raise RuntimeError('Cannot verify created database; retained for inspection')
    oid = int(match[1])
    try:
        maintenance('REVOKE ALL ON DATABASE ' + database + ' FROM PUBLIC; GRANT CONNECT ON DATABASE ' + database + ' TO ' + ROLE + ';')
        candidate = Path(__file__).with_name('candidate.sql').read_text()
        guard = "current_database()<>'nexus_pilot_local'"
        if candidate.count(guard) != 1:
            raise RuntimeError('Unexpected candidate guard')
        candidate = candidate.replace(guard, "current_database()<>'" + database + "'")
        maintenance("BEGIN; SET LOCAL lock_timeout='2s'; SET LOCAL statement_timeout='15s';\n" + candidate + '\nCOMMIT;', database)
        yield url._replace(path='/' + database).geturl(), database
    finally:
        drop_owned(database, oid)
