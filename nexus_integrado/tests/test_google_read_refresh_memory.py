"""Offline tests for access-only READ refresh, cache, authorization and races."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import threading
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from nexus_adaptacao.google_oauth_backend_http import VerifiedAccountBinding
from nexus_adaptacao.google_oauth_pg_storage import StoredGoogleReadCredential
from nexus_adaptacao.google_read_refresh_memory import (
    MemoryReadRefresher, ReadRefreshSource, ReadRefreshUnavailable)

NOW = datetime(2026, 11, 5, 12, tzinfo=timezone.utc)
READ = 'https://www.googleapis.com/auth/calendar.events.readonly'
SECRET = 'SYNTHETIC_SECRET_MUST_NOT_LEAVE'


class MemoryRefreshTests(unittest.TestCase):
    def setUp(self):
        self.now = NOW
        self.binding = VerifiedAccountBinding('clinic', 'calendar', 'subject')
        self.credential = StoredGoogleReadCredential('clinic', 'calendar', 'subject', 'a' * 40,
            NOW - timedelta(hours=1), (READ, 'openid'), 'a' * 64)
        self.source = ReadRefreshSource(self.credential, 'r' * 40)
        self.loader = Mock(side_effect=lambda binding: self.source)
        self.response = dict(access_token='b' * 40, expires_in=3920,
                             scope='openid ' + READ, token_type='Bearer')
        self.exchange = Mock(side_effect=lambda **kwargs: dict(self.response))
        self.authorize = Mock(return_value=True)
        self.wrapper = MemoryReadRefresher(load_source=self.loader, exchange=self.exchange,
                                           clock=lambda: self.now, enabled=True)

    def load(self, wrapper=None):
        return (wrapper or self.wrapper).load(self.binding, authorize=self.authorize)

    def unavailable(self, operation):
        with self.assertRaises(ReadRefreshUnavailable) as found:
            operation()
        self.assertNotIn(SECRET, str(found.exception))
        self.assertNotIn('r' * 40, repr(found.exception))
        return found.exception

    def test_disabled_does_not_touch_vault_or_provider(self):
        wrapper = MemoryReadRefresher(load_source=self.loader, exchange=self.exchange,
                                     clock=lambda: self.now)
        self.unavailable(lambda: self.load(wrapper))
        self.loader.assert_not_called(); self.exchange.assert_not_called()

    def test_valid_stored_access_needs_no_refresh_and_still_rechecks_source(self):
        self.source = ReadRefreshSource(replace(self.credential, expires_at=NOW + timedelta(hours=1)), 'r' * 40)
        result = self.load()
        self.assertEqual(result.access_token, 'a' * 40)
        self.assertTrue(self.wrapper.check_current(self.binding, result))
        self.exchange.assert_not_called()
        self.assertGreaterEqual(self.loader.call_count, 2)

    def test_expired_access_refreshes_same_grant_and_keeps_refresh_secret_private(self):
        result = self.load()
        self.exchange.assert_called_once_with(refresh_token='r' * 40)
        self.assertIs(type(result), StoredGoogleReadCredential)
        self.assertEqual(result.access_token, 'b' * 40)
        self.assertEqual(result.granted_scopes, (READ, 'openid'))
        self.assertEqual(result.read_envelope_ref, self.credential.read_envelope_ref)
        self.assertEqual(result.expires_at, NOW + timedelta(seconds=3920))
        self.assertFalse(hasattr(result, 'refresh_token'))
        self.assertEqual(self.source.credential, self.credential)
        self.assertEqual(self.source.refresh_token, 'r' * 40)
        self.assertGreaterEqual(self.authorize.call_count, 2)
        self.assertGreaterEqual(self.loader.call_count, 2)

    def test_cache_avoids_duplicate_post_but_checks_current_source_every_time(self):
        first = self.load(); calls = self.loader.call_count
        second = self.load()
        self.assertEqual(first.access_token, second.access_token)
        self.assertGreater(self.loader.call_count, calls)
        self.exchange.assert_called_once()
        self.assertTrue(self.wrapper.check_current(self.binding, second))
        self.exchange.assert_called_once()

    def test_authorization_denied_initially_prevents_source_and_exchange(self):
        for denial in (False, None, 1, 'true'):
            self.authorize.return_value = denial
            self.unavailable(self.load)
        self.loader.assert_not_called(); self.exchange.assert_not_called()

    def test_revocation_during_source_load_prevents_refresh_dispatch(self):
        def loader(binding):
            self.authorize.return_value = False
            return self.source
        self.loader.side_effect = loader
        self.unavailable(self.load)
        self.exchange.assert_not_called()

    def test_revocation_during_refresh_discards_result_and_blocks_repeat(self):
        def exchange(**kwargs):
            self.authorize.return_value = False
            return dict(self.response)
        self.exchange.side_effect = exchange
        self.unavailable(self.load)
        self.authorize.return_value = True
        self.unavailable(self.load)
        self.exchange.assert_called_once()

    def test_enrollment_or_fence_denial_prevents_cached_token_use(self):
        result = self.load()
        self.loader.side_effect = PermissionError(SECRET)
        self.unavailable(self.load)
        self.unavailable(lambda: self.wrapper.check_current(self.binding, result))
        self.exchange.assert_called_once()

    def test_source_replacement_invalidates_cache_and_old_page_credential(self):
        old = self.load()
        self.source = ReadRefreshSource(replace(self.credential, read_envelope_ref='c' * 64,
                                                access_token='c' * 40,
                                                expires_at=NOW + timedelta(hours=1)), 'n' * 40)
        self.unavailable(lambda: self.wrapper.check_current(self.binding, old))
        current = self.load()
        self.assertEqual(current.access_token, 'c' * 40)
        self.exchange.assert_called_once()

    def test_source_changes_during_post_discards_response(self):
        def exchange(**kwargs):
            self.source = ReadRefreshSource(replace(self.credential, read_envelope_ref='d' * 64), 'r' * 40)
            return dict(self.response)
        self.exchange.side_effect = exchange
        self.unavailable(self.load)
        self.exchange.assert_called_once()

    def test_foreign_binding_and_scope_are_rejected_before_provider(self):
        for credential in (replace(self.credential, google_account='foreign'),
                           replace(self.credential, clinic_id='foreign'),
                           replace(self.credential, calendar_id='foreign'),
                           replace(self.credential, granted_scopes=('https://www.googleapis.com/auth/calendar',))):
            self.source = ReadRefreshSource(credential, 'r' * 40)
            self.unavailable(self.load)
        self.exchange.assert_not_called()

    def test_expanded_missing_duplicate_scopes_and_bad_expiry_are_held(self):
        invalids = [dict(scope=READ), dict(scope=''), dict(scope=None),
                    dict(scope='openid ' + READ + ' https://www.googleapis.com/auth/calendar'),
                    dict(scope='openid openid ' + READ), dict(expires_in=True),
                    dict(expires_in=120), dict(expires_in=86401), dict(token_type='MAC'),
                    dict(access_token='short')]
        for invalid in invalids:
            with self.subTest(invalid=invalid):
                exchange = Mock(return_value=dict(self.response, **invalid))
                wrapper = MemoryReadRefresher(load_source=self.loader, exchange=exchange,
                                              clock=lambda: self.now, enabled=True)
                self.unavailable(lambda: self.load(wrapper))
                self.unavailable(lambda: self.load(wrapper))
                exchange.assert_called_once()

    def test_provider_exception_is_sanitized_and_not_retried(self):
        self.exchange.side_effect = TimeoutError(SECRET)
        self.unavailable(self.load)
        self.unavailable(self.load)
        self.exchange.assert_called_once()

    def test_rotated_refresh_is_held_for_private_reconciliation(self):
        self.response['refresh_token'] = 'n' * 40
        self.unavailable(self.load)
        self.unavailable(self.load)
        self.exchange.assert_called_once()

    def test_same_refresh_token_in_response_is_allowed(self):
        self.response['refresh_token'] = 'r' * 40
        self.assertEqual(self.load().access_token, 'b' * 40)
        self.exchange.assert_called_once()

    def test_new_envelope_after_private_reconciliation_clears_old_hold(self):
        self.exchange.side_effect = TimeoutError(SECRET)
        self.unavailable(self.load)
        self.source = ReadRefreshSource(replace(self.credential, read_envelope_ref='e' * 64,
                                                access_token='e' * 40,
                                                expires_at=NOW + timedelta(hours=1)), 'n' * 40)
        self.assertEqual(self.load().access_token, 'e' * 40)
        self.exchange.assert_called_once()

    def test_check_current_rejects_forged_cached_access_and_expiry(self):
        credential = self.load()
        for forged in (replace(credential, access_token='f' * 40),
                       replace(credential, expires_at=credential.expires_at + timedelta(days=1)),
                       replace(credential, read_envelope_ref='f' * 64),
                       replace(credential, google_account='foreign')):
            self.unavailable(lambda: self.wrapper.check_current(self.binding, forged))
        self.exchange.assert_called_once()

    def test_expiring_cache_requires_new_refresh_but_never_reuses_near_expiry(self):
        old = self.load()
        self.now = old.expires_at - timedelta(seconds=100)
        self.unavailable(lambda: self.wrapper.check_current(self.binding, old))
        self.response['access_token'] = 'c' * 40
        self.assertEqual(self.load().access_token, 'c' * 40)
        self.assertEqual(self.exchange.call_count, 2)

    def test_clock_regression_blocks_result(self):
        def exchange(**kwargs):
            self.now = NOW - timedelta(seconds=1)
            return dict(self.response)
        self.exchange.side_effect = exchange
        self.unavailable(self.load)
        self.exchange.assert_called_once()

    def test_simultaneous_calls_share_single_provider_request(self):
        entered = threading.Event(); release = threading.Event()
        def exchange(**kwargs):
            entered.set()
            self.assertTrue(release.wait(3))
            return dict(self.response)
        self.exchange.side_effect = exchange
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(self.load)
            self.assertTrue(entered.wait(3))
            second = pool.submit(self.load)
            release.set()
            a, b = first.result(timeout=3), second.result(timeout=3)
        self.assertEqual(a.access_token, b.access_token)
        self.exchange.assert_called_once()

    def test_simultaneous_failure_is_held_for_waiting_request(self):
        entered = threading.Event(); release = threading.Event()
        def exchange(**kwargs):
            entered.set()
            self.assertTrue(release.wait(3))
            raise TimeoutError(SECRET)
        self.exchange.side_effect = exchange
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(self.load)
            self.assertTrue(entered.wait(3))
            second = pool.submit(self.load)
            release.set()
            self.unavailable(lambda: first.result(timeout=3))
            self.unavailable(lambda: second.result(timeout=3))
        self.exchange.assert_called_once()

    def test_cache_pressure_never_evicts_uncertain_source_to_retry(self):
        wrapper = MemoryReadRefresher(load_source=self.loader, exchange=self.exchange,
                                     clock=lambda: self.now, enabled=True, max_entries=1)
        self.exchange.side_effect = TimeoutError(SECRET)
        self.unavailable(lambda: self.load(wrapper))
        original = self.source
        self.source = ReadRefreshSource(replace(self.credential, read_envelope_ref='c' * 64,
                                                expires_at=NOW + timedelta(hours=1)), 'r' * 40)
        self.unavailable(lambda: self.load(wrapper))
        self.source = original
        self.unavailable(lambda: self.load(wrapper))
        self.exchange.assert_called_once()

    def test_sensitive_source_and_wrapper_repr_are_redacted(self):
        rendered = repr(self.source) + repr(self.wrapper)
        for value in ('a' * 40, 'r' * 40, 'subject', 'calendar'):
            self.assertNotIn(value, rendered)


if __name__ == '__main__':
    unittest.main()
