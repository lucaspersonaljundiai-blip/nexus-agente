"""Synthetic contract tests only. No DB, Google SDK, approval or live evidence."""
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
from maintenance import Policy, Credential, maintain, cas_statement, COLUMNS


class FakePorts:
    def __init__(self):
        self.time = datetime(2026, 10, 29, 18, tzinfo=timezone.utc)
        self.policy = Policy(b'b'*32, 10, self.time+timedelta(hours=3),
                             True, True, True, False, False, True,
                             'synthetic', b'n'*12, b'ciphertext-fixture')
        self.credentials = {
            k: Credential(('fixture-account', 'fixture-client', k, 'exact-scope', 'fixed-ref'),
                          self.time-timedelta(minutes=3), True)
            for k in ('read', 'write')}
        self.log = []
        self.fault = None
        self.paused = False
        self.held = False
        self.after_renew = None
        self.unknown_kind = None
        self.cas_count = 0
    def now(self):return self.time
    def pause_and_drain(self):
        self.log.append('pause')
        if self.held:raise RuntimeError('existing owner must reconcile')
        self.held = True
        self.paused = True
        if self.fault == 'drain':raise RuntimeError('in flight')
        return self
    def assert_quiescent(self, fence):
        if fence is not self or not self.paused or self.fault == 'fence':
            raise RuntimeError('not fenced')
    def inspect_policy(self, fence):return self.policy
    def inspect_credentials(self, fence):return dict(self.credentials)
    def cas_create(self, fence, expected, enable):
        self.assert_quiescent(fence)
        self.log.append('enable' if enable else 'disable')
        self.cas_count += 1
        if self.policy != expected or self.fault == ('restore_cas' if enable else 'disable_cas'):
            raise RuntimeError('CAS zero rows')
        sql, args = cas_statement(expected, enable=enable)
        assert len(args) == len(COLUMNS)+2
        self.policy = replace(expected, create_authorized=enable, revision=expected.revision+1)
        if self.fault == ('restore_ack' if enable else 'disable_ack'):
            raise RuntimeError('commit acknowledgement lost')
        return self.policy
    def renew_once(self, fence, kind):
        self.assert_quiescent(fence)
        assert self.policy.create_authorized is False
        self.log.append('renew_' + kind)
        if self.unknown_kind == kind:
            self.credentials[kind] = replace(self.credentials[kind], lock_absent=False)
            return 'PROVIDER_OUTCOME_UNCERTAIN_LOCK_RETAINED_DO_NOT_RETRY'
        self.credentials[kind] = replace(self.credentials[kind], expires_at=self.time+timedelta(hours=1))
        if self.after_renew:self.after_renew(self, kind)
        return 'COMMITTED_EXACT_' + kind.upper() + '_RENEWAL'


