"""Default-off, one-command GitHub bridge. No credential discovery or signing.

GitHub authors are transport accounts, NOT agent identities. The host supplies
an independent detached authorization and a pinned verifier. No free text runs.
"""
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import re
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request

from analyst.operational import runtime
from analyst.command_contract import validate_command
from analyst.task_interface import load_profile
from link.worker_contract import ContractError
from skynet.operational_worker import ANALYST, WORKER, policy_task

API = 'https://api.github.com'
MAX_RESPONSE = 65536
TIMEOUT = 5
DOMAIN = b'nexus-command-authorization-v1\0'
AUTH_FIELDS = {'version','repository','issue_number','source_comment_id','issuer',
               'sender_id','recipient_id','command_sha256','valid_from','valid_until'}


class Ed25519Verifier:
    """Only verify with a host-pinned public key. No signing/secret generation."""
    def __init__(self, public_key: bytes):
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
        self.key = Ed25519PublicKey.from_public_bytes(public_key)

    def __call__(self, message: bytes, signature: bytes):
        from cryptography.exceptions import InvalidSignature
        try:
            self.key.verify(signature, message)
        except (InvalidSignature, ValueError, TypeError):
            raise ContractError('authorization_signature_invalid') from None


@dataclass(frozen=True)
class Policy:
    repository: str
    issue_number: int
    issuer: str
    publication_actor_id: int
    verifier: object

    def validate(self):
        if (type(self.repository) is not str
                or not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', self.repository)
                or type(self.issue_number) is not int or self.issue_number <= 0
                or type(self.publication_actor_id) is not int or self.publication_actor_id <= 0
                or type(self.issuer) is not str or not self.issuer or len(self.issuer) > 160
                or not callable(self.verifier)):
            raise ContractError('invalid_bridge_policy')


class GitHubHTTP:
    """Optional real transport: host injects ephemeral Authorization header.

    No env/token lookup, redirects, implicit ambient proxy, retry or unbounded read.
    Host opt-in can select the fixed managed route. External use needs activation.
    """
    def __init__(self, authorization_header, *, managed_proxy=False):
        if type(managed_proxy) is not bool:
            raise ContractError('invalid_managed_route')
        self.authorization_header = authorization_header
        self.managed_proxy = managed_proxy

    def request(self, method, url, body, *, timeout, max_bytes):
        target = urllib.parse.urlsplit(url)
        if target.scheme != 'https' or target.netloc != 'api.github.com' or target.fragment:
            raise ContractError('invalid_github_destination')
        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *args, **kwargs):
                return None
        class ManagedProxy(urllib.request.ProxyHandler):
            def proxy_open(self, request, proxy, protocol):
                # Fixed host-approved route, never a URL from the envelope/env.
                # Ignore ambient NO_PROXY: opt-in must not silently become direct.
                request.set_proxy('proxy:8080', 'http')
                return None
        route = ManagedProxy({'https': 'http://proxy:8080'}) if self.managed_proxy else urllib.request.ProxyHandler({})
        opener = urllib.request.build_opener(route, NoRedirect(),
            urllib.request.HTTPSHandler(context=ssl.create_default_context()))
        request = urllib.request.Request(url, data=body, method=method, headers={
            'Authorization': self.authorization_header(),
            'Accept': 'application/vnd.github+json', 'Content-Type': 'application/json',
            'X-GitHub-Api-Version': '2022-11-28', 'User-Agent': 'nexus-bounded-command-bridge'})
        with opener.open(request, timeout=timeout) as response:
            return response.status, response.read(max_bytes + 1)


def _request(transport, method, url, body=None):
    try:
        code, raw = transport.request(method, url, body, timeout=TIMEOUT, max_bytes=MAX_RESPONSE)
        if type(code) is not int or type(raw) is not bytes or len(raw) > MAX_RESPONSE:
            raise ContractError('invalid_transport_response')
        # Runtime parser is strict about duplicate fields; allow API response size.
        def unique(pairs):
            obj = {}
            for key, value in pairs:
                if key in obj:
                    raise ValueError()
                obj[key] = value
            return obj
        data = json.loads(raw, object_pairs_hook=unique)
        return code, data
    except (OSError, ValueError, UnicodeError, TypeError, RecursionError):
        raise ContractError('transport_unavailable') from None


