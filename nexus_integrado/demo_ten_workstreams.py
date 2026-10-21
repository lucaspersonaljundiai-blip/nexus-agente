"""Offline, synthetic NEXUS workstreams demo. Does not access external systems."""
from __future__ import annotations
import json
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from nexus_adaptacao.billing import SIMULATION_PLANS, suggest_plan
from nexus_adaptacao.financial_scenarios import simulate_volume_scenarios
from nexus_adaptacao.lead_qualification import ClinicProfile, qualify
from nexus_adaptacao.aggregate_metrics import PeriodTotals, build_clinic_summary
from nexus_adaptacao.pilot_readiness import GATES, assess_production_readiness


costs = dict(average_messages_per_patient='12',
             provider_cost_per_message_brl='0.05', ai_cost_per_patient_brl='0.40',
             infrastructure_brl='120', support_brl='150', taxes_fraction='0.12')
# Entirely hypothetical costs; they must not be interpreted as current tariffs.
report = {
  'title': 'NEXUS — 10 frentes, simulação fictícia',
  'provider_called': False,
  'patient_messages_sent': 0,
  'calendar_events_created': 0,
  'financial_scenarios': simulate_volume_scenarios(
      plans=SIMULATION_PLANS, volumes=(100,300,500,800,1200), cost_assumptions=costs),
  'sample_recommendation': suggest_plan(550),
  'fictional_lead': qualify(ClinicProfile(
      specialty='fisioterapia', monthly_inbound_contacts=550,
      bookable_professionals=4, documented_empty_slots=True,
      manual_scheduling=True, decision_maker_opted_in=False,
      uses_existing_calendar=True)),
  'fictional_kpis': build_clinic_summary(PeriodTotals(
      available_slots=200,filled_slots=150,cancelled_slots=25,
      recovered_cancelled_slots=12,offers_delivered=70,offers_accepted=35,
      net_new_bookings=6,advanced_appointments=18,interruptions_to_professional=2)),
  'production_readiness': assess_production_readiness(
      {}, now=datetime(2026,10,20,20,tzinfo=timezone.utc)),
  'required_production_gates': GATES,
  'all_scenarios_hypothetical': True,
}
output = Path(__file__).parent / 'DEMO_10_FRENTES_2026-10-20.json'
output.write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding='utf-8')
print(json.dumps({'output':str(output),'scenarios':len(report['financial_scenarios']),
                  'production_authorized':report['production_readiness']['production_authorized'],
                  'blocked_production_gates':len(report['production_readiness']['blocked']),
                  'real_messages':report['patient_messages_sent']},ensure_ascii=False))
