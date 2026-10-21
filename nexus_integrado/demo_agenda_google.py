"""Demonstracao com resposta simulada da API Google. Nenhuma conexao real."""
from datetime import timedelta
from nexus_engine import NexusMotor, dt
from nexus_conecta import NexusConecta
from nexus_agenda_google import GoogleCalendarSomenteLeitura

NOW='2026-10-20T09:00:00-03:00'


def demo():
    db=NexusMotor()
    db.register_provider('dentista-teste',{'consulta':60})
    db.register_patient('ana-ficticia','Ana (teste)', accepts_early=True)
    for key,stamp in [('22-09','2026-10-22T09:00:00-03:00'),('22-14','2026-10-22T14:00:00-03:00'),
                      ('22-15','2026-10-22T15:00:00-03:00'),('29-14','2026-10-29T14:00:00-03:00')]:
        db.add_slot(key,'dentista-teste',stamp,(dt(stamp)+timedelta(hours=1)).isoformat())
    original=db.add_appointment('ana-ficticia','29-14','consulta')
    external_busy = {'22-09':True,'22-14':False,'22-15':False}

    def fake_google_events(calendar_id, query):
        items=[]
        for slot_id,busy in external_busy.items():
            if busy:
                s=db._slot(slot_id)
                items.append({'id':slot_id,'status':'confirmed', 'transparency':'opaque',
                              'start':{'dateTime':s['start_at']},'end':{'dateTime':s['end_at']}})
        return {'items':items}

    gate=GoogleCalendarSomenteLeitura({'dentista-teste':'agenda-teste@exemplo.invalid'},fetch_page=fake_google_events)
    menu=NexusConecta(db,slot_guard=gate.slot_allowed)
    proposal=menu.create_early_menu(original,NOW)
    print('=== PROPOSTA UNICA COM TODAS AS OPCOES ===')
    print(proposal['message'])
    external_busy['22-14']=True  # Outro agendamento aparece na agenda enquanto Ana pensa
    rejected=menu.process_message(event_id='e1',proposal_id=proposal['proposal_id'],
                                  patient_id='ana-ficticia',text='1',now=NOW)
    print('\nResposta da Ana: 1 ->',rejected['status'])
    print('Consulta original permanece marcada:',db.con.execute(
        'SELECT status FROM appointments WHERE id=?',(original,)).fetchone()['status'])
    accepted=menu.process_message(event_id='e2',proposal_id=proposal['proposal_id'],
                                  patient_id='ana-ficticia',text='2',now=NOW)
    print('Resposta da Ana: 2 ->', accepted['status'])
    print('Horario liberado na agenda interna:',accepted.get('freed_slot_id'))
    print('Nenhum evento externo foi criado/editado')
    db.close()


if __name__=='__main__':
    demo()
