"""NEXUS: conferência SOMENTE LEITURA de horários no Google Calendar.

NÃO cria/edita eventos. NÃO autentica sozinho e NÃO concede autorização.
Token temporário obtido legalmente via OAuth com escopo readonly deve estar na
variável NEXUS_GOOGLE_ACCESS_TOKEN. Nunca imprimir, armazenar ou compartilhar tokens.

Usar apenas em calendário de teste sem dados de pacientes até avaliação de
segurança, LGPD e integração transacional de produção.
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, date, time, timezone
from zoneinfo import ZoneInfo
from nexus_engine import dt, intersects, ScheduleError


class GoogleCalendarSomenteLeitura:
    API = 'https://www.googleapis.com/calendar/v3/calendars/{}/events'

    def __init__(self, provider_to_calendar: dict[str, str], *, token: str | None = None,
                 fetch_page=None, timezone_name='America/Sao_Paulo'):
        if not provider_to_calendar or any(not p or not cal for p, cal in provider_to_calendar.items()):
            raise ScheduleError('Exige mapeamento explicito dos profissionais para agendas de teste')
        self.mapping = dict(provider_to_calendar)
        self.token = token or os.environ.get('NEXUS_GOOGLE_ACCESS_TOKEN')
        self.fetch_page = fetch_page or self._http_fetch
        self.tz = ZoneInfo(timezone_name)

    def _http_fetch(self, calendar_id, query):
        if not self.token:
            raise ScheduleError('Token de leitura nao configurado. Operacao bloqueada.')
        url = self.API.format(urllib.parse.quote(calendar_id, safe='')) + '?' + urllib.parse.urlencode(query)
        req = urllib.request.Request(url, headers={
            'Authorization': 'Bearer ' + self.token,
            'Accept': 'application/json',
            'User-Agent': 'NEXUS-TestCalendar-ReadOnly/0.5'
        }, method='GET')
        try:
            with urllib.request.urlopen(req, timeout=8) as resp:
                return json.load(resp)
        except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, ValueError) as exc:
            # Nao incluir URL, corpo remoto, nem credenciais em log/erro.
            raise ScheduleError('Falha ao consultar agenda de teste: nenhuma marcacao autorizada.') from exc

    def _stamp(self, field):
        if 'dateTime' in field:
            return dt(field['dateTime'])
        if 'date' in field:
            day = date.fromisoformat(field['date'])
            return datetime.combine(day, time.min, tzinfo=self.tz)
        raise ScheduleError('Evento externo sem data de inicio/fim valida')

    def slot_allowed(self, slot) -> bool:
        """Falha fechada: apenas true após leitura online completa e sem conflito.

        Nunca confia em snapshots antigos e NUNCA grava no Calendar.
        Chamado tanto ao oferecer como ao aceitar uma antecipacao.
        """
        provider = slot['provider_id']
        if provider not in self.mapping:
            raise ScheduleError('Profissional sem agenda de teste mapeada')
        start, end = dt(slot['start_at']), dt(slot['end_at'])
        if end <= start:
            raise ScheduleError('Intervalo invalido')
        cal = self.mapping[provider]
        query = {
            'timeMin': start.isoformat(), 'timeMax': end.isoformat(),
            'singleEvents': 'true', 'showDeleted': 'false',
            'maxResults': '2500'
        }
        visited = set()
        for _ in range(20):
            page = self.fetch_page(cal, dict(query))
            if not isinstance(page, dict) or not isinstance(page.get('items'), list):
                raise ScheduleError('Resposta incompleta da agenda de teste; operacao bloqueada')
            for event in page['items']:
                if event.get('status') == 'cancelled' or event.get('transparency') == 'transparent':
                    continue
                if 'start' not in event or 'end' not in event:
                    raise ScheduleError('Evento externo sem intervalo; operacao bloqueada')
                s, e = self._stamp(event['start']), self._stamp(event['end'])
                if s >= e:
                    raise ScheduleError('Intervalo externo invalido')
                if start < e and s < end:
                    return False
            next_page = page.get('nextPageToken')
            if not next_page:
                return True
            if next_page in visited:
                raise ScheduleError('Paginacao circular da agenda; operacao bloqueada')
            visited.add(next_page)
            query['pageToken'] = next_page
        raise ScheduleError('Agenda com excesso de paginas; operacao bloqueada')
