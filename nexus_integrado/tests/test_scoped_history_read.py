"""Synthetic contract fixtures only. No persistent history, SQL DB or menu activation."""
import io,unittest
from contextlib import redirect_stdout,redirect_stderr
from dataclasses import replace,asdict
from datetime import datetime,timedelta,timezone
from types import SimpleNamespace as NS
from unittest.mock import Mock,patch
from nexus_adaptacao import scoped_history_read as m

class Tests(unittest.TestCase):
    def setUp(self):
        self.now=datetime(2026,10,31,tzinfo=timezone.utc)
        self.scope=m.HistoryScope('clinic','professional','d'*64,'patient')
        self.request=m.HistoryRequest(self.scope,frozenset(['motivo_informado']))
        self.grant=m.HistoryAuthorization(self.scope,self.request.fields,frozenset(['appointment']),
            'assignment','consent',1,self.now-timedelta(hours=1),self.now+timedelta(hours=1),True,True)
        self.entry=m.HistoryEntry('clinic','professional','patient','appointment','entry','motivo_informado',
            'relato ficticio','paciente',self.now-timedelta(days=1))
        self.cur=NS(connection=NS(autocommit=False),execute=Mock(),fetchone=Mock(return_value=('read committed',)))
        self.auth=Mock(return_value=self.grant)
        self.source=NS(available_in_transaction=Mock(return_value=True),read_in_transaction=Mock(return_value=(self.entry,)))
        self.reader=m.ScopedHistoryReader(authorize=self.auth,source=self.source,clock=lambda:self.now,enabled=True)
        self.no_sqlite=patch('sqlite3.connect',side_effect=AssertionError('SQLite forbidden')).start();self.addCleanup(patch.stopall)
    def read(self,request=None):return self.reader.read_in_transaction(self.cur,request or self.request)
    def test_minimized_origin_labeled_repeatable_read_without_audit_or_write(self):
        a=self.read();b=self.read();self.assertEqual(a,b)
        self.assertEqual(set(asdict(a.items[0])),{'field','content','source','occurred_at'})
        self.assertEqual(a.items[0].source,'paciente');self.assertIn('separado',a.notice)
        self.source.read_in_transaction.assert_called_with(self.cur,self.request,self.grant,limit=21)
        self.assertEqual(self.auth.call_count,4)
        self.assertNotIn('relato ficticio',repr(a));self.assertNotIn('patient',repr(self.entry));self.no_sqlite.assert_not_called()
        self.assertTrue(all(call.args==('SHOW transaction_isolation',) for call in self.cur.execute.call_args_list))
    def test_default_off_missing_source_missing_binding_and_role_only_denied(self):
        with self.assertRaises(m.HistoryUnavailable):m.ScopedHistoryReader(authorize=self.auth).read_in_transaction(self.cur,self.request)
        self.auth.assert_not_called()
        with self.assertRaises(m.HistoryUnavailable):m.ScopedHistoryReader(authorize=self.auth,clock=lambda:self.now,enabled=True).read_in_transaction(self.cur,self.request)
        for bad in (None,'MEDICO',NS(role='MEDICO'),replace(self.grant,assignment_ref=''),replace(self.grant,consent_ref='')):
            self.auth.return_value=bad
            with self.assertRaises(m.HistoryUnavailable):self.read()
        self.source.read_in_transaction.assert_not_called()
    def test_foreign_clinic_professional_patient_doctor_purpose_rejected_before_source(self):
        for key,value in (('clinic','other'),('professional','other'),('patient_ref','other'),('doctor_contact','e'*64),('purpose','audit')):
            self.auth.return_value=replace(self.grant,scope=replace(self.scope,**{key:value}))
            with self.subTest(key=key),self.assertRaises(m.HistoryUnavailable):self.read()
        self.source.read_in_transaction.assert_not_called()
    def test_field_escalation_audit_and_prontuario_excluded(self):
        for field in ('exames_trazidos','events','actor','nota_prontuario'):
            with self.subTest(field=field),self.assertRaises(m.HistoryUnavailable):self.read(replace(self.request,fields=frozenset([field])))
        self.source.read_in_transaction.assert_not_called()
    def test_source_mismatch_duplicate_overflow_or_extra_data_fails_whole_read(self):
        cases=[(replace(self.entry,**{key:value}),) for key,value in (
            ('clinic','other'),('professional','other'),('patient_ref','other'),('appointment_ref','other'),
            ('field','exames_previstos'),('source','unknown'),('occurred_at',self.now+timedelta(seconds=1)))]
        cases.extend([(self.entry,self.entry),tuple(replace(self.entry,entry_ref='entry'+str(i)) for i in range(21)),(dict(asdict(self.entry),audit='secret'),)])
        for rows in cases:
            self.source.read_in_transaction.return_value=rows
            with self.assertRaises(m.HistoryUnavailable):self.read()
    def test_revocation_expiry_revision_change_after_read_never_returns_content(self):
        for changed in (replace(self.grant,consent_confirmed=False),replace(self.grant,authorized=False),replace(self.grant,revision=2),replace(self.grant,valid_until=self.now)):
            self.auth.side_effect=[self.grant,changed]
            with self.assertRaises(m.HistoryUnavailable):self.read()
    def test_absence_is_distinct_from_authorized_empty_and_errors_are_sanitized(self):
        self.source.read_in_transaction.return_value=()
        self.assertEqual(self.read().items,())
        self.source.read_in_transaction.side_effect=RuntimeError('SENSITIVE_SYNTHETIC_RECORD')
        log=io.StringIO()
        with redirect_stdout(log),redirect_stderr(log),self.assertRaises(m.HistoryUnavailable) as error:self.read()
        self.assertNotIn('SENSITIVE',str(error.exception));self.assertEqual(log.getvalue(),'')
