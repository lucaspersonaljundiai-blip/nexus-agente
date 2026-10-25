"""Finite opt-in GitHub bridge; host policy is public, HTTP auth is pipe-only."""
import argparse
import base64
import json
import os
from pathlib import Path
import re
import selectors
import stat
import time

from analyst.operational import github_bridge as bridge, runtime
from analyst.operational.storage import Store
from link.worker_contract import ContractError

POLICY_FIELDS = {'repository', 'issue_number', 'issuer', 'publication_actor_id',
                 'public_key_hex'}


def public_json(path):
    with Path(path).open('rb') as stream:
        raw = stream.read(runtime.LIMIT + 1)
    return runtime.parse(raw)


def load_policy(path):
    data = public_json(path)
    if type(data) is not dict or data.keys() != POLICY_FIELDS:
        raise ContractError('invalid_public_policy')
    key = data.pop('public_key_hex')
    if type(key) is not str or not re.fullmatch('[0-9a-f]{64}', key):
        raise ContractError('invalid_public_key')
    policy = bridge.Policy(**data, verifier=bridge.Ed25519Verifier(bytes.fromhex(key)))
    policy.validate()
    return policy


def read_auth_pipe(fd):
    """Read one EOF-terminated header from an inherited host pipe, then close it.

    No argv/env/file lookup. Same-UID host trust, not a secret isolation boundary.
    Never include received content in an exception or log.
    """
    if type(fd) is not int or fd < 3:
        raise ContractError('private_pipe_required')
    try:
        if not stat.S_ISFIFO(os.fstat(fd).st_mode):
            raise ContractError('private_pipe_required')
        os.set_inheritable(fd, False)
        os.set_blocking(fd, False)
        data = bytearray()
        deadline = time.monotonic() + 5
        with selectors.DefaultSelector() as selector:
            selector.register(fd, selectors.EVENT_READ)
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0 or not selector.select(remaining):
                    raise ContractError('private_pipe_timeout')
                chunk = os.read(fd, 4097 - len(data))
                if not chunk:
                    break
                data.extend(chunk)
                if len(data) > 4096:
                    raise ContractError('invalid_http_authorization')
        header = data.decode('ascii')
        if not re.fullmatch(r'Bearer [A-Za-z0-9_.~-]{1,4000}', header):
            raise ContractError('invalid_http_authorization')
        return header
    finally:
        os.close(fd)


class AccountCheckedHTTP:
    """Pin authenticated technical account, never infer an agent from that account."""
    def __init__(self, policy, header, *, managed_proxy=False):
        self.policy = policy
        self.http = bridge.GitHubHTTP(lambda: header, managed_proxy=managed_proxy)

    def preflight(self):
        code, user = bridge._request(self.http, 'GET', bridge.API + '/user')
        if (code != 200 or type(user) is not dict or type(user.get('id')) is not int
                or user['id'] != self.policy.publication_actor_id):
            raise ContractError('http_account_mismatch')

    def request(self, method, url, body, *, timeout, max_bytes):
        # The bridge constructs routes; keep the credential confined even if a
        # caller accidentally supplies a URL outside the fixed repository.
        prefix = bridge.API + '/repos/' + self.policy.repository + '/issues/'
        if method not in ('GET', 'POST') or not url.startswith(prefix):
            raise ContractError('http_destination_mismatch')
        if method == 'POST':
            if url != prefix + str(self.policy.issue_number) + '/comments':
                raise ContractError('http_destination_mismatch')
            self.preflight()
        return self.http.request(method, url, body, timeout=timeout, max_bytes=max_bytes)


def prepare(policy, command, comment_id):
    """Return public signing material only; never produce a key or signature."""
    if type(comment_id) is not int or comment_id <= 0:
        raise ContractError('invalid_source_id')
    statement = dict(version=1, repository=policy.repository,
        issue_number=policy.issue_number, source_comment_id=comment_id,
        issuer=policy.issuer, sender_id=command.sender_id,
        recipient_id=command.recipient_id,
        command_sha256=runtime.digest(runtime.canonical(runtime.asdict(command))),
        valid_from=command.valid_from, valid_until=command.valid_until)
    message = bridge.DOMAIN + runtime.canonical(statement).encode()
    return {'authorization': statement,
            'signing_bytes_base64': base64.b64encode(message).decode('ascii')}


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ContractError('invalid_arguments')


def main(argv=None):
    parser = Parser(description=__doc__)
    parser.add_argument('action', choices=('run-once', 'reconcile', 'prepare'))
    parser.add_argument('--enable', action='store_true')
    parser.add_argument('--managed-proxy', action='store_true',
                        help='Host opt-in to the environment route proxy:8080; never enables execution by itself')
    parser.add_argument('--policy')
    parser.add_argument('--db')
    parser.add_argument('--comment-id', type=int)
    parser.add_argument('--authorization')
    parser.add_argument('--signature-hex')  # Public detached signature file, not a secret.
    parser.add_argument('--command')
    parser.add_argument('--auth-fd', type=int)  # Descriptor number only, never credential bytes.
    try:
        args = parser.parse_args(argv)
        if args.action != 'prepare' and not args.enable:
            output = {'status': 'disabled'}
        else:
            policy = load_policy(args.policy)
            if args.action == 'prepare':
                command = runtime.decode(public_json(args.command))
                output = prepare(policy, command, args.comment_id)
            else:
                if type(args.comment_id) is not int or args.comment_id <= 0:
                    raise ContractError('invalid_source_id')
                store = Store(args.db)  # Existing compatible database only.
                # Validate public input before acquiring any HTTP authorization.
                if args.action == 'run-once':
                    authorization = public_json(args.authorization)
                    with Path(args.signature_hex).open('rb') as stream:
                        raw_signature = stream.read(130)
                    if len(raw_signature) > 129:
                        raise ContractError('invalid_signature_encoding')
                    signature_hex = raw_signature.decode('ascii').strip()
                    if not re.fullmatch('[0-9a-f]{128}', signature_hex):
                        raise ContractError('invalid_signature_encoding')
                    signature = bytes.fromhex(signature_hex)
                transport = AccountCheckedHTTP(policy, read_auth_pipe(args.auth_fd),
                                               managed_proxy=args.managed_proxy)
                transport.preflight()
                if args.action == 'run-once':
                    output = bridge.run_once(store=store, policy=policy, transport=transport,
                        source_comment_id=args.comment_id, authorization=authorization,
                        signature=signature, enabled=True)
                else:
                    source_key = f'{policy.repository}#{policy.issue_number}:{args.comment_id}'
                    output = bridge.reconcile(store, policy, transport, source_key, enabled=True)
        print(json.dumps(output, sort_keys=True))
        return 0
    except Exception:
        # CLI boundary only: third-party, SQLite, HTTP and filesystem exceptions
        # may contain credentials, payloads or private paths. Never print them.
        print('{"status":"error","reason":"bridge_request_failed"}')
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
