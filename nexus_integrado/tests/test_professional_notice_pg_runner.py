"""Offline safety tests for the opt-in PG runner; no PostgreSQL execution."""
from contextlib import contextmanager
import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

SCRIPTS=Path(__file__).resolve().parents[2]/'scripts/local_db'
sys.path.insert(0,str(SCRIPTS))
import validate_calendar_local as calendar
import validate_professional_notice_local as runner

DATABASE='nexus_rehearsal_'+'c'*32
DSN='postgresql://nexus_pilot_runtime_v1:synthetic@127.0.0.1:5432/'+DATABASE+'?sslmode=require&require_auth=scram-sha-256'


class ProfessionalPGRunnerTests(unittest.TestCase):
    def test_operator_schema_refuses_persistent_or_injected_destination_before_io(self):
        for name in ['nexus_pilot_local','postgres',DATABASE+';DROP DATABASE anything',None]:
            with patch.object(calendar,'maintenance') as io_call, \
                    patch.object(calendar.Path,'read_text') as read:
                with self.assertRaises(ValueError):calendar.install_professional_structure(name)
                io_call.assert_not_called();read.assert_not_called()

    def test_operator_schema_requires_exact_existing_guard(self):
        for source in ['CREATE TABLE anything(x int);',
                       "current_database()<>'nexus_pilot_local' "*2]:
            with patch.object(calendar.Path,'read_text',return_value=source), \
                    patch.object(calendar,'maintenance') as io_call:
                with self.assertRaises(ValueError):calendar.install_professional_structure(DATABASE)
                io_call.assert_not_called()

    def test_operator_schema_retargets_only_disposable_database_in_transaction(self):
        with patch.object(calendar,'maintenance') as io_call:
            calendar.install_professional_structure(DATABASE)
        statement,target=io_call.call_args.args
        self.assertEqual(target,DATABASE)
        self.assertTrue(statement.startswith('BEGIN;'))
        self.assertTrue(statement.endswith('COMMIT;'))
        self.assertIn("current_database()<>'"+DATABASE+"'",statement)
        self.assertNotIn("current_database()<>'nexus_pilot_local'",statement)

    def test_unsupported_professional_recovery_or_nonboolean_never_installs(self):
        for value,recovery in [(True,True),('1',False),(1,False)]:
            with patch.object(calendar,'install_professional_structure') as install, \
                    patch.object(calendar,'maintenance') as io_call:
                with self.assertRaises(ValueError):
                    calendar.journey(DSN,DATABASE,None,None,[],None,None,None,
                                     professional_notice=value,lose_create_response=recovery)
                install.assert_not_called();io_call.assert_not_called()

    def test_notice_recovery_rejects_unsupported_modes_before_any_database_write(self):
        for options in [dict(notice_recovery='1'), dict(notice_recovery=1),
                        dict(notice_recovery=True),
                        dict(notice_recovery=True,professional_notice=True),
                        dict(notice_recovery=True,professional_notice=True,
                             supervised=True,lifecycle='cancel')]:
            with patch.object(calendar,'install_professional_structure') as install, \
                    patch.object(calendar,'maintenance') as maintenance:
                with self.assertRaises(ValueError):
                    calendar.journey(DSN,DATABASE,None,None,[],None,None,None,**options)
                install.assert_not_called();maintenance.assert_not_called()

    def test_success_requires_all_explicit_same_journey_checks(self):
        good=dict.fromkeys(runner.REQUIRED_CHECKS,True)
        runner.validate_checks(good)
        for bad in [{},{'unrelated':True},dict(good,patient_receipt_correlated=False),
                    dict(good,professional_signed_receipt_same_create_operation=1),None]:
            with self.assertRaises(RuntimeError):runner.validate_checks(bad)

    def test_runner_reports_success_only_after_context_cleanup_and_zero_database(self):
        events=[]
        @contextmanager
        def ephemeral(dsn):
            events.append('create');yield DSN,DATABASE;events.append('cleanup')
        @contextmanager
        def authority(dsn,database):
            yield (None,[],None,None,None,None)
        def maintenance(query):
            self.assertEqual(events,['create','cleanup'])
            self.assertIn(DATABASE,query)
            return '0'
        capture=io.StringIO()
        with patch.object(sys,'argv',['validator']), \
                patch.object(runner.Path,'read_text',return_value=json.dumps({'NEXUS_GOOGLE_ENROLLMENT_POSTGRES_DSN':'synthetic-private-dsn'})), \
                patch.object(runner,'ephemeral_database',ephemeral), \
                patch('synthetic_calendar_authority.synthetic_authority',authority), \
                patch.object(calendar,'journey',return_value=dict.fromkeys(runner.REQUIRED_CHECKS,True)) as journey, \
                patch.object(runner,'maintenance',side_effect=maintenance), \
                patch('sys.stdout',capture):
            runner.main()
        self.assertTrue(journey.call_args.kwargs['professional_notice'])
        result=json.loads(capture.getvalue())
        self.assertFalse(result['persistent_database_written'])
        self.assertFalse(result['real_integrated_acceptance'])
        self.assertEqual(result['real_provider_calls'],0)
        self.assertNotIn('synthetic-private-dsn',capture.getvalue())


if __name__=='__main__':unittest.main()
