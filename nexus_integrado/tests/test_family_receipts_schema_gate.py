"""PG catalog/transaction fakes only; no PostgreSQL, provider or real authority."""
from copy import deepcopy
import json
import sys
import types
import unittest
from unittest.mock import Mock,patch
from urllib.error import URLError
from nexus_adaptacao import family_pilot_receipts as ledger
from nexus_adaptacao import family_pilot_send_once as sender
from nexus_adaptacao import family_pilot_pg as ingress
from nexus_adaptacao import family_pilot_report as report

REF='nexus_family_reply_refs';RECEIPT='nexus_family_reply_receipts'
def catalog():
    columns=[(table,'r',column,'text',True,'','') for table,names in
             ((REF,('clinic_id','provider_ref','event_digest')),
              (RECEIPT,('clinic_id','provider_ref','provider_state'))) for column in names]
    def constraint(table,kind,names,foreign=False,target=(),definition=''):
        return (table,kind,list(names),True,False,False,True,foreign,list(target),'a','a',definition)
    constraints=[constraint(REF,'p',('clinic_id','provider_ref')),
        constraint(REF,'u',('clinic_id','event_digest')),
        constraint(REF,'f',('clinic_id','event_digest'),True,('clinic_id','event_digest')),
        constraint(RECEIPT,'p',('clinic_id','provider_ref','provider_state')),
        constraint(RECEIPT,'c',('provider_state',),definition="CHECK ((provider_state = ANY (ARRAY['sent'::text, 'delivered'::text, 'read'::text, 'failed'::text])))")]
    return columns,constraints

def schema_steps(columns=None,constraints=None):
    expected_columns,expected_constraints=catalog()
    return [('FROM nexus_family_reply_refs LIMIT 0',None),('FROM nexus_family_reply_receipts LIMIT 0',None),
            ('FROM pg_catalog.pg_class c',expected_columns if columns is None else columns),
            ('FROM pg_catalog.pg_constraint k',expected_constraints if constraints is None else constraints)]

class Cursor:
    def __init__(self,steps):self.steps=list(steps);self.calls=[];self.result=None;self.rowcount=1
    def __enter__(self):return self
    def __exit__(self,*args):return False
    def execute(self,sql,params=()):
        self.calls.append((sql,params))
        if not self.steps:raise AssertionError('Unexpected SQL')
        expected,result=self.steps.pop(0)
        if expected not in sql:raise AssertionError('Wrong SQL stage')
        if isinstance(result,Exception):raise result
        self.result=result
    def fetchone(self):return self.result
    def fetchall(self):return self.result

class Connection:
    def __init__(self,steps,ack_error=False):self.cur=Cursor(steps);self.commits=0;self.rollbacks=0;self.ack_error=ack_error
    def __enter__(self):return self
    def __exit__(self,kind,*args):
        if kind:self.rollbacks+=1;return False
        self.commits+=1
        if self.cur.steps:raise AssertionError('Expected SQL not reached')
        if self.ack_error:raise RuntimeError('Synthetic uncertain ACK')
    def cursor(self):return self.cur

