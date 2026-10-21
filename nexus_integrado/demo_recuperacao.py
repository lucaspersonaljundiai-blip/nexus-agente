"""Demonstra rodada offline do NEXUS v0.4; SEM ENVIO REAL."""
from nexus_engine import NexusMotor
from nexus_operacao import NexusOperacao

NOW = '2026-10-20T09:00:00-03:00'
m=NexusMotor()
try:
    m.register_provider('dentista_demo',{'avaliacao':60})
    for pid, early in [('ana_demo',True),('bia_demo',False)]:
        m.register_patient(pid,pid,early)
    m.add_slot('opcao_1','dentista_demo',
        '2026-10-22T09:00:00-03:00','2026-10-22T10:00:00-03:00')
    m.add_slot('opcao_2','dentista_demo',
        '2026-10-22T14:00:00-03:00','2026-10-22T15:00:00-03:00')
    m.add_slot('original','dentista_demo',
        '2026-10-29T14:00:00-03:00','2026-10-29T15:00:00-03:00')
    m.add_appointment('ana_demo','original','avaliacao')
    m.add_waitlist('bia_demo','avaliacao',
        [('2026-10-29T13:00:00-03:00','2026-10-29T16:00:00-03:00')],NOW)
    o=NexusOperacao(m)
    o.authorize_demo_contact('ana_demo','demo:ana',True,NOW)
    o.authorize_demo_contact('bia_demo','demo:bia',True,NOW)
    first=o.tick_demo(NOW)
    print('PRIMEIRA RODADA — convites novos:',first['scan']['new_invites'])
    for msg in first['dispatch']['simulated_messages']:
        print('\nSIMULADO / NAO ENVIADO\n'+msg['message'])
    # Ana escolhe a primeira entre as duas alternativas, gerando vaga antiga.
    print('\nESCOLHA DA ANA:',o.receive_demo('evt-ana','demo:ana','1',
        '2026-10-20T09:01:00-03:00')['status'])
    second=o.tick_demo('2026-10-20T09:02:00-03:00')
    for msg in second['dispatch']['simulated_messages']:
        print('\nSIMULADO / NAO ENVIADO\n'+msg['message'])
    print('\nNOVAS CONFIRMACOES AINDA NAO SAO COMPARECIMENTOS:',o.audit_summary())
finally:
    m.close()
