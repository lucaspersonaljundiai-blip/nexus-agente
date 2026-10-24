"""Real signed ingress/request/AES composition; DBAPI simulation, not PG proof."""
from copy import deepcopy
import unittest

from tests import test_meta_pilot_self_request_pg as request_fixture
from nexus_adaptacao.meta_pilot_service_selection_pg import (
    PostgresFictionalServiceSelectionStore, ServiceSelectionUnavailable)


class DB(request_fixture.DB):
    def __init__(self):
        super().__init__()
        self.selections, self.heads = {}, {}
        self.sequence = 0
        self.lose_selection_ack = False
        self.corrupt_selection_readback = False
        self.corrupt_original_ingress = False
        self.fail_cas = False
    def connect(self):
        self.connections += 1
        return Connection(self)


class Connection(request_fixture.Connection):
    def __init__(self, db):
        super().__init__(db)
        self.selections, self.heads = deepcopy(db.selections), deepcopy(db.heads)
        self.selection_dirty = False
    def cursor(self): return Cursor(self)
    def commit(self):
        super().commit()
        if self.selection_dirty:
            self.db.selections, self.db.heads = self.selections, self.heads
            if self.db.lose_selection_ack: raise TimeoutError('Synthetic lost selection ACK')


class Cursor(request_fixture.Cursor):
    def execute(self, sql, params=()):
        con, db = self.connection, self.connection.db
        if sql.startswith('SELECT origin_event_hash'):
            db.calls.append(sql)
            self.row = next(((key,) for key, value in con.requests.items()
                             if value[0] == params[0]), None)
            return
        if 'nexus_meta_pilot_selections_v1' not in sql:
            super().execute(sql, params)
            if (db.corrupt_original_ingress and 'SELECT ingress_ref' in sql
                    and params[0] in db.requests and self.row):
                self.row = (*self.row[:-1], b'corrupt')
            return
        db.calls.append(sql)
        if sql.startswith('SELECT nextval'):
            db.sequence += 1
            self.row = (db.sequence,)
        elif sql.startswith('SELECT selection_ref'):
            self.row = con.selections.get(params[0])
            if self.row and db.corrupt_selection_readback and not con.selection_dirty:
                self.row = (*self.row[:-1], b'corrupt')
        elif sql.startswith('SELECT revision,selection_ref'):
            self.row = con.heads.get(params[0])
        elif sql.lstrip().startswith('INSERT INTO nexus_meta_pilot_selections_v1.selections'):
            event_hash, ref, request_ref, revision, now, *envelope = params
            con.selections[event_hash] = (ref, request_ref, revision, now, *envelope)
            con.selection_dirty = True
            self.row = None
        elif sql.lstrip().startswith('INSERT INTO nexus_meta_pilot_selections_v1.heads'):
            request_ref, revision, ref = params
            con.heads[request_ref] = (revision, ref)
            self.row = (revision,)
        elif sql.lstrip().startswith('UPDATE nexus_meta_pilot_selections_v1.heads'):
            revision, ref, request_ref, expected_rev, expected_ref = params
            if not db.fail_cas and con.heads.get(request_ref) == (expected_rev, expected_ref):
                con.heads[request_ref] = (revision, ref)
                self.row = (revision,)
            else: self.row = None
        else: raise AssertionError('Unexpected selection SQL')


