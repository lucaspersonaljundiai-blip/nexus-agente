"""Fixed NEXUS private issue read. No commands, publication or persistent state."""
import json
import re
import urllib.error

from analyst.operational import github_bridge as bridge
from analyst.operational.identity_admin import IdentityAdmin, FIELDS

AUDIENCE = 'nexus-github-diagnostico.repository-read.v1'
DOMAIN = b'nexus-repository-read-v1\0'
PATH = '/admin/github-repository-read'
OPERATION = 'github_repository_read'
REPOSITORY = 'lucaspersonaljundiai-blip/nexus-agente'
REPOSITORY_ID = 1426373984
ISSUE_NUMBER = 128
ISSUE_ID = 6024805635
BINDING = dict(repository=REPOSITORY, repository_id=REPOSITORY_ID,
               issue_number=ISSUE_NUMBER, issue_id=ISSUE_ID)
REPO_URL = bridge.API + '/repos/' + REPOSITORY
ISSUE_URL = REPO_URL + '/issues/' + str(ISSUE_NUMBER)
FLAGS = ('account_matches','repository_matches','issue_matches')
VERIFIED = dict(status='verified',http_status=200,**{k:True for k in FLAGS})


def empty_result():
    return dict(status='unverified',http_status=None,**{k:False for k in FLAGS})


def _get(http, url):
    def unique(pairs):
        result = {}
        for key,value in pairs:
            if key in result:
                raise ValueError()
            result[key] = value
        return result
    code, raw = http.request('GET',url,None,timeout=bridge.TIMEOUT,max_bytes=bridge.MAX_RESPONSE)
    if type(code) is not int or not 100 <= code <= 599 or type(raw) is not bytes or len(raw) > bridge.MAX_RESPONSE:
        raise ValueError()
    return code, json.loads(raw,object_pairs_hook=unique)


def run_once(*, enabled=False, authorization_header=None, expected_login=None,
             expected_id=None):
    """At most three fixed GETs using the same snapshotted host capability.

    Stop at the first mismatch/error; never return any GitHub object or content.
    Transport retains TLS, no redirects/retries and a 64KiB response bound.
    """
    if enabled is not True:
        return {'status':'disabled'}
    if (not callable(authorization_header) or type(expected_login) is not str
            or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9-]{0,38}',expected_login)
            or type(expected_id) is not int or expected_id <= 0):
        return {'status':'invalid_host_policy'}
    result = empty_result()
    try:
        header = authorization_header()
        if type(header) is not str or not re.fullmatch(r'Bearer [A-Za-z0-9_.~-]{1,4000}',header):
            return result
        http = bridge.GitHubHTTP(lambda:header)
        checks = (
            (bridge.API+'/user','account_matches',
             lambda obj: type(obj.get('id')) is int and obj['id'] == expected_id
                         and obj.get('login') == expected_login),
            (REPO_URL,'repository_matches',
             lambda obj: type(obj.get('id')) is int and obj['id'] == REPOSITORY_ID
                         and obj.get('full_name') == REPOSITORY and obj.get('private') is True
                         and obj.get('url') == REPO_URL),
            (ISSUE_URL,'issue_matches',
             lambda obj: type(obj.get('id')) is int and obj['id'] == ISSUE_ID
                         and type(obj.get('number')) is int and obj['number'] == ISSUE_NUMBER
                         and obj.get('url') == ISSUE_URL and obj.get('repository_url') == REPO_URL
                         and 'pull_request' not in obj),
        )
        for url, flag, matches in checks:
            code, obj = _get(http,url)
            if type(code) is int and 100 <= code <= 599:
                result['http_status'] = code
            if code != 200 or type(obj) is not dict or not matches(obj):
                return result
            result[flag] = True
        result['status'] = 'verified'
    except urllib.error.HTTPError as error:
        if type(error.code) is int and 100 <= error.code <= 599:
            result['http_status'] = error.code
        error.close()
    except Exception:
        pass  # No exception, body, header, token, title or private issue text.
    return result


class RepositoryReadAdmin(IdentityAdmin):
    """Same signed admission/replay gate, distinct operation and one read attempt."""
    authorization_fields = FIELDS | BINDING.keys()
    domain, path, operation = DOMAIN, PATH, OPERATION

    def __init__(self, **kwargs):
        kwargs['max_attempts'] = 1
        super().__init__(**kwargs)
        if self.active and self.trust.audience != AUDIENCE:
            self.active = False

    def validate(self, auth):
        now = super().validate(auth)
        if any(type(auth[k]) is not type(v) or auth[k] != v for k,v in BINDING.items()):
            raise ValueError()
        return now

    def empty_result(self):
        return empty_result()

    def perform_read(self):
        return run_once(enabled=True,authorization_header=self.header,
            expected_login=self.trust.account_login,expected_id=self.trust.account_id)

    def sanitize_result(self, checked):
        result = empty_result()
        if type(checked) is dict:
            code = checked.get('http_status')
            if type(code) is int and 100 <= code <= 599:
                result['http_status'] = code
            for flag in FLAGS:
                result[flag] = checked.get(flag) is True
            if checked.get('status') == 'verified' and code == 200 and all(result[k] for k in FLAGS):
                result['status'] = 'verified'
        return result
