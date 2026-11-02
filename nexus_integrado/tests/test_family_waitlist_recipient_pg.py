"""Offline real AES-GCM and custody methods; SQL/authority are explicit doubles.
No PostgreSQL, live credentials, provider or network execution evidence.
"""
from datetime import datetime,timedelta,timezone
from types import SimpleNamespace as NS
from unittest.mock import patch
import unittest
from nexus_adaptacao.family_waitlist_recipient_pg import FamilyWaitlistRecipientPG
from nexus_adaptacao.family_waitlist_pg import FamilyWaitlistPG, JOIN
from nexus_adaptacao.family_pilot_pg import _digest,MOTIVE,VISIT,EXAMS
from nexus_adaptacao.google_oauth_pg_storage import EnvelopeCipher

KEY=b'd'*32;INDEX=b'i'*32;ENC=b'e'*32

class Cursor:
 def __init__(self,f):self.f=f;self.row=None;self.rowcount=0
 def execute(self,sql,args=()):
  f=self.f;s=' '.join(sql.split());self.row=None;self.rowcount=0
  if s.startswith('SELECT role,consent_confirmed'):self.row=('PAI',f.consent)
  elif s.startswith('SELECT source_event,state,config_sha'):self.row=(f.event,f.state,'c'*64)
  elif s.startswith('SELECT stage,motive'):self.row=tuple(f.session)
  elif s.startswith('INSERT INTO nexus_family_waitlist_recipients'):
   if f.stored is None:f.stored=args[3:];self.rowcount=1
  elif s.startswith('SELECT recipient_ref,source_event'):self.row=f.stored
  else:raise AssertionError('Unexpected fixture SQL '+s)
 def fetchone(self):return self.row

class Tests(unittest.TestCase):
 def setUp(self):
  self.now=datetime(2026,11,2,10,tzinfo=timezone.utc);self.open=self.now-timedelta(minutes=10);self.close=self.now+timedelta(minutes=110)
  self.sender='5511999999999';self.contact=_digest(KEY,'family_contact','clinic',self.sender)
  self.event=_digest(KEY,'family_pilot_event','clinic','message','wamid.synthetic-join','')
  self.state='active';self.consent=True;self.stored=None
  self.session=['slots',MOTIVE['1'],VISIT['1'],EXAMS['2'],None,None,None]
  self.w=FamilyWaitlistPG(provider=NS(connect=lambda:None),clinic='clinic',run_id='run',still_active=lambda:True,refresh=lambda*a:None,enabled=True)
  self.w._window=lambda cur:dict(database_now=self.now,opens_at=self.open,closes_at=self.close)
  self.w._configuration=lambda cur:(None,None,'c'*64)
  self.w._busy=lambda cur,contact:False
  self.cipher=EnvelopeCipher(NS(active=lambda:('synthetic-recipient-key',ENC),get=lambda kid:ENC))
  self.a=FamilyWaitlistRecipientPG(waitlist=self.w,digest_key=KEY,cipher=self.cipher,index_key=INDEX,enabled=True)
  self.cur=Cursor(self)
  self.parsed=dict(kind='message',input_kind='text',body=JOIN,sender=self.sender,provider_id='wamid.synthetic-join',provider_timestamp=str(int(self.now.timestamp())))
  for target in ('socket.socket','socket.create_connection'):
   p=patch(target,side_effect=AssertionError('Network forbidden'));m=p.start();self.addCleanup(p.stop);self.addCleanup(m.assert_not_called)
 def enroll(self):return self.a.enroll(self.cur,parsed=self.parsed,clinic='clinic',contact=self.contact,event=self.event)
 def resolve(self,**kw):return self.a.resolve(self.cur,**(dict(clinic='clinic',run='run',contact=self.contact)|kw))
 def test_real_cipher_roundtrip_binds_current_patient_without_plaintext_storage(self):
  ref=self.enroll();binding=self.resolve()
  self.assertEqual(binding.recipient_ref,ref);self.assertEqual(binding.sender,self.sender)
  self.assertEqual(binding.expires_at,self.close);self.assertNotIn(self.sender,repr(binding));self.assertNotIn(self.sender,repr(self.a))
  self.assertNotIn(self.sender.encode(),self.stored[-1]);self.assertNotIn(self.sender,self.stored)
 def test_default_off_and_wrong_tenant_run_contact_denied(self):
  self.a.enabled=False
  with self.assertRaises(PermissionError):self.enroll()
  self.assertIsNone(self.stored);self.a.enabled=True;self.enroll()
  for kw in (dict(clinic='other'),dict(run='other'),dict(contact='f'*64)):
   with self.subTest(kw=kw),self.assertRaises(PermissionError):self.resolve(**kw)
 def test_withdrawal_consent_session_and_source_changes_revoke(self):
  self.enroll();self.state='left'
  with self.assertRaises(PermissionError):self.resolve()
  self.state='active';self.consent=False
  with self.assertRaises(PermissionError):self.resolve()
  self.consent=True;self.session[1]='changed'
  with self.assertRaises(PermissionError):self.resolve()
  self.session[1]=MOTIVE['1'];self.event='a'*64
  with self.assertRaises(PermissionError):self.resolve()
 def test_expiry_and_redelivery_never_extend_custody(self):
  self.enroll();original=self.stored;self.now+=timedelta(seconds=10);self.enroll();self.assertEqual(original,self.stored)
  self.now=self.close
  with self.assertRaises(PermissionError):self.resolve()
 def test_authenticated_metadata_and_explicit_join_required(self):
  for field,value in [('provider_timestamp',None),('provider_timestamp',str(int((self.now+timedelta(seconds=1)).timestamp()))),('provider_timestamp',str(int((self.open-timedelta(seconds=1)).timestamp()))),('body','hello'),('input_kind','button_reply'),('sender','5511888888888'),('provider_id','wamid.wrong')]:
   old=self.parsed[field];self.parsed[field]=value
   with self.subTest(field=field,value=value),self.assertRaises(PermissionError):self.enroll()
   self.assertIsNone(self.stored);self.parsed[field]=old
 def test_envelope_tampering_and_independent_keys_fail_closed(self):
  self.enroll();self.stored=(*self.stored[:-1],b'X'+self.stored[-1][1:])
  with self.assertRaises(RuntimeError):self.resolve()
  with self.assertRaises(ValueError):FamilyWaitlistRecipientPG(waitlist=self.w,digest_key=KEY,cipher=self.cipher,index_key=KEY)
  self.cipher._provider=NS(active=lambda:('bad',INDEX),get=lambda kid:INDEX)
  with self.assertRaises(PermissionError):self.resolve()

if __name__=='__main__':unittest.main()
