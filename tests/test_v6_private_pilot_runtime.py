import copy
from dataclasses import replace
from datetime import datetime,timezone,timedelta
import io
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from scripts.v6_private_pilot_config import SoloPilotConfig
from scripts.v6_private_google_capability import V6CurrentWriteAuthority,V6GoogleCalendarTransport
from scripts.v6_private_pilot_runtime import V6PrivateSoloRuntime
from scripts.v6_private_pilot_provision import verify_calendar_metadata,provision_once
from scripts.v6_private_solo_driver import drive,main
from scripts.v6_private_pilot_host import Tick
from nexus_integrado.nexus_adaptacao.google_integration_runtime import _KeyProvider
from nexus_integrado.nexus_adaptacao.google_oauth_pg_storage import EnvelopeCipher
from nexus_integrado.nexus_adaptacao.google_oauth_write_vault_pg import PostgresWriteCredentialVault,StoredWriteCredentialSnapshot
from nexus_integrado.nexus_adaptacao.google_write_policy_pg import PostgresWritePolicyRepository,CurrentWritePolicy
from nexus_integrado.nexus_adaptacao.google_oauth_write_exchange import WRITE_SCOPES
from nexus_integrado.nexus_adaptacao.calendar_write_candidate import HttpRequest


def config_data(now):
    return dict(run_id='nia-v6-solo-ci',offer_ref='solo-offer-ci',recipient='5511995814886',service_id='solo-test',slot_id='solo-slot-ci',
        start=(now+timedelta(hours=2)).isoformat(),end=(now+timedelta(hours=2,minutes=30)).isoformat(),
        opens_at=now.isoformat(),closes_at=(now+timedelta(minutes=20)).isoformat(),
        authority_until=(now+timedelta(minutes=21)).isoformat(),calendar_summary='NEXUS — Testes')


class ConfigTests(unittest.TestCase):
    def setUp(self):self.now=datetime.now(timezone.utc);self.data=config_data(self.now)
    def test_exact_finite_solo_slot_and_ingress_binding(self):
        c=SoloPilotConfig.parse(json.dumps(self.data),now=self.now)
        b=dict(professional_id='professional-ci',unit_id='unit-ci')
        self.assertTrue(c.eligible(b,now=self.now))
        self.assertEqual(c.slot(b).start,c.start)
        self.assertEqual(c.ingress_binding('clinic-ci')['sender'],c.recipient)
    def test_foreign_recipient_duplicate_key_extra_and_naive_time_denied(self):
        for update in ({'recipient':'5511888888888'},{'extra':True},{'start':'2026-11-17T12:00:00'},
                       {'calendar_summary':'Personal'},{'run_id':'nia-v5-ci'}):
            with self.assertRaises((ValueError,TypeError)):
                SoloPilotConfig.parse(json.dumps(self.data|update),now=self.now)
        raw=json.dumps(self.data)[:-1]+',"recipient":"5511995814886"}'
        with self.assertRaises(ValueError):SoloPilotConfig.parse(raw,now=self.now)
    def test_expired_oversized_window_and_changed_duration_denied(self):
        for update in ({'closes_at':(self.now+timedelta(hours=2)).isoformat()},
                       {'end':(self.now+timedelta(hours=3)).isoformat()},
                       {'authority_until':(self.now+timedelta(hours=1)).isoformat()}):
            with self.assertRaises(ValueError):SoloPilotConfig.parse(json.dumps(self.data|update),now=self.now)
        with self.assertRaises(ValueError):SoloPilotConfig.parse(json.dumps(self.data),now=self.now+timedelta(hours=1))
    def test_default_off_never_connects(self):
        with self.assertRaises(PermissionError):V6PrivateSoloRuntime({})
        self.assertEqual(provision_once({}),'V6_PILOT_PROVISION_DISABLED')
        with patch('builtins.print'):self.assertEqual(main({},['run']),2)


