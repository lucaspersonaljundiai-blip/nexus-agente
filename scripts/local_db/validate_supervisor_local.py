"""Authenticated supervisor + signed booking on exclusive PG; providers simulated."""
import argparse,json
from pathlib import Path
from ephemeral_local import ephemeral_database,maintenance
from synthetic_calendar_authority import synthetic_authority
from validate_calendar_local import journey
from validate_professional_notice_local import validate_checks

def main():
 parser=argparse.ArgumentParser(description=__doc__)
 parser.add_argument('--case',choices=('create','cancel','reschedule','notice-recovery'),default='create')
 case=parser.parse_args().case
 cfg=json.loads(Path('/home/lucas/.config/nexus/pilot.json').read_text())
 with ephemeral_database(cfg['NEXUS_GOOGLE_ENROLLMENT_POSTGRES_DSN']) as (dsn,database):
  with synthetic_authority(dsn,database,changes=case!='create') as (provider,calls,connect,snapshot,policies,vault):
   checks=journey(dsn,database,provider,connect,calls,snapshot,policies,vault,
    professional_notice=True,supervised=True,
    lifecycle=case if case in ('cancel','reschedule') else None,
    notice_recovery=case=='notice-recovery')
   validate_checks(checks)
   if case=='notice-recovery':
    assert all(checks.get(k) is True for k in (
     'unclaimed_notice_boundary_failure_preserves_patient_confirmation',
     'notice_recovery_default_off_has_no_effects',
     'signed_redelivery_recovers_only_unclaimed_professional_notice',
     'notice_recovery_does_not_repeat_google_or_patient',
     'notice_recovery_enabled_replay_does_not_repeat_attempt'))
   assert all(checks.get(k) is True for k in ('authenticated_start_csrf_and_session_real_pg',
    'webhook_unavailable_before_start','supervised_consumer_completed_signed_journey',
    'authenticated_stop_consumer_terminated'))
 assert maintenance("SELECT count(*) FROM pg_database WHERE datname='"+database+"';")=='0'
 print(json.dumps({'case':case,'checks':checks,'sql':'REAL_POSTGRESQL','authority':'SYNTHETIC_FIXTURES',
  'google_and_meta':'SIMULATED','supervisor_start_called':True,'supervisor_stopped':True,
  'persistent_database_written':False,'exclusive_database_removed':True,
  'real_provider_calls':0,'real_integrated_acceptance':False,
  'ingress_transport':'IN_PROCESS_WSGI',
  'limitations':['synthetic_authority_and_providers','first_change_only',
   'uncertain_change_replay_requires_reconciliation','no_professional_notice_for_changes',
   'notice_recovery_requires_signed_redelivery_before_expiry',
   'fault_injection_not_os_process_restart']},sort_keys=True))

if __name__=='__main__':
 try:main()
 except Exception as exc:
  print(json.dumps({'pass':False,'error_type':type(exc).__name__}))
  raise SystemExit(1) from None
