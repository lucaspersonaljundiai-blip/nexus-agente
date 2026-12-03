"""Regression contract for the V8 session state machine.

Freezes behaviour that is already proven (BOOKED on 19/11 and 02/12/2026).
A change that breaks one of these needs a spec, not a test edit.
"""
import unittest
from datetime import datetime, timedelta, timezone

from hypothesis import given, strategies as st

from scripts import v8_session_store as S

TERMINAL = {'BOOKED', 'HOLD', 'EXPIRED'}


class StateMachineContract(unittest.TestCase):
    def test_every_phase_has_a_row_and_targets_are_known(self):
        self.assertEqual(set(S._NEXT), set(S.PHASES))
        for src, dsts in S._NEXT.items():
            self.assertLessEqual(dsts, S.PHASES, src)

    def test_terminal_phases_have_no_exit(self):
        for p in TERMINAL:
            self.assertEqual(S._NEXT[p], set(), p)

    def test_booked_only_from_booking(self):
        into = {s for s, d in S._NEXT.items() if 'BOOKED' in d}
        self.assertEqual(into, {'BOOKING'})

    def test_booking_only_after_professional_approval(self):
        into = {s for s, d in S._NEXT.items() if 'BOOKING' in d}
        self.assertEqual(into, {'APPROVED'})

    def test_approval_only_from_awaiting_professional(self):
        into = {s for s, d in S._NEXT.items() if 'APPROVED' in d}
        # Owner option A (03/12): SELECTED -> APPROVED exists only for direct booking in
        # multi-patient mode; the store requires the flag and the derived marker (test_v8_direct_booking).
        self.assertEqual(into, {'AWAITING_PROFESSIONAL', 'SELECTED'})

    def test_every_phase_can_reach_a_terminal(self):
        for start in S.PHASES:
            seen, todo = {start}, [start]
            while todo:
                for n in S._NEXT[todo.pop()]:
                    if n not in seen:
                        seen.add(n)
                        todo.append(n)
            self.assertTrue(seen & TERMINAL, start)


class TimestampContract(unittest.TestCase):
    @given(st.datetimes(min_value=datetime(2000, 1, 1), max_value=datetime(2100, 1, 1),
                        timezones=st.just(timezone.utc)))
    def test_canonical_utc_isoformat_is_accepted_and_round_trips(self, dt):
        self.assertEqual(S._time(dt.isoformat()), dt)

    @given(st.datetimes(min_value=datetime(2000, 1, 1), max_value=datetime(2100, 1, 1)))
    def test_naive_time_is_rejected(self, dt):
        with self.assertRaises(Exception):
            S._time(dt.isoformat())

    @given(st.integers(min_value=1, max_value=14).map(lambda h: timezone(timedelta(hours=h))),
           st.datetimes(min_value=datetime(2000, 1, 1), max_value=datetime(2100, 1, 1)))
    def test_other_offsets_are_rejected(self, tz, dt):
        with self.assertRaises(Exception):
            S._time(dt.replace(tzinfo=tz).isoformat())

    def test_plain_Z_without_microseconds_is_rejected(self):
        with self.assertRaises(Exception):
            S._time('2026-12-03T10:00:00Z')


if __name__ == '__main__':
    unittest.main()