def _comment(value, policy, comment_id=None):
    expected_issue = f'{API}/repos/{policy.repository}/issues/{policy.issue_number}'
    if (type(value) is not dict or type(value.get('id')) is not int or value['id'] <= 0
            or (comment_id is not None and value['id'] != comment_id)
            or value.get('issue_url') != expected_issue
            or type(value.get('body')) is not str or len(value['body'].encode()) > runtime.LIMIT):
        raise ContractError('invalid_source_comment')
    return value


def _authorize(command, statement, signature, policy, source_id, now):
    if (type(statement) is not dict or statement.keys() != AUTH_FIELDS
            or type(signature) is not bytes or len(signature) != 64
            or type(statement['version']) is not int or statement['version'] != 1
            or type(statement['issue_number']) is not int
            or type(statement['source_comment_id']) is not int):
        raise ContractError('invalid_detached_authorization')
    if (any(type(statement[name]) is not str for name in
            ('repository','issuer','sender_id','recipient_id','command_sha256'))
            or any(type(statement[name]) is not int or not 0 < statement[name] < 2**63
                   for name in ('valid_from','valid_until'))):
        raise ContractError('invalid_detached_authorization')
    if (statement['repository'] != policy.repository or statement['issue_number'] != policy.issue_number
            or statement['source_comment_id'] != source_id or statement['issuer'] != policy.issuer
            or statement['sender_id'] != ANALYST or statement['recipient_id'] != WORKER
            or statement['command_sha256'] != runtime.digest(runtime.canonical(runtime.asdict(command)))):
        raise ContractError('authorization_binding_mismatch')
    # Verifier must raise on rejection; successful verification returns None.
    verified = policy.verifier(DOMAIN + runtime.canonical(statement).encode(), signature)
    if verified is not None:
        raise ContractError('invalid_verifier_result')
    validate_command(command, profile=load_profile(), verified_sender_id=ANALYST,
        authorized_recipient_id=WORKER, authorized_task=policy_task(command.message_id),
        authorization_valid_from=statement['valid_from'],
        authorization_valid_until=statement['valid_until'], now=now)


def _publication_matches(comment, policy, body):
    try:
        _comment(comment, policy)
        return (comment['body'] == body and type(comment.get('user')) is dict
                and type(comment['user'].get('id')) is int
                and comment['user']['id'] == policy.publication_actor_id)
    except ContractError:
        return False