class Tests(unittest.TestCase):
    def setUp(self):
        # Any accidental socket I/O is a hard test error, not a skip.
        p = patch('socket.socket', side_effect=AssertionError('network forbidden'))
        p.start();self.addCleanup(p.stop)
    def test_success_restores_create_only_and_stays_paused(self):
        p=FakePorts();original=p.policy
        result=maintain(p)
        self.assertEqual(result.status,'RENEWED_CREATE_RESTORED_PAUSED')
        self.assertEqual(p.log,['pause','disable','renew_read','renew_write','enable'])
        self.assertEqual(p.policy,replace(original,revision=12))
        self.assertTrue(p.paused and p.held)
    def test_pause_or_drain_failure_never_changes_policy(self):
        for fault in ('drain','fence'):
            p=FakePorts();p.fault=fault
            self.assertEqual(maintain(p).status,'RECONCILIATION_REQUIRED_NO_RETRY')
            self.assertEqual(p.log,['pause'])
    def test_existing_maintenance_not_replayed(self):
        p=FakePorts();maintain(p);before=p.log[:]
        self.assertEqual(maintain(p).stage,'pause_and_drain')
        self.assertEqual(p.log,before+['pause'])
    def test_authority_denials_no_cas(self):
        for key,value in [('refresh_authorized',False),('paused',True),('revoked',True),
                          ('clinic_write_consented',False),('write_enrollment_authorized',False),
                          ('create_authorized',False)]:
            p=FakePorts();p.policy=replace(p.policy,**{key:value})
            self.assertEqual(maintain(p).stage,'precheck')
            self.assertEqual(p.log,['pause'])
    def test_policy_deadline_no_cas(self):
        p=FakePorts();p.policy=replace(p.policy,valid_until=p.time+timedelta(seconds=60))
        self.assertEqual(maintain(p).stage,'precheck');self.assertEqual(p.cas_count,0)
    def test_valid_credentials_no_refresh(self):
        p=FakePorts();p.credentials={k:replace(c,expires_at=p.time+timedelta(hours=1)) for k,c in p.credentials.items()}
        self.assertEqual(maintain(p).status,'NO_RENEWAL_NEEDED_PAUSED')
        self.assertEqual(p.log,['pause'])
    def test_margin_does_not_weaken_expired_only_rule(self):
        p=FakePorts();p.credentials['write']=replace(p.credentials['write'],expires_at=p.time+timedelta(seconds=90))
        self.assertEqual(maintain(p).status,'WAIT_EXPIRY_OR_REVIEWED_EARLY_REFRESH')
        self.assertEqual(p.log,['pause'])
    def test_read_margin_already_authorized_by_existing_read_tool(self):
        p=FakePorts();p.credentials['read']=replace(p.credentials['read'],expires_at=p.time+timedelta(seconds=90))
        self.assertEqual(maintain(p).status,'RENEWED_CREATE_RESTORED_PAUSED')
        self.assertIn('renew_read',p.log)
    def test_existing_credential_lock_stops_before_cas(self):
        p=FakePorts();p.credentials['read']=replace(p.credentials['read'],lock_absent=False)
        self.assertEqual(maintain(p).stage,'precheck');self.assertEqual(p.cas_count,0)
    def test_disable_cas_conflict_or_lost_ack_never_calls_provider(self):
        for fault in ('disable_cas','disable_ack'):
            p=FakePorts();p.fault=fault
            self.assertEqual(maintain(p).stage,'disable_create_cas')
            self.assertEqual(p.log,['pause','disable'])
    def test_unknown_read_stops_write_and_restore(self):
        p=FakePorts();p.unknown_kind='read'
        self.assertEqual(maintain(p).stage,'renew_read')
        self.assertEqual(p.log,['pause','disable','renew_read'])
        self.assertFalse(p.policy.create_authorized);self.assertFalse(p.credentials['read'].lock_absent)
    def test_unknown_write_preserves_pause_disabled_policy_and_lock(self):
        p=FakePorts();p.unknown_kind='write'
        self.assertEqual(maintain(p).stage,'renew_write')
        self.assertNotIn('enable',p.log);self.assertFalse(p.policy.create_authorized)
        self.assertFalse(p.credentials['write'].lock_absent);self.assertTrue(p.paused)
    def test_identity_scope_or_reference_change_prevents_restore(self):
        for kind in ('read','write'):
            p=FakePorts()
            def change(p,k):
                if k==kind:p.credentials[k]=replace(p.credentials[k],identity=('foreign',))
            p.after_renew=change
            self.assertEqual(maintain(p).stage,'renew_'+kind);self.assertNotIn('enable',p.log)
            if kind=='read':self.assertNotIn('renew_write',p.log)
    def test_policy_drift_never_overwritten(self):
        p=FakePorts()
        p.after_renew=lambda p,k:setattr(p,'policy',replace(p.policy,revoked=True,revision=99))
        self.assertEqual(maintain(p).status,'RECONCILIATION_REQUIRED_NO_RETRY')
        self.assertNotIn('renew_write',p.log);self.assertNotIn('enable',p.log)
        self.assertTrue(p.policy.revoked);self.assertEqual(p.policy.revision,99)
    def test_partial_commit_or_stale_expiry_prevents_restore(self):
        for field,value in [('lock_absent',False),('expires_at',datetime(2026,10,29,17,tzinfo=timezone.utc))]:
            p=FakePorts();p.after_renew=lambda p,k:p.credentials.update({k:replace(p.credentials[k],**{field:value})})
            self.assertEqual(maintain(p).stage,'renew_read');self.assertNotIn('enable',p.log)
    def test_restore_cas_conflict_or_unknown_commit_never_resumes(self):
        for fault in ('restore_cas','restore_ack'):
            p=FakePorts();p.fault=fault
            result=maintain(p)
            self.assertEqual(result.stage,'restore_create_cas')
            self.assertTrue(result.supervisor_must_remain_paused and p.paused and p.held)
            self.assertEqual(p.cas_count,2)
    def test_sql_compares_full_row_and_only_changes_create_revision(self):
        p=FakePorts();sql,args=cas_statement(p.policy,enable=False)
        self.assertEqual(sql.split(' WHERE')[0],
            'UPDATE nexus_google_write_policy_v1.policies SET create_authorized=%s')
        for column in COLUMNS:self.assertIn(column+'=%s',sql.split('WHERE')[1])
        self.assertEqual(args,(False,p.policy.binding_hash,*p.policy.values()))
        self.assertNotIn('DELETE',sql);self.assertNotIn('GRANT',sql)
        with self.assertRaises(ValueError):cas_statement(p.policy,enable=True)


if __name__=='__main__':unittest.main()
