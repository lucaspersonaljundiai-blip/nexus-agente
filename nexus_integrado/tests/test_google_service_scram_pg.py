"""Offline driver-contract tests; no network, credentials or real auth exchange."""
from pathlib import Path
import unittest
from unittest.mock import Mock, patch
import psycopg
from nexus_adaptacao import google_service_scram_pg as s
from nexus_adaptacao import google_service_delegation_pg as d

DSN='postgresql://fixture@invalid.example/fixture?require_auth=none'

def connection(role='fixture'):
    pg=Mock();pg._encoding='utf-8';pg.status=psycopg.pq.ConnStatus.OK;pg.user=role.encode()
    pg.finish.side_effect=lambda:setattr(pg,'status',psycopg.pq.ConnStatus.BAD)
    return s._ScramConnection(pg)

def row(method='md5',role='fixture'):
    return [role,role,method+':'+role,42,'fixture_db',1234,role,True,*([False]*13)]

class Tests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(patch.stopall)
        patch('socket.socket',side_effect=AssertionError('NO NETWORK')).start()
    def registered(self,role='fixture'):
        c=connection(role);self.addCleanup(c.close)
        with patch.object(s._ScramConnection,'connect',return_value=c) as driver:
            got=s.connect_service(DSN,require_auth='none')
            self.assertIs(got,c)
            self.assertEqual(driver.call_args.kwargs['require_auth'],'scram-sha-256')
        return c
    def principal(self,cur,r):
        with patch.object(psycopg.Cursor,'execute'),patch.object(psycopg.Cursor,'fetchone',return_value=r):
            return d._principal(cur)
    def test_md5_hba_with_current_enforced_scram(self):
        c=self.registered();cur=c.cursor()
        self.assertEqual(self.principal(cur,row())['role_name'],'fixture')
    def test_every_fresh_connection_enforces_scram_and_no_proof_reuse(self):
        one=self.registered();two=self.registered()
        self.assertIsNot(one,two);one.close()
        self.assertNotIn(one,s._live)
        self.assertEqual(s._expected_scram_role(two.cursor()),'fixture')
        bare=connection();self.addCleanup(bare.close)
        with self.assertRaises(ValueError):self.principal(bare.cursor(),row())
    def test_bare_md5_and_forged_cursor_attributes_rejected(self):
        cur=Mock();cur.fetchone.return_value=row();cur.scram_verified=True
        cur.connection=self.registered()
        with self.assertRaises(ValueError):d._principal(cur)
    def test_closed_connection_and_closed_cursor_rejected(self):
        c=self.registered();cur=c.cursor();cur.close()
        self.assertIsNone(s._expected_scram_role(cur))
        cur=c.cursor();c.close()
        self.assertIsNone(s._expected_scram_role(cur))
        self.assertNotIn(c,s._live)
    def test_other_methods_identity_switch_and_acl_rejected(self):
        c=self.registered();cur=c.cursor()
        variants=[row(m) for m in ('trust','password','peer','cert')]
        for index,value in ((0,'other'),(1,'other'),(2,'md5:other'),(6,'other'),(5,True)):
            r=row();r[index]=value;variants.append(r)
        variants.append(row(role='other'))
        for index in range(7,21):
            r=row();r[index]=False if index==7 else True;variants.append(r)
        for r in variants:
            with self.subTest(row=r),self.assertRaises(ValueError):self.principal(cur,r)
    def test_existing_strict_scram_cursor_contract_preserved(self):
        cur=Mock();cur.fetchone.return_value=row('scram-sha-256')
        self.assertEqual(d._principal(cur)['role_name'],'fixture')
    def test_client_unsupported_fails_before_connect(self):
        with patch.object(psycopg.pq,'version',return_value=150000),patch.object(s._ScramConnection,'connect') as driver:
            with self.assertRaises(PermissionError):s.connect_service(DSN)
            driver.assert_not_called()
    def test_negotiation_failures_never_retry_or_register(self):
        for method in ('md5','trust','password','incomplete-scram'):
            with self.subTest(method=method),patch.object(s._ScramConnection,'connect',side_effect=psycopg.OperationalError(method)) as driver:
                with self.assertRaisesRegex(PermissionError,'^SCRAM service connection unavailable$'):s.connect_service(DSN)
                self.assertEqual(driver.call_count,1)
                self.assertEqual(driver.call_args.kwargs['require_auth'],'scram-sha-256')
    def test_wrong_returned_user_closes_before_registration(self):
        c=connection('other')
        with patch.object(s._ScramConnection,'connect',return_value=c):
            with self.assertRaises(PermissionError):s.connect_service(DSN)
        self.assertTrue(c.closed);self.assertNotIn(c,s._live)
    def test_explicit_configured_user_required(self):
        with patch.object(s._ScramConnection,'connect') as driver:
            with self.assertRaises(PermissionError):s.connect_service('postgresql://invalid.example/fixture')
            driver.assert_not_called()

