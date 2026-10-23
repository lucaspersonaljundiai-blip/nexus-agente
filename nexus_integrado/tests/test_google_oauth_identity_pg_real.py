"""Opt-in real PostgreSQL + local WSGI + real signed JWT synthetic fixtures.

Not Google integration: operator authentication and token endpoint remain fakes.
Uses original strict Unix-socket lab connector, no DSN or network override.
"""
from dataclasses import replace
import json
import os
import unittest
from unittest.mock import patch

import test_google_oauth_pg_real as pg
import test_google_oauth_identity as identity
import test_google_oauth_identity_http as http_identity
import test_google_oauth_backend_http as http
from nexus_adaptacao.google_oauth_backend_http import _Intent
from nexus_adaptacao.google_oauth_pg_storage import PostgresOAuthStorage, EnvelopeCipher, SCHEMA_SQL
from nexus_adaptacao.google_oauth_readonly_preflight import GoogleOAuthReadOnlyPreflight
from test_google_oauth_pg_storage import FixtureKeys

OIDC_OPT_IN = 'local-synthetic-oidc-only'
OIDC_ENABLED = os.environ.get('NEXUS_PG_OIDC_TESTS') == OIDC_OPT_IN


def oidc_lab():
    if os.environ.get('NEXUS_PG_OIDC_TESTS') != OIDC_OPT_IN:
        raise RuntimeError('Explicit isolated OIDC PostgreSQL fixture required')
    # Original marker/root/Unix-socket guard is not weakened or replaced.
    return pg.lab_root()


