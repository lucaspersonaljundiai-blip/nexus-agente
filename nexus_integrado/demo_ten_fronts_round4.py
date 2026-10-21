"""Offline NEXUS demo: zero HTTP calls, sends, calendar writes or billing."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
import json
import tempfile
from nexus_adaptacao.availability_contract import (CalendarSlot, CalendarView, preference_prompt,
    preference_options, slots_for_choice, seal_slot_selection, revalidate_slot_selection)
from nexus_adaptacao.calendar_source_gate import CalendarSource, prepare_readonly_offer
from nexus_adaptacao.billing import BillingLedger, SIMULATION_PLANS
from nexus_adaptacao.billing_close import preview_month_close
from nexus_adaptacao.provider_receipts import ProviderReceiptLedger
from nexus_adaptacao.aggregate_metrics import PeriodTotals
from nexus_adaptacao.clinic_access import ClinicOperator, guarded_dashboard
from nexus_adaptacao.lead_pipeline import B2BLead
from nexus_adaptacao.founder_offer import founder_simulation
from nexus_adaptacao.briefing_contract import professional_briefing


def run_demo():
    now = datetime(2026, 10, 21, 12, tzinfo=timezone.utc)
    key = b'pretend-offline-only-very-long-signing-key'
    slot = CalendarSlot('slotA', 'professional1', now+timedelta(hours=2),now+timedelta(hours=3))
    view = CalendarView('clinicA',now,(slot,))
    source = CalendarSource('clinicA','calendarA','offline_mock','v1',True,now)
    approved = prepare_readonly_offer(view,source,clinic_id='clinicA',allowed_calendar_ids=('calendarA',),now=now)
    asked = preference_prompt(view,now=now)
    days = preference_options(view,now=now,mode='day')
    selected = slots_for_choice(view,now=now,mode='day',chosen='day:2026-10-21')
    first_click = seal_slot_selection(view,slot_id='slotA',patient_reference='mockPerson',now=now,secret=key)
    revalidated = revalidate_slot_selection(first_click,view,patient_reference='mockPerson',now=now,secret=key)
    briefing = professional_briefing({'motivo_consulta':'avaliação inicial','tipo_consulta':'primeira_consulta',
               'possui_exames':False,'quais_exames':[],'telefone':'não mostrar','historico':'não mostrar'})
    aggregate = PeriodTotals(100,60,15,8,40,25,12,9,3)
    dashboard = guarded_dashboard(ClinicOperator('clinicA','owner',True,True),
                                  requested_clinic_id='clinicA',totals=aggregate)
    lead = B2BLead('businessA',business_contact_permission=True)
    founder = founder_simulation(lead=lead, founder_position=1,plan=SIMULATION_PLANS['essencial'],
                                 projected_unique_patients=300,paid_month_number=1)
    with tempfile.TemporaryDirectory() as tmp:
        billing = BillingLedger(Path(tmp)/'billing.sqlite', hmac_key=key)
        receipts = ProviderReceiptLedger(Path(tmp)/'receipts.sqlite',digest_key=key)
        billing.lock_month('clinicA','2026-10',SIMULATION_PLANS['essencial'],observation=True)
        month = preview_month_close(clinic_id='clinicA',month='2026-10',billing=billing,receipts=receipts,
                      cost_review={'simulation_only':True,'review_required':False},
                      month_complete=False,disputes_resolved=False)
    return {'demo':'offline_fictional_only','calendar':approved,'initial_menu_kind':asked['kind'],
            'day_menu_kind':days['kind'],'choice_slot_ids':selected['slot_ids'],
            'first_click_valid':revalidated['first_click_valid'], 'second_click_performed':False,
            'briefing_keys':sorted(briefing),'dashboard_state':dashboard['status'],
            'founder_simulated_brl':founder['estimated_total_brl'],
            'month_close_blockers':month['blockers'], 'billable_patients':month['patients_unique'],
            'messages_sent':0,'google_events_written':0,'patients_confirmed':0,
            'real_leads_contacted':0,'invoices_issued':0,'external_api_calls':0}

if __name__=='__main__':
    print(json.dumps(run_demo(),ensure_ascii=False,indent=2))
