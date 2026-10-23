"""Offline guards only. Passing these does NOT run the PostgreSQL cases."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from scripts import morpheus_receipt_pg_review as review


class ReadOnlyTarget:
    def __init__(self, root, **changes):
        self.values = {
            "SELECT current_database(), current_user": (review.DBNAME, review.OWNER),
            "SHOW listen_addresses": ("127.0.0.1",), "SHOW port": (str(review.PORT),),
            "SHOW unix_socket_directories": ("",), "SHOW fsync": ("on",),
            "SHOW synchronous_commit": ("on",), "SHOW full_page_writes": ("on",),
            "SHOW default_transaction_isolation": ("read committed",),
            "SHOW server_version_num": ("160015",),
            "SHOW data_directory": (str(root / "data"),),
        }
        self.values.update(changes)
        self.statements = []
        self.closed = False
        self.rolled_back = False

    def execute(self, statement):
        self.statements.append(statement)
        if statement not in self.values:
            raise AssertionError("Unexpected SQL in read-only target verification")
        return Mock(fetchone=lambda: self.values[statement])

    def close(self):
        self.closed = True

    def rollback(self):
        self.rolled_back = True


class ReceiptPostgresReviewGuardTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "morpheus-receipt-pg-lab"
        (self.root / "data").mkdir(parents=True)
        (self.root / "LOCAL_SYNTHETIC_ONLY").write_text(review.MARKER + "\n")

    def validate(self, **changes):
        params = dict(opt_in=review.MARKER, uid=1001, env={}) | changes
        original_stat = Path.stat
        def fixture_stat(path, *args, **kwargs):
            values = list(original_stat(path, *args, **kwargs))
            values[4] = 1001  # Model fixture owner; never changes real ownership.
            return os.stat_result(values)
        with patch.object(Path, "stat", fixture_stat):
            return review.validate_local_opt_in(self.root, **params)

    def test_valid_marker_and_nonroot_owner_pass_local_guards(self):
        self.assertEqual(self.validate(), self.root)

    def test_opt_in_and_root_rejected_before_driver_or_files(self):
        for opt_in, uid in (("", 1001), (review.MARKER, 0)):
            with self.subTest(opt_in=opt_in, uid=uid):
                with patch.object(review, "Path") as paths:
                    with self.assertRaises(RuntimeError):
                        review.validate_local_opt_in("unused", opt_in=opt_in, uid=uid, env={})
                    paths.assert_not_called()

    def test_ambient_pg_connection_settings_rejected(self):
        for key in ("PGHOST", "PGHOSTADDR", "PGPORT", "PGDATABASE", "PGSERVICE", "PGOPTIONS"):
            with self.subTest(key=key), self.assertRaises(RuntimeError):
                self.validate(env={key: "fixture"})

    def test_marker_missing_or_changed_rejected(self):
        marker = self.root / "LOCAL_SYNTHETIC_ONLY"
        marker.write_text("not-authorized")
        with self.assertRaises(RuntimeError):
            self.validate()
        marker.unlink()
        with self.assertRaises(RuntimeError):
            self.validate()

    def test_wrong_owner_and_symlinked_data_rejected(self):
        with self.assertRaises(RuntimeError):
            self.validate(uid=1002)
        target = self.root / "data"
        target.rmdir()
        target.symlink_to(self.root, target_is_directory=True)
        with self.assertRaises(RuntimeError):
            self.validate()

    def test_expected_server_is_checked_using_only_read_queries(self):
        db = ReadOnlyTarget(self.root)
        review.verify_target(db, self.root)
        self.assertTrue(db.statements)
        self.assertTrue(all(s.startswith(("SELECT ", "SHOW ")) for s in db.statements))

    def test_wrong_identity_cluster_or_durability_fails_closed(self):
        changes = [
            {"SELECT current_database(), current_user": ("real_database", review.OWNER)},
            {"SELECT current_database(), current_user": (review.DBNAME, "wrong_role")},
            {"SHOW data_directory": (str(self.root / "other"),)},
            {"SHOW server_version_num": ("170001",)},
            {"SHOW listen_addresses": ("*",)}, {"SHOW port": ("5432",)},
            {"SHOW unix_socket_directories": ("/tmp",)},
            {"SHOW default_transaction_isolation": ("serializable",)},
            *[{"SHOW " + key: ("off",)} for key in
              ("fsync", "synchronous_commit", "full_page_writes")],
        ]
        for change in changes:
            with self.subTest(setting=list(change)), self.assertRaises(RuntimeError):
                review.verify_target(ReadOnlyTarget(self.root, **change), self.root)

    def test_connection_is_fixed_loopback_and_failure_closes_it(self):
        db = ReadOnlyTarget(self.root)
        connect = Mock(return_value=db)
        opened = review.LocalDatabase(self.root, connect).open()
        self.assertIs(opened, db)
        self.assertTrue(db.rolled_back)
        kwargs = connect.call_args.kwargs
        self.assertEqual(kwargs["host"], "127.0.0.1")
        self.assertEqual(kwargs["hostaddr"], "127.0.0.1")
        self.assertEqual(kwargs["port"], review.PORT)
        self.assertEqual(kwargs["dbname"], review.DBNAME)
        self.assertEqual(kwargs["password"], "")
        self.assertEqual(kwargs["passfile"], os.devnull)
        db.values["SHOW fsync"] = ("off",)
        with self.assertRaises(RuntimeError):
            review.LocalDatabase(self.root, connect).open()
        self.assertTrue(db.closed)

    def test_schema_guard_rejects_existing_and_injected_names(self):
        for value in ("public", "nexus_oauth_v1", "morpheus_receipt_x", "x; DROP DATABASE real", ""):
            with self.subTest(value=value), self.assertRaises(ValueError):
                review.schema_sql(value)
        self.assertEqual(review.schema_sql("morpheus_receipt_" + "a" * 32),
                         '"morpheus_receipt_' + "a" * 32 + '"')

    def test_real_suite_collects_nine_cases_without_connecting(self):
        database = Mock()
        suite = review.real_suite(database)
        self.assertEqual(suite.countTestCases(), 9)
        database.open.assert_not_called()


if __name__ == "__main__":
    unittest.main()
