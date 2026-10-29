"""Synthetic AST tests only; never imports NEXUS or opens sockets."""
import unittest

from supervisor_composition_contract import audit_supervisor

ENTRY = '''
class OperatorSupervisorApplication:
    def _compose(self, environ, env, fingerprint):
        host_builder = ScopedOperatorHostBuilder(enabled=True)
        control = OperatorSupervisorControl(host_builder=host_builder, enabled=True)
        control.initialize_worker(self._worker)
        return control
    def __call__(self, environ, start_response):
        if self._worker is None: raise PermissionError()
        if env.get(ENABLE_SETTING) != '1': raise PermissionError()
        control = self._control
        try: return control(environ, start_response)
        except Exception: return _reply(start_response,'503 Service Unavailable',{})
application = OperatorSupervisorApplication(os.environ)
'''
CONTROL = '''
class OperatorSupervisorControl:
    def _start(self, environ, context):
        host=self._builder(environ,context)
        self._host = host
    def __call__(self, environ, start_response):
        if path in (START, STOP):
            context = self._authenticate(environ)
            if path == START:
                self._start(environ, context)
        host = self._host
        if host is not None: return host(environ, start_response)
        if path == '/webhooks/whatsapp':
            return _reply(start_response,'503 Service Unavailable',{})
'''
HOST = '''
class SupervisedHost:
    def __init__(self):
        self._app = bind_integrated_pilot(google_runtime=1, enabled=True)
    def __call__(self, environ, start_response):
        return self._app(environ,start_response)
'''

class SupervisorChecks(unittest.TestCase):
    def test_good_synthetic_shape(self):
        self.assertTrue(all(audit_supervisor(ENTRY, CONTROL, HOST).values()))

    def test_missing_export(self):
        self.assertFalse(audit_supervisor(ENTRY.replace('application = OperatorSupervisorApplication(os.environ)', ''), CONTROL, HOST)['supervised_wsgi_export'])

    def test_worker_gate(self):
        self.assertFalse(audit_supervisor(ENTRY.replace('self._worker is None','False'), CONTROL, HOST)['worker_and_flag_gate'])

    def test_flag_gate(self):
        self.assertFalse(audit_supervisor(ENTRY.replace("env.get(ENABLE_SETTING) != '1'",'False'), CONTROL, HOST)['worker_and_flag_gate'])

    def test_missing_protected_builder(self):
        self.assertFalse(audit_supervisor(ENTRY.replace('host_builder=host_builder','host_builder=None'), CONTROL, HOST)['protected_builder'])

    def test_missing_worker_initialization(self):
        self.assertFalse(audit_supervisor(ENTRY.replace('control.initialize_worker(self._worker)', 'pass'), CONTROL, HOST)['protected_builder'])

    def test_missing_operator_authentication(self):
        self.assertFalse(audit_supervisor(ENTRY,CONTROL.replace('self._authenticate(environ)', 'untrusted(environ)'),HOST)['explicit_operator_start'])

    def test_missing_start_action(self):
        self.assertFalse(audit_supervisor(ENTRY,CONTROL.replace('self._start(environ, context)', 'pass'),HOST)['explicit_operator_start'])

    def test_missing_closed_webhook(self):
        self.assertFalse(audit_supervisor(ENTRY,CONTROL.replace("path == '/webhooks/whatsapp'", "path == '/other'"),HOST)['webhook_closed_until_start'])

    def test_missing_host_binding(self):
        self.assertFalse(audit_supervisor(ENTRY,CONTROL,HOST.replace('bind_integrated_pilot(', 'no_pilot('))['integrated_host_delegation'])

    def test_missing_host_enabled(self):
        self.assertFalse(audit_supervisor(ENTRY,CONTROL,HOST.replace('enabled=True','enabled=False'))['integrated_host_delegation'])

    def test_invalid_syntax_fail_closed(self):
        self.assertFalse(any(audit_supervisor('def broken(:',CONTROL,HOST).values()))

if __name__ == '__main__':
    unittest.main()
