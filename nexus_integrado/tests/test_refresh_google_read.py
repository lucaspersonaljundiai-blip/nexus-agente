"""Synthetic refresh transaction/provider tests with real envelope encryption."""
from datetime import timedelta
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from test_google_read_until_revoked import BINDING, INDEX, Keys, NOW
from nexus_adaptacao.google_oauth_pg_storage import EnvelopeCipher, _digest, _json

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'private_maintenance'))
import refresh_google_read as refresh

SECRET = 'SYNTHETIC_SECRET_MUST_NOT_LEAVE'
CLIENT = 'synthetic-client.apps.googleusercontent.com'


class Connection:
    autocommit = False

    def __init__(self, policy, token):
        self.policy, self.token = policy, token
        self.info = SimpleNamespace(transaction_status=SimpleNamespace(name='IDLE'))
        self.statements = []
        self.result = []
        self.commits = self.rollbacks = 0
        self.policy_custody = (True, True, True, True, True, False, False, False)
        self.token_custody = (True, False, False, False)
        self.locked = self.cas_miss = self.policy_changed = self.bad_readback = False
        self.commit_error = self.rollback_error = False
        self.fence_state = 'CLOSED'
        self.operations = 0

    def cursor(self): return self
    def __enter__(self): return self
    def __exit__(self, *args): return False

    def execute(self, sql, params=None):
        self.statements.append((sql, params))
        if sql == refresh.admin.RENDER_CUSTODY:
            self.result = [self.policy_custody]
        elif sql == refresh.TOKEN_CUSTODY:
            self.result = [self.token_custody]
        elif sql == refresh.FENCE_CHECK:
            self.result = [(self.fence_state in (None, 'CLOSED'), self.operations == 0)]
        elif sql.startswith(refresh.admin.SELECT):
            policy = self.policy
            if self.policy_changed and sql.endswith(' FOR SHARE'):
                policy = (policy[0] + 1, *policy[1:])
            self.result = [] if policy is None else [policy]
        elif sql.startswith(refresh.TOKEN_SELECT):
            self.result = [] if self.locked or self.token is None else [self.token]
        elif sql == refresh.TOKEN_UPDATE:
            if self.locked or self.cas_miss:
                self.result = []
            else:
                assert tuple(params[4:]) == tuple(self.token)
                self.token = (*params[:3], self.token[3])
                if self.bad_readback:
                    self.token = (*self.token[:2], b'tampered', self.token[3])
                self.result = [self.token]

    def fetchone(self): return self.result.pop(0) if self.result else None

    def commit(self):
        self.commits += 1
        if self.commit_error: raise RuntimeError(SECRET)

    def rollback(self):
        self.rollbacks += 1
        if self.rollback_error: raise RuntimeError(SECRET)


