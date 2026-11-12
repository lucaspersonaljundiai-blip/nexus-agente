import contextlib
import importlib.util
import io
from pathlib import Path
import unittest
from unittest.mock import patch, MagicMock
import urllib.error

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('pilot_activation', ROOT / 'scripts/activate_private_pilot_role.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class PreparationTests(unittest.TestCase):
    def test_base_schema(self):
        self.assertFalse(module.validate_tables(module.EXPECTED_TABLES))

    def test_approved_extension(self):
        self.assertTrue(module.validate_tables(module.EXPECTED_TABLES | {module.APPROVAL_TABLE}))

    def test_missing_relation(self):
        with self.assertRaises(ValueError):
            module.validate_tables(set(module.EXPECTED_TABLES) - {('nexus_operator_v1', 'sessions')})

    def test_same_count_wrong_identity(self):
        rows = set(module.EXPECTED_TABLES) - {('nexus_operator_v1', 'sessions')}
        rows.add(('nexus_operator_v1', 'unexpected'))
        with self.assertRaises(ValueError):
            module.validate_tables(rows)

    def test_unknown_extension(self):
        with self.assertRaises(ValueError):
            module.validate_tables(module.EXPECTED_TABLES | {('nexus_oauth_v1', 'unexpected')})

    def _probe(self, *, body=None, error=None, expected=0, marker=''):
        stream = io.StringIO()
        with patch.object(module.psycopg, 'connect', side_effect=AssertionError('probe touched database')):
            with patch('urllib.request.urlopen') as open_url, contextlib.redirect_stdout(stream):
                if error:
                    open_url.side_effect = error
                else:
                    response = open_url.return_value.__enter__.return_value
                    response.status = 200
                    response.read.return_value = body
                self.assertEqual(module.check_page(), expected)
        self.assertIn(marker, stream.getvalue())
        self.assertNotIn('PRIVATE', stream.getvalue())

    def test_expected_page(self):
        self._probe(body=b'<button id="identify"></button><button id="login"></button>', marker='identification_buttons=True')

    def test_missing_identify(self):
        self._probe(body=b'id="login"', expected=1, marker='identification_buttons=False')

    def test_missing_login(self):
        self._probe(body=b'id="identify"', expected=1, marker='identification_buttons=False')

    def test_http_errors_sanitized(self):
        for code in (401,404,503):
            with self.subTest(code=code):
                self._probe(error=urllib.error.HTTPError('https://PRIVATE',code,'PRIVATE',{},None), expected=1, marker=f'failure_kind=http_error status={code}')

    def test_transport_sanitized(self):
        self._probe(error=urllib.error.URLError('PRIVATE'), expected=1, marker='failure_kind=transport')

    def test_timeout_sanitized(self):
        self._probe(error=TimeoutError('PRIVATE'), expected=1, marker='failure_kind=timeout')

    def test_wrapped_timeout(self):
        self._probe(error=urllib.error.URLError(TimeoutError('PRIVATE')), expected=1, marker='failure_kind=timeout')

    def test_reset_sanitized(self):
        self._probe(error=ConnectionResetError('PRIVATE'), expected=1, marker='failure_kind=transport')

    def test_private_approval_privilege_aborts_before_activation(self):
        cursor = MagicMock()
        cursor.fetchone.side_effect = [(module.DATABASE,), (False, False, False, False, False, False, False), (0,), (True,)]
        cursor.fetchall.return_value = list(module.EXPECTED_TABLES | {module.APPROVAL_TABLE})
        connection = MagicMock()
        connection.cursor.return_value.__enter__.return_value = cursor
        with patch.dict(module.os.environ, {'PILOT_LOGIN_PASSWORD': 'x'*32, 'PILOT_DATABASE_ADMIN_DSN': 'unused'}):
            with patch.object(module.psycopg, 'connect') as connect:
                connect.return_value.__enter__.return_value = connection
                with self.assertRaises(ValueError):
                    module.main()
                self.assertEqual(connect.call_count, 1)
        self.assertFalse(any('ALTER ROLE' in str(call) for call in cursor.execute.call_args_list))

    def test_private_approval_without_runtime_privilege_continues(self):
        cursor = MagicMock()
        cursor.fetchone.side_effect = [(module.DATABASE,), (True, False, False, False, False, False, False), (0,), (False,)]
        cursor.fetchall.return_value = list(module.EXPECTED_TABLES | {module.APPROVAL_TABLE})
        admin = MagicMock()
        admin.cursor.return_value.__enter__.return_value = cursor
        scoped = MagicMock()
        scoped.cursor.return_value.__enter__.return_value.fetchone.return_value = (True, True, True, True)
        contexts = [MagicMock(), MagicMock()]
        contexts[0].__enter__.return_value = admin
        contexts[1].__enter__.return_value = scoped
        with patch.dict(module.os.environ, {'PILOT_LOGIN_PASSWORD': 'x'*32, 'PILOT_DATABASE_ADMIN_DSN': 'unused'}):
            with patch.object(module.psycopg, 'connect', side_effect=contexts) as connect:
                with patch.object(module, 'conninfo_to_dict', return_value={}), contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(module.main(), 0)
                    self.assertEqual(connect.call_count, 2)
        self.assertFalse(any('ALTER ROLE' in str(call) for call in cursor.execute.call_args_list))

    def test_activation_has_no_http_probe(self):
        import inspect
        source=inspect.getsource(module.main)
        self.assertNotIn('urlopen',source)
        self.assertNotIn('check_page(',source)

if __name__ == '__main__':
    unittest.main()
