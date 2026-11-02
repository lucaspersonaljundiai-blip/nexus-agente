"""Offline durable-linkage checks; scripted cursor, no PostgreSQL/provider."""
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import hashlib
import json
import unittest

from nexus_adaptacao import pilot_shared_create_authority_pg as owner
from nexus_adaptacao.family_calendar_write_pg import BookingBinding, _encode, finalize_episode
from nexus_adaptacao.calendar_write_candidate import WriteIntent


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True)


class Cursor:
    def __init__(self, row):
        self.row, self.queries = row, []
    def execute(self, query, args):
        self.queries.append((query, args))
        self.rows = [self.row] if self.row is not None else []
    def fetchone(self):
        return self.rows.pop(0) if self.rows else None


class WaitlistBookingSourceV2(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 11, 2, 10, 0, tzinfo=timezone.utc)
        contact, selection, acceptance = 'c'*64, 'a'*64, 'b'*64
        identity = hashlib.sha256(canonical(['clinic', contact, 'revision', 'slot']).encode()).hexdigest()
        intent = WriteIntent('clinic', 'calendar', 'professional', 'unit', identity,
                             identity, 'create', self.now+timedelta(hours=1),
                             self.now+timedelta(hours=2))
        proposal = BookingBinding(intent, 'slot', contact, '0'*64, '0'*64, 'revision', 'old-read')
        self.original = dict(v=1, handoff_version=2, purpose='booking_confirmation',
            id='A'*32, clinic='clinic', contact=contact, run='run', operation='handoff',
            slot='slot', slot_digest='1'*64, created=self.now.isoformat(), ttl_seconds=300,
            options=[['slot',intent.start.isoformat()]],
            expires=(self.now+timedelta(minutes=5)).isoformat(),
            calendar_bindings={'slot':_encode(proposal)})
        raw = canonical(self.original)
        source = dict(version=2, purpose='booking_confirmation', run='run', operation='handoff',
            selection_event=selection, acceptance_event=acceptance,
            original_offer=self.original, original_offer_sha256=hashlib.sha256(raw.encode()).hexdigest(),
            acceptance_read_ref='fresh-read')
        self.offer = dict(self.original,
                          calendar_bindings={'slot':_encode(replace(proposal, availability_ref='fresh-read'))},
                          waitlist_source=source, selected_at=self.now.isoformat(),
                          expires=self.original['expires'])
        self.binding = finalize_episode(replace(proposal, availability_ref='fresh-read'),
                                        event_digest=acceptance, offer_sha256='d'*64)
        self.row = ['A'*32, raw, 'accepted', selection, 'e'*64, self.now,
                    acceptance, 'f'*64, self.now+timedelta(seconds=30),
                    'fresh-read', self.now+timedelta(minutes=5)]

    def verify(self, row=None, offer=None, terminal=False):
        cur = Cursor(self.row if row is None else row)
        owner.verify_waitlist_booking_source(cur, self.binding,
            self.offer if offer is None else offer, terminal=terminal)
        return cur

    def test_exact_accepted_linkage_and_query(self):
        cur = self.verify()
        self.assertEqual(cur.queries[0][1], ('clinic','run','handoff','c'*64,'b'*64))

    def test_normal_offer_does_not_query_handoff(self):
        cur = self.verify(offer={'v':1})
        self.assertEqual(cur.queries, [])

    def test_legacy_waitlist_envelope_cannot_become_consent(self):
        for offer in ({'slot_digest':'a'*64}, {'handoff_version':1}, {'purpose':'booking_confirmation'}):
            with self.subTest(offer=offer), self.assertRaises(owner.SharedCreateRejected):
                self.verify(offer=offer)

    def test_protocol_or_patient_or_resource_swaps_rejected(self):
        for field, value in (('handoff_version',1), ('purpose','interest'),
                             ('contact','d'*64), ('slot','other'), ('run','other')):
            changed = deepcopy(self.offer)
            changed['waitlist_source']['original_offer'][field] = value
            with self.subTest(field=field), self.assertRaises(owner.SharedCreateRejected):
                self.verify(offer=changed)

    def test_wrong_event_selection_read_or_extra_metadata_rejected(self):
        for key,value in (('acceptance_event','a'*64), ('selection_event','b'*64),
                          ('acceptance_read_ref','other'), ('extra','not-allowed')):
            changed = deepcopy(self.offer)
            changed['waitlist_source'][key] = value
            with self.subTest(key=key), self.assertRaises(owner.SharedCreateRejected):
                self.verify(offer=changed)

    def test_missing_or_changed_durable_handoff_rejected(self):
        cur = Cursor(None)
        with self.assertRaises(owner.SharedCreateRejected):
            owner.verify_waitlist_booking_source(cur,self.binding,self.offer)
        for index,value in ((1, self.row[1]+' '), (3,'d'*64), (6,'a'*64),
                            (7,self.row[4]), (9,'other'), (10,self.now)):
            changed = list(self.row); changed[index] = value
            with self.subTest(index=index), self.assertRaises(owner.SharedCreateRejected):
                self.verify(row=changed)

    def test_only_terminal_provenance_survives_post_acceptance_invalidation(self):
        changed = list(self.row); changed[2] = 'invalidated'
        with self.assertRaises(owner.SharedCreateRejected):
            self.verify(row=changed)
        self.verify(row=changed,terminal=True)
        changed[6] = None
        with self.assertRaises(owner.SharedCreateRejected):
            self.verify(row=changed,terminal=True)

    def test_unknown_or_unaccepted_state_never_authorizes(self):
        for state in ('planned','selected','unknown','expired'):
            changed = list(self.row); changed[2] = state
            with self.subTest(state=state), self.assertRaises(owner.SharedCreateRejected):
                self.verify(row=changed,terminal=True)

    def test_final_snapshot_cannot_relabel_original_offer_metadata(self):
        for field in ('id','created','ttl_seconds','options','run','operation',
                      'slot','slot_digest','purpose','handoff_version'):
            changed = deepcopy(self.offer)
            changed[field] = {'tampered':True}
            with self.subTest(field=field), self.assertRaises(owner.SharedCreateRejected):
                self.verify(offer=changed)
        changed = deepcopy(self.offer)
        del changed['id']
        with self.assertRaises(owner.SharedCreateRejected):
            self.verify(offer=changed)

    def test_exact_final_reconstruction_rejects_extra_or_stale_binding(self):
        for change in ({'extra':'untrusted'},
                       {'calendar_bindings':deepcopy(self.original['calendar_bindings'])}):
            changed = deepcopy(self.offer); changed.update(change)
            with self.subTest(change=change), self.assertRaises(owner.SharedCreateRejected):
                self.verify(offer=changed)

    def test_selection_time_and_deadline_not_rewritten(self):
        for key,value in (('selected_at',(self.now+timedelta(seconds=1)).isoformat()),
                          ('expires',(self.now+timedelta(minutes=10)).isoformat())):
            changed = deepcopy(self.offer); changed[key] = value
            with self.subTest(key=key), self.assertRaises(owner.SharedCreateRejected):
                self.verify(offer=changed)

    def test_original_mapping_changed_even_with_recomputed_hash_rejected(self):
        changed = deepcopy(self.offer)
        original = changed['waitlist_source']['original_offer']
        raw = json.loads(original['calendar_bindings']['slot'])
        raw['mapping_revision'] = 'foreign'
        original['calendar_bindings']['slot'] = canonical(raw)
        changed['waitlist_source']['original_offer_sha256'] = hashlib.sha256(canonical(original).encode()).hexdigest()
        with self.assertRaises(owner.SharedCreateRejected):
            self.verify(offer=changed)


if __name__ == '__main__':
    unittest.main()
