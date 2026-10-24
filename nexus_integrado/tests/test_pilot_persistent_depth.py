"""Clinic cascade budget must not relax across restarts or stale workers."""
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from threading import Event
import tempfile
import unittest

from test_cascade import NOW, original
from pilot_flow_scenario import PilotLab
from nexus_adaptacao.cascade import CascadeEngine
from nexus_adaptacao.durable_agenda import DurableAgenda


class PersistentCascadeDepthTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'policy.sqlite'
        DurableAgenda.create(self.path, 'pilot', original())

    def engine(self, clinic='pilot', **kwargs):
        return CascadeEngine(DurableAgenda.open(self.path, clinic),
                             refresh=lambda now: None, **kwargs)

    def test_restart_inherits_configured_budget(self):
        self.engine(max_depth=1)
        self.assertEqual(self.engine().max_depth, 1)

    def test_existing_worker_observes_tighter_budget(self):
        worker = self.engine(max_depth=2)
        self.engine(max_depth=1)
        self.assertEqual(worker.max_depth, 1)

    def test_constructor_cannot_silently_relax_persisted_budget(self):
        self.engine(max_depth=1)
        with self.assertRaisesRegex(ValueError, 'relax'):
            self.engine(max_depth=2)
        self.assertEqual(self.engine().max_depth, 1)

    def test_default_and_other_clinic_are_independent(self):
        self.assertEqual(self.engine().max_depth, 2)
        self.engine(max_depth=1)
        DurableAgenda.create(self.path, 'other', original())
        self.assertEqual(self.engine('other').max_depth, 2)

    def test_read_does_not_wait_on_another_workers_python_lock(self):
        worker = self.engine(max_depth=1)
        held, release = Event(), Event()

        def hold_lock():
            with worker.agenda.lock.mutex:
                held.set()
                release.wait(timeout=5)

        with ThreadPoolExecutor(max_workers=2) as pool:
            owner = pool.submit(hold_lock)
            self.assertTrue(held.wait(timeout=2))
            try:
                self.assertEqual(pool.submit(lambda: worker.max_depth).result(timeout=2), 1)
            finally:
                release.set()
            owner.result(timeout=2)

    def test_attached_coordinator_uses_same_policy(self):
        engine = self.engine(max_depth=1)
        with engine.agenda.lock:
            attached = CascadeEngine.attach_existing_transaction(engine.agenda)
            self.assertEqual(attached.max_depth, 1)
        with self.assertRaises(ValueError):
            with engine.agenda.lock:
                CascadeEngine.attach_existing_transaction(engine.agenda, max_depth=2)

    def test_existing_offer_is_checked_again_at_acceptance(self):
        worker = self.engine(max_depth=2)
        offered = worker.cancel('ba', now=NOW).newly_prepared[0]
        with worker.agenda.lock:
            worker.agenda.lock.db.execute(
                'UPDATE cascade_offer_lineage SET depth=1 WHERE clinic_id=? AND offer_id=?',
                ('pilot', offered.offer_id))
        self.engine(max_depth=1)
        result = worker.respond(offered.offer_id, 'd1', now=NOW, max_new_offers=0)
        self.assertEqual(result.decision['status'], 'rejected')
        self.assertEqual(DurableAgenda.open(self.path, 'pilot').bookings['bb'].slot_id, 'd2')

    def test_policy_tightening_rolls_back_with_outer_transaction(self):
        worker = self.engine(max_depth=2)
        with self.assertRaises(RuntimeError):
            with worker.agenda.lock:
                CascadeEngine(worker.agenda, refresh=lambda now: None, max_depth=1)
                raise RuntimeError('fail before commit')
        self.assertEqual(self.engine().max_depth, 2)

    def test_staged_bridge_rechecks_policy_from_another_worker(self):
        with tempfile.TemporaryDirectory() as directory:
            lab = PilotLab(directory)
            lab.cancel_ana()
            first = lab.next_offer('bruno', 'H1', 0)
            lab.advance.submit(first.offer_id, 'H1', 'first-move', now=lab.now)
            second = lab.next_offer('carla', 'H2', 1)
            lab.advance.stage(second.offer_id, 'H2', 'second-move', now=lab.now)
            CascadeEngine(DurableAgenda.open(lab.path, lab.clinic),
                          refresh=lambda now: None, max_depth=1)
            result = lab.advance.process('second-move')
            self.assertEqual((result.status, result.reason),
                             ('review_required', 'AUTOMATIC_POLICY_REVIEW_REQUIRED'))
            state = DurableAgenda.open(lab.path, lab.clinic)
            self.assertEqual(state._active_booking('carla').slot_id, 'H3')


if __name__ == '__main__':
    unittest.main()
