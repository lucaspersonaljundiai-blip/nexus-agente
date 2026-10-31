"""Signed synthetic envelopes and DBAPI doubles, no real identity/DB/network."""
import unittest,json,hmac,hashlib,copy
from datetime import datetime,timedelta,timezone
from dataclasses import replace
from types import SimpleNamespace as NS
from unittest.mock import Mock
from nexus_adaptacao import patient_history_report_pg as m
from nexus_adaptacao.family_pilot_pg import _digest

KEY=b'synthetic-history-key-1234567890123456';SECRET=b'synthetic-meta-secret-123456789012345';PHONE='1368227223044885';SENDER='5511999999999'
class Cursor:
    connection=NS(autocommit=False)
    def __init__(self):self.now=datetime(2026,10,31,tzinfo=timezone.utc);self.rows={};self.calls=[];self.result=None;self.consent=True;self.missing=False
    def execute(self,sql,args=()):
        self.calls.append((sql,args));self.result=None
        if sql=='SHOW transaction_isolation':self.result=('read committed',)
        elif sql=='SELECT CLOCK_TIMESTAMP()':self.result=(self.now,)
        elif sql.startswith('SELECT p.verified'):self.result=(True,self.consent,'appointment')
        elif sql.startswith('SELECT recorded_at'):self.result=None if self.missing else (self.now-timedelta(seconds=1),)
        elif sql.startswith('INSERT INTO nexus_history_entries_v1'):
            if args[4] not in self.rows:self.rows[args[4]]=args;self.result=(args[4],)
        elif sql.startswith('SELECT clinic_id,professional_id'):self.result=self.rows.get(args[1])
    def fetchone(self):return self.result
class Tests(unittest.TestCase):
    def setUp(self):
        self.cur=Cursor();self.binding=m.ReportBinding('clinic','professional','patient',_digest(KEY,'family_contact','clinic',SENDER),'appointment')
        self.proof=m.PatientReportAuthority(self.binding,m.PURPOSE,frozenset(['motivo_informado']),'identity','consent',1,self.cur.now+timedelta(hours=1),True,True,True)
        self.identity=NS(resolve_in_transaction=Mock(return_value=self.proof))
        self.writer=m.PatientHistoryReportPG(binding=self.binding,identity=self.identity,enabled=True)
    def raw(self,body='RELATO motivo_informado: relato sintetico',sender=SENDER):
        return json.dumps({'object':'whatsapp_business_account','entry':[{'changes':[{'field':'messages','value':{'messaging_product':'whatsapp','metadata':{'phone_number_id':PHONE},'messages':[{'from':sender,'id':'wamid.synthetic.report','type':'text','text':{'body':body}}]}}]}]}).encode()
    def stage(self,raw=None,signature=None):
        raw=raw or self.raw();signature=signature or 'sha256='+hmac.new(SECRET,raw,hashlib.sha256).hexdigest()
        before=copy.deepcopy(self.cur.rows)
        try:return self.writer.stage_in_transaction(self.cur,raw=raw,signature=signature,app_secret=SECRET,phone_id=PHONE,digest_key=KEY)
        except Exception:self.cur.rows=before;raise # caller transaction rollback double
    def test_signed_exact_report_replay_and_no_audit_or_commit(self):
        self.assertEqual(self.stage(),m.StagedReport(True));self.assertEqual(self.stage(),m.StagedReport(False))
        self.assertEqual(len(self.cur.rows),1);row=next(iter(self.cur.rows.values()))
        self.assertEqual(row[5:8],('motivo_informado','relato sintetico','paciente'));self.assertIs(row[-1],True)
        self.assertFalse(any(sql.startswith(('COMMIT','UPDATE','DELETE')) or 'audit' in sql for sql,_ in self.cur.calls))
    def test_tampered_signature_other_sender_invalid_field_and_no_auto_briefing(self):
        for raw,signature in ((self.raw(),'sha256='+'0'*64),(self.raw(sender='5511888888888'),None),(self.raw('RELATO nota_prontuario: teste'),None),(self.raw('Motivo: teste\nConsulta: retorno\nExames: nao'),None)):
            with self.assertRaises(m.ReportUnavailable):self.stage(raw,signature)
        self.assertFalse(self.cur.rows)
    def test_default_identity_and_role_or_read_grant_never_authorize_write(self):
        self.writer=m.PatientHistoryReportPG(binding=self.binding,enabled=True)
        with self.assertRaises(m.ReportUnavailable):self.stage()
        for proof in ('MEDICO',NS(role='PAI'),replace(self.proof,purpose='professional_history_read'),replace(self.proof,titular_authenticated=False),replace(self.proof,binding=replace(self.binding,patient_ref='other'))):
            self.writer=m.PatientHistoryReportPG(binding=self.binding,identity=NS(resolve_in_transaction=lambda *a,**k:proof),enabled=True)
            with self.assertRaises(m.ReportUnavailable):self.stage()
        self.assertFalse(self.cur.rows)
    def test_changed_signed_content_same_event_never_overwrites(self):
        self.stage();before=copy.deepcopy(self.cur.rows)
        with self.assertRaises(m.ReportUnavailable):self.stage(self.raw('RELATO motivo_informado: outro relato'))
        self.assertEqual(before,self.cur.rows)
    def test_revocation_after_insert_rolls_back_and_missing_event_or_consent_denied(self):
        self.identity.resolve_in_transaction.side_effect=[self.proof,replace(self.proof,consent_confirmed=False)]
        with self.assertRaises(m.ReportUnavailable):self.stage()
        self.assertFalse(self.cur.rows)
        self.identity.resolve_in_transaction.side_effect=None
        self.cur.consent=False
        with self.assertRaises(m.ReportUnavailable):self.stage()
        self.cur.consent=True;self.cur.missing=True
        with self.assertRaises(m.ReportUnavailable):self.stage()
        self.assertFalse(self.cur.rows)
