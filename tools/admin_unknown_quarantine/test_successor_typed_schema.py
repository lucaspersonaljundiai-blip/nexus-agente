"""Offline schema-routing regression; not PostgreSQL constraint validation."""
import ast
import unittest
from pathlib import Path
from unittest.mock import patch
import activation as a
import closed_successor as c
import deterministic_authorities as d

class Capture:
 def __init__(self,rows=()):self.queries=[];self.rows=list(rows)
 def execute(self,sql,args=None):self.queries.append((sql,args))
 def fetchone(self):return self.rows.pop(0) if self.rows else None
 def fetchall(self):return self.rows

class TypedRouting(unittest.TestCase):
 def test_no_old_physical_admin_names(self):
  for name in ('closed_stage.py','closed_successor.py','activation.py','deterministic_authorities.py'):
   text=(Path(__file__).parent/name).read_text()
   for prefix in ('quarantine_','closed_successor_','activation_','pipeline_'):
    self.assertNotIn('nexus_pilot_refresh_v1.'+prefix,text)
 def test_admin_select_literals_are_purpose_filtered(self):
  for name in ('closed_stage.py','closed_successor.py','activation.py','deterministic_authorities.py'):
   tree=ast.parse((Path(__file__).parent/name).read_text())
   for n in ast.walk(tree):
    if isinstance(n,ast.Constant) and isinstance(n.value,str):
     sql=n.value
     if sql.startswith('SELECT ') and 'FROM nexus_admin_recovery_v1.' in sql and ' WHERE ' in sql:
      self.assertIn('purpose=',sql)
 def test_successor_authority_lookup_typed(self):
  cur=Capture()
  with patch.object(c,'owner_identity'):
   with self.assertRaises(PermissionError):c.read_grant(cur,'1'*64)
  self.assertIn("purpose='SUCCEED_CLOSED_ONLY'",cur.queries[0][0])
 def test_activation_cannot_lookup_successor_purpose(self):
  cur=Capture()
  with patch.object(a,'identity'):
   with self.assertRaises(PermissionError):a.grant(cur,'1'*64)
  self.assertIn("purpose='ACTIVATE_SUCCESSOR_AND_START'",cur.queries[0][0])
 def test_activation_receipt_has_explicit_lineage(self):
  cur=Capture();a.audit(cur,'a'*64,'policy',{'ready':False},'b'*64)
  sql,args=cur.queries[0]
  self.assertIn('successor_id',sql)
  self.assertIn("'ACTIVATE_SUCCESSOR_AND_START'",sql)
  self.assertEqual(args[:3],('a'*64,'policy','b'*64))
 def test_materializer_ack_joins_only_normal_parent(self):
  ledger=type('Ledger',(),{'id':'a'*64,'plan':{'order':['close'],'step_digests':{'close':'b'*64}}})()
  cur=Capture()
  with self.assertRaises(PermissionError):d.acknowledged(cur,ledger,'close')
  sql,args=cur.queries[0]
  self.assertIn('FROM nexus_admin_recovery_v1.audit',sql)
  self.assertIn('FROM nexus_admin_recovery_v1.attempts',sql)
  self.assertEqual(sql.count("purpose='RECOVER_AND_START_DISTINCT_CONTEXT'"),2)
  self.assertNotIn('STOP_ONLY',sql)
  self.assertEqual(args,(ledger.id,'close',ledger.id,'close'))
if __name__=='__main__':unittest.main()