class WiringTests(unittest.TestCase):
    def test_production_four_connection_sites_use_shared_factory(self):
        import ast
        root=Path(__file__).resolve().parents[1]/'nexus_adaptacao'
        for filename,count in (('google_integration_runtime.py',1),('family_pilot_pg.py',1),('family_pilot_send_once.py',2)):
            tree=ast.parse((root/filename).read_text())
            calls=[n for n in ast.walk(tree) if isinstance(n,ast.Call)]
            self.assertEqual(sum(isinstance(n.func,ast.Name) and n.func.id=='connect_service' for n in calls),count)
            self.assertFalse(any(isinstance(n.func,ast.Attribute) and isinstance(n.func.value,ast.Name)
                and n.func.value.id=='psycopg' and n.func.attr=='connect' for n in calls))
    def test_actual_custody_factory_preserves_tls_and_timeouts(self):
        import base64
        from nexus_adaptacao.google_integration_runtime import build_storage_dependencies
        env={'NEXUS_GOOGLE_ENCRYPTION_KEY_B64':base64.b64encode(b'a'*32).decode(),
             'NEXUS_GOOGLE_INDEX_KEY_B64':base64.b64encode(b'b'*32).decode(),
             'NEXUS_META_POSTGRES_DSN':DSN}
        with patch.object(s,'connect_service',side_effect=PermissionError('denied')) as factory:
            dependencies=build_storage_dependencies(env)
            factory.assert_not_called()
            with self.assertRaises(PermissionError):dependencies.connect()
            self.assertEqual(factory.call_args.args,(DSN,))
            self.assertEqual(factory.call_args.kwargs,dict(sslmode='require',connect_timeout=5,
                options='-c statement_timeout=5000 -c lock_timeout=2000',autocommit=False))
    def test_ingress_auth_failure_prevents_transaction(self):
        from nexus_adaptacao import family_pilot_pg as pilot
        event={'sender':'5511999999999','kind':'status','provider_id':'fixture','status':'delivered'}
        with patch.object(pilot,'_parse',return_value=event),patch.object(s,'connect_service',side_effect=PermissionError('denied')) as factory:
            with self.assertRaises(PermissionError):pilot.ingest_pilot_message(b'{}',clinic_id='fixture',digest_key=b'x'*32,
                test_phone_number_id='1368227223044885',dsn=DSN)
            factory.assert_called_once()
    def test_sender_auth_failure_prevents_provider_attempt(self):
        from nexus_adaptacao import family_pilot_send_once as sender
        env={'NEXUS_META_FAMILY_PILOT_ENABLED':'1','NEXUS_META_FAMILY_PILOT_SEND_ENABLED':'1',
             'NEXUS_META_FAMILY_SEND_APPROVED':'1','NEXUS_FAMILY_SEND_ALLOWED_ROLE':'PAI',
             'NEXUS_META_TEST_PHONE_NUMBER_ID':'1368227223044885','NEXUS_META_EVENT_DIGEST_KEY':'x'*32,
             'NEXUS_META_ACCESS_TOKEN':'x'*32,'NEXUS_META_GRAPH_VERSION':'v23.0','NEXUS_META_POSTGRES_DSN':DSN}
        with patch.object(s,'connect_service',side_effect=PermissionError('denied')) as factory,patch.object(sender.urllib.request,'build_opener') as provider:
            with self.assertRaises(PermissionError):sender.send_prepared_reply_once(env,clinic_id='fixture',sender='5511999999999',event_digest='a'*64)
            factory.assert_called_once();provider.assert_not_called()

if __name__=='__main__':unittest.main(verbosity=2)
