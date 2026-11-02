"""SQLite CHECK semantics and static migration contract; NOT PostgreSQL execution."""
import ast
import hashlib
import os
from pathlib import Path
import re
import sqlite3
import unittest

ROOT=Path(__file__).resolve().parents[1]
BASE=Path(os.environ.get('AUDIT_CONTRACT_BASE_ROOT',str(ROOT)))
PRODUCT=Path(os.environ.get('AUDIT_CONTRACT_PRODUCT_ROOT',str(ROOT)))
OLD=BASE/'sql/family_calendar_audit_outcomes_v1.sql'
NEW=ROOT/'sql/family_waitlist_audit_outcome_REVIEW_ONLY.sql'


def check_expression(source):
    matches=re.findall(r'ADD CONSTRAINT nexus_family_pilot_audit_outcome_check CHECK \((outcome IN \(.*?\))\s*\);',source,re.S)
    if len(matches)!=1:raise AssertionError('exact one audit check required')
    return matches[0]


def outcomes(expression):return set(re.findall(r"'([a-z_]+)'",expression))


class AuditContractTests(unittest.TestCase):
    def test_source13_reproduces_real_missing_outcome(self):
        expression=check_expression(OLD.read_text())
        self.assertEqual(len(outcomes(expression)),13)
        db=sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.execute('CREATE TABLE audit(outcome TEXT NOT NULL CHECK ('+expression+'))')
        for value in outcomes(expression):db.execute('INSERT INTO audit VALUES(?)',(value,))
        with self.assertRaises(sqlite3.IntegrityError):db.execute('INSERT INTO audit VALUES(?)',('waitlist_interest',))
        self.assertEqual(db.execute('SELECT COUNT(*) FROM audit').fetchone()[0],13)

    def test_new14_is_exact_extension_preserving_rejection_and_history(self):
        before=outcomes(check_expression(OLD.read_text()))
        expression=check_expression(NEW.read_text())
        self.assertEqual(outcomes(expression),before|{'waitlist_interest'})
        db=sqlite3.connect(':memory:');self.addCleanup(db.close)
        db.execute('CREATE TABLE audit(outcome TEXT NOT NULL CHECK ('+expression+'))')
        for value in sorted(before):db.execute('INSERT INTO audit VALUES(?)',(value,))
        history=db.execute('SELECT rowid,outcome FROM audit ORDER BY rowid').fetchall()
        db.execute('INSERT INTO audit VALUES(?)',('waitlist_interest',))
        self.assertEqual(db.execute('SELECT rowid,outcome FROM audit WHERE rowid<=13 ORDER BY rowid').fetchall(),history)
        for value in ('unknown_outcome','waitlist_interest_extra','confirmed_booking',None):
            with self.subTest(value=value),self.assertRaises(sqlite3.IntegrityError):
                db.execute('INSERT INTO audit VALUES(?)',(value,))
        self.assertEqual(db.execute('SELECT COUNT(*) FROM audit').fetchone()[0],14)

    def test_all_ingest_outcome_assignments_match_exact_constraint(self):
        tree=ast.parse((PRODUCT/'nexus_adaptacao/family_pilot_pg.py').read_text())
        values=set()
        for node in ast.walk(tree):
            if isinstance(node,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='outcome' for t in node.targets):
                values.update(n.value for n in ast.walk(node.value) if isinstance(n,ast.Constant) and isinstance(n.value,str))
        self.assertEqual(values,outcomes(check_expression(NEW.read_text())))

    def test_guard_is_exact_validated_preimage_under_lock_and_review_rolls_back(self):
        text=NEW.read_text();oldvalues=re.findall(r"'([a-z_]+)'",check_expression(OLD.read_text()))
        expected="CHECK ((outcome = ANY (ARRAY["+', '.join("'"+v+"'::text" for v in oldvalues)+"])))"
        self.assertIn('$expected$'+expected+'$expected$',text)
        for token in ("current_user=:'private_owner'","current_user=session_user","t.relowner=",'c.convalidated','NOT c.connoinherit',"a.atttypid='text'::regtype AND a.attnotnull",'c.conkey=ARRAY[a.attnum]::smallint[]','pg_get_constraintdef(c.oid,false)'):
            self.assertIn(token,text)
        self.assertLess(text.index('LOCK TABLE'),text.index('AS audit_preimage_ok'))
        self.assertLess(text.index('AS audit_preimage_ok'),text.index('DROP CONSTRAINT'))
        self.assertIn('\\else\nROLLBACK;\nSELECT 1/0;',text)
        statements='\n'.join(line for line in text.splitlines() if not line.lstrip().startswith('--'))
        self.assertTrue(statements.rstrip().endswith('ROLLBACK;'))
        self.assertNotRegex(statements,r'\b(COMMIT|GRANT|DELETE|UPDATE|TRUNCATE|IF EXISTS|NOT VALID)\b')
        self.assertEqual(statements.count('DROP CONSTRAINT'),1)
        self.assertEqual(statements.count('ADD CONSTRAINT'),1)

if __name__=='__main__':unittest.main()
