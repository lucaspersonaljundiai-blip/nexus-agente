"""Four PG16.15 regressions: real release hook after PATCH then DELETE.
CREATE is seeded; HTTP is fictitious. Not provider E2E. No server is launched.
Historical receipt_change_v2 and its baseline0911 manifest remain untouched.
"""
import hashlib
import json
import unittest
from contextlib import contextmanager
from pathlib import Path

import test_receipt_change_v2_pg as receipt
import test_waitlist_ledger_pg as ledger
from nexus_adaptacao.family_waitlist_pg import FamilyWaitlistPG

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
rows = receipt.row_snapshot


def verify_sources():
    manifest = json.loads((HERE / 'waitlist_release_change_manifest.json').read_text())
    for path, digest in manifest['required_sha256'].items():
        if hashlib.sha256((ROOT / path).read_bytes()).hexdigest() != digest:
            raise PermissionError('Release regression source mismatch: ' + path)


class WaitlistReleaseChangePG(unittest.TestCase):
    unchanged = receipt.ReceiptChangeV2PG.unchanged
    applied = receipt.ReceiptChangeV2PG.applied

    def setUp(self):
        receipt.acknowledge()
        verify_sources()
        receipt.acl.reset()
        receipt.migrate(True)
        ledger.migration(True)  # Only reviewed ledger DDL; no old suite or grants.

    def ready(self):
        c = receipt.Case().moved().confirm_current()
        c.destination = c.holds()[0].occupancy
        self.assertEqual(c.destination.start, c.start)
        c.adapter = FamilyWaitlistPG(
            provider=c.engine.provider, clinic='clinic', run_id=ledger.RUN,
            still_active=lambda: True, refresh=lambda *args: None, enabled=True)
        c.engine._waitlist_release = c.adapter.record_release
        c.events_before = rows('SELECT * FROM nexus_family_pilot_events ORDER BY event_digest')
        self.assertEqual(self.vacancies(), [])
        return c

    @staticmethod
    def vacancies():
        return rows('SELECT * FROM nexus_family_waitlist_vacancies ORDER BY operation_id')

    def notice(self, c):
        return rows('''SELECT e.reply_text,e.reply_payload,e.delivery_state
            FROM nexus_family_pilot_events e JOIN morpheus_changes_v1.operations o
            ON e.clinic_id=o.clinic AND e.event_digest=o.confirmation_reference
            WHERE o.operation_id=%s''', (c.op,))

    def released(self, c):
        self.applied(c)
        d = c.destination
        self.assertEqual(rows('''SELECT clinic_id,run_id,state,operation_id,booking_id,booking_revision,
            calendar_id,professional_id,unit_id,service_id,starts_at,ends_at,source_digest
            FROM nexus_family_waitlist_vacancies'''),
            [('clinic',ledger.RUN,'pending',c.op,d.booking,2,d.calendar,d.professional,d.unit,d.service,
              d.start,d.end,d.occupancy_digest())])
        self.assertEqual(rows('SELECT state FROM morpheus_changes_v1.operations WHERE operation_id=%s',
                              (c.op,)), [('applied',)])
        self.assertEqual(self.notice(c), [(
            'Cancelamento de teste confirmado na agenda. Nenhuma consulta clinica real.',
            None, 'queued')])

    def not_released(self, c, state):
        self.assertEqual(self.vacancies(), [])
        self.assertEqual(rows('SELECT active,pending,revision FROM morpheus_changes_v1.bookings'),
                         [(True,c.op,1)])
        self.assertEqual(rows('SELECT state FROM morpheus_changes_v1.operations WHERE operation_id=%s',
                              (c.op,)), [(state,)])
        self.assertEqual(rows('SELECT count(*) FROM morpheus_changes_v1.applied_events'), [(1,)])
        self.assertEqual(self.notice(c), [('',None,'none')])
        self.assertEqual(rows('SELECT * FROM nexus_family_pilot_events ORDER BY event_digest'), c.events_before)
        self.assertEqual(len(c.holds()), 1)
        self.assertEqual(c.holds()[0].occupancy, c.destination)
        self.unchanged(c)

    def no_replay(self, c):
        sent = list(c.http)
        self.assertEqual(sent, ['GET','DELETE'])
        self.assertEqual(c.run_current().state, 'reconciliation_required')
        self.assertEqual(c.http, sent)

    def test_01_release_current_revision_two_once_preserves_history(self):
        c = self.ready()
        self.assertEqual(c.run_current().state, 'applied')
        self.released(c)
        before = self.vacancies()
        self.assertEqual(c.recover_current().state, 'applied')
        self.no_replay(c)
        self.assertEqual(self.vacancies(), before)
        self.released(c)

    def test_02_postinsert_failure_rolls_back_release_receipt_notice(self):
        c = self.ready()
        inserted = []
        staged = []

        def fail_after_insert(cur, command):
            c.adapter.record_release(cur, command)
            # Prove INSERT and prior notice/receipt existed on THIS transaction.
            inserted.append(cur.execute('SELECT booking_revision FROM nexus_family_waitlist_vacancies').fetchall())
            staged.append((
                cur.execute('SELECT state FROM morpheus_changes_v1.operations WHERE operation_id=%s',
                            (c.op,)).fetchone(),
                cur.execute('SELECT delivery_state FROM nexus_family_pilot_events WHERE event_digest=%s',
                            (command.confirmation_reference,)).fetchone()))
            raise RuntimeError('synthetic release failure after real INSERT')

        c.engine._waitlist_release = fail_after_insert
        self.assertEqual(c.run_current().state, 'reconciliation_required')
        self.assertEqual(inserted, [[(2,)]])
        self.assertEqual(staged, [(('applied',),('queued',))])
        self.not_released(c, 'claimed')
        c.engine._waitlist_release = c.adapter.record_release
        self.no_replay(c)
        self.not_released(c, 'claimed')

    def test_03_commit_ack_lost_recovers_all_three_without_duplicate(self):
        c = self.ready()
        lost = []

        @contextmanager
        def uncertain():
            with receipt.base.connect() as db:
                yield db
                final = db.execute('SELECT active,revision FROM morpheus_changes_v1.bookings').fetchone() == (False,2)
            if final and not lost:
                lost.append(True)
                raise OSError('synthetic final COMMIT acknowledgement lost')

        c.engine.provider.connect = uncertain
        self.assertEqual(c.run_current().state, 'reconciliation_required')
        self.assertEqual(lost, [True])
        c.engine.provider.connect = receipt.base.connect
        self.released(c)
        queries = ['SELECT * FROM '+table+' ORDER BY 1,2' for table in (
            'morpheus_changes_v1.bookings','morpheus_changes_v1.operations',
            'morpheus_changes_v1.applied_events','nexus_family_cancel_confirmations',
            'nexus_family_pilot_events','nexus_family_waitlist_vacancies')]
        before = [rows(q) for q in queries]
        self.assertEqual(c.recover_current().state, 'applied')
        self.no_replay(c)
        self.assertEqual([rows(q) for q in queries], before)
        self.released(c)

    def test_04_unknown_with_enabled_hook_never_releases_or_replays(self):
        c = self.ready()
        c.delete_timeout = True
        calls = []

        def tracked_release(cur, command):
            calls.append(command.intent.operation_id)
            return c.adapter.record_release(cur, command)

        c.engine._waitlist_release = tracked_release
        self.assertEqual(c.run_current().state, 'reconciliation_required')
        self.not_released(c, 'claimed')  # UNKNOWN provider outcome retains durable claim.
        self.no_replay(c)
        self.assertEqual(calls, [])
        self.not_released(c, 'claimed')  # UNKNOWN provider outcome retains durable claim.


if __name__ == '__main__':
    receipt.acknowledge()
    verify_sources()
    with receipt.conn() as db:
        print('Disposable identity:', receipt.validate(db), flush=True)
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(WaitlistReleaseChangePG)
    assert suite.countTestCases() == 4
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    raise SystemExit(0 if result.wasSuccessful() else 1)
