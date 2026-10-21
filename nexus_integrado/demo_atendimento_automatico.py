"""Demonstração da conversa e cascata, sem internet, envio ou pacientes reais."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from nexus_adaptacao.conversations import SimulatedMessaging
from nexus_adaptacao.rules import ServiceProfile, Practitioner, Slot
from nexus_adaptacao.workflow import SimulatedAgenda, Booking, ClientPreference

TZ = ZoneInfo('America/Sao_Paulo')
NOW = datetime(2026,10,20,8,tzinfo=TZ)
BASE = datetime(2026,10,22,10,tzinfo=TZ)


def sample_slot(name, day, hour):
    start = datetime(2026,10,day,hour,tzinfo=TZ)
    return Slot(name, 'consulta', 'prof-ficticio', 'clinica-ficticia',
                start, start+timedelta(minutes=30), source_version='simulado-v1')


def main():
    agenda = SimulatedAgenda(
        [ServiceProfile('consulta', 'fisioterapia', 30)],
        [Practitioner('prof-ficticio', frozenset({'fisioterapia'}))],
        [sample_slot('vaga-cancelada',22,10), sample_slot('outra-opcao',22,12),
         sample_slot('semana-1',29,10), sample_slot('semana-2',30,10)],
        [ClientPreference('P1', 'consulta', True),
         ClientPreference('P2', 'consulta', True),
         ClientPreference('P3-NOVO', 'consulta', True, waiting_for_new_appointment=True)],
        [Booking('B1','P1','consulta','semana-1'),
         Booking('B2','P2','consulta','semana-2')]
    )
    bot = SimulatedMessaging(agenda)
    vacancy = 'vaga-cancelada'
    for n in range(1,4):
        greeting = bot.begin_for_vacancy(vacancy, now=NOW)
        if greeting.status != 'options':
            print('NENHUM CANDIDATO:',greeting.text)
            break
        offer = agenda.offers[greeting.offer_id]
        print(f'\n=== CONVERSA {n}: {offer.patient_token} (PESSOA FICTÍCIA) ===')
        print('NEXUS:',greeting.text)
        choice = offer.option_ids.index(vacancy) + 1
        print('Paciente:',choice)
        prompt = bot.receive(offer.patient_token,f'{n}-selecao',str(choice), now=NOW,
                             reference_offer_id=offer.offer_id)
        print('NEXUS:',prompt.text)
        print('Paciente: CONFIRMAR')
        result = bot.receive(offer.patient_token,f'{n}-aceite','CONFIRMAR',now=NOW,
                             reference_offer_id=offer.offer_id)
        print('NEXUS:',result.text)
        print('Resultado interno:',result.status,'| vaga liberada:',result.freed_slot_id)
        vacancy = result.freed_slot_id
        if vacancy is None:
            break
    print('\nTotal fictício de consultas ativas:',agenda.active_count())
    print('Nenhuma mensagem enviada. Nenhuma agenda Google modificada. Nenhuma compra realizada.')


if __name__=='__main__':
    main()
