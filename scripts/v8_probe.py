"""Passive NIA probe: detects stuck messages and a dead receptor. Read-only.

It never sends a message, never writes to the database and never prints
message content, phone numbers or signatures. Only counts and ages leave it.
Every port is injected, so importing or testing it does no I/O.
Active probing (sending a test message) is deliberately NOT implemented here;
it needs a fresh written authorization from the owner for each window.
"""
from datetime import datetime, timezone
import json
import os
import re
import sys

DEADLINE_SECONDS = 60
HEALTH_TIMEOUT_SECONDS = 20
_URL = re.compile(r'https://[a-z0-9.-]+\.onrender\.com/healthz')

# Aggregates only: no raw, signature, digest or session contents are selected.
STUCK_INBOX_SQL = (
    "SELECT count(*), coalesce(extract(epoch FROM now()-min(i.created_at)),0) "
    "FROM nexus_v7_test.v8_session_inbox i "
    "WHERE i.created_at < now()-make_interval(secs => %s) AND NOT EXISTS("
    "SELECT 1 FROM nexus_v7_test.v8_session_events e "
    "WHERE e.session_id=i.session_id AND e.inbox_event_digest=i.event_digest)")
STUCK_OUTBOX_SQL = (
    "SELECT count(*), coalesce(extract(epoch FROM now()-min(o.created_at)),0) "
    "FROM nexus_v7_test.v8_session_outbox o "
    "WHERE o.state IN ('PLANNED','ATTEMPTED','UNKNOWN') "
    "AND o.created_at < now()-make_interval(secs => %s)")


def utcnow():
    return datetime.now(timezone.utc)


def check_health(fetch, url, *, clock=utcnow):
    """fetch(url, timeout) -> HTTP status int. Any failure is a finding."""
    if type(url) is not str or _URL.fullmatch(url) is None:
        return dict(check='RECEPTOR_HEALTH', ok=False, detail='invalid_health_url')
    started = clock()
    try:
        status = fetch(url, HEALTH_TIMEOUT_SECONDS)
    except Exception:
        return dict(check='RECEPTOR_HEALTH', ok=False, detail='unreachable')
    seconds = round((clock() - started).total_seconds(), 1)
    ok = status == 200
    return dict(check='RECEPTOR_HEALTH', ok=ok, detail='ok' if ok else 'http_%s' % status,
                response_seconds=seconds, cold_start_suspected=ok and seconds >= 5)


def check_database(query, *, deadline=DEADLINE_SECONDS):
    """query(sql, params) -> one (count, oldest_age_seconds) row, read-only."""
    findings = []
    for name, sql in (('STUCK_INBOX', STUCK_INBOX_SQL), ('STUCK_OUTBOX', STUCK_OUTBOX_SQL)):
        try:
            count, age = query(sql, (deadline,))
            count, age = int(count), int(float(age))
        except Exception:
            findings.append(dict(check=name, ok=False, detail='query_failed'))
            continue
        findings.append(dict(check=name, ok=count == 0, count=count, oldest_seconds=age,
                             detail='ok' if count == 0 else 'stuck'))
    return findings


def build_report(findings, *, now):
    failed = [f['check'] for f in findings if not f['ok']]
    return dict(version=1, at=now.astimezone(timezone.utc).isoformat(timespec='seconds'),
                status='ALERT' if failed else 'OK', failed=failed, findings=findings)


def render_issue_comment(report):
    lines = ['AGENTE | sonda passiva | %s | %s' % (report['status'], report['at'])]
    for item in report['findings']:
        extra = ''.join(' %s=%s' % (k, item[k]) for k in ('count', 'oldest_seconds', 'response_seconds') if k in item)
        lines.append('- %s: %s (%s)%s' % (item['check'], 'PASS' if item['ok'] else 'FAIL', item['detail'], extra))
    return '\n'.join(lines)


def run(*, query, fetch, health_url, clock=utcnow, deadline=DEADLINE_SECONDS):
    now = clock()
    findings = [check_health(fetch, health_url, clock=clock)]
    findings += check_database(query, deadline=deadline)
    return build_report(findings, now=now)


def _default_ports(env):
    import urllib.request
    import psycopg

    def fetch(url, timeout):
        with urllib.request.urlopen(url, timeout=timeout) as response:
            return response.status

    def query(sql, params):
        with psycopg.connect(env['NEXUS_CATALOG_DATABASE_URL'],
                             options='-c default_transaction_read_only=on') as conn:
            with conn.cursor() as cur:
                cur.execute(sql, params)
                return cur.fetchone()
    return query, fetch


def main(env=None, out=None):
    env = os.environ if env is None else env
    out = sys.stdout if out is None else out
    query, fetch = _default_ports(env)
    report = run(query=query, fetch=fetch, health_url=env['NEXUS_V8_PROBE_HEALTH_URL'])
    out.write(json.dumps(report, sort_keys=True) + '\n')
    out.write(render_issue_comment(report) + '\n')
    return 0 if report['status'] == 'OK' else 1


if __name__ == '__main__':
    raise SystemExit(main())