class CapabilityTests(unittest.TestCase):
    def setUp(self):
        self.now=datetime.now(timezone.utc);self.clock=lambda:self.now
        self.c=SoloPilotConfig.parse(json.dumps(config_data(self.now)),now=self.now)
        self.b=dict(operator_id='op-ci',clinic_id='clinic-ci',calendar_id='calendar-ci',google_account='account-ci',
                    professional_id='professional-ci',unit_id='unit-ci')
        self.allowed=True
        cipher=EnvelopeCipher(_KeyProvider(b'a'*32));connect=lambda:None
        kw=dict(index_key=b'b'*32,clock=self.clock,storage_profile='v6-isolated-v1')
        self.v=PostgresWriteCredentialVault(connect,cipher,**kw)
        self.p=PostgresWritePolicyRepository(connect,cipher,**kw)
        self.policy=CurrentWritePolicy(**self.b,policy_ref='policy-ci',consent_ref='consent-ci',credential_ref='ref-ci',revision=4,
            valid_until=self.now+timedelta(hours=3),write_enrollment_authorized=True,clinic_write_consented=True,
            create_authorized=True,paused=False,revoked=False)
        self.credential=StoredWriteCredentialSnapshot(self.b['operator_id'],self.b['clinic_id'],self.b['calendar_id'],self.b['google_account'],
            'ref-ci','t'*48,self.now+timedelta(hours=1),WRITE_SCOPES)
        self.p._load_binding=lambda *a,**kw:self.policy
        self.v._load_access_binding=lambda *a,**kw:self.credential
        self.a=V6CurrentWriteAuthority(binding=self.b,config=self.c,vault=self.v,policies=self.p,clock=self.clock,approved=lambda:self.allowed)
    def test_grant_is_current_bound_and_not_a_fake_operator_session(self):
        grant=self.a.grant()
        self.assertEqual(grant.calendar_id,self.b['calendar_id']);self.assertTrue(grant.enabled)
        self.allowed=False;self.assertFalse(self.a.current())
    def test_policy_revocation_rotation_scope_and_foreign_binding_deny(self):
        self.assertTrue(self.a.current())
        original=self.policy
        for update in ({'create_authorized':False},{'revoked':True},{'paused':True},{'refresh_authorized':True},
                       {'revision':5},{'cancel_authorized':True},{'reschedule_authorized':True}):
            self.policy=replace(original,**update);self.assertFalse(self.a.current())
        self.policy=original
        old=self.credential
        for update in ({'access_token':'foreign-token-'+'x'*32},{'calendar_id':'foreign-calendar'},
                       {'granted_scopes':('openid',)},{'credential_ref':'foreign-ref'}):
            self.credential=replace(old,**update);self.assertFalse(self.a.current())
    def test_clock_rollback_and_insufficient_expiry_margin_deny(self):
        self.assertTrue(self.a.current());self.now-=timedelta(seconds=1)
        self.assertFalse(self.a.current())
        self.now+=timedelta(seconds=1)
        self.credential=replace(self.credential,expires_at=self.c.authority_until+timedelta(seconds=30))
        self.assertFalse(self.a.current())
    def test_http_transport_rejects_foreign_url_methods_and_bearer_without_network(self):
        calls=[];transport=V6GoogleCalendarTransport(self.a,opener=lambda *a,**kw:calls.append(1))
        for req in (HttpRequest('DELETE','https://example.com',{}),HttpRequest('GET','https://example.com',{}),
                    HttpRequest('POST','https://www.googleapis.com/calendar/v3/calendars/foreign/events?sendUpdates=none',{})):
            self.assertEqual(transport(req).status,0)
        self.assertEqual(calls,[])
    def test_http_transport_current_get_and_revocation_after_response(self):
        def opener(req,timeout):
            self.assertEqual(req.method,'GET');self.assertEqual(timeout,8)
            class Response(io.BytesIO):status=200
            return Response(b'{"id":"test"}')
        t=V6GoogleCalendarTransport(self.a,opener=opener)
        req=HttpRequest('GET','https://www.googleapis.com/calendar/v3/calendars/calendar-ci/events/'+'a'*64,
                        {'Authorization':'Bearer '+self.credential.access_token})
        self.assertEqual(t(req).status,200)
        def revoke(req,timeout):
            response=opener(req,timeout);self.allowed=False;return response
        t.opener=revoke;self.assertEqual(t(req).status,0)
    def test_calendar_metadata_never_treats_empty_events_as_slot_authority(self):
        calls=[]
        def opener(req,timeout):
            calls.append(req)
            class Response(io.BytesIO):status=200
            return Response(json.dumps(dict(summary=self.c.calendar_summary,timeZone='America/Sao_Paulo',accessRole='owner')).encode())
        self.assertTrue(verify_calendar_metadata(self.b,self.c,self.credential,opener=opener))
        self.assertEqual(calls[0].method,'GET')
        self.assertIn('fields=summary%2CtimeZone%2CaccessRole',calls[0].full_url)
        def foreign(req,timeout):
            class Response(io.BytesIO):status=200
            return Response(b'{"summary":"Personal","timeZone":"UTC","accessRole":"reader"}')
        with self.assertRaises(PermissionError):verify_calendar_metadata(self.b,self.c,self.credential,opener=foreign)


