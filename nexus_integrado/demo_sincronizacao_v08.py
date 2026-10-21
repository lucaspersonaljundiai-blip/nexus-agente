"""Demonstracao NEXUS Dentario v0.8: NENHUMA rede e nenhum paciente real."""
import json
import tempfile
from pathlib import Path
from nexus_engine import NexusMotor
from nexus_conecta import NexusConecta
from nexus_operacao import NexusOperacao
from nexus_sincronizacao_v08 import AgendaExternaFicticia, NexusSyncV08

NOW='2026-10-20T09:00:00-03:00'
CAL='demo:agenda-dentista'
EVENT='demo:consulta-ana'

with tempfile.TemporaryDirectory() as directory:
    m=NexusMotor(Path(directory)/'nexus.sqlite')
    m.register_provider('dentista', {'avaliacao':60})
    for pid in ('ana','bruno','dani'):
        m.register_patient(pid, {'ana':'Ana ficticia','bruno':'Bruno ficticio','dani':'Dani ficticia'}[pid],pid=='ana')
    slots={
        '22_09':('2026-10-22T09:00:00-03:00','2026-10-22T10:00:00-03:00'),
        '22_14':('2026-10-22T14:00:00-03:00','2026-10-22T15:00:00-03:00'),
        '29_14':('2026-10-29T14:00:00-03:00','2026-10-29T15:00:00-03:00')
    }
    for id,(start,end) in slots.items():m.add_slot(id,'dentista',start,end)
    orig=m.add_appointment('ana','29_14','avaliacao')
    g=AgendaExternaFicticia()
    g.add(CAL,EVENT,*slots['29_14'])
    def guard(slot):
        return not g.occupied(CAL,slot['start_at'],slot['end_at'],ignore_event_id=EVENT)
    operacao=NexusOperacao(m,slot_guard=guard)
    menu=operacao.menu
    for pid in ('bruno','dani'):
        operacao.authorize_demo_contact(pid,'demo:'+pid,True,NOW)
        m.add_waitlist(pid,'avaliacao', [('2026-10-21T00:00:00-03:00','2026-11-02T23:59:59-03:00')],NOW)
    proposta=menu.create_early_menu(orig,NOW)
    print('=== UMA mensagem para Ana ===')
    print(proposta['message'])
    sync=NexusSyncV08(m,menu,g,{'dentista':CAL})
    result=sync.accept_choice_demo(request_id='demo:resposta-001',
        proposal_id=proposta['proposal_id'],patient_id='ana',option_number=1,
        calendar_id=CAL,event_id=EVENT,now=NOW)
    print('\n=== Remarcacao (ambiente ficticio) ===')
    print(json.dumps(result,ensure_ascii=False,indent=2))
    print('Evento original na agenda externa:',g.get(CAL,EVENT)['start']['dateTime'])
    print('Vaga antiga de Ana livre:',m._slot_free('29_14'))
    print('Vaga das 14h do dia 22 livre:',m._slot_free('22_14'))
    print('\n=== Varredura da cascata (SEM enviar) ===')
    print(json.dumps(operacao.scan_open_slots(NOW),ensure_ascii=False,indent=2))
    filas=m.con.execute("SELECT kind,status,trigger_slot_id FROM nexus_outbox ORDER BY id").fetchall()
    print('Convites apenas na fila local:',[dict(x) for x in filas])
    print('Comparecimentos confirmados:',m.report().get('waitlist_completed',0))
    m.close()
