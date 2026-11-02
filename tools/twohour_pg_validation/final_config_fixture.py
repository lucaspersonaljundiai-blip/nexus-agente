"""Synthetic identity/grant fixture and two actual-PostgreSQL config/UI cases.

No OAuth, Google, READ token, Calendar/Meta provider, live grant or human approval.
The caller must guard its disposable PG16.15 database BEFORE schema preparation.
DDL/roles/ACL installation belongs to the guarded main fixture, not this module.
"""
import hashlib,json
from dataclasses import asdict
from datetime import datetime,timedelta,timezone
from nexus_adaptacao.google_oauth_backend_http import OperatorContext
from nexus_adaptacao.google_oauth_operator_session import AuthenticatedOperatorSession,GoogleOAuthOperatorSessionResolver
from nexus_adaptacao.google_operator_login_pg import PostgresOperatorLoginStore
from nexus_adaptacao.google_service_config_admin_pg import PostgresServiceConfigAdminReader,_BINDING_FIELDS,_PURPOSE
from nexus_adaptacao.google_approved_service_config_pg import GoogleApprovedServiceConfigStore,ApprovedServiceConfigUnavailable
from nexus_adaptacao import google_service_config_approval_ui as ui

ORIGIN='https://fixture.example.invalid'
TOKEN='fixture_session_'+'s'*48
CSRF='fixture_csrf_'+'c'*48
ROLE='nexus_pilot_config_approver_v1'

class SyntheticConfigFixture:
    def __init__(self,owner,approver_connect,store,fields,now):
        self.owner,self.connect,self.store,self.fields,self.now=owner,approver_connect,store,fields,now
        self.session_hash=hashlib.sha256(b'nexus-operator-session-v1\x00'+TOKEN.encode('ascii')).digest()
        self.binding={k:fields[k] for k in ('operator_id','clinic_id','calendar_id')}
        self.binding.update(issuer='https://accounts.google.com',subject=fields['google_account'],service_id='consulta-piloto',professional_id=fields['professional_id'],unit_id=fields['unit_id'])
        self.grant_hash=store._index(_PURPOSE,[self.binding[k] for k in _BINDING_FIELDS])
        self.context=OperatorContext('synthetic_session_'+('s'*48),fields['operator_id'],fields['clinic_id'],fields['calendar_id'],fields['google_account'],CSRF,now+timedelta(hours=3))
        self.sessions=PostgresOperatorLoginStore(approver_connect,store._cipher,index_key=store._index_key)
        self.resolver=GoogleOAuthOperatorSessionResolver(origin=ORIGIN,load_session_by_digest=self.sessions.load_session_by_digest)
        reader=PostgresServiceConfigAdminReader(session_store=self.sessions,resolve_operator=self.resolver,clock=lambda:datetime.now(timezone.utc),enabled=True)
        self.api=GoogleApprovedServiceConfigStore(administrative_reader=reader,enabled=True,grant_lock_function=True)
        self.request={'wsgi.url_scheme':'https','HTTP_HOST':'fixture.example.invalid','HTTP_COOKIE':'__Host-nexus_operator_session='+TOKEN,'HTTP_ORIGIN':ORIGIN,'QUERY_STRING':'','CONTENT_LENGTH':'0'}
        self.content=ui.proposal_content(json.dumps({'effective_from':(now-timedelta(minutes=1)).isoformat(),'valid_until':(now+timedelta(hours=3)).isoformat(),'slot_starts':[(now+timedelta(minutes=m)).isoformat() for m in (20,40,60,80)]}))
    def seed_identity(self):
        """Private fixture provisioning; explicitly NOT evidence of a human grant."""
        s=self.store;f=self.fields
        subject=s._index('subject',['https://accounts.google.com',f['google_account']])
        principal={k:self.binding[k] for k in ('issuer','subject','operator_id','clinic_id','calendar_id')};principal['google_link_authorized']=True
        record=AuthenticatedOperatorSession(self.context,self.now-timedelta(seconds=1),False,True)
        grant=dict(self.binding,grant_ref='synthetic-disposable-approval-not-human',permission='approve_service_config')
        with self.owner() as c:
            existing=c.execute('SELECT clinic_hash,active,key_id,nonce,ciphertext FROM nexus_operator_v1.principals WHERE subject_hash=%s',(subject,)).fetchone()
            if existing is None:
                c.execute('INSERT INTO nexus_operator_v1.principals(subject_hash,clinic_hash,active,key_id,nonce,ciphertext) VALUES(%s,%s,TRUE,%s,%s,%s)',(subject,s._index('clinic',[f['clinic_id']]),*s._seal('operator-principal',subject,principal)))
            else:
                assert existing[1] is True and s._open('operator-principal',subject,existing[2:])==principal
            c.execute('INSERT INTO nexus_operator_v1.sessions(session_hash,subject_hash,expires_at,revoked,key_id,nonce,ciphertext) VALUES(%s,%s,%s,FALSE,%s,%s,%s)',(self.session_hash,subject,self.context.expires_at,*s._seal('operator-session',self.session_hash,asdict(record))))
            c.execute('INSERT INTO nexus_service_config_admin_v1.grants(binding_hash,revision,valid_from,valid_until,permission_enabled,paused,revoked,key_id,nonce,ciphertext) VALUES(%s,1,%s,%s,TRUE,FALSE,FALSE,%s,%s,%s)',(self.grant_hash,self.now-timedelta(minutes=1),self.now+timedelta(hours=3),*s._seal(_PURPOSE,self.grant_hash,grant)))
        assert self.resolver(self.request)==self.context
        return self
    def app(self,expected=None):
        binding=tuple(self.fields[k] for k in ('operator_id','clinic_id','calendar_id','google_account'))
        return ui.ServiceConfigApprovalUI(store=self.api,origin=ORIGIN,binding=binding,content=self.content,guard=lambda:None,enabled=True,expected_current_revision=expected)
    def call(self,app,suffix='/approve',**changes):
        req=self.request|{'PATH_INFO':ui.PAGE+suffix,'REQUEST_METHOD':'POST','HTTP_X_NEXUS_CONFIG_PROPOSAL':app._proposal_digest,'HTTP_X_CSRF_TOKEN':CSRF,'HTTP_X_NEXUS_CONFIG_UI':'1'}|changes
        out={};raw=b''.join(app(req,lambda status,headers:out.update(status=int(status[:3]))))
        return out['status'],json.loads(raw)
    def count(self):
        with self.owner() as c:return c.execute('SELECT count(*) FROM nexus_approved_service_config_v1.revisions').fetchone()[0]
    def approve_pair(self):
        """Caller must have applied separately reviewed replacement ACL fixture."""
        first=self.api.approve(self.request,self.content,expected_current_revision=None)
        second=self.api.approve(self.request,self.content,expected_current_revision=first.revision)
        assert first.source_ref==second.source_ref and second.supersedes_revision==first.revision
        return first,second