def reconcile(store=None, policy=None, transport=None, source_key=None, *, enabled=False):
    """Read only externally: never POST on missing/uncertain receipt."""
    if enabled is not True:
        return {'status':'disabled'}
    if type(policy) is not Policy or store is None or transport is None:
        raise ContractError('bridge_policy_required')
    policy.validate()
    prefix = f'{policy.repository}#{policy.issue_number}:'
    if type(source_key) is not str or not source_key.startswith(prefix) or not source_key[len(prefix):].isdigit():
        raise ContractError('delivery_policy_mismatch')
    with store.connection(readonly=True) as db:
        row = db.execute('SELECT body,state,comment_id,started_at FROM external_delivery WHERE source_key=?',
                         (source_key,)).fetchone()
    if row is None:
        raise ContractError('unknown_delivery')
    if row[1] == 'received':
        return {'status':'publication_not_attempted'}
    base = f'{API}/repos/{policy.repository}'
    try:
        if row[2] is not None:
            code, comment = _request(transport, 'GET', f'{base}/issues/comments/{row[2]}')
            matches = [comment] if code == 200 and _publication_matches(comment, policy, row[0]) else []
        else:
            since = datetime.fromtimestamp(max(1,row[3]-60), timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
            matches = []
            # Bounded scan. Incomplete/absent results NEVER authorize a new POST.
            for page in (1, 2):
                query = urllib.parse.urlencode({'per_page':100, 'page':page, 'since':since})
                code, comments = _request(transport, 'GET', f'{base}/issues/{policy.issue_number}/comments?{query}')
                if code != 200 or type(comments) is not list or len(comments) > 100:
                    raise ContractError('invalid_receipt_listing')
                matches.extend(c for c in comments if _publication_matches(c, policy, row[0]))
                if len(comments) < 100:
                    break
        if len(matches) != 1:
            return {'status': 'publication_uncertain'}
        comment = matches[0]
        # Re-read stable ID, including after list reconciliation.
        code, actual = _request(transport, 'GET', f"{base}/issues/comments/{comment['id']}")
        if code != 200 or not _publication_matches(actual, policy, row[0]) or actual['id'] != comment['id']:
            return {'status':'publication_uncertain'}
        with store.transaction() as tx:
            tx.db.execute("UPDATE external_delivery SET state='confirmed',comment_id=? WHERE source_key=? AND body=?",
                          (actual['id'], source_key, row[0]))
        return {'status':'publication_confirmed', 'comment_id':actual['id']}
    except ContractError:
        return {'status':'publication_uncertain'}


def run_once(*, store=None, policy=None, transport=None, source_comment_id=None,
             authorization=None, signature=None, enabled=False, clock=time.time):
    """One explicit source, one finite runtime consumption, at most one POST.

    Authorization is supplied independently by the trusted host, never extracted
    from the comment. Repeated calls reconcile uncertain publication, not retry it.
    """
    if enabled is not True:
        return {'status':'disabled'}
    if type(policy) is not Policy or transport is None or store is None:
        raise ContractError('bridge_policy_required')
    policy.validate()
    if type(source_comment_id) is not int or source_comment_id <= 0:
        raise ContractError('invalid_source_id')
    base = f'{API}/repos/{policy.repository}'
    code, source = _request(transport, 'GET', f'{base}/issues/comments/{source_comment_id}')
    if code != 200:
        raise ContractError('source_unavailable')
    source = _comment(source, policy, source_comment_id)
    command = runtime.decode(runtime.parse(source['body'].encode()))
    def check():
        now = clock()
        if type(now) not in (int, float):
            raise ContractError('invalid_bridge_clock')
        _authorize(command, authorization, signature, policy, source_comment_id, int(now))
    check()
    source_key = f'{policy.repository}#{policy.issue_number}:{source_comment_id}'
    command_digest = runtime.digest(runtime.canonical(runtime.asdict(command)))
    def check_binding(row):
        if row and tuple(row) != (command.message_id, command_digest):
            raise ContractError('source_command_conflict')
    with store.connection(readonly=True) as db:
        check_binding(db.execute('SELECT message_id,command_digest FROM external_delivery WHERE source_key=?',
                                 (source_key,)).fetchone())
    runtime.enqueue(store, runtime.asdict(command))
    # Durable provenance before consume. Same source cannot later become another
    # command, even with a fresh authorization. This is not another execution queue.
    with store.transaction() as tx:
        bound = tx.db.execute('SELECT message_id,command_digest FROM external_delivery WHERE source_key=?',
                              (source_key,)).fetchone()
        check_binding(bound)
        if bound is None:
            tx.db.execute("INSERT INTO external_delivery VALUES(?,?,?,NULL,'received',NULL,?)",
                          (source_key, command.message_id, command_digest, int(clock())))
    check()
    outcome = runtime.consume(store, command.message_id, verified_executor_id=WORKER)
    if outcome['status'] != 'completed':
        return {'status':outcome['status']}
    check()
    answer = runtime.read_return(store, command.message_id, verified_recipient_id=ANALYST)
    body = runtime.canonical({'type':'nexus-result-v1', 'source':source_key,
        'receipt_id':runtime.digest(source_key + ':' + answer['result_digest']),
        'message_id':command.message_id, 'command_sha256':command_digest,
        'correlation_id':command.correlation_id,
        'result':answer['result'], 'result_digest':answer['result_digest'],
        'internal_analyst_ack':answer['analyst_ack'], 'self_ack':False})
    with store.transaction() as tx:
        previous = tx.db.execute('SELECT body,state FROM external_delivery WHERE source_key=?', (source_key,)).fetchone()
        if previous is None or (previous[0] is not None and previous[0] != body):
            raise ContractError('external_delivery_conflict')
        new_attempt = previous[1] == 'received'
        if new_attempt:
            tx.db.execute("UPDATE external_delivery SET body=?,state='posting',started_at=? WHERE source_key=?",
                          (body, int(clock()), source_key))
    if not new_attempt:
        return reconcile(store, policy, transport, source_key, enabled=True)
    # Durable attempt precedes POST. Any failure from this point forbids blind retry.
    try:
        check()
        code, created = _request(transport, 'POST', f'{base}/issues/{policy.issue_number}/comments',
                                 runtime.canonical({'body':body}).encode())
        if code != 201 or not _publication_matches(created, policy, body):
            return {'status':'publication_uncertain'}
        with store.transaction() as tx:
            tx.db.execute('UPDATE external_delivery SET comment_id=? WHERE source_key=?',
                          (created['id'], source_key))
    except ContractError:
        return {'status':'publication_uncertain'}
    return reconcile(store, policy, transport, source_key, enabled=True)
