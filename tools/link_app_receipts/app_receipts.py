"""Correlate a caller-observed ChatGPT turn with a registered LINK request.

The caller obtains evidence through the official desktop tools. This offline
verifier neither authenticates a copied JSON document nor sends messages.
Only the existing receipt_store.py writes the existing app_receipts table.
"""
import argparse
from contextlib import closing
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import tempfile
from uuid import UUID


WRITER_SHA256 = 'b81cfef476ed1675ae43aa65ebe606d71d33285614fa48b468c2f042c95c26c4'
# Run the verified bytes. The original writer locates its own database using
# __file__, so retain its real path without reopening its code after verification.
WRITER_ENTRY = """\
import sys
sys.argv = sys.argv[1:]
source = sys.stdin.buffer.read()
namespace = {'__name__': '__main__', '__file__': sys.argv[0]}
exec(compile(source, sys.argv[0], 'exec'), namespace)
"""


class Rejected(ValueError):
    pass


def digest(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def unique_object(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise Rejected('duplicate JSON key')
        value[key] = item
    return value


def valid_id(value):
    try:
        if type(value) is str and str(UUID(value)) == value:
            return value
    except ValueError:
        pass
    raise Rejected('invalid canonical identifier')


def contains_correlation(body, corr):
    # Treat a final prose period as punctuation, but reject longer identifiers.
    return re.search(r'(?<![A-Za-z0-9._-])' + re.escape(corr)
                     + r'(?![A-Za-z0-9_-]|\.[A-Za-z0-9._-])', body) is not None


def request_record(request):
    if (type(request) is not dict or set(request) - {'correlation_id', 'thread_id', 'prompt', 'ack_line'}
            or not {'correlation_id', 'thread_id', 'prompt'} <= set(request)):
        raise Rejected('invalid request fields')
    corr = request['correlation_id']
    if type(corr) is not str or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{7,127}', corr):
        raise Rejected('invalid correlation')
    thread = valid_id(request['thread_id'])
    prompt, line = request['prompt'], request.get('ack_line')
    if type(prompt) is not str or not 1 <= len(prompt) <= 16384 or not contains_correlation(prompt, corr):
        raise Rejected('invalid request text')
    if line is not None and (type(line) is not str or not 1 <= len(line) <= 512 or line != line.strip()
            or len(line.splitlines()) != 1 or line not in prompt or not contains_correlation(line, corr)):
        raise Rejected('expected semantic ACK line must include the correlation and appear in the request')
    return {'schema': 1, 'correlation': corr, 'thread_id': thread, 'thread_kind': 'chatgpt',
            'state': 'unconfirmed', 'request_sha256': digest(prompt),
            'ack_line_sha256': digest(line) if line else None}


def exact_request(item, prompt):
    parts = item.get('content')
    return (item.get('type') == 'userMessage' and not item.get('truncated')
            and isinstance(parts, list) and len(parts) == 1 and isinstance(parts[0], dict)
            and parts[0].get('type') == 'text' and not parts[0].get('truncated')
            and parts[0].get('text') == prompt)


def observations(request, page):
    initial = request_record(request)
    thread = page.get('thread', {})
    if thread.get('id') != initial['thread_id'] or thread.get('kind') != 'chatgpt':
        raise Rejected('different conversation')
    matches = []
    for turn in page['turns']:
        for index, item in enumerate(turn['items']):
            if exact_request(item, request['prompt']):
                matches.append((turn, index, item))
    if len(matches) != 1:
        raise Rejected('expected one exact user request in the supplied page')
    turn, index, outbound = matches[0]
    observed = dict(initial, state='observed', turn_id=valid_id(turn['id']),
                    request_message_id=valid_id(outbound['id']), observation='caller_supplied_read_thread')
    if turn.get('status') != 'completed' or turn.get('error') is not None:
        return [observed]
    replies = []
    for item in turn['items'][index + 1:]:
        if item.get('type') == 'userMessage':
            break
        body = item.get('text')
        if (item.get('type') != 'agentMessage' or item.get('truncated')
                or type(body) is not str or not body.strip()):
            continue
        if contains_correlation(body, initial['correlation']):
            replies.append(item)
    if not replies:
        return [observed]
    if len(replies) != 1:
        raise Rejected('ambiguous reply in the same turn')
    reply = replies[0]
    reply_id = valid_id(reply['id'])
    if reply_id in {observed['request_message_id'], observed['turn_id']}:
        raise Rejected('reply identifier is not distinct')
    response = dict(observed, state='correlated_response_observed', reply_message_id=reply_id,
                    reply_sha256=digest(reply['text']), turn_status='completed')
    records = [observed, response]
    if request.get('ack_line') and reply['text'].splitlines()[0] == request['ack_line']:
        records.append(dict(response, state='explicit_ack_line_observed'))
    return records


def receipt_key(record):
    return 'link.app.v1.' + record['correlation'] + ':' + record['state']


class Ledger:
    """Use the deployed writer and verify its readback, including concurrent races."""

    def __init__(self, store):
        self.store = Path(store).resolve(strict=True)
        if self.store.name != 'receipt_store.py':
            raise Rejected('existing receipt_store.py required')
        self.source = self.store.read_bytes()
        if hashlib.sha256(self.source).hexdigest() != WRITER_SHA256:
            raise Rejected('unexpected receipt_store.py version')

    def record(self, record):
        key = receipt_key(record)
        value = dict(record, correlation_id=key)
        # The temporary input and the legacy output contain only IDs and hashes.
        with tempfile.TemporaryDirectory(prefix='link-app-receipt-') as folder:
            path = Path(folder, 'record.json')
            path.write_text(canonical(value), encoding='utf-8')
            run = subprocess.run([sys.executable, '-I', '-B', '-c', WRITER_ENTRY, str(self.store), 'record',
                                  '--correlation-id', key, '--file', str(path)],
                                 input=self.source, capture_output=True, timeout=20, check=False)
        if run.returncode:
            raise Rejected('receipt conflict or storage unavailable; prior records preserved')
        reply = json.loads(run.stdout, object_pairs_hook=unique_object)
        if reply.get('receipt') != value or reply.get('receipt_sha256') != digest(canonical(value)):
            raise Rejected('different value won the receipt claim')
        return reply['receipt_sha256']

    def read(self, corr, state):
        # Read-only lookup against the same schema, without creating a database.
        key = receipt_key({'correlation': corr, 'state': state})
        path = self.store.parent / 'data' / 'app-receipts.sqlite'
        if not path.is_file():
            return None
        with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as conn:
            row = conn.execute('SELECT digest,body FROM app_receipts WHERE correlation_id=?', (key,)).fetchone()
        if row is None:
            return None
        if digest(row[1]) != row[0]:
            raise Rejected('receipt integrity check failed')
        value = json.loads(row[1], object_pairs_hook=unique_object)
        if value.pop('correlation_id', None) != key or receipt_key(value) != key:
            raise Rejected('receipt key mismatch')
        return value


def process(action, payload, ledger=None):
    request = payload['request']
    initial = request_record(request)
    if action == 'prepare':
        if ledger:
            ledger.record(initial)
        return initial
    records = observations(request, payload['read_thread'])
    if ledger:
        if ledger.read(initial['correlation'], 'unconfirmed') != initial:
            raise Rejected('a matching registered request is required')
        for record in records:
            ledger.record(record)
        for state in ('explicit_ack_line_observed', 'correlated_response_observed'):
            previous = ledger.read(initial['correlation'], state)
            if previous:
                if any(previous.get(k) != v for k, v in records[-1].items() if k != 'state'):
                    raise Rejected('stored response binding mismatch')
                return previous
    return records[-1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('prepare', 'observe'))
    parser.add_argument('--input-file', type=Path, help='UTF-8 JSON projection; default is stdin')
    parser.add_argument('--persist-with', type=Path, metavar='RECEIPT_STORE_PY',
                        help='explicitly write sanitized receipts using this existing store')
    args = parser.parse_args()
    try:
        if args.input_file:
            with args.input_file.open('rb') as source:
                data = source.read(4 * 1024 * 1024 + 1)
        else:
            data = sys.stdin.buffer.read(4 * 1024 * 1024 + 1)
        if len(data) > 4 * 1024 * 1024:
            raise Rejected('page too large; use a bounded official read')
        payload = json.loads(data.decode('utf-8-sig'), object_pairs_hook=unique_object)
        ledger = Ledger(args.persist_with) if args.persist_with else None
        result = process(args.action, payload, ledger)
        print(json.dumps({'persisted': bool(ledger), 'receipt': result}, ensure_ascii=True))
    except Rejected as error:
        parser.exit(2, str(error) + '\n')
    except (KeyError, TypeError, ValueError, AttributeError, OSError, sqlite3.Error,
            subprocess.SubprocessError):
        parser.exit(2, 'invalid evidence or storage unavailable\n')


if __name__ == '__main__':
    main()
