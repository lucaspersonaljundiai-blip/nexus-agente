"""Finite identity-only preflight. No credential lookup or activation mechanism."""
import json
import re
import urllib.error

from analyst.operational.github_bridge import GitHubHTTP, API, TIMEOUT
from analyst.operational.runtime import parse, LIMIT


def run_once(*, enabled=False, authorization_header=None, expected_login=None,
             expected_id=None, managed_proxy=False):
    """Host must authorize each invocation; this function stores no execution fence.

    No task, POST, automatic retry, startup hook or public trigger. The callable
    supplies ephemeral auth from the trusted host; never from an inbound payload.
    A result is evidence only for the host/process that actually called this.
    """
    if enabled is not True:
        return {'status': 'disabled'}
    if (not callable(authorization_header) or type(expected_login) is not str
            or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9-]{0,38}', expected_login)
            or type(expected_id) is not int or expected_id <= 0
            or type(managed_proxy) is not bool):
        return {'status': 'invalid_host_policy'}
    report = {'status': 'unverified', 'http_status': None, 'account_matches': False}

    def header():
        value = authorization_header()
        if type(value) is not str or not re.fullmatch(r'Bearer [A-Za-z0-9_.~-]{1,4000}', value):
            raise ValueError()  # Never retain or echo rejected capability bytes.
        return value

    try:
        code, raw = GitHubHTTP(header, managed_proxy=managed_proxy).request(
            'GET', API + '/user', None, timeout=TIMEOUT, max_bytes=LIMIT)
        if type(code) is not int or not 100 <= code <= 599:
            return report
        report['http_status'] = code
        if code != 200:
            return report
        if type(raw) is not bytes:
            return report
        user = parse(raw)  # Bounded strict JSON; rejects duplicate keys.
        if (type(user) is dict and type(user.get('login')) is str
                and user['login'] == expected_login and type(user.get('id')) is int
                and user['id'] == expected_id):
            report.update(status='verified', account_matches=True,
                          login=expected_login, id=expected_id)
    except urllib.error.HTTPError as exc:
        if type(exc.code) is int and 100 <= exc.code <= 599:
            report['http_status'] = exc.code
        exc.close()
    except Exception:
        # Boundary deliberately suppresses exception text, headers, paths and body.
        pass
    return report


if __name__ == '__main__':
    # No CLI flag can activate this module. It is not a Render startup command.
    print(json.dumps(run_once(), sort_keys=True))
