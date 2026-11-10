"""Offline-only NEXUS QA: deduplicate Render request logs within an explicit UTC window.

Render pages can return a row whose timestamp predates the requested startTime.
Neither ``hasMore: false`` nor a cursor alone attests full window coverage.
This tool never prints raw messages, IPs, user agents, request IDs or query strings.
It does not prove service readiness, signature validity, or M0 acceptance.
"""
from __future__ import annotations

import json
import math
import re
import sys
from datetime import datetime, timezone
from urllib.parse import urlsplit

# Fail closed before parsing excessive offline log envelopes; not a log quota.
MAX_INPUT_CHARS = 32 * 1024 * 1024

_STAMP = re.compile(r'\A([0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2})(?:\.([0-9]{1,9}))?Z\Z')
_STATUS = re.compile(r'\A[1-5][0-9]{2}\Z')
_METHODS = frozenset({'GET', 'HEAD', 'POST', 'OPTIONS', 'PUT', 'PATCH', 'DELETE'})
# Exact static routes only. Includes authorization failure checkpoints needed
# to reconcile M0 progress; query/fragment values and arbitrary paths stay hidden.
# An HTTP 200 or 403 on these routes does not prove a login or calendar grant.
_PUBLIC = frozenset({
    '/', '/healthz', '/webhooks/whatsapp',
    # Static localhost first-operator ceremony routes; never retain callback queries.
    '/operator/enroll', '/operator/enroll/script',
    '/operator/enroll/identify-start', '/operator/enroll/login-start',
    '/operator/enroll/reset',
    '/operator/identify', '/operator/identify/start', '/operator/identify/callback',
    '/operator/login/start',
    '/operator/login', '/operator/login/script',
    '/operator/login/ui-start', '/operator/login/callback',
    '/operator/calendar/read', '/operator/calendar/read/check',
    '/operator/calendar/read/session', '/operator/calendar/read/start',
    '/operator/calendar/read/script',
    '/operator/calendar/write/session', '/operator/calendar/write/start',
    '/operator/calendar/write/callback',
    '/oauth/google/callback',
    '/operator/pilot/config/session', '/operator/pilot/config/approve',
    '/operator/pilot/supervisor', '/operator/pilot/supervisor/start',
    '/operator/pilot/supervisor/stop',
})
_CRITICAL = frozenset({'type', 'method', 'statusCode', 'path'})
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def utc_nanos(value: object) -> int:
    """Parse strict UTC with exact nanoseconds; reject malformed/impossible time."""
    if not isinstance(value, str) or not (match := _STAMP.fullmatch(value)):
        raise ValueError('invalid_timestamp')
    moment = datetime.strptime(match.group(1), '%Y-%m-%dT%H:%M:%S').replace(tzinfo=timezone.utc)
    delta = moment - _EPOCH
    seconds = delta.days * 86400 + delta.seconds
    fraction = (match.group(2) or '').ljust(9, '0')
    return seconds * 1_000_000_000 + int(fraction or '0')


def _request(row: object):
    if not isinstance(row, dict) or not isinstance(row.get('labels'), list):
        raise ValueError('invalid_log_row')
    labels = {}
    for label in row['labels']:
        if not isinstance(label, dict):
            raise ValueError('invalid_log_label')
        key = label.get('name')
        if not isinstance(key, str):
            # Reject non-string names (including unhashable JSON arrays/objects).
            raise ValueError('invalid_log_label_name')
        if key in _CRITICAL:
            value = label.get('value')
            if key in labels or not isinstance(value, str):
                raise ValueError('ambiguous_critical_label')
            labels[key] = value
    if 'type' not in labels:
        raise ValueError('missing_log_type')
    # Blank or whitespace-only log types cannot attest an empty request page.
    if (not labels['type'].strip() or labels['type'] != labels['type'].strip()
            or not labels['type'].isprintable()):
        raise ValueError('invalid_log_type')
    if labels['type'] != 'request':
        return None
    if labels.get('method') not in _METHODS or not _STATUS.fullmatch(labels.get('statusCode', '')):
        raise ValueError('invalid_request_metadata')
    # A request without a nonempty path is malformed, not an unknown route.
    path = labels.get('path')
    if not path:
        raise ValueError('missing_request_path')
    if (not path.startswith('/') or path.startswith('//')
            or '#' in path
            or any(ord(ch) < 32 or ord(ch) == 127 for ch in path)):
        safe_path = '[redacted-path]'
    else:
        try:
            path_without_secrets = urlsplit(path).path
        except ValueError:
            path_without_secrets = ''
        safe_path = path_without_secrets if path_without_secrets in _PUBLIC else '[redacted-path]'
    stamp = row.get('timestamp')
    nanos = utc_nanos(stamp)
    log_id = row.get('id')
    if not isinstance(log_id, str) or not log_id:
        raise ValueError('missing_log_identity')
    safe = {'timestamp_utc': stamp, 'method': labels['method'],
            'path': safe_path, 'status': int(labels['statusCode'])}
    # Report only a boolean on the static READ landing route: a nonempty
    # query is sufficient to trigger its 400 guard, but values remain private.
    if safe_path == '/operator/calendar/read':
        safe['query_present'] = bool(urlsplit(path).query)
    # Retain raw path ONLY for internal collision checks; never export it.
    return log_id, nanos, safe, path


