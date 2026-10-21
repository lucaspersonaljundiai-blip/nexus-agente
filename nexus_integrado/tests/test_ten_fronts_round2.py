"""Second offline development round across the ten Nexus workstreams."""
import hashlib
import hmac
import json
import sys
import unittest
from pathlib import Path
from decimal import Decimal
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nexus_adaptacao.channel_presentation import MenuChoice, plan_interactive_menu, validate_menu_reply
from nexus_adaptacao.briefing_contract import professional_briefing
from nexus_adaptacao.cost_guardrails import cost_guardrail
from nexus_adaptacao.lead_pipeline import B2BLead, change_stage, pipeline_totals
from nexus_adaptacao.integration_envelope import inspect_signed_webhook
from nexus_adaptacao.ten_fronts_release import TrackEvidence, TRACKS, report_tracks
from nexus_adaptacao.capacity_value import RecoveryPeriod, operational_value
from nexus_adaptacao.aggregate_metrics import PeriodTotals


class Menus(unittest.TestCase):
    def choices(self, n): return tuple(MenuChoice(str(i),f'Opção {i}') for i in range(n))
    def test_three_are_buttons(self):
        self.assertEqual(plan_interactive_menu('Escolha', self.choices(3))['kind'], 'button')
    def test_four_are_list(self):
        self.assertEqual(plan_interactive_menu('Escolha', self.choices(4))['kind'], 'list')
    def test_more_than_ten_paginated(self):
        m=plan_interactive_menu('Escolha', self.choices(21), page=1)
        self.assertEqual(len(m['sections'][0]['rows']), 10)
        self.assertEqual(m['total_pages'],3)
        self.assertEqual(m['page'],1)
    def test_page_zero_navigates(self):
        m=plan_interactive_menu('Escolha', self.choices(21))
        self.assertEqual(validate_menu_reply(m,m['navigation_ids']['next']),{'action':'refresh_menu','page':1})
    def test_last_page_has_no_next(self):
        m=plan_interactive_menu('Escolha', self.choices(21),page=2)
        self.assertIsNone(m['navigation_ids']['next'])
        self.assertEqual(len(m['sections'][0]['rows']),6)
    def test_initial_choice_not_confirmed(self):
        m=plan_interactive_menu('Escolha', self.choices(2))
        self.assertTrue(validate_menu_reply(m,'1')['requires_second_click'])
        self.assertTrue(m['does_not_confirm'])
    def test_unknown_choice_rejected(self):
        with self.assertRaises(ValueError):validate_menu_reply(plan_interactive_menu('Q',self.choices(4)),'unknown')
    def test_duplicate_options_rejected(self):
        with self.assertRaises(ValueError):plan_interactive_menu('Q',(MenuChoice('id','Um'),MenuChoice('id','Dois')))
    def test_bad_row_id_rejected(self):
        with self.assertRaises(ValueError):MenuChoice('pessoa teste','Nome')
    def test_bad_title_rejected(self):
        with self.assertRaises(ValueError):MenuChoice('x','c'*25)
    def test_long_button_titles_use_list(self):
        m=plan_interactive_menu('Q',(MenuChoice('x','Título com vinte dois'),))
        self.assertEqual(m['kind'],'list')
    def test_navigation_token_cannot_be_selection(self):
        with self.assertRaises(ValueError):MenuChoice("nexus.nav.next.0", "Vaga")
    def test_zero_options_rejected(self):
        with self.assertRaises(ValueError):plan_interactive_menu('Q',())
    def test_bad_page_rejected(self):
        with self.assertRaises(ValueError):plan_interactive_menu('Q',self.choices(4),page=5)
    def test_boolean_page_rejected(self):
        with self.assertRaises(ValueError):plan_interactive_menu('Q',self.choices(4),page=True)
    def test_does_not_send_messages(self):
        self.assertFalse(plan_interactive_menu('Q',self.choices(2))['send_performed'])


