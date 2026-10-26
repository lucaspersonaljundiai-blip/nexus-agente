"""Real SQLite connection lifecycle; retain handles so GC cannot mask leaks."""
from contextlib import closing, contextmanager
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from analyst.operational import storage

@contextmanager
def captured_connections():
    real_connect = sqlite3.connect
    connections = []
    def connect(*args, **kwargs):
        db = real_connect(*args, **kwargs)
        connections.append(db)
        return db
    try:
        with patch.object(storage.sqlite3, "connect", side_effect=connect):
            yield connections
    finally:
        for db in connections:
            db.close()

class SQLiteClosureTests(unittest.TestCase):
    def assert_closed(self, connections):
        self.assertTrue(connections)
        for db in connections:
            with self.assertRaises(sqlite3.ProgrammingError):
                db.execute("SELECT 1")

    def test_initialize_closes_and_schema_is_committed(self):
        with tempfile.TemporaryDirectory() as directory, captured_connections() as connections:
            path = Path(directory) / "store.sqlite"
            storage.initialize(path)
            self.assert_closed(connections)
            with closing(sqlite3.connect(path)) as db, db:
                self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 2)
                self.assertEqual(db.execute("SELECT count(*) FROM command_binding").fetchone()[0], 0)

    def test_initialize_failure_closes_and_rolls_back(self):
        with tempfile.TemporaryDirectory() as directory, captured_connections() as connections:
            path = Path(directory) / "store.sqlite"
            with patch.object(storage, "SCHEMA", "CREATE TABLE partial(id); INVALID SQL;"):
                with self.assertRaises(sqlite3.OperationalError):
                    storage.initialize(path)
            self.assert_closed(connections)
            self.assertTrue(path.exists())
            with closing(sqlite3.connect(path)) as db, db:
                self.assertEqual(db.execute("SELECT name FROM sqlite_master").fetchall(), [])

    def test_store_closes_memory_and_readonly_connections(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "store.sqlite"
            storage.initialize(path)
            with captured_connections() as connections:
                storage.Store(path)
                self.assertEqual(len(connections), 2)
                self.assert_closed(connections)

    def test_store_schema_failure_closes_memory_connection(self):
        with tempfile.TemporaryDirectory() as directory, captured_connections() as connections:
            with patch.object(storage, "SCHEMA", "INVALID SQL;"):
                with self.assertRaises(sqlite3.OperationalError):
                    storage.Store(Path(directory) / "unused.sqlite")
            self.assertEqual(len(connections), 1)
            self.assert_closed(connections)

if __name__ == "__main__":
    unittest.main()
