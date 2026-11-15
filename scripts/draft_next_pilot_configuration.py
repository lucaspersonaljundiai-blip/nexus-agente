"""Pure proposed test service/scope content. Never connects, approves or writes.

The opening instant must be supplied explicitly. It is a preview parameter, not
a scheduled window. Actual config revision/digest/custody come from the reviewed
private approver after real approval; no invented approval references here.
"""
from datetime import datetime,timedelta,timezone
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'nexus_integrado'))
from nexus_adaptacao.google_approved_scheduling_content import ApprovedCandidateContent,ApprovedSchedulingContent
from nexus_adaptacao.google_approved_service_config_pg import ServiceConfigContent,_content_data

SERVICE='nexus-teste-operacional'


def draft(opens_at):
    if type(opens_at) is not datetime or opens_at.tzinfo is None or opens_at.utcoffset() is None:
        raise ValueError('Explicit timezone-aware preview time required')
    opens_at=opens_at.astimezone(timezone.utc)
    closes_at=opens_at+timedelta(hours=2)
    resources=frozenset({'agenda-piloto'})
    slots=tuple(ApprovedCandidateContent('pilot-slot-'+str(i+1),opens_at+timedelta(minutes=15*i),
        opens_at+timedelta(minutes=15*(i+1)),resources,'available') for i in range(8))
    scheduling=ApprovedSchedulingContent('teste-operacional',resources,0,True,True,
        frozenset({'teste-operacional'}),frozenset({SERVICE}),True,opens_at,closes_at,slots)
    content=ServiceConfigContent(SERVICE,'profissional-piloto','unidade-piloto',15,0,0,
        'America/Sao_Paulo',opens_at,closes_at,scheduling)
    return dict(status='DRAFT_ONLY',scheduled=False,approved=False,custody_approved=False,
        provider_called=False,database_written=False,pilot_started=False,
        proposed_content=_content_data(content),
        proposed_operator_scope=dict(service_id=SERVICE,professional_id='profissional-piloto',
            unit_id='unidade-piloto',max_age_seconds=60),
        unresolved=['actual_opening_time','verified_test_participants','configuration_approval',
            'approved_source_ref_revision_and_digest','current_write_consent',
            'current_operator_session','private_custody_approval',
            'professional_acceptance_before_patient_confirmation_flow'],
        restrictions=dict(environment='test-only',professional_acceptance_required=True,
            automatic_offers_require_separate_human_release=True,
            messages_only_to_verified_test_group=True,real_clinic_data_allowed=False))


if __name__=='__main__':
    if len(sys.argv)!=3 or sys.argv[1]!='--preview-at':raise SystemExit('Use --preview-at ISO8601; preview only')
    print(json.dumps(draft(datetime.fromisoformat(sys.argv[2])),sort_keys=True))