def reconcile(pages: object, start_utc: str, end_utc: str) -> dict:
    """Require a terminal complete page; deduplicate by internal log ID only.

    Every nonterminal page must have hasMore=True, and the final page
    must have hasMore=False. The caller still must validate continuation
    and coverage; this helper never certifies a complete log window.
    """
    lower, upper = utc_nanos(start_utc), utc_nanos(end_utc)
    if lower >= upper:
        raise ValueError('invalid_window')
    if not isinstance(pages, list) or not pages:
        raise ValueError('invalid_pages')
    observed = {}
    accepted = []
    # Private identity -> index of the accepted sanitized row (never exported).
    # Needed to choose a deterministic UTC spelling for repeated equal instants.
    accepted_indexes = {}
    excluded = 0
    duplicates = 0
    for index, page in enumerate(pages):
        # Reject a nested page wrapper inside a nominally complete page:
        # logs=[] and hasMore=False cannot conceal additional unread pages.
        if (not isinstance(page, dict) or 'error' in page or 'errors' in page
                or 'pages' in page
                or type(page.get('hasMore')) is not bool
                or page['hasMore'] != (index < len(pages) - 1)
                or not isinstance(page.get('logs'), list)):
            raise ValueError('incomplete_or_invalid_page')
        for row in page['logs']:
            request = _request(row)
            if request is None:
                continue
            identity, stamp_ns, safe, raw_path = request
            signature = (stamp_ns, safe['method'], raw_path, safe['status'])
            if identity in observed:
                if observed[identity] != signature:
                    raise ValueError('contradictory_duplicate_log')
                duplicates += 1
                # Equal IDs with equivalent UTC fractions (".1Z" and
                # ".100000000Z") must produce the same JSON regardless of
                # page order. Choose the lexical minimum of *sanitized*
                # timestamps; do not change the spelling of singleton logs.
                if identity in accepted_indexes:
                    prior = accepted[accepted_indexes[identity]]
                    if safe['timestamp_utc'] < prior['timestamp_utc']:
                        prior['timestamp_utc'] = safe['timestamp_utc']
                continue
            observed[identity] = signature
            if not lower <= stamp_ns < upper:
                excluded += 1
            else:
                accepted_indexes[identity] = len(accepted)
                accepted.append(safe)
    # Equal instants can arrive in different page orders. Canonicalize ties
    # using ONLY exported sanitized facts; raw path and private log ID must
    # not influence output order or leak through evidence JSON.
    accepted.sort(key=lambda row: (utc_nanos(row['timestamp_utc']),
                                   row['method'], row['path'], row['status'],
                                   row.get('query_present', False),
                                   row['timestamp_utc']))
    return {'requests': accepted, 'unique_requests_in_window': len(accepted),
            'excluded_out_of_window': excluded, 'duplicates_discarded': duplicates,
            'coverage': 'not_attested_by_log_cursor', 'm0_proven': False}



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
    """Reject ambiguous JSON objects at every depth, including pagination metadata."""
    unique: dict[str, object] = {}
    for key, value in pairs:
        if key in unique:
            raise ValueError('duplicate_json_key')
        unique[key] = value
    return unique


def main(argv=None) -> int:
    args = sys.argv[1:] if argv is None else argv
    try:
        if len(args) != 2:
            raise ValueError('expected_start_end_utc')
        payload = sys.stdin.read(MAX_INPUT_CHARS + 1)
        if len(payload) > MAX_INPUT_CHARS:
            raise ValueError('oversized_render_json_input')
        obj = json.loads(payload, object_pairs_hook=_reject_duplicate_json_keys,
                         parse_constant=_reject_nonfinite_json_constant,
                         parse_float=_parse_finite_json_float)
        if isinstance(obj, dict) and 'pages' in obj:
            # A mixed outer envelope can hide an upstream error or partial page.
            # Do not report zero requests just because nested pages look complete.
            if any(key in obj for key in ('error', 'errors', 'hasMore', 'logs')):
                raise ValueError('ambiguous_page_wrapper')
            pages = obj['pages']
        else:
            pages = [obj]
        print(json.dumps(reconcile(pages, args[0], args[1]), sort_keys=True))
        return 0
    except (ValueError, UnicodeError, OSError, TypeError, RecursionError):
        print(json.dumps({'error': 'invalid_input', 'requests': []}, sort_keys=True))
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
