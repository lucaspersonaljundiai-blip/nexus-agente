"""Five-minute boundaries against the pinned Skynet motor, SQL doubles only."""
from datetime import datetime, timedelta
import json
import unittest
from nexus_adaptacao import family_pilot_pg as pilot
from test_family_pilot_offer_snapshot import Cursor, KEY, NOW
from test_family_pilot_post_insert_deadline import DeadlineCursor


class RuntimeOffer300Tests(unittest.TestCase):
    def prepare(self, cursor_type=Cursor):
        self.cur = cursor_type()
        self.key = ('fictional-clinic', 'fictional-contact')
        self.cur.sessions[self.key] = dict(stage='exams', motive='fixture', visit_kind='first',
            exams=None, exam_kind=None, selected_slot=None, offer_snapshot=None)
        self.turn('2')
        self.offer = json.loads(self.cur.sessions[self.key]['offer_snapshot'])
        self.slot = self.offer['options'][0][0]
        self.assertEqual(self.offer['ttl_seconds'], 300)
        self.assertEqual(datetime.fromisoformat(self.offer['expires']) -
                         datetime.fromisoformat(self.offer['created']), timedelta(seconds=300))
        self.select = pilot._offer_code(self.offer, self.slot, 'select', KEY)
        self.confirm = pilot._offer_code(self.offer, self.slot, 'confirm', KEY)

    def turn(self, text, kind='text'):
        return pilot._patient_turn(self.cur, *self.key, text, input_kind=kind,
                                  offer_ttl_seconds=300, digest_key=KEY, reply_plan={})

    def restore_session(self, elapsed):
        # Serialized SQL-row restoration, not a real process/database restart.
        row = json.dumps(self.cur.sessions[self.key])
        self.cur = Cursor()
        self.cur.sessions[self.key] = json.loads(row)
        self.cur.now = NOW + timedelta(seconds=elapsed)

    def test_confirmation_at_299_after_restore_and_replay_inserts_once(self):
        self.prepare()
        self.turn(self.select, 'list_reply')
        self.restore_session(299)
        self.assertIn('CONFIRMADA', self.turn(self.confirm, 'button_reply'))
        self.turn(self.confirm, 'button_reply')
        self.assertEqual(self.cur.bookings, {(self.key[0], self.slot)})
        inserts = [sql for sql, _ in self.cur.calls if sql.startswith('INSERT INTO nexus_family_pilot_bookings')]
        self.assertEqual(len(inserts), 1)

    def test_confirmation_at_300_after_restore_cannot_book(self):
        self.prepare()
        self.turn(self.select, 'list_reply')
        self.restore_session(300)
        self.assertIn('venceu', self.turn(self.confirm, 'button_reply'))
        self.assertFalse(self.cur.bookings)
        self.assertFalse(any(sql.startswith('INSERT INTO nexus_family_pilot_bookings') for sql, _ in self.cur.calls))

    def test_selection_at_300_after_restore_cannot_confirm_old_offer(self):
        self.prepare()
        self.restore_session(300)
        self.assertIn('venceu', self.turn(self.select, 'list_reply'))
        self.turn(self.confirm, 'button_reply')
        self.assertFalse(self.cur.bookings)
        self.assertIsNone(self.cur.sessions[self.key]['selected_slot'])

    def test_insert_wait_crossing_300_rolls_back_claim(self):
        self.prepare(DeadlineCursor)
        self.turn(self.select, 'list_reply')
        self.cur.after_insert_delay = 300
        self.assertIn('venceu', self.turn(self.confirm, 'button_reply'))
        self.assertFalse(self.cur.bookings)
        self.assertIn('ROLLBACK TO SAVEPOINT nexus_family_slot_claim', [sql for sql, _ in self.cur.calls])


if __name__ == '__main__':
    unittest.main()
