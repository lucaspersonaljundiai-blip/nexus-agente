"""Execute: python demo_operacao.py — completamente ficticio, nada enviado."""
from datetime import timedelta
from nexus_engine import NexusMotor, dt
from nexus_operacao import NexusOperacao

NOW='2026-10-20T09:00:00-03:00'
m=NexusMotor()
m.register_provider('dra_camila',{'avaliacao':60})
for key,consent_early in [('ana',True),('bruno',False),('carla',False),('carlos',False)]:
    m.register_patient(key,key.title(),accepts_early=consent_early)
for sid,ts in [
    ('cancelado','2026-10-22T14:00:00-03:00'),
    ('alternativa','2026-10-22T09:00:00-03:00'),
    ('original_ana','2026-10-29T14:00:00-03:00'),
]:
    m.add_slot(sid,'dra_camila',ts,(dt(ts)+timedelta(hours=1)).isoformat())
ana=m.add_appointment('ana','original_ana','avaliacao')
carlos=m.add_appointment('carlos','cancelado','avaliacao')
m.add_waitlist('bruno','avaliacao',[
    ('2026-10-29T13:00:00-03:00','2026-10-29T16:00:00-03:00')],NOW)
m.add_waitlist('carla','avaliacao',[
    ('2026-10-22T13:00:00-03:00','2026-10-22T16:00:00-03:00')],NOW)
o=NexusOperacao(m)
for who in ('ana','bruno','carla'):
    o.authorize_demo_contact(who,f'demo:{who}',True,NOW)
m.cancel(carlos)
print('VAGA CANCELADA:',o.queue_for_vacancy('cancelado',NOW))
for x in o.dispatch_demo(NOW)['simulated_messages']:
    print('\n[SIMULADA; NAO ENVIADA] para',x['channel_ref'],'\n',x['message'])
print('\nAna escolhe ALTERNATIVA (09h), nao a vaga de 14h:')
print(o.receive_demo('evento-ana','demo:ana','1','2026-10-20T09:01:00-03:00'))
print('\nFILA APOS CASCATA:',o.audit_summary())
for x in o.dispatch_demo('2026-10-20T09:02:00-03:00')['simulated_messages']:
    print('\n[SIMULADA; NAO ENVIADA] para',x['channel_ref'],'\n',x['message'])
for who in ('bruno','carla'):
    print('\n',who,'responde SIM:',o.receive_demo(f'evento-{who}',f'demo:{who}','SIM','2026-10-20T09:03:00-03:00'))
print('\nCONSULTAS ATIVAS:')
for a in m.appointments():
    if a['status']=='scheduled':
        print(a['name'],a['start_at'],a['source'])
print('\nRESUMO:',o.audit_summary())
print('\nNenhuma mensagem real foi enviada; nenhuma consulta adicional foi contabilizada sem comparecimento.')
m.close()
