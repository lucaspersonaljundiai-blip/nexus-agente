"""Offline-only demo of calendar preferences, signed status receipt and economics."""
from __future__ import annotations
from datetime import datetime,timedelta,timezone
from decimal import Decimal
import hashlib,hmac,json,tempfile
from pathlib import Path
from nexus_adaptacao.availability_contract import CalendarSlot, CalendarView, preference_prompt, preference_options, slots_for_choice,seal_slot_selection,revalidate_slot_selection
from nexus_adaptacao.provider_receipts import ProviderReceiptLedger
from nexus_adaptacao.billing import ClinicPlan
from nexus_adaptacao.clinic_economics import plan_operating_budget
from nexus_adaptacao.aggregate_metrics import PeriodTotals
from nexus_adaptacao.privacy_dashboard import safe_dashboard_snapshot
from nexus_adaptacao.lead_qualification import ClinicProfile
from nexus_adaptacao.lead_pipeline import B2BLead
from nexus_adaptacao.pilot_decision import decide_fictional_pilot

KEY=b'temporary-offline-mock-key-longer-than-32-bytes'
APP=b'temporary-offline-app-secret-longer-than-32-bytes'
NOW=datetime(2026,10,21,14,tzinfo=timezone.utc)
S=CalendarSlot('slot-001','professional-001',NOW+timedelta(hours=1),NOW+timedelta(hours=2))
VIEW=CalendarView('clinica-demo',NOW,(S,))

def demo():
    prompt=preference_prompt(VIEW,now=NOW)
    days=preference_options(VIEW,now=NOW,mode='day')
    choice=days['buttons'][0]['id']
    offers=slots_for_choice(VIEW,now=NOW,mode='day',chosen=choice)
    token=seal_slot_selection(VIEW,slot_id=S.slot_id,patient_reference='fake-patient',now=NOW,secret=KEY)
    fresh=CalendarView('clinica-demo',NOW+timedelta(seconds=20),(S,))
    verified=revalidate_slot_selection(token,fresh,patient_reference='fake-patient',now=NOW+timedelta(seconds=20),secret=KEY)
    raw=json.dumps({'object':'whatsapp_business_account','entry':[{'changes':[{'field':'messages','value':{
        'messaging_product':'whatsapp','metadata':{'phone_number_id':'123456789'},
        'statuses':[{'id':'wamid.mock1','status':'delivered','timestamp':'1792587600'}]}}]}]},separators=(',',':')).encode()
    signature='sha256='+hmac.new(APP,raw,hashlib.sha256).hexdigest()
    with tempfile.TemporaryDirectory() as directory:
        ledger=ProviderReceiptLedger(Path(directory)/'fake.sqlite3',digest_key=KEY)
        received=ledger.ingest(raw=raw,signature=signature,app_secret=APP,clinic_phone_ids={'clinica-demo':'123456789'})
        duplicate=ledger.ingest(raw=raw,signature=signature,app_secret=APP,clinic_phone_ids={'clinica-demo':'123456789'})
    plan=ClinicPlan('demonstracao',Decimal('500'),200,Decimal('2'))
    assumptions=plan_operating_budget(plan=plan,expected_patients=150,expected_messages_per_patient='5',provider_per_message_brl='0.01',
         ai_per_patient_brl='0.05',infra_brl='10',support_brl='25',tax_rate='.1',monthly_variable_cost_cap_brl='100')
    totals=PeriodTotals(120,90,10,5,20,10,6,4,2)
    prospect=decide_fictional_pilot(profile=ClinicProfile('fisioterapia',240,3,True,True,True,True),
        lead=B2BLead('demo-lead',business_contact_permission=True),agenda=totals,budget=assumptions)
    return {'demo_only':True,'external_messages_sent':0,'external_events_written':0,
       'priority_poll_kind':prompt['kind'],'calendar_day_options':len(days['buttons']),
       'offered_slot_count':len(offers['slot_ids']), 'selection_valid':verified['first_click_valid'],
       'bookings_confirmed':0,'signed_status_receipts_recorded':received['accepted_receipts'],
       'duplicate_receipts_ignored':duplicate['duplicate_receipts'],
       'patient_billable_count':received['patient_billable_count'],
       'cost_manual_review':assumptions['review_required'],
       'dashboard_visibility':safe_dashboard_snapshot(totals)['status'],
       'sales_next_action':prospect['suggested_next_action'],
       'pilots_activated':0,'production_ready':False}

if __name__=='__main__':print(json.dumps(demo(),ensure_ascii=False,indent=2))
