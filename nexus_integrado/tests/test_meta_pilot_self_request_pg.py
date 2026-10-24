"""Real HMAC/AES + simulated DBAPI. No real PG/clinical identities/transport."""
from copy import deepcopy
import unittest
from unittest.mock import patch

from tests import test_meta_authenticated_ingress_pg as source
from nexus_adaptacao.meta_pilot_self_request_pg import (
    PostgresFictionalSelfRequestStore, PilotRequestUnavailable, _START)


class DB(source.DB):
    def __init__(self):
        super().__init__()
        self.requests = {}
        self.lose_request_ack = False
        self.corrupt_request_readback = False
        self.hide_origin = False
    def connect(self):
        self.connections += 1
        return Connection(self)


class Connection(source.Connection):
    def __init__(self, db):
        super().__init__(db)
        self.requests = deepcopy(db.requests)
        self.request_dirty = False
    def cursor(self): return Cursor(self)
    def commit(self):
        super().commit()
        if self.request_dirty:
            self.db.requests = self.requests
            if self.db.lose_request_ack:
                raise TimeoutError('Synthetic unknown request commit')


class Cursor(source.Cursor):
    def execute(self, sql, params=()):
        con = self.connection
        if 'nexus_meta_pilot_requests_v1' not in sql:
            super().execute(sql, params)
            if (con.db.hide_origin and con.db.connections >= 3
                    and sql.startswith('SELECT ingress_ref')):
                self.row = None
            return
        con.db.calls.append(sql)
        if sql.lstrip().startswith('INSERT INTO'):
            event_hash, ref, patient, now, *envelope = params
            if event_hash not in con.requests:
                con.requests[event_hash] = (ref, patient, now, *envelope)
                con.request_dirty = True
            self.row = None
        elif sql.startswith('SELECT request_ref'):
            self.row = con.requests.get(params[0])
            if self.row and con.db.corrupt_request_readback and not con.request_dirty:
                self.row = (*self.row[:-1], b'corrupt')
        else: raise AssertionError('Unexpected request SQL')


class RequestTests(unittest.TestCase):
    def setUp(self):
        self.source = source.IngressTests()
        self.source.setUp()
        self.source.db = self.db = DB()
        self.ingress = self.source.service()
    def store(self, **kwargs):
        return PostgresFictionalSelfRequestStore(ingress=self.ingress,
            **(dict(enabled=True, fictional_pilot=True) | kwargs))
    def payload(self):
        data = self.source.payload()
        self.source.message(data)['text']['body'] = _START
        return data
    def signed(self, data=None): return self.source.signed(data or self.payload())
    def test_same_origin_same_request_new_message_independent_patient(self):
        store = self.store()
        first = store.start(*self.signed())
        replay = store.start(*self.signed())
        self.assertEqual(first, replay)
        self.assertEqual(len({first.request_ref, first.patient_ref, first.contact_ref,
                              first.channel_ref, first.ingress_ref}), 5)
        self.assertEqual((first.patient_state, first.acting_for, first.operation),
                         ('unverified_prospective', 'self', 'create'))
        self.assertFalse(hasattr(first, 'confirmed'))
        newer = self.payload()
        self.source.message(newer)['id'] = 'wamid.synthetic-second'
        second = store.start(*self.signed(newer))
        self.assertNotEqual(first.request_ref, second.request_ref)
        self.assertNotEqual(first.patient_ref, second.patient_ref)
        self.assertEqual(first.contact_ref, second.contact_ref)
        self.assertEqual(len(self.db.requests), 2)

    def test_explicit_gates_and_exact_action_fail_before_io(self):
        for kwargs in ({'enabled': False}, {'fictional_pilot': False}):
            with self.assertRaises(PilotRequestUnavailable): self.store(**kwargs).start(*self.signed())
        for text in (_START.lower(), _START + ' ', 'CONFIRMAR', 'oi', 'NEXUS TESTE AGENDAR PARA TERCEIRO'):
            payload = self.payload()
            self.source.message(payload)['text']['body'] = text
            with self.assertRaises(PilotRequestUnavailable): self.store().start(*self.signed(payload))
        payload = self.payload()
        self.source.message(payload)['context'] = {'id': 'wamid.synthetic-context', 'from': '5511222220000'}
        with self.assertRaises(PilotRequestUnavailable): self.store().start(*self.signed(payload))
        raw, _ = self.signed()
        with self.assertRaises(PilotRequestUnavailable): self.store().start(raw, 'sha256=' + '0' * 64)
        self.assertEqual(self.db.connections, 0)

    def test_authenticated_receipt_does_not_replace_independent_origin_read(self):
        self.db.hide_origin = True
        with self.assertRaises(PilotRequestUnavailable): self.store().start(*self.signed())
        self.assertEqual(len(self.db.rows), 1)
        self.assertEqual(self.db.requests, {})

    def test_generated_alias_rejected_before_request_insert(self):
        # Patch only after real ingress capture; force independent request/patient
        # generator to return one value. No collision retries or aliased identity.
        actual = self.ingress.capture
        def capture(*args):
            receipt = actual(*args)
            self.collision_patch = patch('nexus_adaptacao.meta_pilot_self_request_pg.secrets.token_urlsafe',
                                         return_value='same-synthetic-id')
            self.collision_patch.start()
            return receipt
        self.ingress.capture = capture
        try:
            with self.assertRaises(PilotRequestUnavailable): self.store().start(*self.signed())
        finally:
            self.collision_patch.stop()
        self.assertFalse(any('INSERT INTO nexus_meta_pilot_requests' in s for s in self.db.calls))

    def test_unknown_commit_no_retry_and_corrupt_readback_no_success(self):
        self.db.lose_request_ack = True
        with self.assertRaisesRegex(PilotRequestUnavailable, '^Pilot request unavailable; reconcile uncertain write$'):
            self.store().start(*self.signed())
        self.assertEqual(len(self.db.requests), 1)
        self.assertEqual(self.db.connections, 3)
        self.setUp()
        self.db.corrupt_request_readback = True
        with self.assertRaises(PilotRequestUnavailable): self.store().start(*self.signed())
        self.assertEqual(self.db.connections, 4)

    def test_sender_collision_cannot_create_additional_request(self):
        self.store().start(*self.signed())
        changed = self.payload()
        self.source.message(changed)['from'] = '5511888880000'
        with self.assertRaises(PilotRequestUnavailable): self.store().start(*self.signed(changed))
        self.assertEqual(len(self.db.requests), 1)


if __name__ == '__main__': unittest.main()