class SelectionTests(unittest.TestCase):
    def setUp(self):
        self.fixture = request_fixture.RequestTests()
        self.fixture.setUp()
        self.fixture.source.db = self.fixture.db = self.db = DB()
        self.fixture.ingress = self.fixture.source.service()
        self.requests = self.fixture.store()
        self.request = self.requests.start(*self.fixture.signed())
    def store(self, **kwargs):
        return PostgresFictionalServiceSelectionStore(requests=self.requests,
            **(dict(enabled=True, fictional_pilot=True) | kwargs))
    def payload(self, service='does-not-exist', message_id='wamid.synthetic-selection'):
        payload = self.fixture.payload()
        message = self.fixture.source.message(payload)
        message['id'] = message_id
        message['text']['body'] = f'NEXUS TESTE SERVICO {service} PEDIDO {self.request.request_ref}'
        return payload
    def signed(self, payload=None): return self.fixture.source.signed(payload or self.payload())

    def test_unknown_service_remains_unvalidated_and_latest_replay_stable(self):
        first = self.store().select(*self.signed())
        second = self.store().select(*self.signed())
        self.assertEqual(first, second)
        self.assertEqual(first.service_validation, 'unvalidated')
        self.assertEqual(first.requested_service_id, 'does-not-exist')
        self.assertTrue(first.is_current)
        self.assertEqual(first.selection_revision, first.current_revision)
        self.assertFalse(hasattr(first, 'offer_ref'))

    def test_old_replay_never_rewinds_head_and_exposes_current_revision(self):
        first = self.store().select(*self.signed())
        second = self.store().select(*self.signed(self.payload('other-service', 'wamid.synthetic-selection-2')))
        old = self.store().select(*self.signed())
        self.assertEqual(old.selection_revision, first.selection_revision)
        self.assertEqual(old.current_revision, second.selection_revision)
        self.assertFalse(old.is_current)
        self.assertEqual(self.db.heads[self.request.request_ref][0], second.selection_revision)
        self.assertEqual(len(self.db.selections), 2)

    def test_wrong_contact_unknown_request_and_corrupt_original_origin_denied(self):
        payload = self.payload()
        self.fixture.source.message(payload)['from'] = '5511888880000'
        with self.assertRaises(ServiceSelectionUnavailable): self.store().select(*self.signed(payload))
        payload = self.payload(message_id='wamid.synthetic-unknown-request')
        self.fixture.source.message(payload)['text']['body'] = 'NEXUS TESTE SERVICO service PEDIDO unknown-request'
        with self.assertRaises(ServiceSelectionUnavailable): self.store().select(*self.signed(payload))
        # Same syntactically valid contact on another authenticated clinic/channel
        # is not authority over the first request, even with its opaque reference.
        other_ingress = self.fixture.source.service(clinic_phone_ids={
            'clinic': '12345678901', 'other-clinic': '99999999999'})
        other_requests = request_fixture.PostgresFictionalSelfRequestStore(
            ingress=other_ingress, enabled=True, fictional_pilot=True)
        other_store = PostgresFictionalServiceSelectionStore(
            requests=other_requests, enabled=True, fictional_pilot=True)
        payload = self.payload(message_id='wamid.synthetic-cross-clinic')
        payload['entry'][0]['changes'][0]['value']['metadata']['phone_number_id'] = '99999999999'
        with self.assertRaises(ServiceSelectionUnavailable): other_store.select(*self.signed(payload))
        self.db.corrupt_original_ingress = True
        with self.assertRaises(ServiceSelectionUnavailable): self.store().select(*self.signed())
        self.assertEqual(self.db.selections, {})

    def test_disabled_and_nonexact_or_context_action_fail_before_new_io(self):
        before = self.db.connections
        for kwargs in ({'enabled': False}, {'fictional_pilot': False}):
            with self.assertRaises(ServiceSelectionUnavailable): self.store(**kwargs).select(*self.signed())
        for text in ('CONFIRMAR', 'NEXUS TESTE SERVICO s PEDIDO p ', 'nexus teste servico s pedido p',
                     'NEXUS TESTE SERVICO two words PEDIDO p'):
            payload = self.payload()
            self.fixture.source.message(payload)['text']['body'] = text
            with self.assertRaises(ServiceSelectionUnavailable): self.store().select(*self.signed(payload))
        payload = self.payload()
        self.fixture.source.message(payload)['context'] = {'id': 'wamid.synthetic-context'}
        with self.assertRaises(ServiceSelectionUnavailable): self.store().select(*self.signed(payload))
        self.assertEqual(self.db.connections, before)

    def test_unknown_commit_and_corrupt_readback_no_success_or_retry(self):
        before = self.db.connections
        self.db.lose_selection_ack = True
        with self.assertRaises(ServiceSelectionUnavailable): self.store().select(*self.signed())
        self.assertEqual(self.db.connections, before + 3)
        self.assertEqual(len(self.db.selections), 1)
        self.setUp()
        self.db.corrupt_selection_readback = True
        with self.assertRaises(ServiceSelectionUnavailable): self.store().select(*self.signed())

    def test_head_cas_failure_rolls_back_new_selection(self):
        first = self.store().select(*self.signed())
        self.db.fail_cas = True
        with self.assertRaises(ServiceSelectionUnavailable):
            self.store().select(*self.signed(self.payload('new', 'wamid.synthetic-second')))
        self.assertEqual(len(self.db.selections), 1)
        self.assertEqual(self.db.heads[self.request.request_ref][0], first.selection_revision)


if __name__ == '__main__': unittest.main()
