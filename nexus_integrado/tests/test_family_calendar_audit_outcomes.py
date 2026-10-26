"""Real SQLite CHECK on original DDL; PG ALTER/locking remain unexecuted.

Only TIMESTAMPTZ/default-clock syntax is translated. Migration CHECK expression
is transplanted for SQLite because SQLite cannot DROP/ADD a CHECK constraint.
The rest of ingest storage is the existing transaction double, not a PG proof.
"""
from pathlib import Path
import re
import sqlite3
import unittest
from unittest.mock import patch
from nexus_adaptacao.family_pilot_window import _AUDIT_DDL
from nexus_adaptacao import family_pilot_pg as p
import test_family_pilot_calendar_gate as gate

SQL = Path(__file__).resolve().parents[1]/'sql/family_calendar_audit_outcomes_v1.sql'
CHECK = r'CHECK\s*\(\s*outcome\s+IN\s*\([^)]*\)\s*\)'


class AuditOutcomeTests(unittest.TestCase):
    def fixture(self, migrated):
        f = gate.CalendarGateTests()
        f.setUp()
        self.addCleanup(f.doCleanups)
        ddl = _AUDIT_DDL
        if migrated:
            expression = re.findall(CHECK, SQL.read_text(), re.I)
            self.assertEqual(len(expression), 1)
            ddl, count = re.subn(CHECK, expression[0], ddl, flags=re.I)
            self.assertEqual(count, 1)
        db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.execute(ddl.replace('TIMESTAMPTZ','TEXT').replace('CLOCK_TIMESTAMP()','CURRENT_TIMESTAMP'))
        original = f.cur.execute
        def execute(sql, args=()):
            if sql.startswith('INSERT INTO nexus_family_pilot_audit'):
                db.execute(sql.replace('%s','?'), args)
            return original(sql,args)
        guard = patch.object(f.cur,'execute',side_effect=execute)
        guard.start(); self.addCleanup(guard.stop)
        return f, db

    def test_original_check_reproduces_ingest_rollback(self):
        f, db = self.fixture(False)
        with self.assertRaises(sqlite3.IntegrityError):
            f.ingest(f.raw('2'),calendar_provider=None,calendar_adapter=None)
        self.assertTrue(f.conn.rolled_back)
        self.assertFalse(f.cur.events)
        self.assertFalse(f.cur.bookings)
        self.assertFalse(f.cur.journal)
        for outcome in ('calendar_unavailable','calendar_pending','calendar_prompt'):
            with self.subTest(outcome=outcome), self.assertRaises(sqlite3.IntegrityError):
                db.execute("INSERT INTO nexus_family_pilot_audit VALUES ('c',?,'PAI','patient',?,CURRENT_TIMESTAMP)", (outcome,outcome))

    def test_migrated_check_accepts_real_calendar_ingest_outcomes(self):
        f, db = self.fixture(True)
        f.ingest(f.raw('2'),calendar_provider=None,calendar_adapter=None)
        offer = f.select()
        result = f.ingest(f.raw(p._offer_code(offer,f.template.slot_id,'confirm',gate.KEY),'button_reply'))
        self.assertTrue(f.conn.committed)
        self.assertIsNone(result['reply'])
        self.assertEqual(f.cur.event_rows[(f.clinic,result['event_digest'])][3:],('',None,'none'))
        self.assertEqual({r[0] for r in db.execute('SELECT outcome FROM nexus_family_pilot_audit')},
                         {'calendar_unavailable','calendar_prompt','calendar_pending'})

    def test_legacy_and_all_constraints_remain(self):
        f, db = self.fixture(True)
        f.ingest(f.raw('2'),calendar_enabled=False)
        old = re.findall("'([^']+)'", re.search(CHECK,_AUDIT_DDL,re.I).group())
        for value in old:
            db.execute("INSERT INTO nexus_family_pilot_audit VALUES ('c',?,'PAI','patient',?,CURRENT_TIMESTAMP)",(value,value))
        for kind,outcome in [('patient','calendar_confirmed'),('invalid','prompt'),('patient',None)]:
            with self.subTest(kind=kind,outcome=outcome),self.assertRaises(sqlite3.IntegrityError):
                db.execute("INSERT INTO nexus_family_pilot_audit VALUES ('c','bad','PAI',?,?,CURRENT_TIMESTAMP)",(kind,outcome))
        with self.assertRaises(sqlite3.IntegrityError):
            db.execute("INSERT INTO nexus_family_pilot_audit VALUES ('c','prompt','PAI','patient','prompt',CURRENT_TIMESTAMP)")

    def test_migration_is_explicit_atomic_and_preserves_exact_allowlist(self):
        sql = SQL.read_text()
        statements = '\n'.join(line for line in sql.splitlines() if not line.startswith('--'))
        self.assertTrue(statements.strip().startswith('BEGIN;'))
        self.assertTrue(statements.strip().endswith('COMMIT;'))
        self.assertIn('LOCK TABLE nexus_family_pilot_audit IN ACCESS EXCLUSIVE MODE;',sql)
        self.assertIn('DROP CONSTRAINT nexus_family_pilot_audit_outcome_check;',sql)
        self.assertNotIn('IF EXISTS',statements)
        old = set(re.findall("'([^']+)'", re.search(CHECK,_AUDIT_DDL,re.I).group()))
        new = set(re.findall("'([^']+)'", re.search(CHECK,sql,re.I).group()))
        self.assertEqual(new, old|{'calendar_unavailable','calendar_pending','calendar_prompt'})


if __name__ == '__main__': unittest.main()
