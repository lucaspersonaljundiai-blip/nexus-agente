"""Actual runtime62 classes and installed SDKs; synthetic config, sockets forbidden.

Does not claim real PostgreSQL authentication. Verifies pure construction and
rejection before any SQL/HTTP when no existing operator cookie is supplied.
"""
import base64,json,os,socket,types,unittest
from pathlib import Path
from unittest.mock import patch
from host_observation import compose_existing_host_observer

class RealComposition(unittest.TestCase):
    def test_real_factory_is_pure_and_missing_session_denies_without_network(self):
        from nexus_adaptacao.operator_supervisor_wsgi import OperatorSupervisorApplication
        from nexus_adaptacao.google_operator_login_pg import PostgresOperatorLoginStore
        from nexus_adaptacao.google_oauth_operator_session import GoogleOAuthOperatorSessionResolver
        import nexus_adaptacao.operator_supervisor_wsgi as module
        env={'NEXUS_GOOGLE_ENROLLMENT_POSTGRES_DSN':'postgresql://nexus_pilot_runtime_v1:fixture@127.0.0.1:55449/nexus_test',
            'NEXUS_GOOGLE_ENCRYPTION_KEY_B64':base64.b64encode(b'a'*32).decode(),
            'NEXUS_GOOGLE_INDEX_KEY_B64':base64.b64encode(b'b'*32).decode(),
            'NEXUS_GOOGLE_ORIGIN':'https://fixture.invalid','RENDER_SERVICE_ID':'srv-fixture',
            'NEXUS_GOOGLE_BINDINGS_JSON':json.dumps([['operator','clinic','calendar','subject']]),
            'NEXUS_OPERATOR_SUPERVISOR_ENABLED':'0'}
        with patch.object(socket,'socket',side_effect=AssertionError('Network forbidden')):
            app=OperatorSupervisorApplication(env)
            wrapper=compose_existing_host_observer(application=app,env=env,source_root=Path(module.__file__).resolve().parents[2])
            self.assertIs(type(wrapper.resolve),GoogleOAuthOperatorSessionResolver)
            self.assertIs(type(wrapper.resolve._load.__self__),PostgresOperatorLoginStore)
            wrapper.initialize_worker(types.SimpleNamespace(cfg=types.SimpleNamespace(workers=1,threads=2,preload_app=False)))
            result={}
            def respond(status,headers):result['status']=status
            body=wrapper({'PATH_INFO':'/operator/pilot/admin-observation','REQUEST_METHOD':'GET','wsgi.url_scheme':'https','HTTP_HOST':'fixture.invalid'},respond)
            self.assertEqual(result['status'],'403 Forbidden')
            self.assertEqual(json.loads(body[0]),{'error':'operator_observation_unavailable'})
            self.assertIsNone(app._control)
            wrapper.close()

if __name__=='__main__':unittest.main()
