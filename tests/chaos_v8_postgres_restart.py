"""Three-phase, actual PostgreSQL container crash rehearsal (disposable CI only).

Run via v8-infrastructure-concurrency.yml. No provider I/O and no production
credentials. All input envelopes are synthetic, signed by the test fixture.
"""
import io
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from datetime import datetime,timezone

import psycopg
from scripts.v8_intake_store import CALENDAR,CLINIC,V8IntakeStore
from scripts.v8_multi_ingress import V8MultiIngress
from scripts.v8_multi_unrouted import UnroutedDrain
from scripts.v8_session_protocol import inspect_incoming
from scripts.v8_session_store import V8SessionStore
from scripts.v8_session_wsgi import HOST,V8SessionApplication
from tests.test_v8_multi_ingress_pg import KEY,PHONE,PRO,SECRET,envelope

DSN=os.environ['NEXUS_TEST_PG_DSN']
AT=datetime.fromtimestamp(int(os.environ['V8_CHAOS_TIMESTAMP']),timezone.utc)
os.environ['NEXUS_V8_MULTI_PATIENT']='YES'
BASE=dict(clinic_id=CLINIC,calendar_id=CALENDAR,professional_id='prof-1',
          unit_id='unit-1',professional_sender=PRO,phone_id=PHONE)
CASES=[('5511933330291','wamid.chaos.container.ack'),
       ('5511933330292','wamid.chaos.container.redelivery'),
       ('5511933330293','wamid.chaos.container.worker')]


def connection(restricted=False):
    conn=psycopg.connect(DSN,connect_timeout=2)
    try:
        if conn.execute('SELECT current_database()').fetchone()!=('v7_disposable',):
            raise RuntimeError('Refusing non-disposable database')
        if restricted:
            conn.execute('SET ROLE nexus_v6_runtime')
        conn.commit()
        return conn
    except BaseException:
        conn.close()
        raise


def ingress(restricted=False):
    connect=lambda:connection(restricted)
    auth=lambda:True
    return V8MultiIngress(store=V8SessionStore(connect,current_authority=auth,enabled=True),
        intake_store=V8IntakeStore(connect,current_authority=auth,enabled=True),
        base_binding=BASE,app_secret=SECRET,digest_key=KEY,open_new=not restricted)


def packet(i):
    number,mid=CASES[i]
    raw,sig=envelope(number,mid,now=AT,text='synthetic chaos case %d'%i)
    event=inspect_incoming(raw,sig,app_secret=SECRET,digest_key=KEY,clinic_id=CLINIC,
                          phone_id=PHONE,sender=number,now=datetime.now(timezone.utc))
    return raw,sig,event


def http(i):
    raw,sig,event=packet(i)
    app=V8SessionApplication(factory=lambda:ingress(True),enabled=True)
    environ={'PATH_INFO':'/webhooks/whatsapp/v8','REQUEST_METHOD':'POST','HTTP_HOST':HOST,
             'wsgi.url_scheme':'https','QUERY_STRING':'','CONTENT_TYPE':'application/json',
             'CONTENT_LENGTH':str(len(raw)),'HTTP_X_HUB_SIGNATURE_256':sig,'wsgi.input':io.BytesIO(raw)}
    status=[]
    body=b''.join(app(environ,lambda value,headers:status.append(value)))
    return status[0],body


def assert_mailbox(i,count):
    raw,sig,event=packet(i)
    with connection() as conn:
        rows=conn.execute("SELECT raw_body,signature FROM nexus_v7_test.v8_multi_unrouted_inbox WHERE event_digest=%s",
                          (event['event_digest'],)).fetchall()
        assert len(rows)==count
        if count:
            assert rows==[(raw,sig)]


def crash_item():
    _,_,event=packet(2)
    with connection() as conn:
        row=conn.execute("SELECT intake_id FROM nexus_v7_test.v8_multi_unrouted_done "
                         "WHERE event_digest=%s AND outcome IN ('OPENED','ROUTED')",
                         (event['event_digest'],)).fetchone()
        assert row and row[0]
        return dict(kind='INTAKE',id=row[0])


def review_for(owner):
    from scripts.v8_message_review import MessageReview
    return MessageReview(owner.store,dict(clinic_id=CLINIC,calendar_id=CALENDAR,phone_id=PHONE))


