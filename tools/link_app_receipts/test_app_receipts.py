import copy
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import os
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from app_receipts import Ledger, Rejected, process


THREAD = '10000000-0000-4000-a000-000000000001'
TURN = '10000000-0000-4000-a000-000000000002'
USER = '10000000-0000-4000-a000-000000000003'
AGENT = '10000000-0000-4000-a000-000000000004'
CORR = 'LINK-SYNTH-12345678'
PROMPT = f'Teste fictício. Responda com a correlação {CORR}.'
ANSWER = f'**Correlação** `{CORR}`.\nResposta fictícia de teste.'


def fixture():
    return {'request': {'thread_id': THREAD, 'correlation_id': CORR, 'prompt': PROMPT},
            'read_thread': {'thread': {'id': THREAD, 'kind': 'chatgpt'}, 'turns': [
                {'id': TURN, 'status': 'completed', 'error': None, 'items': [
                    {'type': 'userMessage', 'id': USER, 'content': [{'type': 'text', 'text': PROMPT}]},
                    {'type': 'agentMessage', 'id': AGENT, 'text': ANSWER}]}]}}


class CorrelationTests(unittest.TestCase):
    def setUp(self):
        self.payload = fixture()
        self.page = self.payload['read_thread']
        self.turn = self.page['turns'][0]
        self.user, self.agent = self.turn['items']

    def observe(self):
        return process('observe', self.payload)

    def test_correlated_answer_does_not_imply_semantic_acceptance(self):
        result = self.observe()
        self.assertEqual(result['state'], 'correlated_response_observed')
        self.assertEqual(result['turn_id'], TURN)
        self.assertEqual(result['reply_message_id'], AGENT)
        self.assertNotIn('text', result)

    def test_different_thread_or_kind_is_rejected(self):
        for field, value in [('id', AGENT), ('kind', 'codex')]:
            with self.subTest(field=field):
                change = fixture()
                change['read_thread']['thread'][field] = value
                with self.assertRaises(Rejected): process('observe', change)

    def test_outbound_must_match_exact_text_role_and_completeness(self):
        for tweak in ('text', 'role', 'truncated', 'truncated_part'):
            with self.subTest(tweak=tweak):
                value = fixture()
                user = value['read_thread']['turns'][0]['items'][0]
                if tweak == 'text': user['content'][0]['text'] += ' '
                if tweak == 'role': user['type'] = 'agentMessage'
                if tweak == 'truncated': user['truncated'] = True
                if tweak == 'truncated_part': user['content'][0]['truncated'] = True
                with self.assertRaises(Rejected): process('observe', value)

    def test_reply_in_another_turn_or_before_request_cannot_ack(self):
        self.turn['items'] = [self.agent, self.user]
        self.page['turns'].append(dict(self.turn, id=AGENT, items=[self.agent]))
        self.assertEqual(self.observe()['state'], 'observed')

    def test_other_user_message_ends_reply_scope(self):
        self.turn['items'].insert(1, dict(self.user, content=[{'type': 'text', 'text': 'Outro pedido'}]))
        self.assertEqual(self.observe()['state'], 'observed')

    def test_running_or_failed_turn_cannot_ack(self):
        self.turn['status'] = 'inProgress'
        self.assertEqual(self.observe()['state'], 'observed')
        self.turn.update(status='completed', error={'message': 'fixture only'})
        self.assertEqual(self.observe()['state'], 'observed')

    def test_missing_truncated_or_longer_correlation_cannot_ack(self):
        for reply in ('', '  ', CORR + '-suffix', CORR + '.next', 'X' + CORR, 'sem correlação'):
            with self.subTest(reply=reply):
                self.agent['text'] = reply
                self.assertEqual(self.observe()['state'], 'observed')
        self.agent.update(text=ANSWER, truncated=True)
        self.assertEqual(self.observe()['state'], 'observed')

    def test_tool_receipt_is_not_a_chat_response(self):
        self.agent['type'] = 'toolResult'
        self.assertEqual(self.observe()['state'], 'observed')

    def test_repeated_user_or_correlated_reply_is_ambiguous(self):
        for item in (self.user, self.agent):
            with self.subTest(kind=item['type']):
                self.turn['items'].append(copy.deepcopy(item))
                with self.assertRaises(Rejected): self.observe()
                self.turn['items'].pop()

    def test_reused_response_identifier_is_rejected(self):
        self.agent['id'] = USER
        with self.assertRaises(Rejected): self.observe()

    def test_explicit_ack_requires_the_registered_first_line(self):
        line = 'ACK ' + CORR
        self.payload['request'].update(prompt=PROMPT + '\n' + line, ack_line=line)
        self.user['content'][0]['text'] = self.payload['request']['prompt']
        self.assertEqual(self.observe()['state'], 'correlated_response_observed')
        self.agent['text'] = line + '\nOutra informação fictícia.'
        self.assertEqual(self.observe()['state'], 'explicit_ack_line_observed')

    def test_rejects_an_unrecognized_legacy_writer_before_opening_database(self):
        with tempfile.TemporaryDirectory(prefix='link-receipt-pin-') as folder:
            writer = Path(folder, 'receipt_store.py')
            writer.write_text('raise AssertionError("untrusted writer executed")', encoding='utf-8')
            with self.assertRaisesRegex(Rejected, 'unexpected receipt_store.py'):
                Ledger(writer)
            self.assertFalse(Path(folder, 'data').exists())


class LedgerTests(unittest.TestCase):
    def setUp(self):
        source = os.environ.get('LINK_RECEIPT_STORE_SOURCE')
        if not source:
            self.skipTest('set LINK_RECEIPT_STORE_SOURCE to the reviewed receipt_store.py')
        folder = tempfile.TemporaryDirectory(prefix='link-receipt-test-')
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        # Only the writer source is copied. No operational database is opened.
        writer = self.folder / 'receipt_store.py'
        shutil.copyfile(source, writer)
        self.ledger = Ledger(writer)
        self.payload = fixture()

    def test_observation_requires_registration(self):
        with self.assertRaises(Rejected): process('observe', self.payload, self.ledger)
        self.assertFalse((self.folder / 'data').exists())

    def test_persist_replay_conflict_and_redacted_storage(self):
        process('prepare', self.payload, self.ledger)
        expected = process('observe', self.payload, self.ledger)
        self.assertEqual(process('observe', self.payload, self.ledger), expected)
        self.payload['read_thread']['turns'][0]['items'][1]['text'] += 'mudou'
        with self.assertRaises(Rejected): process('observe', self.payload, self.ledger)
        self.assertEqual(self.ledger.read(CORR, 'correlated_response_observed'), expected)
        with closing(sqlite3.connect(self.folder / 'data/app-receipts.sqlite')) as db:
            rows = db.execute('SELECT body FROM app_receipts').fetchall()
        self.assertEqual(len(rows), 3)
        self.assertNotIn('fictíc', str(rows))

    def test_concurrent_binding_conflict_cannot_report_two_successes(self):
        other = copy.deepcopy(self.payload)
        other['request']['thread_id'] = AGENT
        def attempt(payload):
            try:
                return process('prepare', payload, self.ledger)
            except Rejected:
                return None
        with ThreadPoolExecutor(max_workers=2) as pool:
            successful = [v for v in pool.map(attempt, [self.payload, other]) if v]
        self.assertEqual(len(successful), 1)
        self.assertEqual(self.ledger.read(CORR, 'unconfirmed'), successful[0])


if __name__ == '__main__':
    unittest.main()
