"""Owner-only native change journals; unknown commits and attempts never retry.

All SQL writes are explicit. Import has no I/O. A separate read_authority lets
already applied cancellation/reschedule status remain visible after new change
admission is switched off. The existing raw V8 inbox remains the ingress path.
"""
from contextlib import closing,contextmanager
from dataclasses import asdict
from copy import deepcopy
from datetime import timedelta
import re

from .v8_booking_changes import (CurrentBooking,ChangeIntent,ChangeOutcome,ChangePolicy,TERMINAL,
    canonical,digest,instant,iso,origin_document,write_intent,valid_outcome,new_operation,observed)

_OP='intent_json,state_json,phase,revision'
_CURRENT=('session_id,origin_sha256,origin_json,booking_id,booking_revision,state,calendar_id,'
          'event_id,starts_at,ends_at,etag,provider_intent_sha256,source_change_id,pending_change_id')
_MESSAGE=('message_key,phase,kind,payload_json,actions_json,presentation_json,plan_sha256,state,'
          'provider_id,expires_at,attempted_at,completed_at,operation_revision')


class ChangeStoreUnavailable(PermissionError):pass


def _require(value):
    if not value:raise ChangeStoreUnavailable('Native change storage denied')


def _operation(row):
    return None if row is None else dict(zip(('intent','state','phase','revision'),row))


def _message(row):
    return dict(zip(('message_key','phase','kind','payload','actions','presentation','plan_sha256',
        'state','provider_id','expires_at','attempted_at','completed_at','operation_revision'),row))


def _json(value):return canonical(value).decode('ascii')


