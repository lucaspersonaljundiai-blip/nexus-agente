"""Explicit disposable-PostgreSQL rehearsal; no actual provider or server START.

Run with the existing local venv and sudo on the PC, like the sibling official
local validators. The private file remains local; only sanitized results print.
"""
import argparse
import json
from pathlib import Path

from ephemeral_local import ephemeral_database, maintenance

REQUIRED_CHECKS=frozenset({
    'one_confirmed_booking_google_event_and_shared_hold',
    'patient_receipt_correlated','confirmation_replay_no_extra_event_or_send',
    'professional_send_after_durable_applied_and_patient_acceptance',
    'professional_receipt_durable_before_ack',
    'professional_signed_receipt_same_create_operation',
    'distinct_patient_and_professional_recipients',
    'fictional_briefing_collected_before_offer','fictional_briefing_persisted_in_booking',
})


def validate_checks(checks):
    if (type(checks) is not dict or not REQUIRED_CHECKS.issubset(checks)
            or not all(value is True for value in checks.values())):
        raise RuntimeError('Professional rehearsal incomplete')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config',type=Path,
                        default=Path('/home/lucas/.config/nexus/pilot.json'))
    args=parser.parse_args()
    # Import existing authority fixtures only for this explicit opt-in runner.
    from synthetic_calendar_authority import synthetic_authority
    from validate_calendar_local import journey
    config=json.loads(args.config.read_text())
    private_dsn=config['NEXUS_GOOGLE_ENROLLMENT_POSTGRES_DSN']
    with ephemeral_database(private_dsn) as (dsn,database):
        with synthetic_authority(dsn,database) as dependencies:
            provider,calls,connect,snapshot,policies,vault=dependencies
            checks=journey(dsn,database,provider,connect,calls,snapshot,policies,vault,
                           professional_notice=True)
            validate_checks(checks)
    if maintenance("SELECT count(*) FROM pg_database WHERE datname='"+database+"';")!='0':
        raise RuntimeError('Disposable database retained')
    print(json.dumps({'checks':checks,'sql':'REAL_POSTGRESQL',
        'google_and_meta':'SIMULATED','authority':'SYNTHETIC_FIXTURES',
        'persistent_database_written':False,'exclusive_database_removed':True,
        'supervisor_start_called':False,'real_provider_calls':0,
        'real_integrated_acceptance':False},sort_keys=True))


if __name__=='__main__':
    try:main()
    except Exception as exc:
        # Never print exception messages, DSNs, private config or traceback.
        print(json.dumps({'pass':False,'error_type':type(exc).__name__}))
        raise SystemExit(1) from None
