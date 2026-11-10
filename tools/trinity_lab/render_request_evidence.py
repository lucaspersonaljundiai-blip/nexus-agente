"""Export minimal, sanitized Render request-log facts for NEXUS pilot evidence.

This OPTIONAL, offline Trinity helper deliberately ignores application log text,
request messages, IPs, request IDs, user agents, and URL query/fragment values.
OAuth authorization codes and state MUST NOT be copied into GitHub reports.
It does not prove login, Google Calendar access, or M0/E2E completion.
"""
from __future__ import annotations

import json
import math
import re
import sys
from datetime import datetime
from urllib.parse import urlsplit

# Cap offline evidence imports before parsing to avoid unbounded JSON input.
# This is a character limit on UTF-8-decoded stdin, not a Render log quota.
MAX_INPUT_CHARS = 32 * 1024 * 1024

# Exact allowlist only: arbitrary URL path segments can contain patient data.
# /healthz is liveness only; its HTTP 200 never establishes supervisor/M0 readiness.
PUBLIC_PATHS = frozenset({
    '/', '/healthz', '/webhooks/whatsapp',
    # Static localhost first-operator ceremony routes; never retain callback queries.
    '/operator/enroll', '/operator/enroll/script',
    '/operator/enroll/identify-start', '/operator/enroll/login-start',
    '/operator/enroll/reset',
    '/operator/identify', '/operator/identify/start', '/operator/identify/callback',
    '/operator/login/start',
    '/operator/login', '/operator/login/script',
    '/operator/login/ui-start', '/operator/login/callback',
    '/oauth/google/callback',
    '/operator/calendar/read', '/operator/calendar/read/script',
    '/operator/calendar/read/session', '/operator/calendar/read/start',
    '/operator/calendar/read/check',
    '/operator/calendar/write/session', '/operator/calendar/write/start',
    '/operator/calendar/write/callback',
    '/operator/pilot/config/session', '/operator/pilot/config/approve',
    '/operator/pilot/supervisor',
    '/operator/pilot/supervisor/start', '/operator/pilot/supervisor/stop',
})
METHODS = frozenset({'GET', 'HEAD', 'POST', 'OPTIONS', 'PUT', 'PATCH', 'DELETE'})
TIMESTAMP = re.compile(r'\A[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,9})?Z\Z')
STATUS = re.compile(r'\A[1-5][0-9]{2}\Z')


def safe_request_row(row: object) -> dict[str, object] | None:
    """Fail closed on malformed rows. Never return a raw label or message."""
    if not isinstance(row, dict) or not isinstance(row.get('labels'), list):
        return None
    labels: dict[str, str] = {}
    for item in row['labels']:
        if not isinstance(item, dict):
            # Reject malformed entries rather than silently accepting a partial row.
            return None
        name, value = item.get('name'), item.get('value')
        if not isinstance(name, str):
            # Malformed label names must not be silently ignored as valid evidence.
            return None
        if name in {'type', 'method', 'statusCode', 'path'}:
            # Contradictory/duplicated labels would make this audit ambiguous.
            # Do not silently accept the last claimed status or path.
            if name in labels or not isinstance(value, str):
                return None
            labels[name] = value
    if labels.get('type') != 'request':
        return None
    method, status = labels.get('method'), labels.get('statusCode')
    if method not in METHODS or not isinstance(status, str) or not STATUS.fullmatch(status):
        return None
    # Missing or empty path metadata cannot establish an HTTP request route.
    # Retain nonempty unknown paths as redacted evidence instead.
    raw_path = labels.get('path')
    if not raw_path:
        return None
    # Network paths and control characters must not impersonate safe routes:
    # urllib.parse.urlsplit silently removes CR/LF/TAB inside paths.
    if (not raw_path.startswith('/') or raw_path.startswith('//')
            or '#' in raw_path
            or any(ord(ch) < 32 or ord(ch) == 127 for ch in raw_path)):
        path = '[redacted-path]'
    else:
        # Relative path only; all query parameters are discarded unconditionally.
        try:
            clean_path = urlsplit(raw_path).path
        except ValueError:
            clean_path = ''
        path = clean_path if clean_path in PUBLIC_PATHS else '[redacted-path]'
    result: dict[str, object] = {'method': method, 'path': path, 'status': int(status)}
    timestamp = row.get('timestamp')
    if isinstance(timestamp, str) and TIMESTAMP.fullmatch(timestamp):
        # A regex alone accepts impossible dates/times, breaking evidence chronology.
        try:
            datetime.fromisoformat(timestamp[:-1] + '+00:00')
        except ValueError:
            pass
        else:
            result['timestamp_utc'] = timestamp
    # Only this public landing route may expose whether any query was present.
    # Do not disclose query keys/values or a flag on OAuth callback routes.
    if path == '/operator/calendar/read':
        result['query_present'] = bool(urlsplit(raw_path).query)
    return result


