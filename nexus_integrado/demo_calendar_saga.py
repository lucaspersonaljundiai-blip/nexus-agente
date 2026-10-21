"""Run reproducible offline two-commit crash demonstration; 100% fictional."""
from dataclasses import asdict, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import json

from nexus_adaptacao.calendar_saga import CalendarSaga, SagaCommand, SimulatedInterruption
from nexus_adaptacao.mock_calendar_writer import SQLiteMockCalendar


def run():
    with TemporaryDirectory() as temp:
        source=Path(temp)
        mock=SQLiteMockCalendar(source/'external-mock.sqlite')
        saga=CalendarSaga(source/'local-saga.sqlite',mock)
        start=datetime(2026,11,5,9,tzinfo=timezone.utc)
        cmd=SagaCommand(clinic_id='clinica-ficticia',request_id='pedido-001',
            operation='create',calendar_id='cal-ficticio',event_id='consulta-exemplo',
            professional_id='prof-exemplo',unit_id='unidade-exemplo',
            start=start,end=start+timedelta(hours=1),expected_revision=0)
        try:
            saga.submit(cmd,interrupt_at='after_external')
        except SimulatedInterruption:
            pass
        halfway=saga.status(cmd.clinic_id,cmd.request_id)
        before=saga.mirror(cmd.clinic_id,cmd.calendar_id,cmd.event_id)
        # Local process and mock calendar process are both recreated.
        mock=SQLiteMockCalendar(source/'external-mock.sqlite')
        saga=CalendarSaga(source/'local-saga.sqlite',mock)
        recovered=saga.recover(cmd.clinic_id)[0]
        revision=mock.revision(cmd.calendar_id)
        # Simulate a second operation whose external event changes in the gap.
        cmd2=replace(cmd,request_id='pedido-002',event_id='consulta-divergente',
                     professional_id='prof-2',expected_revision=revision,
                     start=start+timedelta(hours=2),end=start+timedelta(hours=3))
        try:
            saga.submit(cmd2,interrupt_at='after_receipt')
        except SimulatedInterruption:
            pass
        mock.change(operation='move',calendar_id=cmd2.calendar_id,
                    event_id=cmd2.event_id,professional_id=cmd2.professional_id,
                    unit_id=cmd2.unit_id,start=start+timedelta(hours=5),
                    end=start+timedelta(hours=6),idempotency_key='outside-change',
                    expected_revision=revision+1,expected_event_version=1)
        review=saga.recover(cmd.clinic_id)[0]
        result={
          'demo_only':True,'google_written':False,'messages_sent':0,
          'case_1':{'scenario':'external_commit_then_crash_before_local_receipt',
                    'state_after_crash':halfway.status,
                    'mirror_after_crash':before is not None,
                    'state_after_restart':recovered.status,
                    'external_calendar_revision':revision,
                    'duplicate_external_write':revision != 1},
          'case_2':{'scenario':'external_event_changed_before_local_commit',
                    'state_after_recovery':review.status,
                    'review_reason':review.review_reason,
                    'wrong_local_confirmation':saga.mirror(cmd2.clinic_id,cmd2.calendar_id,cmd2.event_id) is not None},
        }
        assert result['case_1']['state_after_restart']=='committed'
        assert result['case_1']['duplicate_external_write'] is False
        assert result['case_2']['state_after_recovery']=='review_required'
        assert result['case_2']['wrong_local_confirmation'] is False
        return result


if __name__=='__main__':
    print(json.dumps(run(),ensure_ascii=False,indent=2))