@unittest.skipUnless(pg.ENABLED and OIDC_ENABLED, 'Explicit isolated OIDC PostgreSQL lab required; NOT executed')
@unittest.skipUnless(identity.HAS_GOOGLE_AUTH, 'Official google-auth required; NOT executed')
class RealIdentityPostgresTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        oidc_lab()
        identity.SignedFixtureTests.setUpClass()

    def setUp(self):
        oidc_lab()  # Must run before ANY database connection/destructive fixture reset.
        with pg.connect(admin=True) as db:
            db.execute('DROP SCHEMA IF EXISTS nexus_oauth_v1 CASCADE')
            db.execute(SCHEMA_SQL)
            db.execute('GRANT USAGE ON SCHEMA nexus_oauth_v1 TO nexus_oauth_test_app')
            db.execute('GRANT SELECT, INSERT, DELETE ON ALL TABLES IN SCHEMA nexus_oauth_v1 TO nexus_oauth_test_app')
        # Sequential runner only: reset/cleanup exclusively the fixed schema in
        # the guarded disposable lab. No external DB or unrelated schema touched.
        self.addCleanup(self.cleanup_schema)
        self.h = http_identity.IdentityHTTPTests()
        self.h.setUp()
        self.addCleanup(self.h.doCleanups)
        self.cipher = EnvelopeCipher(FixtureKeys())
        self.last_id_token = None
        self.install_storage()

    def cleanup_schema(self):
        oidc_lab()
        with pg.connect(admin=True) as db:
            db.execute('DROP SCHEMA IF EXISTS nexus_oauth_v1 CASCADE')

    def storage(self, enabled=True):
        return PostgresOAuthStorage(pg.connect, self.cipher, clock=lambda:self.h.f.now,
                                    index_key=b'i'*32, identity_profile_enabled=enabled)

    def preflight(self, store, enabled=True):
        return GoogleOAuthReadOnlyPreflight(state_store=store,
            allowed_calendars_by_clinic={self.h.f.ctx.clinic_id:(self.h.f.ctx.calendar_id,)},
            client_id=self.h.f.client.client_id, redirect_uri=http.REDIRECT,
            identity_profile_enabled=enabled)

    def flow(self, *args, **kwargs):
        flow = self.h.flow(*args, **kwargs)
        self.last_id_token = flow.credentials.id_token
        return flow

    def install_storage(self, vault=None):
        store = self.storage()
        self.h.f.store = store
        self.h.f.vault = vault or store
        self.h.f.preflight = self.preflight(store)
        self.h.f.app = self.h.build(flow_factory=self.flow)
        return store

    def row_count(self, table):
        if table not in ('tokens','enrollment_locks','intents','preflight'):
            raise ValueError('Fixed synthetic tables only')
        with pg.connect() as db:
            return db.execute('SELECT count(*) FROM nexus_oauth_v1.'+table).fetchone()[0]

    def decrypt_grant(self):
        with pg.connect() as db:
            row = db.execute('SELECT binding_hash,key_id,nonce,ciphertext FROM nexus_oauth_v1.tokens').fetchone()
        self.assertIsNotNone(row)
        return json.loads(self.cipher.open('tokens',bytes(row[0]),row[1:])), bytes(row[3])

    def test_01_signed_http_identity_to_real_encrypted_vault(self):
        with patch('sqlite3.connect',side_effect=AssertionError('SQLite forbidden during OIDC flow')):
            state = self.h.begin()
            result = self.h.callback(state)
        self.assertEqual(200,result['status'])
        self.assertFalse(result['body']['google_connected'])
        self.assertEqual(1,self.row_count('tokens'))
        data,ciphertext = self.decrypt_grant()
        self.assertEqual(set(data),{'clinic_id','calendar_id','access_token','refresh_token',
                                    'expires_at','granted_scopes','google_account'})
        self.assertEqual([http.SCOPE,'openid'],data['granted_scopes'])
        self.assertEqual(self.h.f.ctx.expected_google_account,data['google_account'])
        self.assertEqual(http.REFRESH,data['refresh_token'])
        self.assertNotIn(self.last_id_token,json.dumps(data))
        for secret in (self.last_id_token,http.ACCESS,http.REFRESH):
            self.assertNotIn(secret.encode(),ciphertext)
        self.assertEqual(403,self.h.callback(state)['status'])
        self.assertEqual(1,len(self.h.f.exchange_calls))
        self.assertEqual(1,self.row_count('tokens'))

    def test_02_invalid_signature_rejected_before_vault(self):
        self.h.bad_signature = True
        with patch.object(self.h.f.vault,'store',wraps=self.h.f.vault.store) as store:
            self.assertEqual(403,self.h.callback(self.h.begin())['status'])
            store.assert_not_called()
        self.assertEqual(0,self.row_count('tokens'))
        self.assertEqual(0,self.row_count('enrollment_locks'))

    def test_03_nonce_subject_and_access_token_binding_rejected(self):
        for changes in ({'nonce':'foreign'},{'sub':'foreign'},{'at_hash':'foreign'},
                        {'aud':'foreign'},{'azp':'foreign'}):
            with self.subTest(changes=changes):
                self.h.changes = changes
                with patch.object(self.h.f.vault,'store',wraps=self.h.f.vault.store) as store:
                    self.assertEqual(403,self.h.callback(self.h.begin())['status'])
                    store.assert_not_called()
                self.assertEqual(0,self.row_count('tokens'))
                self.assertEqual(0,self.row_count('enrollment_locks'))

    def test_04_persisted_profile_mixup_rejected_both_directions(self):
        for enabled in (False,True):
            source = self.preflight(self.storage(),enabled)
            target = self.preflight(self.storage(),not enabled)
            started=source.begin(clinic_id=self.h.f.ctx.clinic_id,calendar_id=self.h.f.ctx.calendar_id,
                                 now=self.h.f.now,operator_authorized_upstream=True)
            args=dict(state=started.state,pkce_verifier=started.pkce_verifier,
                      clinic_id=self.h.f.ctx.clinic_id,calendar_id=self.h.f.ctx.calendar_id,
                      now=self.h.f.now,code_received=True)
            with self.assertRaises(PermissionError):target.consume_callback(**args)
            source.consume_callback(**args)
        self.assertEqual(0,self.row_count('preflight'))
        self.assertEqual(0,self.row_count('tokens'))

    def test_05_readonly_state_cannot_enter_oidc_http_exchange(self):
        source = self.preflight(self.storage(),False)
        started=source.begin(clinic_id=self.h.f.ctx.clinic_id,calendar_id=self.h.f.ctx.calendar_id,
                             now=self.h.f.now,operator_authorized_upstream=True)
        self.h.f.store.put(_Intent(self.h.f.ctx,started.state,started.pkce_verifier,
                                  started.expires_at),self.h.f.now)
        self.assertEqual(403,self.h.callback(started.state)['status'])
        self.assertEqual([],self.h.f.exchange_calls)
        self.assertEqual(0,self.row_count('tokens'))

    def test_06_vault_profile_mismatch_keeps_reconciliation_gate(self):
        self.install_storage(vault=self.storage(False))
        result=self.h.callback(self.h.begin())
        self.assertEqual(503,result['status'])
        self.assertTrue(result['body']['reconciliation_required'])
        self.assertEqual(0,self.row_count('tokens'))
        self.install_storage()
        self.assertEqual(409,self.h.f.call()['status'])
        self.assertEqual(1,self.row_count('enrollment_locks'))

    def test_07_persisted_intent_survives_adapter_reconstruction(self):
        state=self.h.begin()
        self.install_storage()  # New DBAPI adapter and preflight, same trusted keys/config.
        self.assertEqual(200,self.h.callback(state)['status'])
        # Rebuild adapter AND cipher after successful storage before reading DB.
        # This is persistence across adapter reconstruction, not server restart.
        self.cipher=EnvelopeCipher(FixtureKeys())
        self.install_storage()
        data,_=self.decrypt_grant()
        self.assertEqual(http.REFRESH,data['refresh_token'])
        self.assertEqual(self.h.f.ctx.expected_google_account,data['google_account'])
        self.assertNotIn('id_token',data)
        self.assertEqual(0,self.row_count('intents'))
        self.assertEqual(0,self.row_count('preflight'))

    def test_08_changed_authenticated_context_rejected_before_exchange(self):
        state=self.h.begin()
        original=self.h.f.ctx
        self.h.f.ctx=replace(original,operator_id='other-synthetic-operator')
        self.assertEqual(403,self.h.callback(state)['status'])
        self.assertEqual([],self.h.f.exchange_calls)
        self.assertEqual(0,self.row_count('tokens'))


if __name__=='__main__':unittest.main()