class RefreshTests(unittest.TestCase):
    def setUp(self):
        self.cipher = EnvelopeCipher(Keys())
        self.policy_locator = _digest(INDEX, 'calendar-read-policy-binding', list(BINDING.values()))
        self.locator = _digest(INDEX, 'binding',
                              [BINDING[k] for k in ('clinic_id', 'calendar_id', 'google_account')])
        payload = dict(BINDING, professional_id='synthetic-professional', unit_id='synthetic-unit',
                       calendar_timezone='America/Sao_Paulo')
        envelope = self.cipher.seal('calendar-read-policy', self.policy_locator, _json(payload))
        self.policy = (9, None, True, True, True, False, False, *envelope, NOW)
        self.data = {key: BINDING[key] for key in ('clinic_id', 'calendar_id', 'google_account')}
        self.data.update(access_token='a' * 40, refresh_token='r' * 40,
                         expires_at=(NOW - timedelta(hours=2)).isoformat(),
                         granted_scopes=list(refresh.SCOPES))
        self.result = dict(access_token='b' * 40, expires_in=3920,
                           scope=' '.join(reversed(refresh.SCOPES)), token_type='Bearer')
        self.exchange = Mock(return_value=self.result)

    def connection(self, data=None):
        envelope = self.cipher.seal('tokens', self.locator, _json(self.data if data is None else data))
        return Connection(self.policy, (*envelope, NOW - timedelta(days=1)))

    def run_case(self, conn, execute=True):
        result = refresh.refresh(conn, cipher=self.cipher, index_key=INDEX,
                                 binding=dict(BINDING), client_id=CLIENT,
                                 client_secret='synthetic-client-secret', execute=execute,
                                 exchange=self.exchange)
        self.assertNotIn(SECRET, result)
        return result

    def test_default_inspection_has_no_provider_update_or_commit(self):
        conn = self.connection()
        self.assertEqual(self.run_case(conn, False), 'INSPECTED_EXPIRED_REFRESH_READY')
        self.assertIn('READ ONLY', conn.statements[0][0])
        self.exchange.assert_not_called()
        self.assertFalse(any(sql == refresh.TOKEN_UPDATE for sql, _ in conn.statements))
        self.assertFalse(any(sql.startswith('LOCK TABLE') for sql, _ in conn.statements))
        self.assertEqual((conn.commits, conn.rollbacks), (0, 1))

    def test_enrollment_table_lock_precedes_provider_and_token_lock(self):
        conn = self.connection()
        def exchange(**kwargs):
            statements = [sql for sql, _ in conn.statements]
            self.assertIn('LOCK TABLE nexus_oauth_v1.enrollment_locks IN SHARE MODE', statements)
            self.assertIn(refresh.FENCE_LOCK, statements)
            self.assertLess(statements.index(refresh.FENCE_LOCK), statements.index(refresh.FENCE_CHECK))
            self.assertLess(statements.index('LOCK TABLE nexus_oauth_v1.enrollment_locks IN SHARE MODE'),
                            statements.index(refresh.TOKEN_SELECT + ' FOR UPDATE OF t'))
            return self.result
        self.exchange = Mock(side_effect=exchange)
        self.assertEqual(self.run_case(conn), 'COMMITTED_REFRESHED_EXISTING_READ')

    def test_every_nonclosed_shared_fence_including_unknown_blocks_provider(self):
        for state in ('RUNNING', 'DRAINING', 'DRAINED', 'REFRESHING', 'UNKNOWN'):
            for execute in (False, True):
                conn = self.connection(); conn.fence_state = state
                self.assertEqual(self.run_case(conn, execute), 'BLOCKED: refresh_precheck_rejected')
                self.assertEqual(conn.commits, 0)
                self.assertFalse(any(sql == refresh.TOKEN_UPDATE for sql, _ in conn.statements))
        self.exchange.assert_not_called()

    def test_remaining_shared_operation_blocks_even_closed_fence(self):
        conn = self.connection(); conn.operations = 1
        self.assertEqual(self.run_case(conn), 'BLOCKED: refresh_precheck_rejected')
        self.exchange.assert_not_called()

    def test_success_only_replaces_exact_envelope_preserves_binding_and_refresh(self):
        conn = self.connection()
        before = conn.token
        self.assertEqual(self.run_case(conn), 'COMMITTED_REFRESHED_EXISTING_READ')
        self.exchange.assert_called_once_with(client_id=CLIENT, client_secret='synthetic-client-secret',
                                               refresh_token=self.data['refresh_token'])
        statements = [(sql, params) for sql, params in conn.statements if sql == refresh.TOKEN_UPDATE]
        self.assertEqual(len(statements), 1)
        self.assertEqual(statements[0][1][3:], (self.locator, *before))
        self.assertEqual(conn.token[3], before[3])
        after, expiry = refresh.token_data(conn.token, self.cipher, self.locator, BINDING)
        self.assertEqual(after, dict(self.data, access_token='b' * 40,
                                    expires_at=(NOW + timedelta(seconds=3920)).isoformat()))
        self.assertEqual(expiry, NOW + timedelta(seconds=3920))
        self.assertEqual((conn.commits, conn.rollbacks), (1, 0))

    def test_refresh_token_rotation_is_encrypted_in_same_grant(self):
        self.result['refresh_token'] = 'n' * 40
        conn = self.connection()
        self.assertEqual(self.run_case(conn), 'COMMITTED_REFRESHED_EXISTING_READ')
        after, _ = refresh.token_data(conn.token, self.cipher, self.locator, BINDING)
        self.assertEqual(after['refresh_token'], 'n' * 40)
        self.assertEqual(after['granted_scopes'], self.data['granted_scopes'])

    def test_valid_access_does_not_refresh(self):
        conn = self.connection(dict(self.data, expires_at=(NOW + timedelta(hours=1)).isoformat()))
        self.assertEqual(self.run_case(conn), 'ALREADY_VALID_NO_CHANGE')
        self.exchange.assert_not_called()
        self.assertEqual((conn.commits, conn.rollbacks), (0, 1))

    def test_every_custody_denial_blocks_before_provider(self):
        for field in ('policy_custody', 'token_custody'):
            for index in range(8 if field == 'policy_custody' else 4):
                conn = self.connection()
                flags = list(getattr(conn, field)); flags[index] = not flags[index]
                setattr(conn, field, tuple(flags))
                self.assertEqual(self.run_case(conn), 'BLOCKED: refresh_precheck_rejected')
                self.assertEqual(conn.commits, 0)
        self.exchange.assert_not_called()

    def test_expired_paused_revoked_or_unconsented_policy_blocks_provider(self):
        policies = [(9, NOW - timedelta(hours=1), False, *self.policy[3:])]
        for index in range(3, 7):
            row = list(self.policy); row[index] = not row[index]; policies.append(tuple(row))
        for policy in policies:
            conn = self.connection(); conn.policy = policy
            self.assertEqual(self.run_case(conn), 'BLOCKED: refresh_precheck_rejected')
        self.exchange.assert_not_called()

    def test_binding_scope_cipher_or_enrollment_lock_prevents_provider(self):
        cases = []
        conn = self.connection(); conn.locked = True; cases.append(conn)
        conn = self.connection(); conn.token = (*conn.token[:2], b'corrupt', conn.token[3]); cases.append(conn)
        cases.append(self.connection(dict(self.data, google_account='different-account')))
        cases.append(self.connection(dict(self.data, granted_scopes=['https://www.googleapis.com/auth/calendar'])))
        for conn in cases:
            self.assertEqual(self.run_case(conn), 'BLOCKED: refresh_precheck_rejected')
        self.exchange.assert_not_called()

    def test_expanded_missing_or_duplicate_scopes_never_persist(self):
        for scopes in (None, '', refresh.SCOPES[0], ' '.join(refresh.SCOPES + ['https://www.googleapis.com/auth/calendar']),
                       ' '.join(refresh.SCOPES + ['openid'])):
            self.result['scope'] = scopes
            conn = self.connection()
            self.assertEqual(self.run_case(conn), 'REFRESH_ISSUED_NOT_COMMITTED_DO_NOT_RETRY')
            self.assertFalse(any(sql == refresh.TOKEN_UPDATE for sql, _ in conn.statements))
            self.assertEqual(conn.commits, 0)

    def test_malformed_access_refresh_type_and_expiry_never_persist(self):
        for key, value in [('access_token', 'short'), ('refresh_token', ''), ('token_type', 'MAC'),
                           ('expires_in', True), ('expires_in', 120), ('expires_in', 86401)]:
            original = dict(self.result)
            self.result[key] = value
            conn = self.connection()
            self.assertEqual(self.run_case(conn), 'REFRESH_ISSUED_NOT_COMMITTED_DO_NOT_RETRY')
            self.assertEqual(conn.commits, 0)
            self.result.clear(); self.result.update(original)

    def test_policy_changed_after_provider_does_not_persist(self):
        conn = self.connection(); conn.policy_changed = True
        self.assertEqual(self.run_case(conn), 'REFRESH_ISSUED_NOT_COMMITTED_DO_NOT_RETRY')
        self.assertFalse(any(sql == refresh.TOKEN_UPDATE for sql, _ in conn.statements))

    def test_cas_miss_tampered_readback_and_new_enrollment_do_not_commit(self):
        for attr in ('cas_miss', 'bad_readback', 'locked'):
            conn = self.connection()
            def exchange(**kwargs):
                setattr(conn, attr, True)
                return self.result
            self.exchange = Mock(side_effect=exchange)
            self.assertEqual(self.run_case(conn), 'REFRESH_ISSUED_NOT_COMMITTED_DO_NOT_RETRY')
            self.assertEqual((conn.commits, conn.rollbacks), (0, 1))

    def test_provider_uncertainty_has_one_attempt_no_update(self):
        self.exchange.side_effect = TimeoutError(SECRET)
        conn = self.connection()
        self.assertEqual(self.run_case(conn), 'PROVIDER_OUTCOME_UNCERTAIN_DO_NOT_RETRY')
        self.exchange.assert_called_once()
        self.assertFalse(any(sql == refresh.TOKEN_UPDATE for sql, _ in conn.statements))

    def test_invalid_grant_is_known_reauthorization_needed(self):
        self.exchange.side_effect = refresh.ProviderRejected(reauth=True)
        conn = self.connection()
        self.assertEqual(self.run_case(conn), 'BLOCKED: google_reauthorization_required')
        self.exchange.assert_called_once()
        self.assertEqual(conn.commits, 0)

    def test_uncertain_commit_does_not_retry_or_claim_rollback(self):
        conn = self.connection(); conn.commit_error = True
        self.assertEqual(self.run_case(conn), 'COMMIT_UNCERTAIN_DO_NOT_RETRY')
        self.assertEqual((conn.commits, conn.rollbacks), (1, 0))
        self.exchange.assert_called_once()

    def test_foreign_transaction_is_not_touched(self):
        for autocommit, state in ((True, 'IDLE'), (False, 'INTRANS')):
            conn = self.connection(); conn.autocommit = autocommit
            conn.info.transaction_status.name = state
            self.assertEqual(self.run_case(conn), 'BLOCKED: fresh_transaction_required')
            self.assertEqual((conn.commits, conn.rollbacks, conn.statements), (0, 0, []))
        self.exchange.assert_not_called()

    def test_transport_fixed_endpoint_no_scope_no_redirect_no_retry(self):
        response = Mock()
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        response.status_code = 200
        response.iter_content.return_value = [json.dumps(self.result).encode()]
        session = Mock()
        session.__enter__ = Mock(return_value=session)
        session.__exit__ = Mock(return_value=False)
        session.post.return_value = response
        adapter = SimpleNamespace(max_retries=SimpleNamespace(total=0))
        requests = SimpleNamespace(Session=Mock(return_value=session),
                                   adapters=SimpleNamespace(HTTPAdapter=Mock(return_value=adapter)))
        with patch.dict(sys.modules, {'requests': requests}):
            self.assertEqual(refresh.exchange_once(client_id=CLIENT, client_secret=SECRET,
                                                   refresh_token='r' * 40), self.result)
        session.post.assert_called_once()
        args, kwargs = session.post.call_args
        self.assertEqual(args, (refresh.TOKEN_URL,))
        self.assertEqual(set(kwargs['data']), {'client_id', 'client_secret', 'grant_type', 'refresh_token'})
        self.assertFalse(kwargs['allow_redirects'])
        self.assertEqual(kwargs['timeout'], (5, 10))
        self.assertFalse(session.trust_env)
        self.assertEqual(session.mount.call_args.args[1].max_retries.total, 0)
        requests.adapters.HTTPAdapter.assert_called_once_with(max_retries=0)

    def test_transport_body_limit_and_duplicate_fields_fail_closed(self):
        for chunks in ([b'x' * 65537], [b'{"access_token":"a","access_token":"b"}']):
            response = Mock(); response.status_code = 200
            response.__enter__ = Mock(return_value=response)
            response.__exit__ = Mock(return_value=False)
            response.iter_content.return_value = chunks
            session = Mock(); session.__enter__ = Mock(return_value=session)
            session.__exit__ = Mock(return_value=False); session.post.return_value = response
            requests = SimpleNamespace(Session=Mock(return_value=session),
                                       adapters=SimpleNamespace(HTTPAdapter=Mock()))
            with patch.dict(sys.modules, {'requests': requests}):
                with self.assertRaises(ValueError):
                    refresh.exchange_once(client_id=CLIENT, client_secret=SECRET, refresh_token='r' * 40)
            session.post.assert_called_once()


if __name__ == '__main__':
    unittest.main()