class DriverTests(unittest.TestCase):
    def runtime(self,states,details=None):
        now=datetime.now(timezone.utc);counts=[];current=[0]
        c=SoloPilotConfig.parse(json.dumps(config_data(now)),now=now)
        snapshots=[SimpleNamespace(state=s) if s else None for s in states]
        def tick():
            state=snapshots[current[0]].state;counts.append(state)
            step={'OFFERED':Tick.SLOT_SEND_ATTEMPTED,'SELECTED':Tick.CONFIRM_PROMPT_ATTEMPTED,
                  'CONFIRMED':Tick.BOOKING_CONFIRMED_RECEIPT_ATTEMPTED}[state]
            return SimpleNamespace(step=step,detail=(details or {}).get(state,'ACCEPTED_BY_META'))
        r=SimpleNamespace(config=c,clock=lambda:now,start_once=lambda:'STARTED',issue_offer_once=lambda:'ISSUED',tick_once=tick,
            offers=SimpleNamespace(current=lambda ref:snapshots[current[0]]))
        def sleep(seconds):current[0]+=1
        return r,sleep,counts
    def test_repeated_phase_does_not_repeat_send_and_two_clicks_precede_booking(self):
        r,sleep,counts=self.runtime(['OFFERED','OFFERED','SELECTED','SELECTED','CONFIRMED'])
        self.assertEqual(drive(r,sleep=sleep,emit=lambda *a,**kw:None),'V6_BOOKING_AND_RECEIPT_COMMITTED_META_ACCEPTED')
        self.assertEqual(counts,['OFFERED','SELECTED','CONFIRMED'])
    def test_unknown_rejected_or_already_attempted_is_not_retried(self):
        for detail in ('UNKNOWN_NO_RETRY','REJECTED_NO_RETRY','ALREADY_ATTEMPTED'):
            r,sleep,counts=self.runtime(['OFFERED'],{'OFFERED':detail})
            self.assertEqual(drive(r,sleep=sleep,emit=lambda *a,**kw:None),'V6_PHASE_NOT_ACKNOWLEDGED_NO_RETRY')
            self.assertEqual(counts,['OFFERED'])
    def test_missing_second_click_or_invalid_phase_never_books(self):
        for states in (['CONFIRMED'],['OFFERED','CONFIRMED'],['OFFERED',None]):
            r,sleep,counts=self.runtime(states)
            self.assertNotEqual(drive(r,sleep=sleep,emit=lambda *a,**kw:None),'V6_BOOKING_AND_RECEIPT_COMMITTED_META_ACCEPTED')
            self.assertNotIn('CONFIRMED',counts)
    def test_start_replay_and_offer_replay_never_send(self):
        r,sleep,counts=self.runtime(['OFFERED']);r.start_once=lambda:'ALREADY_RUNNING'
        self.assertEqual(drive(r,sleep=sleep),'V6_START_DENIED_NO_RETRY');self.assertEqual(counts,[])
        r.start_once=lambda:'STARTED';r.issue_offer_once=lambda:'OFFER_REPLAY'
        self.assertEqual(drive(r,sleep=sleep),'V6_OFFER_DENIED_NO_SEND');self.assertEqual(counts,[])

    def test_media_once_after_first_click_and_accepted_text_unknown_does_not_replay(self):
        r,sleep,counts=self.runtime(['OFFERED','SELECTED','SELECTED','CONFIRMED'])
        media=[]
        def welcome():
            media.append(tuple(counts));return 'V6_WELCOME_UNCONFIRMED_TEXT_PRESERVED'
        r.welcome_once=welcome
        self.assertEqual(drive(r,sleep=sleep,emit=lambda *a,**kw:None),'V6_BOOKING_AND_RECEIPT_COMMITTED_META_ACCEPTED')
        self.assertEqual(media,[('OFFERED','SELECTED')])
        self.assertEqual(counts,['OFFERED','SELECTED','CONFIRMED'])

    def test_media_never_runs_after_rejected_confirmation_text(self):
        r,sleep,counts=self.runtime(['OFFERED','SELECTED'],{'SELECTED':'REJECTED_NO_RETRY'})
        media=[];r.welcome_once=lambda:media.append(1)
        self.assertEqual(drive(r,sleep=sleep,emit=lambda *a,**kw:None),'V6_PHASE_NOT_ACKNOWLEDGED_NO_RETRY')
        self.assertEqual(media,[])


if __name__=='__main__':unittest.main()