class Briefing(unittest.TestCase):
    def record(self,**kw):
        x=dict(motivo_consulta='Avaliação inicial',tipo_consulta='primeira_consulta',possui_exames=True,
               quais_exames=['Raio X'],nome='NOME PRIVADO',telefone='11999999999',historico='NUNCA NO BRIEFING',
               endereco='RUA PRIVADA',observacoes='DADOS SENSÍVEIS')
        x.update(kw)
        return x
    def test_exact_allowed_keys(self):
        self.assertEqual(set(professional_briefing(self.record())),
                         {'motivo_consulta','tipo_consulta','possui_exames','quais_exames'})
    def test_no_private_tabs_leaked(self):
        self.assertNotIn('NOME PRIVADO',str(professional_briefing(self.record())))
        self.assertNotIn('NUNCA NO BRIEFING',str(professional_briefing(self.record())))
    def test_return_allowed(self):
        self.assertEqual(professional_briefing(self.record(tipo_consulta='retorno'))['tipo_consulta'],'retorno')
    def test_no_exams(self):
        self.assertEqual(professional_briefing(self.record(possui_exames=False,quais_exames=None))['quais_exames'],[])
    def test_exams_mismatch(self):
        with self.assertRaises(ValueError):professional_briefing(self.record(possui_exames=False))
    def test_unmarked_exams(self):
        with self.assertRaises(ValueError):professional_briefing(self.record(possui_exames=True,quais_exames=[]))
    def test_no_type(self):
        with self.assertRaises(ValueError):professional_briefing(self.record(tipo_consulta='consulta'))
    def test_no_motive(self):
        with self.assertRaises(ValueError):professional_briefing(self.record(motivo_consulta=''))
    def test_unknown_consultation_type_supported(self):
        self.assertEqual(professional_briefing(self.record(tipo_consulta="nao_informado"))["tipo_consulta"],"nao_informado")
    def test_unknown_exams_supported(self):
        self.assertIsNone(professional_briefing(self.record(possui_exames=None,quais_exames=None))["possui_exames"])
    def test_missing_key(self):
        d=self.record(); del d['quais_exames']
        with self.assertRaises(ValueError):professional_briefing(d)
    def test_wrong_shape(self):
        with self.assertRaises(TypeError):professional_briefing('paciente')


class CostLimits(unittest.TestCase):
    def calc(self,**kw):
        d=dict(projected_patients=100,messages_per_patient='10',message_unit_brl='.1',ai_unit_brl='.2',monthly_cost_ceiling_brl='150')
        d.update(kw)
        return cost_guardrail(**d)
    def test_within(self):
        self.assertEqual(self.calc()['projected_variable_cost_brl'],'120.00')
        self.assertFalse(self.calc()['manual_review_required'])
    def test_above(self):
        self.assertTrue(self.calc(monthly_cost_ceiling_brl='100')['manual_review_required'])
    def test_equal_is_allowed(self):
        self.assertTrue(self.calc(monthly_cost_ceiling_brl=120)['within_ceiling'])
    def test_messages_change_cost_not_billing_units(self):
        self.assertGreater(Decimal(self.calc(messages_per_patient=50)['projected_variable_cost_brl']),Decimal(self.calc()['projected_variable_cost_brl']))
    def test_rounding_risk_is_conservative(self):
        r=self.calc(projected_patients=1,messages_per_patient="1",message_unit_brl="0.001",ai_unit_brl=0,monthly_cost_ceiling_brl="0.004")
        self.assertEqual(r["projected_variable_cost_brl"],"0.01")
        self.assertTrue(r["manual_review_required"])
    def test_zero_vol(self):
        self.assertEqual(self.calc(projected_patients=0)['projected_variable_cost_brl'],'0.00')
    def test_negative_rejected(self):
        with self.assertRaises(ValueError):self.calc(ai_unit_brl=-1)
    def test_nonfinite_rejected(self):
        with self.assertRaises(ValueError):self.calc(message_unit_brl='NaN')
    def test_bool_rejected(self):
        with self.assertRaises(ValueError):self.calc(projected_patients=True)
    def test_no_customer_plan_switch(self):
        self.assertTrue(self.calc()['does_not_change_customer_plan'])


class Leads(unittest.TestCase):
    def test_cannot_contact_without_permission(self):
        with self.assertRaises(PermissionError):change_stage(B2BLead('c1'),'permitted')
    def test_eligible_can_progress(self):
        x=change_stage(B2BLead('c1',business_contact_permission=True),'permitted')
        self.assertEqual(x.stage,'permitted')
    def test_idempotent_transition(self):
        x=B2BLead('c1')
        self.assertIs(change_stage(x,'identified'),x)
    def test_skip_stages_blocked(self):
        with self.assertRaises(ValueError):change_stage(B2BLead('c1'),'contracted')
    def test_pilot_requires_diagnosis(self):
        x=B2BLead('c1',stage='diagnosis_completed',business_contact_permission=True)
        with self.assertRaises(ValueError):change_stage(x,'pilot_proposed')
    def test_pilot_requires_readiness(self):
        x=B2BLead('c1',stage='pilot_proposed',business_contact_permission=True)
        with self.assertRaises(ValueError):change_stage(x,'pilot_agreed')
    def test_completed_contract_pipeline(self):
        x=B2BLead('c1',business_contact_permission=True,diagnosed_problem=True,readiness_for_pilot=True)
        for stage in ['permitted','diagnosis_offered','diagnosis_completed','pilot_proposed','pilot_agreed','pilot_completed','contracted']:
            x=change_stage(x,stage)
        self.assertEqual(x.stage,'contracted')
    def test_duplicate_lead_rejected(self):
        with self.assertRaises(ValueError):pipeline_totals((B2BLead('a'),B2BLead('a')))
    def test_pipeline_not_real_outreach(self):
        self.assertFalse(pipeline_totals((B2BLead('a'),))['outreach_performed'])
    def test_lead_id_rejected(self):
        with self.assertRaises(ValueError):B2BLead('foo @bar')


