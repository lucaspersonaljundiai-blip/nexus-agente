"""Executar: python demo_conecta.py (nenhum envio real)."""
from nexus_engine import NexusMotor
from nexus_conecta import NexusConecta

m=NexusMotor()
m.register_provider('dra_1',{'avaliacao':60})
m.register_patient('ana','Ana',accepts_early=True)
m.register_patient('bruno','Bruno')
for key,start in [('op1','2026-10-22T09:00:00-03:00'),('op2','2026-10-22T14:00:00-03:00'),
                  ('op3','2026-10-23T10:00:00-03:00'),('original','2026-10-29T14:00:00-03:00')]:
    from datetime import timedelta
    from nexus_engine import dt
    m.add_slot(key,'dra_1',start,(dt(start)+timedelta(hours=1)).isoformat())
a=m.add_appointment('ana','original','avaliacao')
m.add_waitlist('bruno','avaliacao',[('2026-10-29T13:00:00-03:00','2026-10-29T16:00:00-03:00')],
               '2026-10-20T09:00:00-03:00')
c=NexusConecta(m)
menu=c.create_early_menu(a,'2026-10-20T09:00:00-03:00')
print('MENSAGEM ÚNICA COM TODOS OS HORÁRIOS:')
print(menu['message'])
print('\nAna escolhe a opção 2:')
result=c.process_message(event_id='whatsapp-ficticio-1',proposal_id=menu['proposal_id'],
                         patient_id='ana',text='2',now='2026-10-20T09:05:00-03:00')
print(result)
print('Efeito cascata: vaga antiga liberada ->',result['freed_slot_id'])
o=m.offer_next(result['freed_slot_id'],'2026-10-20T09:06:00-03:00')
print('Oferta seguinte à lista de espera:',o)
if o:
    print('Confirmação fictícia:',m.answer_offer(o['offer_id'],True,'2026-10-20T09:07:00-03:00'))
m.close()
