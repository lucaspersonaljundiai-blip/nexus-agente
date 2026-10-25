"""CHECK-expression regression only: SQLite memory, NOT PostgreSQL validation.

Extracts the actual proposal's state/identity CHECK; never applies its full DDL.
Does not test migration, PostgreSQL transactions, locks, claims or real workers.
"""
from pathlib import Path
import re
import sqlite3
import unittest


class TerminalSchemaTests(unittest.TestCase):
    def setUp(self):
        source = Path(__file__).with_name('schema_v2.sql').read_text('utf-8')
        checks = re.findall(r"CHECK (\(\(state IN[^\n]+)", source)
        self.assertEqual(len(checks), 1, 'one explicit state/lease CHECK required')
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.execute('CREATE TABLE probe (state TEXT, agent_id TEXT, '
                        'lease_until INTEGER, CHECK ' + checks[0] + ')')

    def insert(self, state, agent, until):
        self.db.execute('INSERT INTO probe VALUES (?,?,?)', (state, agent, until))

    def test_terminal_states_preserve_lease_identity(self):
        for state in ('succeeded', 'failed'):
            self.insert(state, 'analyst-operational', 1100)
        self.assertEqual(self.db.execute('SELECT * FROM probe').fetchall(), [
            ('succeeded', 'analyst-operational', 1100),
            ('failed', 'analyst-operational', 1100)])

    def test_active_and_terminal_states_require_both_identity_fields(self):
        for state in ('claimed', 'running', 'succeeded', 'failed'):
            for agent, until in ((None, None), ('agent-a', None), (None, 1100)):
                with self.subTest(state=state, agent=agent, until=until):
                    with self.assertRaises(sqlite3.IntegrityError):
                        self.insert(state, agent, until)

    def test_ready_and_blocked_still_reject_owned_lease(self):
        for state in ('ready', 'blocked'):
            with self.subTest(state=state), self.assertRaises(sqlite3.IntegrityError):
                self.insert(state, 'agent-a', 1100)

    def test_ready_and_blocked_allow_cleared_lease(self):
        for state in ('ready', 'blocked'):
            self.insert(state, None, None)
        self.assertEqual(self.db.execute('SELECT count(*) FROM probe').fetchone(), (2,))


if __name__ == '__main__':
    unittest.main()
