"""Two-hour preflight concrete durable custody; synthetic policy/binding fixtures."""
import unittest
from dataclasses import replace
from datetime import timedelta
import test_twohour_integration as original
from test_pilot_refresh_fence import Database
from nexus_adaptacao.pilot_refresh_fence_pg import PostgresPilotRefreshFence
from nexus_adaptacao.google_oauth_pg_storage import _binding
from nexus_adaptacao.google_oauth_backend_http import VerifiedAccountBinding

class Tests(unittest.TestCase):
    check=original.CoverageTests.check
    def setUp(self):
        original.CoverageTests.setUp(self)
        self.db=Database();self.db.now=self.now;self.builder._index=b'i'*32
        group=_binding(VerifiedAccountBinding('clinic','calendar','subject'),self.builder._index)
        self.db.db.execute('UPDATE nexus_pilot_refresh_v1.fences SET group_id=?,run_id=?,authority_until=?,refresh_ready_until=?',(group,self.window['run_id'],self.end,self.now+timedelta(seconds=30)))
        self.db.db.execute('UPDATE nexus_family_pilot_window SET active_run_id=?,opens_at=?,closes_at=?',(self.window['run_id'],self.opens,self.end));self.db.db.commit()
        args=dict(group_id=group,clinic_id='clinic',run_id=self.window['run_id'],enabled=True)
        self.gate=PostgresPilotRefreshFence(connect=lambda:self.db.connect('runtime'),principal='runtime',**args)
        self.private=PostgresPilotRefreshFence(connect=lambda:self.db.connect('private'),principal='private',mode='maintenance',**args)
        self.private.attest_ready('a'*64,lambda c:True)
        self.builder._admission=self.gate
        self.write_policy.valid_until=self.end+timedelta(seconds=61)
        self.read=replace(self.read,valid_until=self.end+timedelta(seconds=61))
        self.credential=replace(self.credential,expires_at=self.now+timedelta(hours=1))
        self.write_token.expires_at=self.now+timedelta(hours=1)
    def test_one_hour_tokens_only_with_current_concrete_custody(self):
        with self.gate.operation(kind='request'):self.assertEqual(self.check(),self.end)
        with self.assertRaises(PermissionError):self.check()
        self.builder._admission=None
        with self.assertRaises(PermissionError):self.check()
    def test_tokens_require_strict_three_minute_margin(self):
        for seconds in (0,120,180):
            self.credential=replace(self.credential,expires_at=self.now+timedelta(seconds=seconds))
            with self.gate.operation(kind='request'),self.assertRaises(PermissionError):self.check()
    def test_no_authority_or_wrong_binding_or_short_policy(self):
        self.read=replace(self.read,valid_until=self.end-timedelta(seconds=1))
        with self.gate.operation(kind='request'),self.assertRaises(PermissionError):self.check()
        self.read=replace(self.read,valid_until=self.end);self.builder._index=b'x'*32
        with self.gate.operation(kind='request'),self.assertRaises(PermissionError):self.check()
    def test_private_authority_must_cover_whole_window(self):
        self.db.db.execute('UPDATE nexus_pilot_refresh_v1.fences SET authority_until=?',(self.end-timedelta(seconds=1),));self.db.db.commit()
        with self.gate.operation(kind='request'),self.assertRaises(PermissionError):self.check()
    def test_no_heartbeat_no_fallback_even_long_tokens(self):
        self.credential=replace(self.credential,expires_at=self.end+timedelta(seconds=121));self.write_token.expires_at=self.credential.expires_at
        self.db.now+=timedelta(seconds=31)
        with self.assertRaises(PermissionError):
            with self.gate.operation(kind='request'):self.check()

    def test_private_maintenance_policy_margin_is_stricter_than_base(self):
        for seconds in (30,60):
            self.write_policy.valid_until=self.end+timedelta(seconds=seconds)
            with self.gate.operation(kind='request'),self.assertRaises(PermissionError):self.check()
        self.write_policy.valid_until=self.end+timedelta(seconds=61)
        with self.gate.operation(kind='request'):self.assertEqual(self.check(),self.end)

    def test_private_read_renewal_policy_margin(self):
        for seconds in (0,60):
            self.read=replace(self.read,valid_until=self.end+timedelta(seconds=seconds))
            with self.gate.operation(kind='request'),self.assertRaises(PermissionError):self.check()
        self.read=replace(self.read,valid_until=self.end+timedelta(seconds=61))
        with self.gate.operation(kind='request'):self.assertEqual(self.check(),self.end)
