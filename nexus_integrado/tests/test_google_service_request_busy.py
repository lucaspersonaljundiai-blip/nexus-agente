"""Actual custody/credential/Calendar pipeline with scripted DBAPI/fake pages."""
from dataclasses import replace
from datetime import timedelta
import json
import unittest
from unittest.mock import Mock, patch

from tests import test_google_service_request_policy as bridge_fixture
from nexus_adaptacao.google_oauth_pg_storage import PostgresOAuthStorage, _digest
from nexus_adaptacao.google_oauth_backend_http import VerifiedAccountBinding
from nexus_adaptacao.google_calendar_read_policy_pg import PostgresCalendarReadPolicyRepository
from nexus_adaptacao.google_service_read_credential import GoogleServiceReadCredentialReader, _READ
from nexus_adaptacao.google_service_calendar_reader import GoogleServiceCalendarReader
from nexus_adaptacao.google_service_request_busy import GoogleServiceRequestBusyReader
from nexus_adaptacao.google_readonly import CalendarReadOnlyError
from nexus_adaptacao import google_service_delegation_pg as delegation


class DB(bridge_fixture.DB):
    def __init__(self, clock, policy):
        super().__init__(clock, policy)
        self.read_policies, self.tokens = {}, {}
    def connect(self):
        self.connections += 1
        return Connection(self)


class Connection(bridge_fixture.Connection):
    def cursor(self): return Cursor(self)


class Cursor(bridge_fixture.Cursor):
    def execute(self, sql, params=()):
        db = self.connection.db
        if sql.startswith(('SELECT n.nspowner=', 'SELECT t.relowner=')):
            db.calls.append(sql)
            self.row = (False,False) if sql.startswith('SELECT n.') else (False,False,False)
        elif sql.startswith('SELECT revision,valid_until,read_authorized'):
            db.calls.append(sql)
            self.row = db.read_policies.get(params[0])
        elif sql.startswith('SELECT t.key_id,t.nonce,t.ciphertext'):
            db.calls.append(sql)
            self.row = db.tokens.get(params[0])
        else: super().execute(sql, params)


