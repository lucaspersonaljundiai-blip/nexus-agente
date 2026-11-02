"""Offline HTTP/transaction doubles only; no live PG/Meta/Google."""
import ast
import copy
import hashlib
import hmac
import io
import json
import os
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from nexus_adaptacao import family_consent_only as m

NOW = datetime.now(timezone.utc).replace(microsecond=0)
ENV = {m.ENABLE:'1', m.OPEN:(NOW-timedelta(minutes=5)).isoformat(),
       m.CLOSE:(NOW+timedelta(hours=1)).isoformat(),
       'NEXUS_META_TEST_PHONE_NUMBER_ID':m.PHONE,
       'NEXUS_META_CLINIC_PHONE_IDS_JSON':json.dumps({m.CLINIC:m.PHONE}),
       'NEXUS_META_EVENT_DIGEST_KEY':'D'*32, 'NEXUS_META_APP_SECRET':'S'*32,
       'NEXUS_FAMILY_MULTI_ROLE_APPROVED':'1', 'NEXUS_FAMILY_SEND_ALLOWED_ROLES':'PAI,MAE,IRMA',
       'NEXUS_META_POSTGRES_DSN':'postgresql://nexus_pilot_runtime_v1:fictional@dpg-dbcp0h7avr4c73ctspb0-a/nexus_whatsapp_test_inbox'}

def envelope(text='ACEITO', identity='wamid.fictional-1', stamp=None):
    return {'object':'whatsapp_business_account','entry':[{'id':m.WABA,'changes':[{
        'field':'messages','value':{'messaging_product':'whatsapp','metadata':{'phone_number_id':m.PHONE},
        'messages':[{'from':'5500000000000','id':identity,'type':'text',
        'timestamp':str(int(NOW.timestamp()) if stamp is None else stamp),'text':{'body':text}}]}}]}]}

def encoded(payload):
    raw=json.dumps(payload).encode();signature='sha256='+hmac.new(b'S'*32,raw,hashlib.sha256).hexdigest()
    return raw,signature

def parsed(text='ACEITO', identity='wamid.fictional-1', stamp=None):
    return m.parse(*encoded(envelope(text,identity,stamp)),ENV,NOW)

class DB:
    def __init__(self):
        self.state={'consent':False,'events':{},'audit':[],'receipts':set(),'statuses':set()};self.fail=None;self.role='MAE';self.committed=0;self.rolled_back=0;self.sql=[];self.times=[NOW,NOW]
    def __enter__(self):self.saved=copy.deepcopy(self.state);return self
    def __exit__(self,typ,*_):
        if typ or self.fail=='commit':
            self.state=self.saved;self.rolled_back+=1
            if not typ:raise OSError('synthetic lost acknowledgment')
        else:self.committed+=1
    def cursor(self):return Cursor(self)

class Cursor:
    def __init__(self,db):self.db=db;self.answer=None;self.rowcount=-1
    def __enter__(self):return self
    def __exit__(self,*_):return False
    def execute(self,sql,args=()):
        self.db.sql.append((sql,args));s=' '.join(sql.split());d=self.db
        if d.fail=='insert' and s.startswith('INSERT INTO public.nexus_family_pilot_events'):raise OSError('synthetic insert failure')
        if s.startswith('SELECT current_user'):self.answer=(True,)*5
        elif s=='SELECT clock_timestamp()':self.answer=(d.times.pop(0) if len(d.times)>1 else d.times[0],)
        elif s.startswith('SELECT role,consent'):self.answer=(d.role,d.state['consent']) if d.role else None
        elif s.startswith('SELECT sender_digest,reply_payload'):self.answer=d.state['events'].get(args[1])
        elif s.startswith('SELECT reply_payload'):self.answer=[(p,) for sender,p in d.state['events'].values() if sender==args[1] and isinstance(p,dict) and 'consent_only_v1' in p]
        elif s.startswith('UPDATE public.nexus_family_pilot_contacts'):d.state['consent']=args[0];self.rowcount=1
        elif s.startswith('INSERT INTO public.nexus_family_pilot_audit'):
            assert args[4] in ('before_open','after_close','waiting_consent','consented','opted_out','prompt','confirmed','slot_conflict','doctor_view','delivery_status')
            d.state['audit'].append(args)
        elif s.startswith('INSERT INTO public.nexus_family_pilot_events'):
            assert args[3]=='' and args[5]=='none';d.state['events'][args[1]]=(args[2],json.loads(args[4]))
        elif s.startswith('INSERT INTO nexus_family_reply_receipts'):
            if d.fail=='receipt':raise PermissionError('synthetic denied receipt ACL')
            d.state['receipts'].add(args)
        elif s.startswith('SELECT event_digest FROM nexus_family_reply_refs'):self.answer=None
        elif s.startswith('SELECT provider_state FROM nexus_family_reply_receipts'):
            self.answer=[(state,) for clinic,ref,state in d.state['receipts'] if (clinic,ref)==args]
        elif s.startswith('INSERT INTO public.nexus_family_pilot_meta_statuses'):d.state['statuses'].add(args)
        else:raise AssertionError('Unexpected SQL: '+s)
        return self
    def fetchone(self):return self.answer
    def fetchall(self):return self.answer

