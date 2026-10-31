import unittest
from datetime import datetime,timedelta,timezone
from types import SimpleNamespace
from nexus_adaptacao.calendar_write_candidate import WriteIntent
from nexus_adaptacao.pilot_cancel_worker_v3 import CancelCommand
from nexus_adaptacao.family_cancel_notice_pg import FamilyCancelNoticePG
from nexus_adaptacao.google_create_origin_release import CreateOriginReleaseV1,_canonical

class Cursor:
    connection=SimpleNamespace(autocommit=False)
    rowcount=1
    def __init__(self,lineage,source):self.lineage=lineage;self.source=source;self.calls=[]
    def execute(self,sql,args=()):
        self.calls.append((sql,args))
        self.result=self.lineage if 'FROM morpheus_changes_v1.operations' in sql else self.source
    def fetchone(self):return self.result

class NoticeTests(unittest.TestCase):
    def setUp(self):
        now=datetime(2026,10,30,12,tzinfo=timezone.utc)
        self.i=WriteIntent('clinic','calendar','professional','unit','booking','operation','cancel',now,now+timedelta(minutes=30),'"etag"')
        self.cmd=CancelCommand(None,self.i,'a'*64,'b'*64)
        r=_canonical(CreateOriginReleaseV1('operation',0,1,'c'*64,None,'d'*64,self.i.event_id,None,'cancelled'))
        self.row=('applied','cancel',3,self.i.fingerprint,'a'*64,'b'*64,'c'*64,'d'*64,False,None,1,
                  self.i.event_id,1,self.i.event_id,None,0,'c'*64,None,'d'*64,3,'cancelled',r)
        self.c=Cursor(self.row,('',None,'none',True,'PAI'))
        self.adapter=FamilyCancelNoticePG(contact_digest='e'*64,enabled=True)
    def test_queues_only_existing_source_after_applied_lineage(self):
        self.assertTrue(self.adapter(self.c,self.cmd))
        sql,args=self.c.calls[-1]
        self.assertTrue(sql.startswith('UPDATE nexus_family_pilot_events'))
        self.assertEqual(args[1:],('clinic','a'*64,'e'*64))
        self.assertFalse(any(s.startswith(('INSERT','CREATE','COMMIT','DELETE')) for s,_ in self.c.calls))
    def test_unknown_or_mismatched_lineage_never_queues(self):
        for index,value in ((0,'unknown'),(4,'f'*64),(8,True),(10,True),(15,1),(20,'held')):
            row=list(self.row);row[index]=value;self.c.lineage=tuple(row);self.c.calls=[]
            with self.subTest(index=index),self.assertRaises(ValueError):self.adapter(self.c,self.cmd)
            self.assertFalse(any(s.startswith('UPDATE') for s,_ in self.c.calls))
    def test_attempted_unknown_or_nonconsenting_source_never_reset(self):
        for source in (('',None,'unknown',True,'PAI'),('',None,'attempted',True,'PAI'),
                       ('',None,'none',False,'PAI'),('',None,'none',True,'MAE')):
            self.c.source=source;self.c.calls=[]
            with self.subTest(source=source),self.assertRaises(ValueError):self.adapter(self.c,self.cmd)
            self.assertFalse(any(s.startswith('UPDATE') for s,_ in self.c.calls))
    def test_disabled_or_failed_cas_propagates(self):
        with self.assertRaises(ValueError):FamilyCancelNoticePG(contact_digest='e'*64)(self.c,self.cmd)
        self.assertEqual(self.c.calls,[])
        self.c.rowcount=0
        with self.assertRaises(ValueError):self.adapter(self.c,self.cmd)
