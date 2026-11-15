"""No network/real DB: readiness routing, quiet boundary and forbidden effects."""
import json,unittest
from datetime import datetime,timedelta,timezone
from types import SimpleNamespace
from unittest.mock import Mock,patch
from nexus_adaptacao import operator_local_readiness as r
from nexus_adaptacao.google_oauth_backend_http import OperatorContext


class Tests(unittest.TestCase):
    def setUp(self):
        self.env={r.ENABLE:'1','RENDER_SERVICE_ID':'srv-dbqgsqgn74is73c5hn40',
            'NEXUS_GOOGLE_ORIGIN':'https://nexus-agenda-login-teste.onrender.com',
            'NEXUS_OPERATOR_PILOT_RUN_ID':'fixture-readiness-run'}
        self.request={'REQUEST_METHOD':'GET','wsgi.url_scheme':'https','HTTP_HOST':'nexus-agenda-login-teste.onrender.com','QUERY_STRING':''}
        self.context=OperatorContext('s'*43,'operator','nexus-piloto','calendar','subject','c'*43,datetime.now(timezone.utc)+timedelta(hours=2))
        self.cur=Mock();self.cur.fetchone.return_value=(True,True,True,True)
        self.con=Mock();self.con.autocommit=False;self.con.__enter__=Mock(return_value=self.con);self.con.__exit__=Mock(return_value=False)
        self.con.execute.return_value.fetchone.return_value=(True,);self.con.cursor.return_value=self.cur
        self.original=SimpleNamespace(resolve_operator=Mock(return_value=self.context),
            vault=SimpleNamespace(_connect=Mock(return_value=self.con),_index_key=b'i'*32,_cipher=object()),clock=lambda:datetime.now(timezone.utc))
        self.runtime=SimpleNamespace(backend=Mock(return_value=self.original))
        self.candidate=SimpleNamespace(check_ready=Mock())
        self.host=SimpleNamespace(_worker=SimpleNamespace(_composition=SimpleNamespace(_adapter=SimpleNamespace(_candidate=self.candidate))),stop=Mock(),start=Mock())
        self.builder=Mock(return_value=self.host)
        for name,value in (
            ('nexus_adaptacao.google_operator_login_pg.PostgresOperatorLoginStore',Mock()),
            ('nexus_adaptacao.google_host_read_reader.build_host_reader',Mock()),
            ('nexus_adaptacao.google_write_policy_pg.PostgresWritePolicyRepository',Mock()),
            ('nexus_adaptacao.google_oauth_write_vault_pg.PostgresWriteCredentialVault',Mock()),
            ('nexus_adaptacao.operator_pilot_scope_pg.ScopedOperatorHostBuilder',Mock(return_value=self.builder)),
            ('nexus_adaptacao.operator_supervisor_control.OperatorSupervisorControl._clear_references',Mock())):
            p=patch(name,value);p.start();self.addCleanup(p.stop)

    def call(self,**changes):
        out={};body=b''.join(r.application(self.request|changes,lambda status,headers:out.update(status=status),runtime=self.runtime,env=self.env));return out['status'],body.decode()

    def test_default_off_no_backend(self):
        self.env.pop(r.ENABLE);self.assertEqual(self.call()[0],'404 Not Found');self.runtime.backend.assert_not_called()

    def test_wrong_host_and_mutation_method_never_inspect(self):
        self.assertEqual(self.call(HTTP_HOST='foreign.invalid')[0],'403 Forbidden')
        self.assertEqual(self.call(REQUEST_METHOD='POST')[0],'405 Method Not Allowed')
        self.runtime.backend.assert_not_called()

    def test_current_operator_required_before_database(self):
        self.original.resolve_operator.return_value=None
        self.assertEqual(self.call()[0],'403 Forbidden');self.original.vault._connect.assert_not_called()

    def test_active_or_uncertain_custody_refused_before_host(self):
        self.cur.fetchone.return_value=(True,False,True,True)
        status,body=self.call();self.assertEqual(status,'503 Service Unavailable')
        self.assertEqual(json.loads(body)['stage'],'quiet_expired_window');self.builder.assert_not_called()

    def test_local_checks_cannot_start_send_or_refresh(self):
        status,body=self.call();self.assertEqual(status,'200 OK');self.assertIn('Prontidão local validada',body)
        self.assertEqual([x.kwargs for x in self.candidate.check_ready.call_args_list],[{'operation':op,'require_execution':False} for op in ('create','cancel','reschedule')])
        self.host.start.assert_not_called();self.host.stop.assert_called_once_with(timeout=0)
        self.con.execute.assert_any_call('SET TRANSACTION READ ONLY')

    def test_diagnostic_transport_is_forbidden_and_error_redacted(self):
        def fail(**kwargs):raise RuntimeError('synthetic-secret-never-display')
        self.candidate.check_ready.side_effect=fail
        status,body=self.call();self.assertEqual(status,'503 Service Unavailable');self.assertNotIn('synthetic-secret',body)
        from nexus_adaptacao.operator_pilot_scope_pg import ScopedOperatorHostBuilder
        transport=ScopedOperatorHostBuilder.call_args.kwargs['transport_factory']
        with self.assertRaises(PermissionError):transport(object())
        self.host.start.assert_not_called()


class SharedReadOnlyCustody(unittest.TestCase):
    def test_real_resolver_policy_and_vault_share_connection_without_mutating_original(self):
        import test_operator_supervisor_wsgi as fixture
        from nexus_adaptacao.google_host_read_reader import build_host_reader
        f=fixture.Tests('runTest');f.setUp();self.addCleanup(f.doCleanups)
        f.call();original=f.app._control._runtime.backend(f.request)
        old_session_store=original.resolve_operator._load.__self__
        def read_only_connect():raise AssertionError('Composition must not connect')
        cloned=r.read_only_oauth(original,read_only_connect)
        reader=build_host_reader(oauth=cloned,page_loader=Mock(),enabled=True)
        for store in (reader._policy.__self__,reader._credential.__self__,reader._resolve._load.__self__):
            self.assertIs(store._connect,read_only_connect)
            self.assertIs(store._cipher,original.vault._cipher)
            self.assertEqual(store._index_key,original.vault._index_key)
        self.assertIs(original.resolve_operator._load.__self__,old_session_store)
        self.assertIsNot(old_session_store._connect,read_only_connect)
        f.connect.assert_not_called();f.page.assert_not_called();f.transport.assert_not_called()