class ReceiptSchemaGateTests(unittest.TestCase):
    def setUp(self):
        self.env={'NEXUS_META_FAMILY_PILOT_ENABLED':'1','NEXUS_META_FAMILY_PILOT_SEND_ENABLED':'1',
            'NEXUS_META_FAMILY_SEND_APPROVED':'1','NEXUS_FAMILY_SEND_ALLOWED_ROLE':'PAI',
            'NEXUS_META_TEST_PHONE_NUMBER_ID':'1368227223044885','NEXUS_META_EVENT_DIGEST_KEY':'k'*32,
            'NEXUS_META_ACCESS_TOKEN':'t'*32,'NEXUS_META_GRAPH_VERSION':'v22.0','NEXUS_META_POSTGRES_DSN':'postgresql://fixture.invalid/lab'}
        self.event={'kind':'status','sender':'5511999999999','provider_id':'wamid.FIXTURE','status':'delivered'}
    def send(self):return sender.send_prepared_reply_once(self.env,clinic_id='lab',sender=self.event['sender'],event_digest='b'*64)
    def ingest(self):return ingress.ingest_pilot_message(b'fixture',clinic_id='lab',digest_key=b'k'*32,
                        test_phone_number_id='1368227223044885',dsn=self.env['NEXUS_META_POSTGRES_DSN'])
    def test_valid_catalog_is_exact_readonly_resolved_relations(self):
        cur=Cursor(schema_steps());ledger.verify_schema(cur);self.assertEqual([],cur.steps)
        self.assertTrue(all(sql.lstrip().startswith('SELECT ') for sql,_ in cur.calls))
        self.assertIn("to_regclass('nexus_family_reply_refs')",cur.calls[2][0])
        self.assertIn('i.indpred IS NULL',cur.calls[3][0]);self.assertIn('k.confrelid=pg_catalog.to_regclass',cur.calls[3][0])
    def test_column_type_nullability_relation_and_constraint_negatives(self):
        cols,cons=catalog()
        for index,value in ((1,'v'),(3,'character varying'),(4,False),(5,'s'),(6,'a')):
            bad=deepcopy(cols);row=list(bad[0]);row[index]=value;bad[0]=tuple(row)
            cur=Cursor(schema_steps(columns=bad)[:3])
            with self.assertRaises(ledger.ReceiptSchemaUnavailable):ledger.verify_schema(cur)
            self.assertEqual(3,len(cur.calls))
        for index,value in ((2,['provider_ref','clinic_id']),(3,False),(4,True),(5,True),(6,False)):
            bad=deepcopy(cons);row=list(bad[0]);row[index]=value;bad[0]=tuple(row)
            with self.assertRaises(ledger.ReceiptSchemaUnavailable):ledger.verify_schema(Cursor(schema_steps(constraints=bad)))
        for i,index,value in ((2,7,False),(2,8,['event_digest','clinic_id']),(2,10,'c'),(4,11,'CHECK (true)')):
            bad=deepcopy(cons);row=list(bad[i]);row[index]=value;bad[i]=tuple(row)
            with self.assertRaises(ledger.ReceiptSchemaUnavailable):ledger.verify_schema(Cursor(schema_steps(constraints=bad)))
        for bad in ([],cons[:-1],cons+[cons[0]]):
            with self.assertRaises(ledger.ReceiptSchemaUnavailable):ledger.verify_schema(Cursor(schema_steps(constraints=bad)))
    def test_missing_or_incompatible_schema_blocks_all_three_entries_before_effects(self):
        for steps in ([('FROM nexus_family_reply_refs LIMIT 0',RuntimeError('SECRET relation missing'))],schema_steps(constraints=[])):
            for entry in ('send','ingest','report'):
                with self.subTest(entry=entry):
                    db=Connection(steps);connect=Mock(return_value=db);http=Mock()
                    with patch.dict(sys.modules,{'psycopg':types.SimpleNamespace(connect=connect)}),patch.object(sender.urllib.request,'build_opener',http),patch.object(ingress,'_parse',return_value=self.event):
                        with self.assertRaises(ledger.ReceiptSchemaUnavailable) as caught:
                            if entry=='report':report.prepare_family_report(db.cur,'lab')
                            else:getattr(self,entry)()
                    self.assertNotIn('SECRET',str(caught.exception));http.assert_not_called()
                    self.assertTrue(all(q.lstrip().startswith('SELECT ') for q,_ in db.cur.calls))
                    if entry!='report':self.assertEqual(1,db.rollbacks);self.assertEqual(0,db.commits)
    def test_varchar_receipt_state_fixture_blocks_send_and_ingress_with_rollback(self):
        columns,_=catalog()
        columns=[row[:3]+('character varying(16)',)+row[4:]
                 if row[0]==RECEIPT and row[2]=='provider_state' else row
                 for row in columns]
        for entry in ('send','ingest'):
            with self.subTest(entry=entry):
                db=Connection(schema_steps(columns=columns)[:3]);http=Mock()
                with patch.dict(sys.modules,{'psycopg':types.SimpleNamespace(connect=Mock(return_value=db))}),patch.object(sender.urllib.request,'build_opener',http),patch.object(ingress,'_parse',return_value=self.event):
                    with self.assertRaises(ledger.ReceiptSchemaUnavailable):getattr(self,entry)()
                http.assert_not_called()
                self.assertEqual([],db.cur.steps)
                self.assertEqual(1,db.rollbacks);self.assertEqual(0,db.commits)
                self.assertTrue(all(q.lstrip().startswith('SELECT ') for q,_ in db.cur.calls))

    def test_sender_dml_only_schema_valid_claim_before_single_http_unknown(self):
        first=Connection(schema_steps()+[('SELECT e.reply_text',('synthetic reply','queued')),('UPDATE nexus_family_pilot_events',None)])
        second=Connection([('UPDATE nexus_family_pilot_events',None)])
        connect=Mock(side_effect=[first,second]);opener=Mock()
        def network(*args,**kwargs):
            self.assertEqual(1,first.commits);raise URLError('synthetic uncertain result')
        opener.open.side_effect=network
        with patch.dict(sys.modules,{'psycopg':types.SimpleNamespace(connect=connect)}),patch.object(sender.urllib.request,'build_opener',return_value=opener):result=self.send()
        self.assertFalse(result['retry_allowed']);self.assertFalse(result['meta_accepted']);self.assertEqual(1,result['external_attempts'])
        self.assertEqual(1,opener.open.call_count);self.assertEqual(1,second.commits)
        self.assertTrue(all(q.lstrip().startswith(('SELECT ','UPDATE ','INSERT ')) for db in (first,second) for q,_ in db.cur.calls))
    def test_uncertain_claim_commit_prevents_http_and_no_retry(self):
        first=Connection(schema_steps()+[('SELECT e.reply_text',('synthetic reply','queued')),('UPDATE nexus_family_pilot_events',None)],ack_error=True)
        connect=Mock(return_value=first)
        with patch.dict(sys.modules,{'psycopg':types.SimpleNamespace(connect=connect)}),patch.object(sender.urllib.request,'build_opener') as http:
            with self.assertRaises(RuntimeError):self.send()
            http.assert_not_called();self.assertEqual(1,connect.call_count)
    def test_signed_status_ingress_keeps_receipt_before_duplicate_ack_dml_only(self):
        steps=schema_steps()+[('SELECT role,consent_confirmed',('PAI',True)),
            ('INSERT INTO nexus_family_reply_receipts',None),('SELECT event_digest FROM nexus_family_reply_refs',None),
            ('SELECT provider_state FROM nexus_family_reply_receipts',[('delivered',)]),
            ('SELECT reply_text FROM nexus_family_pilot_events',('',))]
        db=Connection(steps)
        with patch.dict(sys.modules,{'psycopg':types.SimpleNamespace(connect=Mock(return_value=db))}),patch.object(ingress,'_parse',return_value=self.event):result=self.ingest()
        self.assertTrue(result['ack_authorized']);self.assertFalse(result['new']);self.assertEqual(1,db.commits)
        self.assertFalse(result['receipt']['delivery_confirmed']);self.assertFalse(result['receipt']['retry_allowed'])
        self.assertTrue(all(q.lstrip().startswith(('SELECT ','INSERT ')) for q,_ in db.cur.calls))
    def test_report_and_phase_preinstalled_are_readonly_and_missing_fails(self):
        from nexus_adaptacao.family_pilot_window import phase
        steps=schema_steps()+[('SELECT opens_at,closes_at',None),
            ('SELECT role,consent_confirmed',[]),('SELECT role,slot_id',[]),
            ('SELECT delivery_state,COUNT(*)',[]),('SELECT outcome,COUNT(*)',[]),
            ('SELECT provider_state,COUNT(*)',[]),('SELECT COUNT(DISTINCT r.event_digest)',(0,0,0,0)),
            ('SELECT opens_at,closes_at',None)]
        cur=Cursor(steps);result=report.prepare_family_report(cur,'lab')
        self.assertEqual('unscheduled',result['window']['status']);self.assertEqual([],cur.steps)
        self.assertTrue(all(q.lstrip().startswith('SELECT ') for q,_ in cur.calls))
        cur=Cursor([('SELECT opens_at,closes_at',RuntimeError('Missing window'))])
        with self.assertRaises(RuntimeError):phase(cur,'lab')
        self.assertEqual(1,len(cur.calls));self.assertTrue(cur.calls[0][0].startswith('SELECT '))

    def test_migration_explicit_complete_order_and_no_automatic_authority(self):
        cur=Mock()
        with self.assertRaises(PermissionError):ledger.install_pilot_runtime_schema(cur,confirmation='yes')
        cur.execute.assert_not_called()
        with patch.object(ledger,'verify_schema') as verify:
            ledger.install_pilot_runtime_schema(cur,confirmation='INSTALL_FICTIONAL_PILOT_RUNTIME_SCHEMA')
        sql=[call.args[0] for call in cur.execute.call_args_list]
        self.assertEqual(8,len(sql));self.assertTrue(all(q.startswith('CREATE TABLE IF NOT EXISTS') for q in sql))
        self.assertIn('nexus_family_pilot_events',sql[2]);self.assertIn('nexus_family_reply_refs',sql[6]);verify.assert_called_once_with(cur)
        for forbidden in ('GRANT ','CREATE ROLE','INSERT ','UPDATE ','DELETE '):self.assertNotIn(forbidden,' '.join(sql))

if __name__=='__main__':unittest.main()
