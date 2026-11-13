import unittest,json
from datetime import datetime,timedelta,timezone
from unittest.mock import patch
import approved_admin_enrollment_wrapper as w
from admin_enrollment_policy_once import payload
from nexus_adaptacao.google_oauth_pg_storage import EnvelopeCipher
class Row:
 def __init__(self,row):self.row=row
 def fetchone(self):return self.row
class Conn:
 def __init__(self,row,now,wrong_target=False):self.row,self.now,self.wrong_target=row,now,wrong_target
 def execute(self,sql,args=None):
  if 'current_database()' in sql:return Row(('wrong' if self.wrong_target else w.DATABASE,w.OWNER,w.OWNER,w.SERVER,w.PORT,w.OWNER,180006))
  if 'WHERE binding_hash' in sql:return Row(self.row)
  if 'count(*)' in sql:return Row((0 if 'credentials' in sql else 1,))
  if 'clock_timestamp' in sql:return Row((self.now,))
  raise AssertionError(sql)
class Tests(unittest.TestCase):
 def setUp(self):
  self.now=datetime.now(timezone.utc);self.deadline=self.now+timedelta(hours=1);self.index=b'i'*32
  self.p=patch.multiple(w,BINDING={'operator_id':'op','clinic_id':'clinic','calendar_id':'calendar','google_account':'subject','professional_id':'prof','unit_id':'unit'},DATABASE='fixture_db',OWNER='fixture_owner',SERVER='127.0.0.1',PORT=5432,VERIFIED_HOST_KEY_ID='fixture',APPROVAL_REFERENCE='actual-message-fixture',ENROLLMENT_REFERENCE='fixture-ref');self.p.start();self.addCleanup(self.p.stop)
  self.cipher=EnvelopeCipher(w.ExistingHostKey(b'e'*32))
  self.locator,self.envelope,_=payload(approved_binding=w.BINDING,enrollment_reference=w.ENROLLMENT_REFERENCE,approval_reference=w.APPROVAL_REFERENCE,index_key=self.index,cipher=self.cipher)
  self.row=(1,self.deadline,True,True,False,False,False,False,*self.envelope)
 def test_exact_encrypted_binding_passes(self):w.verify_policy_readonly(Conn(self.row,self.now),self.cipher,self.index,self.deadline)
 def test_wrong_target_rejected(self):
  with self.assertRaises(PermissionError):w.verify_policy_readonly(Conn(self.row,self.now,True),self.cipher,self.index,self.deadline)
 def test_foreign_plaintext_rejected(self):
  data=json.loads(self.cipher.open('google-write-policy-v1',self.locator,self.envelope));data['calendar_id']='foreign'
  env=self.cipher.seal('google-write-policy-v1',self.locator,json.dumps(data).encode())
  with self.assertRaises(PermissionError):w.verify_policy_readonly(Conn((*self.row[:8],*env),self.now),self.cipher,self.index,self.deadline)
 def test_create_enabled_or_expired_rejected(self):
  bad=list(self.row);bad[4]=True
  with self.assertRaises(PermissionError):w.verify_policy_readonly(Conn(tuple(bad),self.now),self.cipher,self.index,self.deadline)
  with self.assertRaises(PermissionError):w.verify_policy_readonly(Conn(self.row,self.deadline),self.cipher,self.index,self.deadline)
if __name__=='__main__':unittest.main()
