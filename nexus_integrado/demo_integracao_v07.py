"""Demonstração OFFLINE do NEXUS Dentário v0.7, sem pacientes reais."""
from datetime import datetime
from tempfile import TemporaryDirectory
from pathlib import Path
from nexus_engine import NexusMotor, dt
from nexus_agenda_google import GoogleCalendarSomenteLeitura
from nexus_monitor_agenda import MonitorAgenda
from nexus_operacao import NexusOperacao
from nexus_integracao_v07 import NexusIntegracaoV07

NOW='2026-10-20T09:00:00-03:00'
BEGIN='2026-10-20T00:00:00-03:00'
END='2026-11-15T23:59:59-03:00'
CAL='demo:agenda-dentista'


def evento(eid, start, end):
    return {'id':eid,'status':'confirmed','start':{'dateTime':start},'end':{'dateTime':end}}


def demonstrar():
    with TemporaryDirectory() as root:
        motor=NexusMotor(Path(root)/'agenda.sqlite')
        motor.register_provider('dentista',{'avaliacao':60})
        for patient,earlier in [('carlos',False),('ana',True),('bruno',False),('dani',False)]:
            motor.register_patient(patient,patient.title()+' (fictício)',accepts_early=earlier)
        slots={
            'quinta-09':('2026-10-22T09:00:00-03:00','2026-10-22T10:00:00-03:00'),
            'quinta-14':('2026-10-22T14:00:00-03:00','2026-10-22T15:00:00-03:00'),
            'sexta-10':('2026-10-23T10:00:00-03:00','2026-10-23T11:00:00-03:00'),
            'ana-antigo':('2026-10-29T14:00:00-03:00','2026-10-29T15:00:00-03:00')}
        for ident,(start,end) in slots.items():
            motor.add_slot(ident,'dentista',start,end)
        c=motor.add_appointment('carlos','quinta-14','avaliacao')
        a=motor.add_appointment('ana','ana-antigo','avaliacao')
        motor.add_waitlist('bruno','avaliacao',[(BEGIN,END)],NOW)
        motor.add_waitlist('dani','avaliacao',[(BEGIN,END)],NOW)
        source={
            'demo:carlos':evento('demo:carlos',*slots['quinta-14']),
            'demo:ana':evento('demo:ana',*slots['ana-antigo'])
        }
        def fetch(cal,params):
            assert cal==CAL
            items=[]
            for item in source.values():
                if item['status']=='cancelled':
                    if params.get('showDeleted')=='true':
                        items.append({'id':item['id'],'status':'cancelled'})
                elif (dt(item['start']['dateTime']) < dt(params['timeMax'])
                      and dt(params['timeMin']) < dt(item['end']['dateTime'])):
                    items.append(dict(item))
            return {'items':items}
        google=GoogleCalendarSomenteLeitura({'dentista':CAL},token='DEMO',fetch_page=fetch)
        monitor=MonitorAgenda(google,Path(root)/'monitor.sqlite')
        operacao=NexusOperacao(motor,slot_guard=google.slot_allowed)
        for pid in ('ana','bruno','dani'):
            operacao.authorize_demo_contact(pid,'demo:'+pid,True,NOW)
        integracao=NexusIntegracaoV07(motor,monitor,operacao)
        print('1. PRIMEIRA LEITURA: agenda de teste sem ação automática')
        print(integracao.poll_and_review(now=NOW,window_start=BEGIN,window_end=END)['monitor'])
        integracao.link_demo_event(calendar_id=CAL,event_id='demo:carlos',appointment_id=c)
        source['demo:carlos']={'id':'demo:carlos','status':'cancelled'}
        print('\n2. CANCELAMENTO FICTÍCIO DO CARLOS DETECTADO')
        status=integracao.poll_and_review(now='2026-10-20T09:05:00-03:00',window_start=BEGIN,window_end=END)
        print(status['revisao'])
        print('A consulta do Carlos AINDA NÃO foi modificada:',
              motor.con.execute('SELECT status FROM appointments WHERE id=?',(c,)).fetchone()['status'])
        alerta_id=status['revisao'][0]['alert_id']
        print('\n3. RECEPÇÃO FICTÍCIA VALIDA O CANCELAMENTO')
        print(integracao.approve_cancel_demo(alerta_id,'2026-10-20T09:06:00-03:00',
                                             approved_by='recepcao_demo',explicit_confirmation=True))
        print('\n4. MENSAGEM SIMULADA PARA ANA — TODAS AS OPÇÕES')
        res=operacao.dispatch_demo('2026-10-20T09:07:00-03:00')
        for message in res['simulated_messages']:
            print('\n'+message['message'])
        print('\n5. ANA RESPONDE 1 (TESTE, SEM WHATSAPP)')
        accepted=operacao.receive_demo('resposta_demo_1','demo:ana','1','2026-10-20T09:08:00-03:00')
        print(accepted)
        print('A consulta anterior de Ana foi marcada como:',
              motor.con.execute('SELECT status FROM appointments WHERE id=?',(a,)).fetchone()['status'])
        print('\n6. TESTE DE SEGURANÇA: A VAGA ANTIGA DE ANA AINDA ESTÁ OCUPADA NO GOOGLE SIMULADO')
        print('NEXUS preserva a vaga antiga até a agenda externa refletir a mudança:',
              operacao.queue_for_vacancy('ana-antigo','2026-10-20T09:08:30-03:00'))
        print('\n7. A RECEPÇÃO FICTÍCIA ATUALIZA A AGENDA EXTERNA INDEPENDENTEMENTE')
        source['demo:ana']=evento('demo:ana',*slots['quinta-09'])
        print('NEXUS agora pode oferecer a vaga antiga de Ana:',
              operacao.queue_for_vacancy('ana-antigo','2026-10-20T09:08:40-03:00'))
        print('Mensagens ainda preparadas:',
              [dict(row) for row in motor.con.execute('SELECT kind,patient_id,status FROM nexus_outbox ORDER BY id')])
        print('\n8. REPETIR O MESMO ALERTA NÃO FAZ A AÇÃO DUAS VEZES')
        print(integracao.approve_cancel_demo(alerta_id,'2026-10-20T09:09:00-03:00',
                                             approved_by='recepcao_demo',explicit_confirmation=True))
        print('\nRESULTADO: 0 mensagens reais; 0 alterações externas; aprovação humana simulada.')
        monitor.close()
        motor.close()


if __name__=='__main__':
    demonstrar()