def case_config_ui_no_read_token_and_baseline_replacement_denied(test,f):
    """Case 1: actual encrypted session/grant + UI/API, no READ token relation rows."""
    with f.owner() as c:
        # Main fixture creates OAuth schema but this case must deliberately have
        # zero READ credentials. Do not fake/override any repository method.
        test.assertEqual(c.execute('SELECT count(*) FROM nexus_oauth_v1.tokens').fetchone(),(0,))
    app=f.app()
    test.assertEqual(f.call(app,HTTP_X_CSRF_TOKEN='wrong')[0],403)
    test.assertEqual(f.count(),0)
    status,body=f.call(app)
    test.assertEqual(status,200);test.assertTrue(body['approval_acknowledged'])
    test.assertFalse(body['event_created']);test.assertFalse(body['pilot_started'])
    first=f.api.load_current(f.request,service_id='consulta-piloto',professional_id=f.fields['professional_id'],unit_id=f.fields['unit_id'])
    test.assertEqual(first.revision,body['revision']);test.assertEqual(len(first.content.scheduling_rules.candidates),4)
    test.assertEqual(first.approver_subject,f.fields['google_account']);test.assertIsNone(first.supersedes_revision)
    with f.connect() as c:
        test.assertEqual(c.execute("SELECT current_user,has_column_privilege(current_user,'nexus_approved_service_config_v1.heads','updated_at','UPDATE'),has_table_privilege(current_user,'nexus_service_config_admin_v1.grants','UPDATE')").fetchone(),(ROLE,False,False))
    test.assertEqual(f.call(f.app(first.revision))[0],503)
    test.assertEqual(f.count(),1)
    test.assertEqual(f.call(app)[0],503) # first-only replay does not add history
    test.assertEqual(f.count(),1)


def case_config_exact_cas_lineage_and_live_session_grant(test,f,apply_reviewed_acl):
    """Case 2: call actual proposed ACL, CAS + session/grant negatives, immutable history."""
    first=f.api.approve(f.request,f.content,expected_current_revision=None)
    apply_reviewed_acl() # actual reviewed SQL supplied by main, not broad GRANT
    app=f.app(first.revision)
    for table,key,value in [('nexus_operator_v1.sessions','session_hash',f.session_hash),('nexus_service_config_admin_v1.grants','binding_hash',f.grant_hash)]:
        with f.owner() as c:c.execute('UPDATE '+table+' SET revoked=TRUE WHERE '+key+'=%s',(value,))
        test.assertEqual(f.call(app)[0],503);test.assertEqual(f.count(),1)
        with f.owner() as c:c.execute('UPDATE '+table+' SET revoked=FALSE WHERE '+key+'=%s',(value,))
    test.assertEqual(f.call(app,HTTP_X_NEXUS_CONFIG_PROPOSAL='stale')[0],409)
    test.assertEqual(f.count(),1)
    status,body=f.call(app);test.assertEqual(status,200)
    current=f.api.load_current(f.request,service_id='consulta-piloto',professional_id=f.fields['professional_id'],unit_id=f.fields['unit_id'])
    test.assertEqual(current.source_ref,first.source_ref);test.assertEqual(current.supersedes_revision,first.revision)
    test.assertGreater(current.revision,first.revision);test.assertNotEqual(current.approval_event_ref,first.approval_event_ref)
    test.assertEqual(f.call(app)[0],503);test.assertEqual(f.count(),2)
    with f.owner() as c:
        rows=c.execute('SELECT revision,supersedes_revision FROM nexus_approved_service_config_v1.revisions ORDER BY revision').fetchall()
        test.assertEqual(rows,[(first.revision,None),(current.revision,first.revision)])
    import psycopg
    with test.assertRaises(psycopg.errors.RaiseException):
        with f.owner() as c:c.execute('UPDATE nexus_approved_service_config_v1.revisions SET valid_until=valid_until')
    with f.connect() as c:
        test.assertEqual(c.execute("SELECT has_column_privilege(current_user,'nexus_approved_service_config_v1.heads','updated_at','UPDATE'),has_table_privilege(current_user,'nexus_approved_service_config_v1.revisions','UPDATE'),has_table_privilege(current_user,'nexus_service_config_admin_v1.grants','UPDATE')").fetchone(),(True,False,False))