class SignedEnvelope(unittest.TestCase):
    secret=b'!'*32
    def body(self, **kw):
        b={'object':'whatsapp_business_account','entry':[{'changes':[{'field':'messages','value':{
           'messaging_product':'whatsapp','metadata':{'phone_number_id':'123456'},
           'messages':[{'id':'fake1','from':'phone-private'}]}}]}]}
        b.update(kw)
        return json.dumps(b).encode()
    def signed(self,raw): return 'sha256='+hmac.new(self.secret,raw,hashlib.sha256).hexdigest()
    def call(self, raw=None, signature=None, **kw):
        raw = self.body() if raw is None else raw
        return inspect_signed_webhook(raw,self.signed(raw) if signature is None else signature,
                 app_secret=self.secret,clinic_phone_ids={'c1':'123456'},**kw)
    def test_valid_routes_no_content(self):
        r=self.call()
        self.assertEqual(r['clinic_id'],'c1')
        self.assertNotIn('phone-private',str(r))
    def test_tamper_denied(self):
        raw=self.body()
        with self.assertRaises(PermissionError):self.call(raw+b' ', self.signed(raw))
    def test_missing_header_denied(self):
        with self.assertRaises(PermissionError):self.call(signature='')
    def test_malformed_signed_denied(self):
        raw=b'{invalid'
        with self.assertRaises(ValueError):self.call(raw)
    def test_wrong_channel_denied(self):
        raw=self.body();
        with self.assertRaises(PermissionError):inspect_signed_webhook(raw,self.signed(raw),app_secret=self.secret,clinic_phone_ids={'other':'000000'})
    def test_signed_multi_clinic_batch_is_blocked(self):
        b=json.loads(self.body())
        part=b["entry"][0]["changes"][0]
        other=json.loads(json.dumps(part))
        other["value"]["metadata"]["phone_number_id"]="222222"
        b["entry"][0]["changes"].append(other)
        raw=json.dumps(b).encode()
        with self.assertRaises(PermissionError):inspect_signed_webhook(raw,self.signed(raw),app_secret=self.secret,clinic_phone_ids={"c1":"123456","c2":"222222"})
    def test_duplicate_phone_routes_denied(self):
        raw=self.body()
        with self.assertRaises(ValueError):inspect_signed_webhook(raw,self.signed(raw),app_secret=self.secret,clinic_phone_ids={'a':'123456','b':'123456'})
    def test_wrong_platform_denied(self):
        b=json.loads(self.body()); b['object']='bogus'; raw=json.dumps(b).encode()
        with self.assertRaises(ValueError):self.call(raw)
    def test_invalid_secret(self):
        raw=self.body()
        with self.assertRaises(ValueError):inspect_signed_webhook(raw,self.signed(raw),app_secret=b'bad',clinic_phone_ids={'c1':'123456'})
    def test_empty_body(self):
        with self.assertRaises(ValueError):self.call(b'')
    def test_large_body(self):
        with self.assertRaises(ValueError):self.call(b' ' * 256001)
    def test_does_not_process_booking(self):
        self.assertTrue(self.call()['payload_not_acted_on'])


class ReleaseTracks(unittest.TestCase):
    def test_exactly_ten_tracks(self):self.assertEqual(len(TRACKS),10)
    def test_empty_unverified(self):
        r=report_tracks(())
        self.assertEqual(r['reported'],0)
        self.assertTrue(all(row['state']=='unverified' for row in r['tracks']))
    def test_single_attested(self):
        r=report_tracks((TrackEvidence('tests','tested_offline','run-tests-local'),))
        self.assertEqual(r['reported'],1)
        self.assertFalse(r['deployment_approved'])
    def test_duplicate_attestation(self):
        with self.assertRaises(ValueError):report_tracks((TrackEvidence('tests','design_only','document-001'), TrackEvidence('tests','design_only','document-002')))
    def test_unknown(self):
        with self.assertRaises(ValueError):TrackEvidence('magic','design_only','document-123')
    def test_bad_artifact(self):
        with self.assertRaises(ValueError):TrackEvidence('tests','design_only','x')


class Capacity(unittest.TestCase):
    def period(self, recovered=5, **kw):
        data=dict(available_slots=50,filled_slots=30,cancelled_slots=10,recovered_cancelled_slots=5,
                  offers_delivered=8,offers_accepted=4,net_new_bookings=2,
                  advanced_appointments=3,interruptions_to_professional=1)
        data.update(kw)
        return RecoveryPeriod(PeriodTotals(**data), recovered)
    def test_not_double_counting(self):
        r=operational_value(self.period())
        self.assertEqual(r['observed_filled_slots'],30)
        self.assertTrue(r['no_financial_value_inferred'])
    def test_recovered_too_many(self):
        with self.assertRaises(ValueError):self.period(recovered=6)
    def test_recovered_negative(self):
        with self.assertRaises(ValueError):self.period(recovered=-1)
    def test_report_type(self):
        with self.assertRaises(TypeError):operational_value('untrusted')

if __name__=='__main__':unittest.main()
