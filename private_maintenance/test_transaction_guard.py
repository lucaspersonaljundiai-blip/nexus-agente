"""No network: driver-state denials and ports exercising real capture SQL flow."""
import json
import unittest
from contextlib import ExitStack
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch, Mock
import policy_adapter as pa
import private_ports as pp
import test_adapters as fixtures
from transaction_guard import require_transactional


class CaptureCursor(fixtures.Cursor):
    def execute(self,sql,args=()):
        c=self.conn;c.calls.append((sql,args))
        c.info.transaction_status=fixtures.TransactionStatus.INTRANS
        if sql=='SHOW transaction_isolation':self.rows=[('read committed',)]
        elif sql=='SELECT clock_timestamp()':self.rows=[(c.now,)]
        elif 'FROM nexus_google_write_oauth_v1.credentials c' in sql:self.rows=[c.write_row]
        elif 'FROM nexus_google_write_policy_v1.policies' in sql:self.rows=[c.policy.values()]
        elif 'FROM nexus_operator_pilot_scope_v1.scopes' in sql:self.rows=[c.scope_row]
        elif 'FROM nexus_approved_service_config_v1.heads' in sql:self.rows=[('fixture-config',)]
        elif 'FROM nexus_oauth_v1.tokens t' in sql:self.rows=[c.read_row]
        elif sql.startswith('UPDATE nexus_google_write_policy_v1.policies'):
            c.policy=replace(c.policy,revision=c.policy.revision+1,create_authorized=args[0])
            self.rows=[c.policy.values()]
        else:raise AssertionError(sql)


class CaptureConnection(fixtures.Connection):
    def cursor(self):return CaptureCursor(self)
    def rollback(self):
        super().rollback();self.info.transaction_status=fixtures.TransactionStatus.IDLE
    def commit(self):
        super().commit();self.info.transaction_status=fixtures.TransactionStatus.IDLE