def worker_during_crash():
    from scripts.v8_multi_worker import MultiWorker
    marker=Path(os.environ['V8_CHAOS_EFFECT_MARKER'])
    owner=ingress()
    item=crash_item()
    def synthetic_effect():
        with marker.open('xb') as file:
            file.write(b'one')
            file.flush()
            os.fsync(file.fileno())
        while True:
            time.sleep(1)
    MultiWorker(lister=lambda:[item],factory=lambda _:SimpleNamespace(tick=synthetic_effect),
                clock=None,review=review_for(owner)).tick()
    raise AssertionError('worker exited before crash')


def verify_worker_recovery():
    from scripts.v8_multi_worker import MultiWorker
    item=crash_item()
    owner=ingress()
    review=review_for(owner)
    with connection() as conn:
        assert conn.execute("SELECT count(*) FROM nexus_v7_test.v8_attendance_review WHERE attendance_id=%s",
                            (item['id'],)).fetchone()==(0,)
        assert conn.execute("SELECT count(*) FROM nexus_v7_test.v8_attendance_attempt WHERE attendance_id=%s",
                            (item['id'],)).fetchone()==(1,)
    def forbidden(_):
        raise AssertionError('effect replay after crash')
    assert MultiWorker(lister=lambda:[],factory=forbidden,clock=None,review=review).tick()=='WAIT_NO_ATTENDANCE'
    assert review.blocked(item)
    assert MultiWorker(lister=lambda:[item],factory=forbidden,clock=None,review=review_for(ingress())).tick()=='WAIT_NO_ATTENDANCE'
    with connection() as conn:
        assert conn.execute("SELECT failure_code FROM nexus_v7_test.v8_attendance_review WHERE attendance_id=%s",
                            (item['id'],)).fetchone()==('INTERRUPTED_ATTEMPT',)
        assert conn.execute("SELECT count(*) FROM nexus_v7_test.v8_attendance_attempt WHERE attendance_id=%s",
                            (item['id'],)).fetchone()==(0,)
    assert Path(os.environ['V8_CHAOS_EFFECT_MARKER']).read_bytes()==b'one'
    print('V8_CONTAINER_WORKER_RECOVERY private_hold=1 provider_replay=0')


def run(phase):
    if phase=='before':
        assert http(0)==('200 OK',b'EVENT_COMMITTED')
        assert_mailbox(0,1)
        assert_mailbox(1,0)
        assert http(2)==('200 OK',b'EVENT_COMMITTED')
        owner=ingress()
        drain=UnroutedDrain(store=owner.store,ingress=owner,clinic_id=CLINIC,phone_id=PHONE,
            app_secret=SECRET,digest_key=KEY,clock=lambda:datetime.now(timezone.utc),daily_cap=1000)
        for _ in range(3):
            drain.drain()
        crash_item()
        print('V8_CONTAINER_BEFORE durable_http_ack=1')
    elif phase=='worker':
        worker_during_crash()
    elif phase=='offline':
        assert http(1)==('503 Service Unavailable',b'NOT_COMMITTED')
        print('V8_CONTAINER_OFFLINE http=503 false_ack=0')
    elif phase=='after':
        verify_worker_recovery()
        assert_mailbox(0,1)
        assert_mailbox(1,0)
        assert http(0)==('200 OK',b'EVENT_COMMITTED')
        assert http(1)==('200 OK',b'EVENT_COMMITTED')
        assert http(1)==('200 OK',b'EVENT_COMMITTED')
        owner=ingress()
        drain=UnroutedDrain(store=owner.store,ingress=owner,clinic_id=CLINIC,phone_id=PHONE,
            app_secret=SECRET,digest_key=KEY,clock=lambda:datetime.now(timezone.utc),daily_cap=1000)
        for _ in range(3):
            drain.drain()
        for i in range(2):
            assert_mailbox(i,1)
            raw,sig,event=packet(i)
            with connection() as conn:
                assert conn.execute("SELECT count(*) FROM nexus_v7_test.v8_multi_unrouted_done WHERE event_digest=%s AND outcome IN ('OPENED','ROUTED')",(event['event_digest'],)).fetchone()==(1,)
                assert conn.execute("SELECT raw,signature FROM nexus_v7_test.v8_intake_inbox WHERE event_digest=%s",(event['event_digest'],)).fetchall()==[(raw,sig)]
        print('V8_CONTAINER_AFTER recovered=2 duplicates=0 lost=0')
    else:
        raise RuntimeError('Unknown disposable rehearsal phase')


if __name__=='__main__':
    run(sys.argv[1])
