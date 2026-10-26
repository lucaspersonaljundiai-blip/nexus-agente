"""Profile compatibility; custody fixtures do not prove crypto or PG ACLs."""
from pathlib import Path
import sys,unittest
from datetime import timedelta
from dataclasses import replace
from contextlib import contextmanager,ExitStack
from types import SimpleNamespace as NS
from unittest.mock import Mock,patch,ANY
ROOT=Path(__file__).resolve().parent
sys.path[:0]=[str(ROOT),str(ROOT/'nexus_integrado'),str(ROOT/'nexus_integrado/tests')]
from nexus_adaptacao.google_oauth_readonly_preflight import calendar_scope_profile,is_calendar_scope_profile
from nexus_adaptacao.google_clinic_reader import ClinicGoogleReadGrant,read_scoped_google_busy
from nexus_adaptacao.google_gate import CalendarScope
from nexus_adaptacao.calendar_write_candidate import CalendarWriteCandidate,CandidateRejected
from nexus_adaptacao.google_calendar_http_transport import GoogleCalendarHttpTransport
import test_runtime_chain as chain
from family_host import build_runtime_factory


class ProfileTests(unittest.TestCase):
    def setUp(self):
        self.f=chain.RuntimeChain();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.db=self.f.f

    def test_write_profiles_preserved_and_extra_scopes_block_io(self):
        for oidc in (False,True):
            scopes=calendar_scope_profile(write=True,identity_profile_enabled=oidc)
            grant=replace(self.db.grant,scopes=scopes)
            transport=GoogleCalendarHttpTransport(grant,enabled=True)
            candidate=CalendarWriteCandidate(grant,transport=transport,clock=lambda:self.db.now,prewrite_check=lambda i:True)
            candidate.reconcile(self.db.intent)
            self.assertEqual(scopes,transport._grant.scopes);self.assertEqual('GET',self.db.calls[-1])
        calls=len(self.db.calls)
        for scopes in (calendar_scope_profile(),calendar_scope_profile(write=True)+('email',),
                       calendar_scope_profile(write=True)+('openid','profile'),('openid',)):
            grant=replace(self.db.grant,scopes=scopes)
            candidate=CalendarWriteCandidate(grant,transport=GoogleCalendarHttpTransport(grant,enabled=True),
                clock=lambda:self.db.now,prewrite_check=lambda i:True)
            with self.assertRaises(CandidateRejected):candidate.reconcile(self.db.intent)
        self.assertEqual(calls,len(self.db.calls))

    def test_read_profiles_and_binding_guard(self):
        for oidc in (False,True):
            scopes=calendar_scope_profile(identity_profile_enabled=oidc)
            grant=ClinicGoogleReadGrant('clinic',(self.db.intent.calendar_id,),scopes,
                self.db.grant.expires_at,'fictitious-token-123456789012345',True,True,False,
                (CalendarScope(self.db.intent.calendar_id,'professional','unit'),))
            with patch('nexus_adaptacao.google_clinic_reader.fetch_google_busy_snapshot',return_value='snapshot') as read:
                args=dict(grant=grant,scope=grant.calendar_scopes[0],period_start=self.db.intent.start,
                    period_end=self.db.intent.end,now=self.db.now)
                self.assertEqual('snapshot',read_scoped_google_busy(clinic_id='clinic',**args))
                with self.assertRaises(PermissionError):read_scoped_google_busy(clinic_id='other',**args)
                read.assert_called_once();self.assertEqual(scopes,grant.granted_scopes)
            for bad in (calendar_scope_profile(write=True),scopes+('email',),scopes+scopes):
                with self.assertRaises(PermissionError):replace(grant,granted_scopes=bad)

    def test_profiles_are_exact_not_scope_subset_checks(self):
        read=calendar_scope_profile();write=calendar_scope_profile(write=True)
        for scopes in ((),('openid',),read+write,write+('email',),write+write,list(write)):
            self.assertFalse(is_calendar_scope_profile(scopes,write=True))
            self.assertFalse(is_calendar_scope_profile(scopes))

    def test_enabled_factory_preserves_authenticated_vault_profiles(self):
        # Existing AES test sentinel raises if used; custody reader boundaries
        # below are fixtures, not successful crypto/ACL verification.
        import test_button_record_chain
        import importlib
        import pilot_entry
        scope=dict(sponsor_operator_id='operator',clinic_id='clinic',calendar_id=self.db.intent.calendar_id,
            google_account='account',service_id='service',professional_id='professional',unit_id='unit',credential_ref='ref')
        read_pin=NS(purpose='calendar_read',valid_from=self.db.now-timedelta(minutes=1),valid_until=self.db.grant.expires_at)
        write_pin=NS(purpose='calendar_create',valid_until=self.db.grant.expires_at)
        delegations=Mock();delegations.read.side_effect=lambda **kw:read_pin if kw['purpose']=='calendar_read' else write_pin
        credentials=Mock();read_credentials=Mock();observed={};owner=Mock()
        @contextmanager
        def authority(*args):yield owner
        @contextmanager
        def connect():yield NS(cursor=lambda:NS(close=lambda:None))
        def build(**kw):
            observed.update(kw)
            self.f.runtime.provider.authority=authority
            self.f.runtime.read_grant_factory=kw['read_grant_factory']
            return self.f.runtime
        specs=[('meta_authenticated_ingress_pg','PostgresAuthenticatedMetaIngress',Mock()),
            ('google_service_delegation_pg','PostgresDatabaseServiceDelegationReader',delegations),
            ('google_service_approved_config_pg','GoogleServiceApprovedConfigReader',Mock()),
            ('google_service_write_credential','GoogleServiceWriteCredentialReader',credentials),
            ('google_write_policy_pg','PostgresWritePolicyRepository',Mock()),
            ('google_oauth_write_vault_pg','PostgresWriteCredentialVault',Mock()),
            ('google_service_read_credential','GoogleServiceReadCredentialReader',read_credentials),
            ('google_calendar_read_policy_pg','PostgresCalendarReadPolicyRepository',Mock()),
            ('google_oauth_pg_storage','PostgresOAuthStorage',Mock())]
        with ExitStack() as stack:
            for module,name,result in specs:
                stack.enter_context(patch.object(importlib.import_module('nexus_adaptacao.'+module),name,return_value=result))
            stack.enter_context(patch('test_participant_create_pg.TestParticipantCreateProducer',return_value=Mock()))
            stack.enter_context(patch.object(pilot_entry,'build_family_runtime',side_effect=build))
            factory=build_runtime_factory(connect=connect,cipher=object(),index_key=b'x'*32,clock=lambda:self.db.now,
                app_secret=b'y'*32,clinic_phone_ids={'clinic':'12345'},routing_revision='v1',read_scope=scope,write_scope=scope,
                pins=dict(expected_source_ref='source',expected_revision=1,expected_config_digest='a'*64),
                ingest_options={'clinic_id':'clinic'},max_age_seconds=120,enabled=True)
            runtime=factory()
            from nexus_adaptacao.google_service_read_credential import ServiceReadCredentialSnapshot
            from nexus_adaptacao.google_operator_calendar_reader import CurrentCalendarReadPolicy
            policy=CurrentCalendarReadPolicy('operator','clinic','account',
                CalendarScope(self.db.intent.calendar_id,'professional','unit'),'UTC','v1',
                self.db.grant.expires_at,True,True,False,False)
            read_credentials.read.return_value=ServiceReadCredentialSnapshot(read_pin,policy,
                self.db.grant.token,self.db.grant.expires_at,'ref',calendar_scope_profile(identity_profile_enabled=True))
            with patch.object(runtime.provider,'refresh',return_value='persisted-snapshot') as refresh:
                self.assertEqual('persisted-snapshot',runtime.refresh(start=self.db.intent.start,end=self.db.intent.end))
                full_grant=refresh.call_args.args[1]
                self.assertEqual(calendar_scope_profile(identity_profile_enabled=True),full_grant.granted_scopes)
                self.assertEqual(policy.scope,full_grant.calendar_scopes[0])
                read_credentials.read.assert_called_once_with(**scope)
            for oidc in (False,True):
                scopes=calendar_scope_profile(write=True,identity_profile_enabled=oidc)
                credentials.read.return_value=NS(delegation=write_pin,granted_scopes=scopes,
                    expires_at=self.db.grant.expires_at,policy=NS(valid_until=self.db.grant.expires_at),access_token=self.db.grant.token)
                grant=observed['grant_for_binding'](self.db.binding)
                self.assertEqual(scopes,grant.scopes)
                owner.proof.assert_called_with(ANY,self.db.binding,'check')
            credentials.read.return_value.granted_scopes=calendar_scope_profile(write=True)+('email',)
            with self.assertRaises(PermissionError):observed['grant_for_binding'](self.db.binding)
            credentials.read.assert_called_with(**scope)
            self.assertEqual(2,delegations.read.call_count)

    def test_read_custody_rejects_write_mismatch_revocation_and_expiry(self):
        import test_button_record_chain
        from family_host import _read_grant
        from nexus_adaptacao.google_service_read_credential import ServiceReadCredentialSnapshot
        from nexus_adaptacao.google_operator_calendar_reader import CurrentCalendarReadPolicy
        scope=dict(sponsor_operator_id='operator',clinic_id='clinic',calendar_id=self.db.intent.calendar_id,
            google_account='account',service_id='service',professional_id='professional',unit_id='unit',credential_ref='ref')
        pin=NS(purpose='calendar_read',valid_from=self.db.now-timedelta(minutes=1),valid_until=self.db.grant.expires_at)
        policy=CurrentCalendarReadPolicy('operator','clinic','account',
            CalendarScope(self.db.intent.calendar_id,'professional','unit'),'UTC','v1',self.db.grant.expires_at,True,True,False,False)
        snapshot=ServiceReadCredentialSnapshot(pin,policy,self.db.grant.token,self.db.grant.expires_at,
            'ref',calendar_scope_profile(identity_profile_enabled=True))
        reader=Mock(return_value=None);reader.read.return_value=snapshot
        self.assertEqual(snapshot.granted_scopes,_read_grant(reader,scope,pin,lambda:self.db.now).granted_scopes)
        for bad in (replace(snapshot,granted_scopes=calendar_scope_profile(write=True,identity_profile_enabled=True)),
                    replace(snapshot,policy=replace(policy,scope=CalendarScope('other','professional','unit'))),
                    replace(snapshot,policy=replace(policy,revoked=True)),
                    replace(snapshot,expires_at=self.db.now),replace(snapshot,read_envelope_ref='other'),
                    replace(snapshot,delegation=NS(purpose='calendar_create'))):
            reader.read.return_value=bad
            with self.assertRaises(PermissionError):_read_grant(reader,scope,pin,lambda:self.db.now)


if __name__=='__main__':unittest.main()
