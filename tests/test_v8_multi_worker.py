import os
import unittest
from datetime import datetime, timezone

from scripts.v8_multi_worker import MultiWorker, list_attendances
from scripts.v8_session_store import SessionStoreUnavailable


class W:
    def __init__(self, fn): self.fn = fn
    def tick(self): return self.fn()


class MultiWorkerIsolation(unittest.TestCase):
    def test_failure_in_one_attendance_does_not_stop_the_others(self):
        items = [dict(kind='SESSION', id='a'), dict(kind='SESSION', id='b'), dict(kind='INTAKE', id='c')]
        calls = []
        def factory(i):
            def tick():
                calls.append(i['id'])
                if i['id'] == 'a':
                    raise RuntimeError('boom')
                return 'WAIT_USER_MESSAGE'
            return W(tick)
        mw = MultiWorker(lister=lambda: items, factory=factory, clock=None)
        self.assertEqual(mw.tick(), 'HOLD_PRIVATE_REVIEW')
        self.assertEqual(calls, ['a', 'b', 'c'])
        calls.clear()
        self.assertEqual(mw.tick(), 'WAIT_USER_MESSAGE')      # a is held, never replayed
        self.assertEqual(calls, ['b', 'c'])

    def test_database_outage_reconnects_without_halting(self):
        def factory(i):
            def tick(): raise SessionStoreUnavailable('x')
            return W(tick)
        mw = MultiWorker(lister=lambda: [dict(kind='SESSION', id='a')], factory=factory, clock=None)
        self.assertEqual(mw.tick(), 'WAIT_DATABASE_RECONNECT')
        self.assertFalse(mw.halted)

    def test_no_attendance(self):
        self.assertEqual(MultiWorker(lister=lambda: [], factory=None, clock=None).tick(), 'WAIT_NO_ATTENDANCE')


    def test_stop_between_attendances_does_not_start_next_tick(self):
        from threading import Event
        stop=Event()
        calls=[]
        def factory(i):
            def run():
                calls.append(i['id'])
                stop.set()
                return 'WAIT_USER_MESSAGE'
            return W(run)
        mw=MultiWorker(lister=lambda:[dict(kind='SESSION',id='a'),dict(kind='SESSION',id='b')],
                       factory=factory,clock=None,stop_requested=stop.is_set)
        self.assertEqual(mw.tick(),'STOP_REQUESTED')
        self.assertEqual(mw.tick(),'STOP_REQUESTED')
        self.assertEqual(calls,['a'])

    def test_raw_driver_outage_pauses_without_halt_or_processing_other_sessions(self):
        from psycopg import OperationalError
        calls=[]
        def factory(i):
            def run():
                calls.append(i['id'])
                if len(calls)==1:
                    raise OperationalError('synthetic disconnect')
                return 'WAIT_USER_MESSAGE'
            return W(run)
        mw=MultiWorker(lister=lambda:[dict(kind='SESSION',id='a'),dict(kind='SESSION',id='b')],
                       factory=factory,clock=None)
        self.assertEqual(mw.tick(),'WAIT_DATABASE_RECONNECT')
        self.assertFalse(mw.halted)
        self.assertEqual(calls,['a'])
        self.assertEqual(mw.tick(),'WAIT_USER_MESSAGE')
        self.assertEqual(calls,['a','a','b'])


if __name__ == '__main__':
    unittest.main()
