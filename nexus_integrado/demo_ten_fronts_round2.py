"""Offline demonstration of release 2. Does not send messages/book real appointments."""
from __future__ import annotations
import hashlib
import hmac
import json
from nexus_adaptacao.channel_presentation import MenuChoice, plan_interactive_menu, validate_menu_reply
from nexus_adaptacao.briefing_contract import professional_briefing
from nexus_adaptacao.cost_guardrails import cost_guardrail
from nexus_adaptacao.lead_pipeline import B2BLead, change_stage, pipeline_totals
from nexus_adaptacao.integration_envelope import inspect_signed_webhook
from nexus_adaptacao.ten_fronts_release import TRACKS, report_tracks, TrackEvidence


def run_demo():
    opts = tuple(MenuChoice(f'slot.{i}', f'{i+8:02d}:00') for i in range(19))
    page0 = plan_interactive_menu('Horários realmente disponíveis (simulação):',opts)
    navigation = validate_menu_reply(page0, page0['navigation_ids']['next'])
    page1 = plan_interactive_menu('Novamente verifique o calendário antes de oferecer:',opts,
                                  page=navigation['page'])
    chosen = validate_menu_reply(page1, page1['choice_ids'][0])
    record = professional_briefing({'motivo_consulta':'Avaliação fictícia','tipo_consulta':'retorno',
             'possui_exames': False,'quais_exames': None,'nome':'APENAS_ABA_CADASTRO',
             'historico':'NÃO_MOSTRAR'})
    cost = cost_guardrail(projected_patients=600, messages_per_patient=15,
           message_unit_brl='.08',ai_unit_brl='.40', monthly_cost_ceiling_brl=800)
    lead = change_stage(B2BLead('clinica-demo-001',business_contact_permission=True),'permitted')
    raw=json.dumps({'object':'whatsapp_business_account','entry':[{'changes':[{
       'field':'messages','value':{'messaging_product':'whatsapp',
       'metadata':{'phone_number_id':'123456'},'messages':[{'id':'test.1'}]}
    }]}]}).encode()
    secret=b'!demo-only-not-credential-secret!' + b'!' * 8
    signature='sha256='+hmac.new(secret,raw,hashlib.sha256).hexdigest()
    envelope=inspect_signed_webhook(raw,signature,app_secret=secret,clinic_phone_ids={'clinic.demo':'123456'})
    return {'scenario':'all fictional; local only',
            'menu':{'type':page0['kind'],'page1_rows':len(page0['sections'][0]['rows']),
                    'page2_rows':len(page1['sections'][0]['rows']),
                    'first_click_action':chosen['action'],'second_click_required':chosen['requires_second_click']},
            'briefing':record,'estimated_cost':cost,'marketing_pipeline':pipeline_totals((lead,)),
            'webhook':envelope,'tracked_workstreams':len(TRACKS),
            'release_review':report_tracks((TrackEvidence('tests','tested_offline','test_ten_fronts_round2.py'),)),
            'actual_messages_sent':0,'actual_appointments_created':0,
            'production_authorized':False}

if __name__=='__main__':
    print(json.dumps(run_demo(),ensure_ascii=False,indent=2))
