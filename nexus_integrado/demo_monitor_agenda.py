"""Demonstracao sem Google real, sem WhatsApp e com identidades ficticias."""
from nexus_agenda_google import GoogleCalendarSomenteLeitura
from nexus_monitor_agenda import MonitorAgenda

start='2026-10-20T00:00:00-03:00'
end='2026-11-20T00:00:00-03:00'
source = {'items': [
    {'id':'e1','summary':'TESTE ficticio',
     'start':{'dateTime':'2026-10-22T14:00:00-03:00'},
     'end':{'dateTime':'2026-10-22T15:00:00-03:00'}},
    {'id':'e2','summary':'TESTE ficticio',
     'start':{'dateTime':'2026-10-29T14:00:00-03:00'},
     'end':{'dateTime':'2026-10-29T15:00:00-03:00'}}]}

def mock_fetch(_calendar_id, _params):
    return {'items': list(source['items'])}

google = GoogleCalendarSomenteLeitura({'dentista_ficticio':'agenda_ficticia'},
        token='DEMO-SEM-REDE',fetch_page=mock_fetch)
watcher = MonitorAgenda(google)
print('1) Iniciando linha de base:')
print(watcher.poll('2026-10-20T09:00:00-03:00',start,end))
print('\n2) Evento e1 cancelado na fonte externa simulada:')
source['items'][0]={'id':'e1','status':'cancelled'}
print(watcher.poll('2026-10-20T09:05:00-03:00',start,end))
print('\n3) e2 muda de 14h para 15h:')
source['items'][1]={'id':'e2','summary':'TESTE ficticio',
                   'start':{'dateTime':'2026-10-29T15:00:00-03:00'},
                   'end':{'dateTime':'2026-10-29T16:00:00-03:00'}}
print(watcher.poll('2026-10-20T09:10:00-03:00',start,end))
print('\n4) Central de revisao:')
for alert in watcher.pending_alerts():
    print({'id':alert['id'],'tipo':alert['category'],'anterior':alert['old_starts'],
           'novo':alert['new_starts'],'situacao':'Aguardando verificacao da equipe'})
print('\nNENHUMA CONSULTA ALTERADA; NENHUMA MENSAGEM ENVIADA.')
watcher.close()
