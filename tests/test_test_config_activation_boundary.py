import base64
import contextlib
from datetime import datetime, timezone
import io
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import activate_test_config_approver as activation


class ActivationBoundary(unittest.TestCase):
    def env(self):
        return dict(RENDER_SERVICE_ID=activation.scope.SERVICE,
            PILOT_DATABASE_ADMIN_DSN='host=dpg-dbqggalbedkc73dhkn30-a dbname=nexus_whatsapp_inbox_teste user=nexus_inbox_teste password=fixture-secret',
            PILOT_CONFIG_APPROVER_PASSWORD='K' * 64,
            PILOT_BROWSER_ENCRYPTION_KEY_B64=base64.b64encode(b'E' * 32).decode(),
            PILOT_BROWSER_INDEX_KEY_B64=base64.b64encode(b'I' * 32).decode())

    def test_missing_authorization_never_connects(self):
        with patch.object(sys, 'argv', ['activation']), patch('psycopg.connect') as connect, contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(activation.main(), 1)
            connect.assert_not_called()

    def test_foreign_target_never_connects(self):
        env = self.env(); env['PILOT_DATABASE_ADMIN_DSN'] = 'host=foreign dbname=production user=owner'
        with patch.object(sys, 'argv', ['activation', activation.FLAG]), patch.dict(os.environ, env, clear=True), patch('psycopg.connect') as connect, contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(activation.main(), 1)
            connect.assert_not_called()

    def exercise_failure(self, *, commit=False, drift=False, actor=False):
        con = MagicMock(); con.cursor.return_value.__enter__.return_value.fetchone.return_value = (True,)
        output = io.StringIO()
        if commit: con.commit.side_effect = RuntimeError('fixture-secret')
        connections = [con, RuntimeError('fixture-secret')] if actor else [con]
        catalogs = [{}, {}, {'drift': True} if drift else {}]
        with patch.object(sys, 'argv', ['activation', activation.FLAG]), patch.dict(os.environ, self.env(), clear=True), \
             patch('psycopg.connect', side_effect=connections) as connect, \
             patch.object(activation.scope, 'inspect', return_value=dict(binding_eligible_for_acl_proposal=True, plan_fingerprint=activation.common.EXPECTED_FINGERPRINT)), \
             patch.object(activation.common, 'metadata', side_effect=catalogs), \
             patch.object(activation.security, 'activate', return_value={'expiry': datetime.now(timezone.utc)}) as activate, \
             patch.object(activation.security, 'verify_grant'), contextlib.redirect_stdout(output):
            self.assertEqual(activation.main(), 1)
        self.assertEqual(activate.call_count, 1)
        self.assertEqual(con.commit.call_count, 1)
        self.assertEqual(connect.call_count, 2 if actor else 1)
        self.assertIn('STATE_UNCONFIRMED_DO_NOT_RETRY', output.getvalue())
        self.assertNotIn('fixture-secret', output.getvalue())
        self.assertNotIn('K' * 64, output.getvalue())

    def test_uncertain_commit_never_retries(self): self.exercise_failure(commit=True)
    def test_postcommit_drift_never_retries(self): self.exercise_failure(drift=True)
    def test_failed_dedicated_login_never_retries_activation(self): self.exercise_failure(actor=True)


if __name__ == '__main__': unittest.main()