def safe_request_rows(rows: object) -> list[dict[str, object]]:
    """Process only iterable JSON arrays. Ignore all other log types."""
    if not isinstance(rows, list):
        return []
    return [safe for row in rows if (safe := safe_request_row(row)) is not None]


def _reject_nonfinite_json_constant(value: str) -> None:
    """Fail closed on NaN/Infinity, which Python JSON accepts by default."""
    raise ValueError('nonfinite_json_constant')


def _parse_finite_json_float(value: str) -> float:
    """Reject valid JSON numeric exponents that overflow Python float to inf."""
    number = float(value)
    if not math.isfinite(number):
        raise ValueError('nonfinite_json_number')
    return number


def _reject_duplicate_json_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    """Reject ambiguous JSON objects before interpreting Render log pagination."""
    unique: dict[str, object] = {}
    for key, value in pairs:
        if key in unique:
            raise ValueError('duplicate_json_key')
        unique[key] = value
    return unique


def main() -> int:
    """Read Render logs JSON on stdin; print only sanitized request rows."""
    try:
        payload = sys.stdin.read(MAX_INPUT_CHARS + 1)
        if len(payload) > MAX_INPUT_CHARS:
            raise ValueError('oversized_render_json_input')
        source = json.loads(payload, object_pairs_hook=_reject_duplicate_json_keys,
                            parse_constant=_reject_nonfinite_json_constant,
                            parse_float=_parse_finite_json_float)
        if isinstance(source, dict):
            # An upstream error cannot prove zero requests, even when a response
            # also contains a syntactically empty logs array.
            if 'error' in source or 'errors' in source:
                raise ValueError('invalid_render_error_envelope')
            # A multi-page wrapper must not be mixed into a single-page
            # response: otherwise logs=[] can conceal unread request pages.
            if 'pages' in source:
                raise ValueError('ambiguous_render_page_envelope')
            rows = source.get('logs')
            # Render can return only the first page of a larger log window.
            # A partial page must not be reported as a complete/empty result.
            # A Render envelope without a boolean pagination marker cannot
            # establish a complete window; reject rather than claim zero logs.
            if type(source.get('hasMore')) is not bool:
                raise ValueError('invalid_render_pagination_flag')
            if source['hasMore']:
                print(json.dumps({'requests': [], 'error': 'incomplete_page'}, sort_keys=True))
                return 2
        else:
            # A bare JSON list loses Render's hasMore pagination metadata.
            # Even [] could be page one of an incomplete window; fail closed.
            raise ValueError('missing_render_pagination_envelope')
        # An API error envelope or truncated response is NOT an empty log page.
        if not isinstance(rows, list):
            raise ValueError('invalid_render_log_envelope')
        # Invalid entries must not masquerade as an empty period of request logs.
        if any(not isinstance(row, dict) or not isinstance(row.get('labels'), list)
               for row in rows):
            raise ValueError('invalid_render_log_record')
        # De-duplicate only requests with the same private log ID and facts.
        # Never export IDs, raw paths, or messages; reject contradictory IDs.
        seen_requests: dict[str, tuple[str, ...]] = {}
        request_facts: list[dict[str, object]] = []
        # Private identity -> index of the corresponding sanitized output row.
        # Used solely to choose a stable timestamp spelling on identical replays.
        accepted_indexes: dict[str, int] = {}
        # Never turn a rejected request row into a misleading 'zero requests'.
        # App/build rows remain eligible for intentional omission.
        for row in rows:
            if any(not isinstance(label, dict) for label in row['labels']):
                raise ValueError('invalid_render_log_label')
            # All log types must have valid names: a malformed app/build label
            # cannot be silently excluded as a trustworthy empty request page.
            if any(not isinstance(label.get('name'), str) for label in row['labels']):
                raise ValueError('invalid_render_log_label_name')
            # Even app/build records may carry malformed critical metadata.
            # Reject duplicates/non-string values instead of falsely reporting
            # an empty request page; keep the same rules as the reconciler.
            seen_critical = set()
            for label in row['labels']:
                name = label['name']
                if name in {'type', 'method', 'statusCode', 'path'}:
                    if name in seen_critical or not isinstance(label.get('value'), str):
                        raise ValueError('ambiguous_render_critical_label')
                    seen_critical.add(name)
            types = [label.get('value') for label in row['labels']
                     if label.get('name') == 'type']
            if (len(types) != 1 or not isinstance(types[0], str)
                    or not types[0].strip()
                    or types[0] != types[0].strip()
                    or not types[0].isprintable()):
                raise ValueError('invalid_render_log_type')
            if types[0] == 'request':
                # CLI evidence must have a stable identity and a real UTC instant
                # for audit correlation. The direct safe_request_row API remains
                # best-effort and may omit an invalid timestamp without leakage.
                identity, stamp = row.get('id'), row.get('timestamp')
                if (not isinstance(identity, str) or not identity
                        or not isinstance(stamp, str)
                        or not TIMESTAMP.fullmatch(stamp)):
                    raise ValueError('invalid_render_request_identity_or_timestamp')
                datetime.fromisoformat(stamp[:-1] + '+00:00')
                safe = safe_request_row(row)
                if safe is None:
                    raise ValueError('invalid_render_request')
                # The reconciler compares exact instants (up to 9 fractional
                # digits) and the original raw path, not sanitized path text.
                base, separator, fraction = stamp[:-1].partition('.')
                key_stamp = (base, fraction.ljust(9, '0') if separator else '000000000')
                critical = {label['name']: label['value'] for label in row['labels']
                            if label['name'] in {'method', 'path', 'statusCode'}}
                signature = (*key_stamp, critical['method'], critical['path'],
                             critical['statusCode'])
                previous = seen_requests.get(identity)
                if previous is not None:
                    if previous != signature:
                        raise ValueError('contradictory_duplicate_request_log')
                    # UTC fractions like ".1Z" and ".100000000Z" are the same
                    # instant. A duplicate ID must not preserve whichever
                    # spelling happened to arrive first in the page.
                    prior = request_facts[accepted_indexes[identity]]
                    if safe['timestamp_utc'] < prior['timestamp_utc']:
                        prior['timestamp_utc'] = safe['timestamp_utc']
                    continue
                seen_requests[identity] = signature
                accepted_indexes[identity] = len(request_facts)
                request_facts.append(safe)
        # Render may emit rows in either order. Export a canonical,
        # chronological order so two equivalent, complete pages yield the
        # same sanitized evidence without using private IDs/raw paths.
        # All accepted CLI requests have strict UTC stamps of up to 9 digits.
        def evidence_order(row: dict[str, object]) -> tuple:
            stamp = row['timestamp_utc']
            base, separator, fraction = stamp[:-1].partition('.')
            return (base, fraction.ljust(9, '0') if separator else '000000000',
                    row['method'], row['path'], row['status'],
                    row.get('query_present', False), stamp)

        request_facts.sort(key=evidence_order)
        print(json.dumps({'requests': request_facts}, sort_keys=True))
        return 0
    except (ValueError, UnicodeError, OSError, RecursionError):
        print(json.dumps({'requests': [], 'error': 'invalid_input'}, sort_keys=True))
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
