"""Actual waitlist priority transaction + database container/worker SIGKILL.
Only for disposable CI; Calendar and Meta are simulated.
"""
import json
import os
import sys
import time
from datetime import timedelta
from pathlib import Path

import psycopg
from scripts.v8_message_review import MessageReview
from scripts.v8_native_calendar_transport import NativeCalendarLock
from scripts.v8_session_store import V8SessionStore
from scripts.v8_slot_waitlist import SlotWaitlist
from tests.test_v8_slot_waitlist_pg import SlotWaitlistPgTests, B, C, SCOPE, base

MARKER = Path(os.environ["V8_WAITLIST_CRASH_MARKER"])
SCOPE_REVIEW = dict(clinic_id=base.CLINIC, calendar_id=base.CALENDAR, phone_id=base.PHONE)
DECISION = "d" * 64

def connect():
    conn = psycopg.connect(base.DSN, connect_timeout=3)
    try:
        if conn.execute("SELECT current_database()").fetchone() != ("v7_disposable",):
            raise RuntimeError("Refusing non-disposable database")
        conn.commit()
        return conn
    except BaseException:
        conn.close()
        raise

def crash_worker():
    with connect() as conn:
        assert conn.execute("SHOW synchronous_commit").fetchone() == ("on",)
        assert conn.execute("SHOW fsync").fetchone() == ("on",)
    fixture = SlotWaitlistPgTests("test_freed_slot_fifo_exclusive_offer_and_restart_never_double_notifies")
    fixture.setUpClass()
    fixture.setUp()
    fixture.setup_cancelled()
    consumer = fixture.new_consumer()
    sb, sc = fixture.sid(B), fixture.sid(C)
    assert consumer._eligible("chg-waitlist") == [sb, sc]

    class PauseBeforeFinish(MessageReview):
        def finish(self, item, attempt):
            assert item == dict(kind="SESSION", id=sc)
            # The priority transaction has committed; the attempt is still durable.
            with connect() as conn:
                assert conn.execute("SELECT urgency_level FROM nexus_v7_test.v8_waitlist_priority WHERE session_id=%s AND decision_ref=%s", (sc, DECISION)).fetchall() == [(3,)]
                assert conn.execute("SELECT count(*) FROM nexus_v7_test.v8_attendance_attempt WHERE attendance_id=%s", (sc,)).fetchone() == (1,)
                assert conn.execute("SELECT count(*) FROM nexus_v7_test.v8_attendance_review WHERE attendance_id=%s", (sc,)).fetchone() == (0,)
            tmp = MARKER.with_suffix(".tmp")
            with tmp.open("x") as f:
                json.dump(dict(sb=sb, sc=sc), f)
                f.flush()
                os.fsync(f.fileno())
            tmp.replace(MARKER)
            while True:
                time.sleep(1)

    consumer.review = PauseBeforeFinish(fixture.sess, SCOPE_REVIEW)
    consumer.record_priority(sc, urgency_level=3, decision_ref=DECISION,
        expires_at=base.now()+timedelta(minutes=20), operator_authority=lambda:True)
    raise AssertionError("priority worker returned before crash")

def after():
    os.environ["NEXUS_V8_MULTI_PATIENT"] = "YES"
    ids = json.loads(MARKER.read_text())
    sb, sc = ids["sb"], ids["sc"]
    store = V8SessionStore(connect, current_authority=lambda:True, enabled=True)
    review = MessageReview(store, SCOPE_REVIEW)
    item = dict(kind="SESSION", id=sc)
    consumer = SlotWaitlist(store=store, calendar=base.Calendar(store), binding=SCOPE,
        phone_id=base.PHONE, professional_sender=base.PRO,
        resource_lock=NativeCalendarLock(connect, enabled=True, authority=lambda:True),
        clock=base.now, authority=lambda:True)
    consumer.review = review
    with connect() as conn:
        assert conn.execute("SELECT urgency_level FROM nexus_v7_test.v8_waitlist_priority WHERE session_id=%s AND decision_ref=%s", (sc, DECISION)).fetchall() == [(3,)]
        assert conn.execute("SELECT count(*) FROM nexus_v7_test.v8_attendance_attempt WHERE attendance_id=%s", (sc,)).fetchone() == (1,)
        assert conn.execute("SELECT count(*) FROM nexus_v7_test.v8_attendance_review WHERE attendance_id=%s", (sc,)).fetchone() == (0,)
    assert consumer.tick() == 0
    review.recover_orphans()
    assert review.blocked(item)
    assert consumer.tick() == 0
    for sid in (sb, sc):
        assert store.snapshot(sid)["phase"] == "NEEDS_OFFER"
    with connect() as conn:
        assert conn.execute("SELECT count(*) FROM nexus_v7_test.v8_slot_waitlist_offers WHERE change_id='chg-waitlist'").fetchone() == (0,)
        assert conn.execute("SELECT failure_code FROM nexus_v7_test.v8_attendance_review WHERE attendance_id=%s", (sc,)).fetchall() == [("INTERRUPTED_ATTEMPT",)]
        assert conn.execute("SELECT count(*) FROM nexus_v7_test.v8_attendance_attempt WHERE attendance_id=%s", (sc,)).fetchone() == (0,)
        # Fixture-only resolution after verifying the exact committed priority.
        conn.execute("DELETE FROM nexus_v7_test.v8_attendance_review WHERE attendance_id=%s", (sc,))
    assert consumer._eligible("chg-waitlist") == [sc, sb]
    assert consumer.tick() == 1
    assert consumer.tick() == 0
    assert store.snapshot(sc)["phase"] == "OFFERED"
    assert store.snapshot(sb)["phase"] == "NEEDS_OFFER"
    with connect() as conn:
        assert conn.execute("SELECT session_id FROM nexus_v7_test.v8_slot_waitlist_offers WHERE change_id='chg-waitlist'").fetchall() == [(sc,)]
    print("V8_WAITLIST_DOUBLE_CRASH priority_durable=1 review_hold=1 premature_offers=0 resolved_urgent_offers=1")

if __name__ == "__main__":
    {"worker": crash_worker, "after": after}[sys.argv[1]]()