class BusyTests(unittest.TestCase):
    def setUp(self):
        self.f = bridge_fixture.BridgeTests()
        with patch.object(bridge_fixture, 'DB', DB): self.f.setUp()
        f, db = self.f, self.f.db
        self.db = db
        shared = dict(connect=f.connect,cipher=f.fixture.ingress._store._cipher,
                      index_key=b'i'*32,clock=f.clock)
        self.vault = PostgresOAuthStorage(**shared, identity_profile_enabled=True)
        policies = PostgresCalendarReadPolicyRepository(**shared)
        account = VerifiedAccountBinding('clinic','calendar@example.invalid','verified-subject')
        locator = self.vault._binding(account)
        token = dict(clinic_id=account.clinic_id,calendar_id=account.calendar_id,google_account=account.google_account,
            access_token='synthetic-access-'*4,refresh_token='synthetic-refresh-'*4,
            expires_at=(f.now+timedelta(hours=1)).isoformat(),granted_scopes=[_READ,'openid'])
        envelope = f.fixture.ingress._store._cipher.seal('tokens',locator,json.dumps(token).encode())
        db.tokens[locator] = envelope
        reference = _digest(b'i'*32,'calendar-read-envelope-reference-v1',
            [locator.hex(),envelope[0],envelope[1].hex(),envelope[2].hex()]).hex()
        f.scope['credential_ref'] = reference
        f.binding['credential_ref'] = reference
        f.locator = f.delegation._store._index(delegation._PURPOSE,f.binding)
        db.grants.clear()
        db.grants[f.locator] = (1,f.now-timedelta(minutes=1),f.now+timedelta(hours=1),True,False,
            *f.delegation._store._seal(delegation._PURPOSE,f.locator,f.binding|{'grant_ref':'grant'}))
        f.routing[('clinic','service')] = replace(f.routing[('clinic','service')],credential_ref=reference)
        policy_data = dict(operator_id='sponsor',clinic_id='clinic',calendar_id=account.calendar_id,
            google_account=account.google_account,professional_id='professional',unit_id='unit',calendar_timezone='UTC')
        policy_loc = _digest(b'i'*32,'calendar-read-policy-binding',
                            ['sponsor','clinic',account.calendar_id,account.google_account])
        db.read_policies[policy_loc] = (1,f.now+timedelta(minutes=30),True,True,False,False,
            *f.fixture.ingress._store._cipher.seal('calendar-read-policy',policy_loc,json.dumps(policy_data).encode()),f.now)
        self.credentials = GoogleServiceReadCredentialReader(delegations=f.delegation,
            policies=policies,vault=self.vault,clock=f.clock,enabled=True)
        self.pages = Mock(return_value={'items':[]})
        self.calendar = GoogleServiceCalendarReader(credentials=self.credentials,page_loader=self.pages,clock=f.clock,enabled=True)
        self.bridge = f.bridge()
        self.reader = GoogleServiceRequestBusyReader(requests=self.bridge,calendar=self.calendar,enabled=True)
        self.start, self.end = f.now, f.now+timedelta(days=1)
    def read(self):
        return self.reader.read(*self.f.signed(),period_start=self.start,period_end=self.end)

    def test_multipage_request_bound_busy_no_offers_and_no_revalidation_writes(self):
        first_page_index = []
        def page(url, headers):
            if not first_page_index:
                first_page_index.append(len(self.db.calls))
                return {'items':[],'nextPageToken':'second'}
            return {'items':[{'id':'synthetic-event','summary':'omit synthetic detail',
                'start':{'dateTime':'2026-10-24T13:00:00Z'},'end':{'dateTime':'2026-10-24T14:00:00Z'}}]}
        self.pages.side_effect = page
        result = self.read()
        self.assertEqual(result.request.request_ref,self.f.request.request_ref)
        self.assertEqual(len(result.busy.blockers),1)
        self.assertFalse(result.availability_established)
        self.assertFalse(result.booking_performed)
        self.assertFalse(hasattr(result,'options'))
        self.assertFalse(hasattr(result,'access_token'))
        self.assertNotIn('omit synthetic detail',repr(result))
        self.assertEqual(self.pages.call_count,2)
        self.assertIs(self.calendar._page,self.pages)
        self.assertTrue(all(sql.startswith(('SELECT','SHOW')) for sql in self.db.calls[first_page_index[0]:]))

    def test_empty_busy_is_not_available_slots(self):
        result = self.read()
        self.assertEqual(result.busy.blockers,())
        self.assertFalse(result.availability_established)
        self.assertFalse(result.request.clinical_eligibility_established)

    def test_midpage_selection_or_config_change_discards_all_without_next_page(self):
        def selection_change(url, headers):
            self.f.selections.select(*self.f.signed(message_id='wamid.synthetic-new-selection'))
            return {'items':[],'nextPageToken':'second'}
        self.pages.side_effect = selection_change
        with self.assertRaises(CalendarReadOnlyError): self.read()
        self.assertEqual(self.pages.call_count,1)
        self.setUp()
        def revoke(url, headers):
            row = list(self.db.policy)
            row[1:3] = [self.f.now,'revoked']
            self.db.policy = tuple(row)
            return {'items':[],'nextPageToken':'second'}
        self.pages.side_effect = revoke
        with self.assertRaises(CalendarReadOnlyError): self.read()
        self.assertEqual(self.pages.call_count,1)

    def test_nested_disable_during_page_discards_all(self):
        def disable(url, headers):
            self.f.requests._enabled = False
            return {'items':[],'nextPageToken':'second'}
        self.pages.side_effect = disable
        with self.assertRaises(CalendarReadOnlyError): self.read()
        self.assertEqual(self.pages.call_count,1)

    def test_failed_second_page_no_retry_or_partial_result(self):
        self.pages.side_effect = [{'items':[],'nextPageToken':'second'},RuntimeError('synthetic error')]
        with self.assertRaisesRegex(CalendarReadOnlyError,'^Current request-bound busy evidence unavailable$'):
            self.read()
        self.assertEqual(self.pages.call_count,2)

    def test_default_off_invalid_interval_and_split_clock_before_any_capture(self):
        before = self.db.connections
        self.reader._enabled = False
        with self.assertRaises(CalendarReadOnlyError): self.read()
        self.reader._enabled = True
        self.end = self.start+timedelta(days=47)
        with self.assertRaises(CalendarReadOnlyError): self.read()
        self.assertEqual(self.db.connections,before)
        self.pages.assert_not_called()
        self.calendar._clock = lambda:self.f.now
        with self.assertRaises(ValueError): GoogleServiceRequestBusyReader(requests=self.bridge,calendar=self.calendar)


if __name__ == '__main__': unittest.main()
