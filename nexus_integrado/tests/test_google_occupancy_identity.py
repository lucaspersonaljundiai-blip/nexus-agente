"""Literal cross-implementation golden vectors; no SQL or locking simulation."""
import hashlib
import unittest

from nexus_adaptacao.google_occupancy_identity import (
    SHARED_OCCUPANCY_LOCK_SQL, occupancy_lock_key,
)


class OccupancyIdentityTests(unittest.TestCase):
    def test_literal_text_utf8_and_sha256_vectors(self):
        vectors = (
            ('clinic-A', 'professional-1',
             '["nexus-occupancy-v2","clinic-A","professional-1"]',
             b'["nexus-occupancy-v2","clinic-A","professional-1"]',
             'e5d9a63d77e4d9411644b02e28e3d1cc4ae6dbd5dfe4e4f4b7f0ed3d6627f26e'),
            ('clinic"A', 'professional\\1',
             r'["nexus-occupancy-v2","clinic\"A","professional\\1"]',
             br'["nexus-occupancy-v2","clinic\"A","professional\\1"]',
             'dda25edb20d74daf12c05f202dba36c543d6a8cf34cb89b13c2052a1a22bb690'),
        )
        for clinic, professional, expected_text, expected_bytes, digest in vectors:
            with self.subTest(clinic=clinic):
                key = occupancy_lock_key(clinic, professional)
                self.assertEqual(key, expected_text)
                self.assertEqual(key.encode('utf-8'), expected_bytes)
                self.assertEqual(hashlib.sha256(expected_bytes).hexdigest(), digest)
        self.assertEqual(SHARED_OCCUPANCY_LOCK_SQL,
                         'SELECT pg_advisory_xact_lock(hashtextextended(%s,0))')

    def test_identity_boundaries_and_fixed_redacted_error(self):
        class StringSubclass(str):
            pass
        for invalid in ('', 'a' * 251, 'with space', '\n', '\t', '\x7f', 'clínica',
                        None, True, 1, b'clinic', StringSubclass('clinic')):
            for pair in ((invalid, 'professional'), ('clinic', invalid)):
                with self.subTest(value=repr(invalid), first=pair[0] is invalid):
                    with self.assertRaisesRegex(ValueError, '^Invalid occupancy identity$'):
                        occupancy_lock_key(*pair)
        key = occupancy_lock_key('a' * 250, '!' + '~' * 249)
        self.assertEqual(key, '["nexus-occupancy-v2","' + 'a' * 250 + '","' +
                         '!' + '~' * 249 + '"]')

    def test_order_and_delimiters_cannot_alias_distinct_resources(self):
        pairs = [('a', 'b'), ('b', 'a'), ('a:b', 'c'), ('a', 'b:c'),
                 ('a","b', 'c'), ('a', 'b","c')]
        keys = [occupancy_lock_key(*pair) for pair in pairs]
        self.assertEqual(len(set(keys)), len(pairs))