def status_envelope(state='delivered'):
    payload=envelope();v=payload['entry'][0]['changes'][0]['value'];v.pop('messages')
    v['statuses']=[{'id':'wamid.fictional-receipt','recipient_id':'5500000000000',
                    'timestamp':str(int(NOW.timestamp())), 'status':state}]
    return payload

class ConsentTests(unittest.TestCase):
    def run_persist(self,intent,db,env=None):
        with patch('nexus_adaptacao.google_service_scram_pg.connect_service',return_value=db) as connect:
            m.persist(intent,env or ENV)
            self.assertEqual(connect.call_args.kwargs['sslmode'],'require')
    def http(self,payload=None,**changes):
        raw,sig=encoded(payload or envelope());environ={'PATH_INFO':m.PATH,'REQUEST_METHOD':'POST','CONTENT_TYPE':'application/json','CONTENT_LENGTH':str(len(raw)),'wsgi.input':io.BytesIO(raw),'HTTP_X_HUB_SIGNATURE_256':sig};environ.update(changes)
        result=[]
        body=b''.join(m.application(environ,lambda s,h:result.append(s),ENV))
        return result[0],json.loads(body)
    def test_receipts_all_states_idempotent_without_consent_or_outbox(self):
        db=DB()
        for state in ('sent','delivered','read','failed'):
            intent=m.parse(*encoded(status_envelope(state)),ENV,NOW)
            self.run_persist(intent,db);self.run_persist(intent,db)
        self.assertEqual(len(db.state['receipts']),4)
        self.assertEqual(len(db.state['statuses']),4)
        self.assertEqual(len(db.state['audit']),4)
        self.assertEqual(len(db.state['events']),4)
        self.assertFalse(db.state['consent'])
        self.assertFalse(any(sql.startswith('UPDATE') or 'bookings' in sql for sql,args in db.sql))
        self.run_persist(parsed(),db);self.assertTrue(db.state['consent'])
        self.run_persist(parsed('PARAR','wamid.stop'),db);self.assertFalse(db.state['consent'])
    def test_receipt_unknown_contact_or_role_never_stored(self):
        for role in (None,'MEDICO','ESPOSA'):
            db=DB();db.role=role
            with self.assertRaises(PermissionError):self.run_persist(m.parse(*encoded(status_envelope()),ENV,NOW),db)
            self.assertFalse(db.state['receipts'])
    def test_receipt_db_or_commit_failure_never_ack(self):
        for fail in ('receipt','insert','commit'):
            db=DB();db.fail=fail
            with patch('nexus_adaptacao.google_service_scram_pg.connect_service',return_value=db):
                self.assertEqual(self.http(status_envelope())[0],'503 Service Unavailable')
            self.assertEqual(db.committed,0);self.assertFalse(db.state['receipts'])
    def test_receipt_signature_waba_phone_and_mixed_batch(self):
        with patch.object(m,'persist') as store:
            self.assertEqual(self.http(status_envelope(),HTTP_X_HUB_SIGNATURE_256='sha256='+'0'*64)[0],'503 Service Unavailable')
            store.assert_not_called()
        for mutation in ('waba','phone','mixed','state','future'):
            p=status_envelope();v=p['entry'][0]['changes'][0]['value']
            if mutation=='waba':p['entry'][0]['id']='other'
            if mutation=='phone':v['metadata']['phone_number_id']='other'
            if mutation=='mixed':v['messages']=envelope()['entry'][0]['changes'][0]['value']['messages']
            if mutation=='state':v['statuses'][0]['status']='accepted'
            if mutation=='future':v['statuses'][0]['timestamp']=str(int(NOW.timestamp())+1)
            with self.subTest(mutation=mutation),self.assertRaises((PermissionError,ValueError)):
                m.parse(*encoded(p),ENV,NOW)
    def test_receipt_legacy_duplicate_still_observed(self):
        db=DB();intent=m.parse(*encoded(status_envelope()),ENV,NOW)
        db.state['events'][intent['event']]=(intent['contact'],None)
        self.run_persist(intent,db)
        self.assertEqual(len(db.state['receipts']),1);self.assertFalse(db.state['audit'])

    def test_01_valid_optin(self):
        db=DB();self.run_persist(parsed(),db);self.assertTrue(db.state['consent']);self.assertEqual(db.committed,1)
    def test_02_optout(self):
        db=DB();db.state['consent']=True;self.run_persist(parsed('PARAR'),db);self.assertFalse(db.state['consent'])
    def test_03_duplicate_no_update_or_audit(self):
        db=DB();e=parsed();self.run_persist(e,db);self.run_persist(e,db);self.assertEqual(len(db.state['audit']),1)
    def test_04_optout_then_late_optin(self):
        db=DB();self.run_persist(parsed('PARAR','wamid.stop',int(NOW.timestamp())),db);self.run_persist(parsed('ACEITO','wamid.late',int(NOW.timestamp())-1),db);self.assertFalse(db.state['consent'])
    def test_05_equal_time_optout_dominates_both_orders(self):
        for first,second in [('PARAR','ACEITO'),('ACEITO','PARAR')]:
            db=DB();self.run_persist(parsed(first,'wamid.first'),db);self.run_persist(parsed(second,'wamid.second'),db);self.assertFalse(db.state['consent'])
    def test_06_newer_explicit_optin_allowed(self):
        db=DB();self.run_persist(parsed('PARAR','wamid.stop',int(NOW.timestamp())-1),db);self.run_persist(parsed('ACEITO','wamid.new'),db);self.assertTrue(db.state['consent'])
    def test_07_unsupported_no_booking_no_outbox(self):
        for text in ('NEXUS PILOTO','1','AGENDA','CANCELAR','REMARCAR','NEXUS CADASTRAR MAE 5500000000000'):
            db=DB();self.run_persist(parsed(text),db);self.assertFalse(db.state['consent']);self.assertEqual(len(db.state['events']),1)
            self.assertFalse(any('bookings' in sql or 'sessions' in sql or 'google_' in sql for sql,_ in db.sql))
    def test_08_unregistered_or_other_role(self):
        for role in (None,'MEDICO','ESPOSA','UNKNOWN'):
            db=DB();db.role=role
            with self.assertRaises(PermissionError):self.run_persist(parsed(),db)
            self.assertFalse(db.state['consent']);self.assertEqual(db.committed,0)
    def test_four_existing_patient_slots_require_explicit_policy(self):
        env = dict(ENV, NEXUS_FAMILY_SEND_ALLOWED_ROLES='PAI,ESPOSA,MAE,IRMA')
        for role in ('PAI', 'ESPOSA', 'MAE', 'IRMA'):
            db=DB();db.role=role
            self.run_persist(parsed(),db,env)
            self.assertTrue(db.state['consent'])
            self.run_persist(parsed('PARAR','wamid.stop'),db,env)
            self.assertFalse(db.state['consent'])
            self.assertFalse(any('bookings' in sql or 'sessions' in sql or 'google_' in sql for sql,_ in db.sql))
    def test_existing_pai_slot_supported_without_fourth_role_enablement(self):
        db=DB();db.role='PAI';db.state['consent']=True
        self.run_persist(parsed('UNSUPPORTED'),db)
        self.assertTrue(db.state['consent'])
    def test_fourth_slot_cannot_bypass_policy(self):
        db=DB();db.role='ESPOSA'
        with self.assertRaises(PermissionError):self.run_persist(parsed(),db)
        self.assertEqual(db.committed,0)
        self.assertFalse(db.state['consent'])
    def test_09_insert_failure_rolls_back_consent(self):
        db=DB();db.fail='insert'
        with self.assertRaises(OSError):self.run_persist(parsed(),db)
        self.assertFalse(db.state['consent']);self.assertFalse(db.state['audit'])
    def test_10_commit_failure_never_ack(self):
        with patch.object(m,'persist',side_effect=OSError('secret synthetic')):
            status,body=self.http();self.assertEqual(status,'503 Service Unavailable');self.assertNotIn('secret',str(body))
    def test_11_only_ack_after_persistence(self):
        seen=[]
        with patch.object(m,'persist',side_effect=lambda *a:seen.append('committed')):
            status,_=self.http()
        self.assertEqual(status,'200 OK');self.assertEqual(seen,['committed'])
    def test_12_bad_signature_no_db(self):
        with patch.object(m,'persist') as persist:
            self.assertEqual(self.http(HTTP_X_HUB_SIGNATURE_256='sha256='+'0'*64)[0],'503 Service Unavailable');persist.assert_not_called()
    def test_13_wrong_waba_phone_tenant(self):
        p=envelope();p['entry'][0]['id']='wrong'
        with self.assertRaises(PermissionError):m.parse(*encoded(p),ENV,NOW)
        p=envelope();p['entry'][0]['changes'][0]['value']['metadata']['phone_number_id']='111111'
        with self.assertRaises(PermissionError):m.parse(*encoded(p),ENV,NOW)
        env=dict(ENV,NEXUS_META_CLINIC_PHONE_IDS_JSON=json.dumps({'other':m.PHONE}))
        with self.assertRaises(PermissionError):m.parse(*encoded(envelope()),env,NOW)
    def test_14_disabled_expired_future_and_conflict(self):
        for env in ({**ENV,m.ENABLE:'0'},{**ENV,m.CLOSE:NOW.isoformat()},{**ENV,m.OPEN:(NOW+timedelta(minutes=1)).isoformat()}, {**ENV,'NEXUS_OPERATOR_SUPERVISOR_ENABLED':'1'}, {**ENV,m.CLOSE:(NOW+timedelta(days=2)).isoformat()}):
            with self.assertRaises(PermissionError):m.parse(*encoded(envelope()),env,NOW)
    def test_15_invalid_timestamp(self):
        for stamp in (int(NOW.timestamp())+1,int(NOW.timestamp())+31,int(NOW.timestamp())-3600):
            with self.assertRaises(PermissionError):parsed(stamp=stamp)
    def test_16_shape_duplicate_batch_status(self):
        p=envelope();p['entry'].append(copy.deepcopy(p['entry'][0]))
        with self.assertRaises(PermissionError):m.parse(*encoded(p),ENV,NOW)
        raw=b'{"object":1,"object":2}';sig='sha256='+hmac.new(b'S'*32,raw,hashlib.sha256).hexdigest()
        with self.assertRaises(ValueError):m.parse(raw,sig,ENV,NOW)
    def test_17_bad_http_does_not_persist(self):
        with patch.object(m,'persist') as persist:
            for changes in ({'REQUEST_METHOD':'GET'},{'PATH_INFO':'/operator/pilot/supervisor/start'},{'QUERY_STRING':'x=y'},{'CONTENT_LENGTH':'9999999'},{'CONTENT_TYPE':'text/plain'}):
                self.assertNotEqual(self.http(**changes)[0],'200 OK')
            persist.assert_not_called()
    def test_18_duplicate_collision_rolls_back(self):
        db=DB();self.run_persist(parsed(),db)
        with self.assertRaises(PermissionError):self.run_persist(parsed('PARAR'),db)
        self.assertTrue(db.state['consent'])
    def test_19_expiry_during_transaction_rolls_back(self):
        db=DB();db.times=[NOW,NOW+timedelta(hours=2)]
        with self.assertRaises(PermissionError):self.run_persist(parsed(),db)
        self.assertFalse(db.state['consent'])
    def test_20_empty_button_payload_not_caption_consent(self):
        p=envelope();v=p['entry'][0]['changes'][0]['value']['messages'][0];v['type']='button';v['button']={'payload':'','text':'ACEITO'}
        with self.assertRaises(PermissionError):m.parse(*encoded(p),ENV,NOW)
    def test_21_no_credential_transport_import(self):
        source=Path(m.__file__).read_text()
        for word in ('urlopen','requests.','access_token','refresh_token','NEXUS_META_ACCESS_TOKEN','INSERT INTO public.nexus_family_pilot_contacts'):
            self.assertNotIn(word,source)
    def test_22_runtime_identity_and_lock(self):
        db=DB();self.run_persist(parsed(),db)
        self.assertTrue(any('FOR UPDATE' in sql for sql,_ in db.sql))
        with self.assertRaises(PermissionError):self.run_persist(parsed(),DB(),{**ENV,'NEXUS_META_POSTGRES_DSN':'postgresql://owner:fictional@other/other'})

    def test_23_legacy_duplicate_never_reapplied(self):
        db=DB();e=parsed();db.state['events'][e['event']]=(e['contact'],None)
        self.run_persist(e,db);self.assertFalse(db.state['consent']);self.assertFalse(db.state['audit'])
    def test_24_commit_ack_failure_rolls_back_in_double(self):
        db=DB();db.fail='commit'
        with self.assertRaises(OSError):self.run_persist(parsed(),db)
        self.assertFalse(db.state['consent']);self.assertEqual(db.committed,0)
    def test_25_invalid_flag_and_missing_allowlist(self):
        for env in ({**ENV,m.ENABLE:'2'}, {**ENV,'NEXUS_FAMILY_SEND_ALLOWED_ROLES':'PAI'}):
            with self.assertRaises(PermissionError):m.parse(*encoded(envelope()),env,NOW)
    def test_26_wrapper_exclusive_routing_and_lifecycle(self):
        # Execute the actual changed method AST, avoiding unrelated Google imports.
        source=Path(m.__file__).with_name('operator_supervisor_wsgi.py').read_text()
        cls=next(n for n in ast.parse(source).body if isinstance(n,ast.ClassDef) and n.name=='OperatorSupervisorApplication')
        method=next(n for n in cls.body if isinstance(n,ast.FunctionDef) and n.name=='__call__')
        namespace={'__package__':'nexus_adaptacao','os':os,'ENABLE_SETTING':'NEXUS_OPERATOR_SUPERVISOR_ENABLED',
                   '_reply':lambda start,status,body:m.reply(start,status,body)}
        exec(compile(ast.fix_missing_locations(ast.Module(body=[method],type_ignores=[])),'actual-wrapper','exec'),namespace)
        def host(env=ENV,closed=False):
            return SimpleNamespace(_closed=closed,_worker=object(),_pid=os.getpid(),_lock=threading.RLock(),
                _control=None,_admission=None,_snapshot=lambda:(dict(env),'fixed'),_fingerprint='fixed',
                _compose=lambda *a:(_ for _ in ()).throw(AssertionError('Google compose forbidden')))
        with patch.object(m,'application',return_value=[b'limited']) as app:
            for path in (m.PATH,'/operator/pilot/supervisor/start','/oauth/google/start'):
                self.assertEqual(namespace['__call__'](host(),{'PATH_INFO':path},lambda *a:None),[b'limited'])
            self.assertEqual(app.call_count,3)
            status=[];namespace['__call__'](host(closed=True),{'PATH_INFO':m.PATH},lambda s,h:status.append(s))
            self.assertEqual(status,['503 Service Unavailable']);self.assertEqual(app.call_count,3)
            active=host();active._control=object();status=[]
            namespace['__call__'](active,{'PATH_INFO':m.PATH},lambda s,h:status.append(s))
            self.assertEqual(status,['503 Service Unavailable']);self.assertEqual(app.call_count,3)
            status=[];namespace['__call__'](host({**ENV,m.ENABLE:'0'}),{'PATH_INFO':m.PATH},lambda s,h:status.append(s))
            self.assertEqual(status,['503 Service Unavailable']);self.assertEqual(app.call_count,3)

if __name__=='__main__':unittest.main()