class Tests(unittest.TestCase):
    def setUp(self):
        self.stack=ExitStack();self.addCleanup(self.stack.close)
        self.stack.enter_context(patch('socket.socket',side_effect=AssertionError('offline only')))

    def build(self):
        c=CaptureConnection(fixtures.fixture())
        payload=dict(operator_id=pa.spec.OPERATOR,clinic_id=pa.spec.CLINIC,
            calendar_id=pa.spec.CALENDAR,google_account='123',**pa.spec.FIXED)
        cipher=fixtures.EnvelopeCipher(fixtures.Keys())
        deps=SimpleNamespace(index_key=b'i'*32,cipher=cipher)
        fields={k:payload[k] for k in pa.common.POLICY_KEYS}
        scope_fields=dict(fields,service_id=pa.SERVICE)
        scope=dict(scope_fields,source_ref=pa.PIN[0],config_revision=pa.PIN[1],
                   config_digest=pa.PIN[2],max_age_seconds=60)
        store=SimpleNamespace(_index=lambda *a:b's'*32,_open=lambda *a:scope)
        reference=b'r'*32
        secret=dict(oauth_client_id='fixture',granted_scopes=['fixture-write'],enrollment_reference='original')
        vault=SimpleNamespace(_binding_fields=lambda x:b'w'*32,
            _decode_fields=lambda *a:(secret,reference,c.now.replace(hour=19)))
        c.write_row=(reference,b'e'*32,'fixture',b'n'*12,b'cipher')
        c.policy=replace(c.before.policy,valid_until=pa.spec.EXPIRES)
        c.scope_row=(1,pa.spec.EXPIRES,True,False,'fixture',b'n'*12,b'cipher')
        rh=pa._binding(pa.VerifiedAccountBinding(payload['clinic_id'],payload['calendar_id'],'123'),deps.index_key)
        read=dict(clinic_id=payload['clinic_id'],calendar_id=payload['calendar_id'],google_account='123',
            access_token='a'*40,refresh_token='r'*40,expires_at='2026-10-29T19:00:00+00:00',
            granted_scopes=[fixtures.READ,'openid'])
        c.read_row=cipher.seal('tokens',rh,json.dumps(read).encode())
        a=pa.PolicyAdapter(deps=deps,store=store,vault=vault,payload=payload,user='owner',
            client_id='fixture',guard=fixtures.Guard())
        for obj,name in [(pa.common,'custody'),(pa.read_renewal,'custody'),(pa.spec,'custody')]:
            self.stack.enter_context(patch.object(obj,name,return_value=('acl',)))
        self.stack.enter_context(patch.object(a,'_scope_custody',return_value=('scope-acl',)))
        self.stack.enter_context(patch.object(pa.common,'principal'))
        self.stack.enter_context(patch.object(pa.common,'policy',side_effect=lambda *a:replace(
            c.before.decoded_policy,revision=c.policy.revision,create_authorized=c.policy.create_authorized)))
        self.stack.enter_context(patch.object(pa.read_renewal,'authorize',return_value=c.now))
        self.stack.enter_context(patch.object(pa,'_decode_approved_row',return_value=SimpleNamespace(
            source_ref=pa.PIN[0],approver_subject='123',approver_ref=pa.spec.OPERATOR)))
        return c,a

    def ports(self,c,a):
        return pp.PrivateMaintenancePorts(adapter=a,connection=c,fence='synthetic-only',
            env={'NEXUS_GOOGLE_CLIENT_ID':'fixture'})

    def test_invalid_driver_properties_rejected_before_any_sql(self):
        for value in (True,0,1,None,'false',Mock()):
            c,a=self.build();c.autocommit=value
            for action in (lambda:self.ports(c,a),lambda:a.capture(c,'synthetic-only'),
                           lambda:a.cas(c,'synthetic-only',None,enable=False)):
                with self.assertRaises(PermissionError):action()
            self.assertEqual((c.calls,c.commits,c.rollbacks),([],0,0))

    def test_missing_raising_and_unexpected_state(self):
        class Raises:
            @property
            def autocommit(self):raise RuntimeError('private detail')
        for conn in (object(),Raises(),SimpleNamespace(autocommit=False,closed=False,
            info=SimpleNamespace(transaction_status=0))):
            with self.assertRaisesRegex(PermissionError,'no SQL attempted'):require_transactional(conn)
        c,a=self.build();c.info.transaction_status=fixtures.TransactionStatus.INTRANS
        for action in (lambda:self.ports(c,a),lambda:a.capture(c,'synthetic-only'),
                       lambda:a.cas(c,'synthetic-only',None,enable=False)):
            with self.assertRaises(PermissionError):action()
        self.assertEqual(c.calls,[]);self.assertEqual(c.rollbacks,0)

    def test_ports_real_capture_cas_readback_and_credentials(self):
        c,a=self.build();p=self.ports(c,a);f=p.pause_and_drain()
        before=p.inspect_policy(f);self.assertTrue(before.create_authorized)
        self.assertEqual(set(p.inspect_credentials(f)),{'read','write'})
        after=p.cas_create(f,before,False)
        self.assertFalse(after.create_authorized);self.assertEqual(c.commits,1)
        self.assertEqual(p.now(),c.now)
        self.assertGreater(sum('SHOW transaction_isolation' in s for s,_ in c.calls),3)

    def test_ports_recheck_changed_connection_before_sql_or_provider(self):
        c,a=self.build();p=self.ports(c,a);c.autocommit=True
        for action in (p.now,p._snapshot,lambda:p.inspect_policy(p.fence),
                       lambda:p.renew_once(p.fence,'read'),lambda:p.renew_once(p.fence,'write')):
            with self.assertRaises(PermissionError):action()
        self.assertEqual((c.calls,c.commits,c.rollbacks),([],0,0))

    def test_ports_renew_paths_use_real_capture_and_reject_enabled_create(self):
        c,a=self.build();p=self.ports(c,a)
        with patch.object(pa.read_renewal,'run') as read,patch.object(pp.write_renewal,'run') as write:
            for kind in ('read','write'):
                with self.assertRaisesRegex(PermissionError,'CREATE still enabled'):p.renew_once(p.fence,kind)
            read.assert_not_called();write.assert_not_called()
            c.policy=replace(c.policy,create_authorized=False,revision=3)
            read.return_value='READ_FIXTURE';write.return_value='WRITE_FIXTURE'
            self.assertEqual(p.renew_once(p.fence,'read'),'READ_FIXTURE')
            self.assertEqual(p.renew_once(p.fence,'write'),'WRITE_FIXTURE')
            self.assertEqual(read.call_count,1);self.assertEqual(write.call_count,1)


if __name__=='__main__':unittest.main()
