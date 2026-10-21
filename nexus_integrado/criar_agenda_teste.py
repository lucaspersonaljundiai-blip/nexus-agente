"""Gera um arquivo ICS para importar MANUALMENTE em agenda Google SEPARADA.

Somente eventos ficticios, nunca enviar convites nem pessoas reais.
Importar arquivo ICS NAO equivale a sincronizacao automatica.
"""
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

TZ = ZoneInfo('America/Sao_Paulo')


def ics_dt(date_hour):
    aware=datetime.fromisoformat(date_hour).replace(tzinfo=TZ)
    return aware.astimezone(timezone.utc).strftime('%Y%m%dT%H%M%SZ')


def generate(filename):
    # Horarios ocupados propositalmente; 22/10 as 14h e 15h ficam LIVRES.
    data = [
        ('dentista-a-bloqueio-9', '2026-10-22T09:00:00', 60, 'TESTE NEXUS - Bloqueio externo ficticio'),
        ('dentista-a-consulta-10', '2026-10-22T10:00:00', 60, 'TESTE NEXUS - Consulta ficticia'),
        ('dentista-a-ana-original', '2026-10-29T14:00:00', 60, 'TESTE NEXUS - Consulta original ficticia'),
    ]
    lines=['BEGIN:VCALENDAR','VERSION:2.0','PRODID:-//NEXUS-Dentario//Agenda de Testes 0.5//PT-BR',
           'CALSCALE:GREGORIAN','METHOD:PUBLISH','X-WR-CALNAME:NEXUS Dentario Testes']
    for uid,start,minutes,summary in data:
        start_dt=datetime.fromisoformat(start).replace(tzinfo=TZ)
        end_dt=start_dt+timedelta(minutes=minutes)
        lines += [
            'BEGIN:VEVENT',
            f'UID:{uid}@nexus.test.invalid',
            'DTSTAMP:20261020T120000Z',
            f'DTSTART:{start_dt.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")}',
            f'DTEND:{end_dt.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")}',
            f'SUMMARY:{summary}',
            'DESCRIPTION:Apenas simulacao - nao e consulta real',
            'TRANSP:OPAQUE',
            'STATUS:CONFIRMED',
            'END:VEVENT'
        ]
    lines.append('END:VCALENDAR')
    Path(filename).write_bytes(('\r\n'.join(lines)+'\r\n').encode('utf-8'))
    return filename


if __name__ == '__main__':
    path=Path(__file__).with_name('agenda_nexus_teste.ics')
    print('Gerado:',generate(path))
