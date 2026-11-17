from io import StringIO
import json
import unittest
from unittest.mock import MagicMock
from scripts.v6_google_storage_metadata_probe import run, approved_dsn, HOST, DATABASE

DSN = 'postgresql://synthetic:synthetic-secret@' + HOST + '/' + DATABASE


class MetadataProbeTests(unittest.TestCase):
    def test_disabled_import_and_run_do_not_connect(self):
        connect = MagicMock()
        self.assertEqual(run(environ={}, connect=connect, output=StringIO()), 2)
        connect.assert_not_called()

    def test_rejects_external_or_relaxed_connections(self):
        for dsn in (DSN.replace(HOST, 'example.com'), DSN + '?sslmode=disable',
                    DSN.replace(DATABASE, 'production'), DSN + '?options=anything'):
            self.assertFalse(approved_dsn(dsn))

    def test_only_fixed_selects_readonly_and_rollback(self):
        connect = MagicMock()
        conn = connect.return_value
        cur = conn.cursor.return_value.__enter__.return_value
        cur.fetchone.side_effect = [(True, True), (True,), (1,), (1,)]
        out = StringIO()
        self.assertEqual(run(environ={'NEXUS_V6_GOOGLE_STORAGE_READONLY': 'YES',
                                     'NEXUS_CATALOG_DATABASE_URL': DSN},
                             connect=connect, output=out), 0)
        self.assertIn('default_transaction_read_only=on', connect.call_args.kwargs['options'])
        self.assertTrue(all(c.args[0].startswith('SELECT ') for c in cur.execute.call_args_list))
        conn.rollback.assert_called_once()
        conn.close.assert_called_once()
        self.assertEqual(json.loads(out.getvalue())['token_rows'], 1)
        self.assertNotIn('synthetic-secret', out.getvalue())

    def test_failed_readonly_binding_stops_before_counts(self):
        connect = MagicMock()
        cur = connect.return_value.cursor.return_value.__enter__.return_value
        cur.fetchone.return_value = (True, False)
        self.assertEqual(run(environ={'NEXUS_V6_GOOGLE_STORAGE_READONLY': 'YES',
                                     'NEXUS_CATALOG_DATABASE_URL': DSN},
                             connect=connect, output=StringIO()), 2)
        self.assertEqual(cur.execute.call_count, 1)


if __name__ == '__main__':
    unittest.main()
