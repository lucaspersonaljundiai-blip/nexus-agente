"""Offline composition: real reader/provider; synthetic authority, DB and Google.

Temporary SQLite translates SQL only; no PostgreSQL locks, real policy,
credential, patient, OAuth server or external provider is exercised.
"""
from dataclasses import replace
from datetime import timedelta
from hashlib import sha256
from unittest.mock import Mock,patch
from contextlib import closing
import json
import sqlite3
import unittest
import test_family_calendar_provider_pg as fixture
from nexus_adaptacao.family_calendar_read_composition import OperatorSnapshotReader,build_family_provider
from nexus_adaptacao.family_calendar_provider_pg import ProviderUnavailable
from nexus_adaptacao.google_oauth_backend_http import OperatorContext
from nexus_adaptacao.google_oauth_operator_session import GoogleOAuthOperatorSessionResolver,AuthenticatedOperatorSession
from nexus_adaptacao.google_oauth_pg_storage import StoredGoogleReadCredential
from nexus_adaptacao.google_operator_calendar_reader import CurrentCalendarReadPolicy,GoogleOperatorCalendarReader
from nexus_adaptacao.google_gate import CalendarScope

READ='https://www.googleapis.com/auth/calendar.events.readonly'
class Tests(unittest.TestCase):
    def setUp(self):
        self.f=fixture.ProviderTests('runTest');self.f.setUp();self.addCleanup(self.f.doCleanups)
        f=self.f;self.now=lambda:f.now;token='s'*43
        self.ctx=OperatorContext('i'*48,'operator','nexus-piloto',f.config.calendar_id,'subject','c'*48,f.now+timedelta(hours=2))
        self.record=AuthenticatedOperatorSession(self.ctx,f.now-timedelta(minutes=1),False,True)
        digest=sha256(b'nexus-operator-session-v1\x00'+token.encode()).digest()
        self.resolve=GoogleOAuthOperatorSessionResolver(origin='https://fixture.invalid',
            load_session_by_digest=lambda d:self.record if d==digest else None,clock=self.now)
        scope=CalendarScope(f.config.calendar_id,'professional','unit')
        self.policy=CurrentCalendarReadPolicy('operator','nexus-piloto','subject',scope,'UTC','1',
            f.now+timedelta(hours=1),True,True,False,False)
        self.credential=StoredGoogleReadCredential('nexus-piloto',f.config.calendar_id,'subject',
            'fixture-token-not-real-'+'x'*32,f.now+timedelta(hours=1),(READ,'openid'))
        self.items=[];self.pages=0;self.read_error=False;self.change_during_read=False
        def page(url,headers):
            self.assertEqual(f.active,0,'Google page requested inside SQL transaction')
            self.pages+=1
            if self.read_error:raise TimeoutError('fixture no response')
            if self.change_during_read:self.policy=replace(self.policy,revoked=True,permission_version='2')
            return {'items':self.items}
        self.reader=GoogleOperatorCalendarReader(resolve_operator=self.resolve,load_read_policy=lambda _:self.policy,
            load_credential=lambda _:self.credential,page_loader=page,clock=self.now,enabled=True)
        self.environ={'wsgi.url_scheme':'https','HTTP_HOST':'fixture.invalid','HTTP_COOKIE':'__Host-nexus_operator_session='+token}
        self.binding=('operator','nexus-piloto',f.config.calendar_id,'subject','professional','unit')
        self.snapshot=OperatorSnapshotReader(reader=self.reader,environ=self.environ,binding=self.binding,enabled=True)
        # Test capability only: production requires protected same-cursor checks.
        def current(cur,config,binding):
            self.assertGreater(f.active,0)
            current_binding=(self.policy.operator_id,self.policy.clinic_id,self.policy.scope.calendar_id,
                self.policy.google_account,self.policy.scope.professional_id,self.policy.scope.unit_id)
            return (binding==self.binding==current_binding and self.record.revoked is False and self.policy.read_authorized
                and self.policy.clinic_consented and not self.policy.revoked and not self.policy.paused
                and f.now < min(self.policy.valid_until,self.credential.expires_at,self.ctx.expires_at))
        self.provider=build_family_provider(connect=f.connect,load_configuration=lambda cur,clinic:f.config,
            authenticate_configuration=lambda cur,config:f.authorized,verify_current_authority_on_cursor=current,
            occupancy_authority=f.authority,snapshot_reader=self.snapshot,binding=self.binding,enabled=True)
        f.provider=self.provider
    def refresh(self):return self.provider.refresh('nexus-piloto',None,self.f.start-timedelta(days=1),self.f.start+timedelta(days=1))
    def test_credential_read_persisted_evidence_drives_real_provider_options(self):
        self.assertIsNotNone(self.refresh());self.assertEqual(self.pages,1)
        self.assertEqual(len(self.f.options()),1);self.assertEqual(self.pages,1)
        # Extend only the synthetic SQLite schema to exercise the real menu.
        with closing(sqlite3.connect(self.f.path)) as db,db:
            for column in ('stage','motive','visit_kind','exams','exam_kind','selected_slot'):
                db.execute('ALTER TABLE nexus_family_pilot_sessions ADD COLUMN '+column+' TEXT')
            db.execute('INSERT INTO nexus_family_pilot_sessions(clinic_id,contact_digest,stage) VALUES(?,?,?)',
                ('nexus-piloto',self.f.contact,'exams'))
        from nexus_adaptacao.family_pilot_pg import _menu
        session=dict(stage='exams',motive='fixture',visit_kind='first',exams='no',exam_kind=None,selected_slot=None,offer_snapshot=None)
        with self.provider('nexus-piloto',self.f.contact) as scope,self.f.connect() as conn,closing(conn.cursor()) as cur:
            scope.begin(cur);plan={}
            message=_menu(cur,'nexus-piloto',self.f.contact,session,offer_ttl_seconds=120,
                digest_key=b'fixture-only-digest-key-with-32-bytes',reply_plan=plan,_calendar=scope)
        self.assertIn('Escolha um horario',message)
        self.assertEqual(json.loads(session['offer_snapshot'])['options'][0][0],'slot')
        self.assertEqual(json.loads(session['offer_snapshot'])['options'][0][1],self.f.start.isoformat())
        # A single offer uses a WhatsApp button, not the old list layout.
        # Persist the exact instant; show a short, local Brazilian title.
        from nexus_adaptacao.family_pilot_buttons import format_slot_label
        action=plan['interactive']['action']
        self.assertEqual(plan['interactive']['type'],'button')
        button=action['buttons'][0]['reply']
        self.assertEqual(button['title'],format_slot_label(self.f.start.isoformat()))
        self.assertIn(' às ',button['title'])
        self.assertNotIn('T',button['title'])
        self.assertEqual(self.pages,1,'Offer must use persisted evidence without Google I/O')
        # Google busy event removes the configured slot after a fresh snapshot.
        self.f.now+=timedelta(seconds=1)
        self.items=[{'id':'synthetic-busy','start':{'dateTime':self.f.start.isoformat()},
                     'end':{'dateTime':(self.f.start+timedelta(minutes=30)).isoformat()}}]
        self.assertIsNotNone(self.refresh());self.assertEqual(self.f.options(),())
    def test_revoked_or_expired_policy_prevents_refresh_and_offer(self):
        self.refresh();self.assertEqual(len(self.f.options()),1)
        for policy in (replace(self.policy,revoked=True),replace(self.policy,clinic_consented=False),
                       replace(self.policy,valid_until=self.f.now),replace(self.policy,google_account='foreign')):
            old=self.policy;self.policy=policy
            with self.assertRaises(ProviderUnavailable):self.f.options()
            with self.assertRaises(ProviderUnavailable):self.refresh()
            self.policy=old
        self.record=replace(self.record,revoked=True)
        with self.assertRaises(ProviderUnavailable):self.f.options()
        with self.assertRaises(ProviderUnavailable):self.refresh()
    def test_expired_or_foreign_credential_fails_closed(self):
        for credential in (replace(self.credential,expires_at=self.f.now+timedelta(seconds=30)),
                           replace(self.credential,google_account='other')):
            old=self.credential;self.credential=credential
            with self.assertRaises(ProviderUnavailable):self.refresh()
            self.credential=old
    def test_every_binding_dimension_and_wrong_config_rejected(self):
        for index in range(6):
            binding=list(self.binding);binding[index]='foreign'
            reader=OperatorSnapshotReader(reader=self.reader,environ=self.environ,binding=tuple(binding),enabled=True)
            with self.subTest(index=index),self.assertRaises(ProviderUnavailable):
                reader(self.f.config,None,self.f.start-timedelta(days=1),self.f.start+timedelta(days=1),self.f.now)
        self.refresh()
        old=self.f.config;self.f.config=replace(old,calendar_id='foreign@example.invalid')
        with self.assertRaises(ProviderUnavailable):self.f.options()
        with self.assertRaises(ProviderUnavailable):self.refresh()
    def test_revocation_during_provider_page_discards_evidence(self):
        self.change_during_read=True
        with self.assertRaises(ProviderUnavailable):self.refresh()
        self.assertEqual(self.pages,1)

    def test_revocation_blocks_persisted_selection_create_check(self):
        self.f.refresh=self.refresh
        offer,binding,_=self.f.prepare_selection()
        self.f.now+=timedelta(seconds=1);self.refresh()
        with self.provider.write_authority(binding) as scope,self.f.connect() as conn,closing(conn.cursor()) as cur:
            scope.begin(cur)
            self.assertTrue(scope.revalidate_selection(cur,binding,offer))
            self.assertTrue(scope.check(cur,binding))
        self.policy=replace(self.policy,revoked=True,permission_version='2')
        with self.provider.write_authority(binding) as scope,self.f.connect() as conn,closing(conn.cursor()) as cur:
            scope.begin(cur)
            with self.assertRaises(ProviderUnavailable):scope.check(cur,binding)
    def test_clock_skew_and_provider_failure_reject(self):
        with self.assertRaises(ProviderUnavailable):
            self.snapshot(self.f.config,None,self.f.start-timedelta(days=1),self.f.start+timedelta(days=1),self.f.now+timedelta(seconds=1))
        self.read_error=True
        with self.assertRaises(ProviderUnavailable):self.refresh()
    def test_unapproved_and_missing_authority_cannot_build(self):
        with self.assertRaises(ValueError):OperatorSnapshotReader(reader=self.reader,environ=self.environ,binding=self.binding)
        args=dict(connect=self.f.connect,load_configuration=lambda cur,clinic:self.f.config,
            authenticate_configuration=lambda cur,c:True,verify_current_authority_on_cursor=None,
            occupancy_authority=self.f.authority,snapshot_reader=self.snapshot,binding=self.binding,enabled=True)
        with self.assertRaises(ValueError):build_family_provider(**args)

    def test_compact_slot_title_does_not_silently_drop_precision_or_fuse(self):
        from nexus_adaptacao.family_pilot_buttons import _slot_title
        self.assertEqual(_slot_title('2026-10-27T12:34:56-03:00'),'27/10 às 12:34:56')
        self.assertEqual(_slot_title('2026-10-27T15:34:56+00:00'),'27/10 às 12:34:56')
        for label in ('2026-10-27T12:34:56.123456+00:00','2026-10-27T12:34:56+00:00:30',
                      'an arbitrary long label that must not be truncated'):
            with self.subTest(label=label),self.assertRaises(ValueError):_slot_title(label)

    def test_explicit_host_mount_routes_google_runtime_without_global_mutation(self):
        from nexus_adaptacao.meta_webhook_application import bind_integrated_pilot
        from nexus_adaptacao.google_integration_runtime import GoogleIntegrationRuntime
        from nexus_adaptacao.family_calendar_pilot_composition import FamilyCalendarPilotComposition
        from nexus_adaptacao.family_calendar_write_pg import FamilyCalendarWritePG
        adapter=FamilyCalendarWritePG(lambda:None,lambda _:None,lambda *_:None,enabled=True)
        pilot=FamilyCalendarPilotComposition(calendar_provider=lambda *_:None,calendar_adapter=adapter,enabled=True)
        runtime=GoogleIntegrationRuntime({},read_reader_factory=lambda _:None)
        with self.assertRaises(ValueError):bind_integrated_pilot(google_runtime=runtime,calendar_pilot=pilot)
        app=bind_integrated_pilot(google_runtime=runtime,calendar_pilot=pilot,enabled=True)
        output=[]
        with patch.object(GoogleIntegrationRuntime,'__call__',return_value=[b'fixture']) as dispatched:
            response=app({'PATH_INFO':'/operator/calendar/read','REQUEST_METHOD':'GET'},
                         lambda status,headers:output.append(status))
        self.assertEqual(response,[b'fixture']);dispatched.assert_called_once()

if __name__=='__main__':unittest.main()