class PgBookingChangeStore:
    def __init__(self,connect,*,current_authority,enabled=False,read_authority=None,app_secret=None,digest_key=None):
        self.connect=connect;self.current_authority=current_authority;self.enabled=enabled
        self.read_authority=read_authority if read_authority is not None else lambda:enabled is True
        self.app_secret,self.digest_key=app_secret,digest_key

    def _allowed(self,write=False):
        _require(callable(self.connect) and callable(self.read_authority) and self.read_authority() is True)
        if write:_require(self.enabled is True and self.current_authority() is True
            and type(self.app_secret) is bytes and type(self.digest_key) is bytes and len(self.digest_key)>=32)

    def _identity(self,cur):
        cur.execute('SELECT current_database(),current_user,session_user')
        row=cur.fetchone()
        _require(row in (('v7_disposable','nexus_inbox_teste','nexus_inbox_teste'),
            ('nexus_whatsapp_inbox_teste','nexus_inbox_teste','nexus_inbox_teste')))

    @contextmanager
    def _read(self):
        self._allowed()
        with closing(self.connect()) as conn:
            _require(conn.autocommit is False)
            try:
                with conn.cursor() as cur:
                    cur.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY')
                    self._identity(cur);yield cur
            except Exception:raise ChangeStoreUnavailable('Native change read unavailable') from None
            finally:conn.rollback()

    def _write(self,fn,*,observation=False):
        conn=None;committing=False
        try:
            self._allowed(not observation)
            if observation:_require(type(self.app_secret) is bytes and type(self.digest_key) is bytes and len(self.digest_key)>=32)
            conn=self.connect();_require(conn.autocommit is False)
            with conn.cursor() as cur:
                self._identity(cur);result,changed=fn(cur)
            if changed:
                self._allowed(not observation);committing=True;conn.commit()
            else:conn.rollback()
            return result
        except Exception:return {'status':'COMMIT_UNKNOWN_NO_RETRY' if committing else 'NOT_COMMITTED'}
        finally:
            if conn is not None:
                try:conn.rollback()
                finally:conn.close()

    @contextmanager
    def booking_lock(self,booking_id):
        self._allowed(True)
        with closing(self.connect()) as conn:
            _require(conn.autocommit is False)
            with conn.cursor() as cur:
                self._identity(cur)
                cur.execute('SELECT pg_try_advisory_lock(hashtextextended(%s,0))',('v8-booking:'+booking_id,))
                acquired=cur.fetchone()==(True,);conn.commit()
                try:yield acquired
                finally:
                    if acquired:
                        cur.execute('SELECT pg_advisory_unlock(hashtextextended(%s,0))',('v8-booking:'+booking_id,));conn.commit()

    def snapshot(self,change_id):
        with self._read() as cur:
            cur.execute('SELECT '+_OP+' FROM nexus_v7_test.v8_change_operations WHERE change_id=%s',(change_id,))
            return _operation(cur.fetchone())

    def has_original_input(self,session_id,*,raw,signature,event_digest):
        if type(raw) is not bytes or not 0<len(raw)<=32768:return False
        with self._read() as cur:
            cur.execute('SELECT raw,signature FROM nexus_v7_test.v8_session_inbox '
                'WHERE session_id=%s AND event_digest=%s',(session_id,event_digest))
            row=cur.fetchone()
            return row is not None and bytes(row[0])==raw and row[1]==signature

    def current_verified(self,origin):
        document=origin_document(origin)
        with self._read() as cur:
            cur.execute('SELECT '+_CURRENT+' FROM nexus_v7_test.v8_booking_current WHERE session_id=%s',(origin.session_id,))
            row=cur.fetchone()
            if row is None:return None
            fields=('session_id','origin_sha256','origin_json','booking_id','revision','state','calendar_id',
                'event_id','starts_at','ends_at','etag','provider_intent_sha256','source_change_id','pending_change_id')
            value=dict(zip(fields,row))
            _require(value['origin_json']==document and value['origin_sha256']==origin.origin_sha256
                and value['booking_id']==origin.booking_id and value['event_id']==origin.event_id
                and value['calendar_id']==origin.calendar_id)
            if value['revision']==0:
                _require(value['source_change_id'] is None and value['state']=='ACTIVE'
                    and (instant(value['starts_at']),instant(value['ends_at']))==(origin.starts_at,origin.ends_at))
            else:
                cur.execute('SELECT kind,booking_revision,phase,result_json,write_intent_sha256 FROM '
                    'nexus_v7_test.v8_change_operations WHERE change_id=%s AND session_id=%s',
                    (value['source_change_id'],origin.session_id))
                source=cur.fetchone();_require(source is not None)
                kind,revision,phase,result,decision=source
                _require(revision==value['revision']-1 and phase=='APPLIED' and result['state']=='APPLIED'
                    and result['event_id']==origin.event_id and result['operation_sha256']==decision)
                if kind=='CANCEL':_require(value['state']=='CANCELLED')
                else:_require(value['state']=='ACTIVE' and result['etag']==value['etag']
                    and result['provider_fingerprint']==value['provider_intent_sha256']
                    and (instant(result['starts_at']),instant(result['ends_at']))
                        ==(instant(value['starts_at']),instant(value['ends_at'])))
            if value['pending_change_id'] is not None:
                cur.execute('SELECT phase,booking_revision FROM nexus_v7_test.v8_change_operations '
                    'WHERE change_id=%s AND session_id=%s',(value['pending_change_id'],origin.session_id))
                pending=cur.fetchone();_require(pending is not None and pending[0] not in TERMINAL and pending[1]==value['revision'])
            return CurrentBooking(origin.origin_sha256,origin.session_id,origin.booking_id,value['revision'],
                origin.calendar_id,origin.event_id,value['etag'],instant(value['starts_at']),instant(value['ends_at']),
                value['state']=='ACTIVE',value['pending_change_id'] is not None,digest(value),
                value['source_change_id'],value['provider_intent_sha256'])

    def open_once(self,origin,observation,operation,*,raw,signature):
        intent=operation['intent'];change_id=intent['change_id']
        def action(cur):
            from .v8_booking_change_protocol import inspect_incoming
            cur.execute('SELECT clock_timestamp()');now=cur.fetchone()[0]
            event=inspect_incoming(raw,signature,app_secret=self.app_secret,digest_key=self.digest_key,
                clinic_id=origin.clinic_id,phone_id=origin.phone_id,sender=origin.patient_sender,now=now)
            _require(event['event_digest']==intent['request_event_digest']
                and event['provider_event_id']==intent['request_provider_id']
                and iso(event['timestamp'])==intent['request_at']
                and event['kind']==('REQUEST_CANCEL' if intent['kind']=='CANCEL' else 'REQUEST_RESCHEDULE')
                and instant(intent['opened_at'])<=now<instant(intent['expires_at'])
                and origin.session_id!='v8s-solo-20261119-a'
                and intent['request_sha256']==digest({k:v for k,v in intent.items() if k!='request_sha256'}))
            cur.execute('SELECT '+_OP+' FROM nexus_v7_test.v8_change_operations WHERE request_event_digest=%s',
                (event['event_digest'],))
            existing=_operation(cur.fetchone())
            if existing is not None:return {'status':'ALREADY_OPEN','operation':existing},False
            cur.execute('SELECT '+_CURRENT+' FROM nexus_v7_test.v8_booking_current WHERE session_id=%s FOR UPDATE',
                (origin.session_id,));current=cur.fetchone()
            position=None if current is None else CurrentBooking(origin.origin_sha256,origin.session_id,
                origin.booking_id,current[4],current[6],current[7],current[10],instant(current[8]),instant(current[9]),
                current[5]=='ACTIVE',current[13] is not None,digest(list(current)),current[12],current[11])
            _require(observed(origin,position,observation,now=now))
            draft_policy=ChangePolicy(frozenset((origin.session_id,)),intent['self_review_approved'],
                max(instant(intent['expires_at'])-instant(intent['opened_at']),timedelta(seconds=30)))
            _require(operation==new_operation(origin,position,observation,event,change_id=change_id,
                policy=draft_policy,options=intent['options'],now=instant(intent['opened_at'])))
            if current is None:
                _require(intent['booking_revision']==0)
                cur.execute('INSERT INTO nexus_v7_test.v8_booking_current (session_id,origin_sha256,origin_json,'
                    'booking_id,calendar_id,event_id,starts_at,ends_at,etag,provider_intent_sha256) '
                    'VALUES(%s,%s,%s::jsonb,%s,%s,%s,%s,%s,%s,%s)',
                    (origin.session_id,origin.origin_sha256,_json(origin_document(origin)),origin.booking_id,
                     origin.calendar_id,origin.event_id,origin.starts_at,origin.ends_at,observation.etag,observation.provider_fingerprint))
            else:
                _require(current[1]==origin.origin_sha256 and current[4]==intent['booking_revision']
                    and current[5]=='ACTIVE' and current[13] is None and current[10]==intent['expected_etag']
                    and (instant(current[8]),instant(current[9]))==(instant(intent['old_starts_at']),instant(intent['old_ends_at'])))
            cur.execute('INSERT INTO nexus_v7_test.v8_change_operations (change_id,session_id,origin_sha256,'
                'booking_revision,kind,request_event_digest,intent_json,state_json,phase,expires_at,created_at) '
                'VALUES(%s,%s,%s,%s,%s,%s,%s::jsonb,%s::jsonb,%s,%s,%s)',
                (change_id,origin.session_id,origin.origin_sha256,intent['booking_revision'],intent['kind'],
                 event['event_digest'],_json(intent),_json(operation['state']),operation['phase'],intent['expires_at'],intent['opened_at']))
            self._inbox(cur,origin.session_id,change_id,event['event_digest'],raw,signature)
            cur.execute('INSERT INTO nexus_v7_test.v8_change_events(change_id,event_ref,event_kind,event_digest,data_json) '
                'VALUES(%s,%s,%s,%s,%s::jsonb)',(change_id,'request','REQUEST',event['event_digest'],_json(operation)))
            cur.execute('UPDATE nexus_v7_test.v8_booking_current SET pending_change_id=%s,updated_at=clock_timestamp() '
                'WHERE session_id=%s',(change_id,origin.session_id))
            return {'status':'OPENED','operation':deepcopy(operation)},True
        return self._write(action)

    def _messages(self,cur,change_id):
        cur.execute('SELECT '+_MESSAGE+' FROM nexus_v7_test.v8_change_outbox WHERE change_id=%s ORDER BY created_at,message_key',(change_id,))
        return [_message(row) for row in cur.fetchall()]

    def _inbox(self,cur,session_id,change_id,event_digest,raw,signature):
        cur.execute('SELECT raw,signature FROM nexus_v7_test.v8_session_inbox WHERE session_id=%s AND event_digest=%s',
            (session_id,event_digest));source=cur.fetchone()
        _require(source is not None and bytes(source[0])==bytes(raw) and source[1]==signature)
        cur.execute('INSERT INTO nexus_v7_test.v8_change_inbox(change_id,session_id,event_digest,raw,signature) VALUES(%s,%s,%s,%s,%s)',
            (change_id,session_id,event_digest,raw,signature))

    def pending_for_session(self,session_id):
        with self._read() as cur:
            cur.execute('SELECT '+','.join('o.'+x for x in _OP.split(','))+' FROM nexus_v7_test.v8_change_operations o '
                'JOIN nexus_v7_test.v8_booking_current c ON c.session_id=o.session_id AND c.pending_change_id=o.change_id '
                'WHERE c.session_id=%s',(session_id,))
            return _operation(cur.fetchone())

    def operations_for_session(self,session_id,*,limit=20):
        _require(type(limit) is int and 1<=limit<=100)
        with self._read() as cur:
            cur.execute('SELECT '+_OP+' FROM nexus_v7_test.v8_change_operations WHERE session_id=%s '
                'ORDER BY created_at DESC,change_id DESC LIMIT %s',(session_id,limit))
            return [_operation(row) for row in cur.fetchall()]

    def receipt_route(self,provider_id,*,clinic_id,recipient,phone_id):
        with self._read() as cur:
            cur.execute('SELECT session_id FROM nexus_v7_test.v8_change_receipt_routes '
                'WHERE provider_id=%s AND clinic_id=%s AND recipient=%s AND phone_id=%s LIMIT 2',
                (provider_id,clinic_id,recipient,phone_id))
            rows=cur.fetchall();_require(len(rows)<=1)
            return None if not rows else rows[0][0]

    def messages(self,change_id):
        with self._read() as cur:return self._messages(cur,change_id)

    def evidence(self,change_id):
        with self._read() as cur:
            messages=self._messages(cur,change_id)
            cur.execute('SELECT event_digest,raw,signature FROM nexus_v7_test.v8_change_inbox WHERE change_id=%s',(change_id,))
            inbox=[dict(zip(('event_digest','raw','signature'),row)) for row in cur.fetchall()]
            cur.execute("SELECT event_digest,data_json FROM nexus_v7_test.v8_change_events WHERE change_id=%s AND event_kind='ACTION' ORDER BY created_at,event_ref",(change_id,))
            events=[dict(event_digest=row[0],**row[1]) for row in cur.fetchall()]
            return dict(messages=messages,inbox=inbox,events=events)

    def apply_once(self,expected,*,raw,signature,verify):
        change_id=expected['intent']['change_id']
        def action(cur):
            cur.execute('SELECT '+_OP+' FROM nexus_v7_test.v8_change_operations WHERE change_id=%s FOR UPDATE',(change_id,))
            current=_operation(cur.fetchone());_require(current==expected)
            messages=self._messages(cur,change_id)
            event,result=verify(current,messages)
            from .v8_booking_change_protocol import verify_reply
            from .v8_booking_changes import transition
            cur.execute('SELECT clock_timestamp()');now=cur.fetchone()[0]
            checked=verify_reply(current,messages,raw,signature,app_secret=self.app_secret,digest_key=self.digest_key,now=now)
            _require(event==checked and result==transition(current,checked,now=now))
            cur.execute('SELECT change_id FROM nexus_v7_test.v8_change_inbox WHERE event_digest=%s',(event['event_digest'],))
            if cur.fetchone() is not None:return {'status':'ALREADY_PROCESSED'},False
            self._inbox(cur,current['intent']['session_id'],change_id,event['event_digest'],raw,signature)
            cur.execute('INSERT INTO nexus_v7_test.v8_change_events(change_id,event_ref,event_kind,event_digest,data_json) '
                'VALUES(%s,%s,%s,%s,%s::jsonb)',(change_id,'action:'+event['event_digest'],'ACTION',event['event_digest'],
                 _json(dict(before=current,after=result))))
            cur.execute('UPDATE nexus_v7_test.v8_change_operations SET phase=%s,state_json=%s::jsonb,revision=revision+1,'
                'updated_at=clock_timestamp() WHERE change_id=%s',(result['phase'],_json(result['state']),change_id))
            if result['phase'] in TERMINAL:
                cur.execute('UPDATE nexus_v7_test.v8_booking_current SET pending_change_id=NULL,updated_at=clock_timestamp() '
                    'WHERE session_id=%s AND pending_change_id=%s',(current['intent']['session_id'],change_id))
            return {'status':'TRANSITIONED','operation':dict(intent=current['intent'],revision=current['revision']+1,**result)},True
        return self._write(action)

    def plan_once(self,message):
        from .v8_booking_change_protocol import validate_change_message
        validate_change_message(message,recipient=message.recipient,phone_id=message.phone_id,digest_key=self.digest_key)
        change_id=message.operation['intent']['change_id']
        def action(cur):
            cur.execute('SELECT '+_OP+' FROM nexus_v7_test.v8_change_operations WHERE change_id=%s FOR UPDATE',(change_id,))
            current=_operation(cur.fetchone());_require(current==message.operation)
            self._message_current(cur,message)
            cur.execute('SELECT '+_MESSAGE+' FROM nexus_v7_test.v8_change_outbox WHERE change_id=%s AND message_key=%s',
                (change_id,message.message_key));row=cur.fetchone()
            if row is not None:
                old=_message(row);_require(old['plan_sha256']==message.plan_sha256)
                return {'status':old['state'],'message':old},False
            cur.execute('INSERT INTO nexus_v7_test.v8_change_outbox(change_id,message_key,phase,operation_revision,kind,'
                'payload_json,actions_json,presentation_json,plan_sha256,expires_at) '
                'VALUES(%s,%s,%s,%s,%s,%s::jsonb,%s::jsonb,%s::jsonb,%s,%s)',
                (change_id,message.message_key,current['phase'],current['revision'],message.kind,_json(message.payload),
                 _json(list(message.actions)),_json(message.presentation),message.plan_sha256,message.expires_at))
            return {'status':'PLANNED'},True
        return self._write(action)

    def _message_current(self,cur,message):
        """Only the newest episode may describe this booking's current effect.

        The coordinator holds the shared book lock across these checks and
        POST+finish. Rechecking here also protects callers of the store API.
        """
        intent=message.operation['intent'];phase=message.operation['phase']
        cur.execute('SELECT change_id FROM nexus_v7_test.v8_change_operations WHERE session_id=%s '
            'ORDER BY created_at DESC,change_id DESC LIMIT 1',(intent['session_id'],))
        _require(cur.fetchone()==(intent['change_id'],))
        cur.execute('SELECT origin_sha256,booking_id,booking_revision,state,pending_change_id,source_change_id '
            'FROM nexus_v7_test.v8_booking_current WHERE session_id=%s',(intent['session_id'],))
        row=cur.fetchone();_require(row is not None and row[:2]==(intent['origin_sha256'],intent['booking_id']))
        revision,state,pending,source=row[2:]
        if phase=='APPLIED':
            _require(pending is None and source==intent['change_id'] and revision==intent['booking_revision']+1
                and state==('CANCELLED' if intent['kind']=='CANCEL' else 'ACTIVE'))
        elif phase in TERMINAL:
            _require(pending is None and state=='ACTIVE' and revision==intent['booking_revision'])
        else:_require(pending==intent['change_id'] and state=='ACTIVE' and revision==intent['booking_revision'])

    def claim_message(self,message):
        def action(cur):
            cur.execute('SELECT '+_OP+' FROM nexus_v7_test.v8_change_operations WHERE change_id=%s FOR UPDATE',
                (message.operation['intent']['change_id'],));_require(_operation(cur.fetchone())==message.operation)
            self._message_current(cur,message)
            cur.execute("UPDATE nexus_v7_test.v8_change_outbox SET state='ATTEMPTED',attempted_at=clock_timestamp() "
                "WHERE change_id=%s AND message_key=%s AND plan_sha256=%s AND state='PLANNED' AND clock_timestamp()<expires_at",
                (message.operation['intent']['change_id'],message.message_key,message.plan_sha256))
            return {'status':'CLAIMED' if cur.rowcount==1 else 'HELD'},cur.rowcount==1
        return self._write(action)

    def admit_message(self,message):
        try:
            self._allowed(True)
            with self._read() as cur:
                cur.execute('SELECT '+_OP+' FROM nexus_v7_test.v8_change_operations WHERE change_id=%s',
                    (message.operation['intent']['change_id'],));_require(_operation(cur.fetchone())==message.operation)
                self._message_current(cur,message)
                cur.execute("SELECT 1 FROM nexus_v7_test.v8_change_outbox WHERE change_id=%s AND message_key=%s "
                    "AND plan_sha256=%s AND state='ATTEMPTED' AND clock_timestamp()<expires_at",
                    (message.operation['intent']['change_id'],message.message_key,message.plan_sha256))
                return cur.fetchone()==(1,)
        except Exception:return False

    def finish_message(self,message,state,provider_id=None):
        _require(state in ('ACCEPTED','REJECTED','UNKNOWN'))
        _require((state=='ACCEPTED' and type(provider_id) is str and re.fullmatch(r'wamid\.[A-Za-z0-9._:+/=-]{1,490}',provider_id))
            or (state!='ACCEPTED' and provider_id is None))
        def action(cur):
            cur.execute("UPDATE nexus_v7_test.v8_change_outbox SET state=%s,provider_id=%s,completed_at=clock_timestamp() "
                "WHERE change_id=%s AND message_key=%s AND plan_sha256=%s AND state='ATTEMPTED'",
                (state,provider_id,message.operation['intent']['change_id'],message.message_key,message.plan_sha256))
            return {'status':state if cur.rowcount==1 else 'HELD'},cur.rowcount==1
        # An already attempted POST must retain its truthful result even if
        # admission of future sends has since been switched off.
        return self._write(action,observation=True)

    def claim_once(self,expected,intent):
        def action(cur):
            cur.execute('SELECT '+_OP+' FROM nexus_v7_test.v8_change_operations WHERE change_id=%s FOR UPDATE',(intent.change_id,))
            current=_operation(cur.fetchone());_require(current==expected and current['phase']=='READY' and write_intent(current)==intent)
            cur.execute('SELECT clock_timestamp()');now=cur.fetchone()[0];_require(now<intent.expires_at)
            from .v8_booking_change_protocol import verify_change_evidence
            _require(verify_change_evidence(self,current,app_secret=self.app_secret,digest_key=self.digest_key,now=now))
            cur.execute('SELECT booking_revision,state,pending_change_id,etag FROM nexus_v7_test.v8_booking_current '
                'WHERE session_id=%s FOR UPDATE',(intent.session_id,))
            _require(cur.fetchone()==(intent.booking_revision,'ACTIVE',intent.change_id,intent.expected_etag))
            cur.execute("UPDATE nexus_v7_test.v8_change_operations SET phase='ATTEMPTED',revision=revision+1,"
                'attempted_at=clock_timestamp(),write_intent_json=%s::jsonb,write_intent_sha256=%s,updated_at=clock_timestamp() '
                'WHERE change_id=%s',(_json(asdict(intent)),intent.intent_sha256,intent.change_id))
            cur.execute('INSERT INTO nexus_v7_test.v8_change_events(change_id,event_ref,event_kind,data_json) VALUES(%s,%s,%s,%s::jsonb)',
                (intent.change_id,'attempt','ATTEMPT',_json(asdict(intent))))
            return {'status':'CLAIMED'},True
        return self._write(action)

    def admit_claim(self,intent):
        try:
            self._allowed(True)
            with self._read() as cur:
                cur.execute("SELECT 1 FROM nexus_v7_test.v8_change_operations o JOIN nexus_v7_test.v8_booking_current c USING(session_id) "
                    "WHERE o.change_id=%s AND o.phase='ATTEMPTED' AND o.write_intent_sha256=%s AND o.write_intent_json=%s::jsonb "
                    "AND c.pending_change_id=o.change_id AND c.booking_revision=o.booking_revision AND c.state='ACTIVE' "
                    "AND c.etag=%s AND clock_timestamp()<o.expires_at",
                    (intent.change_id,intent.intent_sha256,_json(asdict(intent)),intent.expected_etag))
                return cur.fetchone()==(1,)
        except Exception:return False

    def claim_reconciliation_read(self,intent):
        """Persist bounded GET-only recovery cadence before network I/O.
        The caller holds the same booking lock as writes and briefings.
        """
        def action(cur):
            _require(intent.kind=='RESCHEDULE')
            cur.execute('SELECT '+_OP+',write_intent_json,write_intent_sha256 FROM nexus_v7_test.v8_change_operations '
                        'WHERE change_id=%s FOR UPDATE',(intent.change_id,))
            row=cur.fetchone()
            _require(row is not None)
            current=_operation(row[:4])
            _require(current['phase'] in ('ATTEMPTED','UNKNOWN') and write_intent(current)==intent
                     and row[4]==json_document(asdict(intent)) and row[5]==intent.intent_sha256)
            cur.execute("SELECT 1 FROM nexus_v7_test.v8_booking_current WHERE session_id=%s "
                        "AND pending_change_id=%s AND booking_revision=%s AND state='ACTIVE' "
                        "AND etag=%s FOR SHARE",(intent.session_id,intent.change_id,intent.booking_revision,intent.expected_etag))
            _require(cur.fetchone()==(1,))
            cur.execute("SELECT clock_timestamp(), NOT EXISTS(SELECT 1 FROM nexus_v7_test.v8_change_events "
                        "WHERE change_id=%s AND event_kind='READBACK_ATTEMPT' "
                        "AND created_at>clock_timestamp()-interval '60 seconds')",(intent.change_id,))
            at,due=cur.fetchone()
            if not due:
                return {'status':'WAIT_READBACK'},False
            cur.execute("INSERT INTO nexus_v7_test.v8_change_events(change_id,event_ref,event_kind,data_json) "
                        "VALUES(%s,%s,'READBACK_ATTEMPT',%s::jsonb)",
                        (intent.change_id,'readback:'+digest([intent.intent_sha256,iso(at)]),
                         _json(dict(intent_sha256=intent.intent_sha256))))
            return {'status':'CLAIMED'},True
        return self._write(action)

    def finish_once(self,intent,outcome,*,reconciliation=False):
        def action(cur):
            cur.execute('SELECT '+_OP+',write_intent_json,write_intent_sha256 FROM nexus_v7_test.v8_change_operations '
                'WHERE change_id=%s FOR UPDATE',(intent.change_id,));row=cur.fetchone();_require(row is not None)
            current=_operation(row[:4]);_require(current['phase'] in (('ATTEMPTED','UNKNOWN') if reconciliation else ('ATTEMPTED',))
                and row[4]==json_document(asdict(intent)) and row[5]==intent.intent_sha256)
            cur.execute('SELECT clock_timestamp()');now=cur.fetchone()[0]
            _require(valid_outcome(intent,outcome,now=now,reconciliation=reconciliation))
            result=json_document(asdict(outcome));phase=outcome.state
            if phase=='UNKNOWN' and current['phase']=='UNKNOWN':return {'status':'UNKNOWN'},False
            cur.execute('UPDATE nexus_v7_test.v8_change_operations SET phase=%s,result_json=%s::jsonb,revision=revision+1,'
                'updated_at=clock_timestamp() WHERE change_id=%s',(phase,_json(result),intent.change_id))
            cur.execute('INSERT INTO nexus_v7_test.v8_change_events(change_id,event_ref,event_kind,data_json) VALUES(%s,%s,%s,%s::jsonb)',
                (intent.change_id,'reconcile' if reconciliation else 'result','RESULT',_json(result)))
            if phase=='APPLIED':
                if intent.kind=='CANCEL':
                    cur.execute("UPDATE nexus_v7_test.v8_booking_current SET state='CANCELLED',booking_revision=booking_revision+1,"
                        'source_change_id=%s,pending_change_id=NULL,updated_at=clock_timestamp() WHERE session_id=%s '
                        'AND booking_revision=%s AND pending_change_id=%s',
                        (intent.change_id,intent.session_id,intent.booking_revision,intent.change_id))
                else:
                    cur.execute('UPDATE nexus_v7_test.v8_booking_current SET starts_at=%s,ends_at=%s,etag=%s,provider_intent_sha256=%s,'
                        'booking_revision=booking_revision+1,source_change_id=%s,pending_change_id=NULL,updated_at=clock_timestamp() '
                        'WHERE session_id=%s AND booking_revision=%s AND pending_change_id=%s',
                        (outcome.starts_at,outcome.ends_at,outcome.etag,outcome.provider_fingerprint,intent.change_id,
                         intent.session_id,intent.booking_revision,intent.change_id))
                _require(cur.rowcount==1)
            elif phase in TERMINAL:
                cur.execute('UPDATE nexus_v7_test.v8_booking_current SET pending_change_id=NULL,updated_at=clock_timestamp() '
                    'WHERE session_id=%s AND pending_change_id=%s',(intent.session_id,intent.change_id));_require(cur.rowcount==1)
            return {'status':phase},True
        return self._write(action,observation=True)

    def expire_once(self,expected):
        def action(cur):
            change_id=expected['intent']['change_id']
            cur.execute('SELECT '+_OP+' FROM nexus_v7_test.v8_change_operations WHERE change_id=%s FOR UPDATE',(change_id,))
            current=_operation(cur.fetchone());_require(current==expected and current['phase'] not in TERMINAL|{'ATTEMPTED','UNKNOWN'})
            cur.execute('SELECT clock_timestamp()');_require(cur.fetchone()[0]>=instant(current['intent']['expires_at']))
            cur.execute("UPDATE nexus_v7_test.v8_change_operations SET phase='EXPIRED',revision=revision+1,updated_at=clock_timestamp() WHERE change_id=%s",(change_id,))
            cur.execute('INSERT INTO nexus_v7_test.v8_change_events(change_id,event_ref,event_kind,data_json) VALUES(%s,%s,%s,%s::jsonb)',
                (change_id,'expired','EXPIRED',_json({'before':current})))
            cur.execute('UPDATE nexus_v7_test.v8_booking_current SET pending_change_id=NULL,updated_at=clock_timestamp() '
                'WHERE session_id=%s AND pending_change_id=%s',(current['intent']['session_id'],change_id))
            return {'status':'EXPIRED'},True
        return self._write(action)

    def record_receipt(self,origin,raw,signature):
        def action(cur):
            from .v8_booking_change_protocol import inspect_incoming
            cur.execute('SELECT clock_timestamp()');now=cur.fetchone()[0]
            event=None
            for sender in dict.fromkeys((origin.patient_sender,origin.professional_sender)):
                try:
                    event=inspect_incoming(raw,signature,app_secret=self.app_secret,digest_key=self.digest_key,
                        clinic_id=origin.clinic_id,phone_id=origin.phone_id,sender=sender,now=now)
                    break
                except PermissionError:continue
            _require(event is not None)
            _require(event['kind']=='STATUS')
            cur.execute("SELECT o.change_id,o.attempted_at,o.payload_json->>'to' FROM nexus_v7_test.v8_change_outbox o JOIN nexus_v7_test.v8_change_operations p USING(change_id) "
                "WHERE o.provider_id=%s AND o.state='ACCEPTED' AND p.session_id=%s",
                (event['provider_event_id'],origin.session_id));row=cur.fetchone();_require(row is not None)
            from .v8_session_protocol import sender_digest
            _require(instant(event['timestamp'])>=row[1]-timedelta(seconds=5)
                and event['sender_digest']==sender_digest(digest_key=self.digest_key,clinic_id=origin.clinic_id,sender=row[2]))
            cur.execute('SELECT 1 FROM nexus_v7_test.v8_change_inbox WHERE event_digest=%s',(event['event_digest'],))
            if cur.fetchone() is not None:return {'status':'ALREADY_RECORDED'},False
            self._inbox(cur,origin.session_id,row[0],event['event_digest'],raw,signature)
            cur.execute('INSERT INTO nexus_v7_test.v8_change_events(change_id,event_ref,event_kind,event_digest,data_json) '
                'VALUES(%s,%s,%s,%s,%s::jsonb)',(row[0],'receipt:'+event['event_digest'],'DELIVERY',event['event_digest'],
                 _json(dict(provider_id=event['provider_event_id'],status=event['status'],timestamp=iso(event['timestamp'])))))
            return {'status':'RECORDED'},True
        return self._write(action,observation=True)


def json_document(value):
    import json
    return json.loads(canonical(value))
