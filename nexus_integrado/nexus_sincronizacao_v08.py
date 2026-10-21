"""NEXUS v0.8: remarcacao DEMO sincronizada com uma agenda externa.

ATENCAO: demonstracao offline. O fluxo v0.7 continua apenas local;
para sincronizacao, o chamador precisa usar APENAS NexusSyncV08 para
processar a resposta de antecipacao. Nao habilitar em clinicas reais.

A Google Calendar API permite atualizacao condicional por If-Match/ETag,
mas NAO impede criacao concorrente de outros eventos sobrepostos. Por isso,
este modulo consulta conflitos e devolve revisao humana na incerteza.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import sqlite3
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from nexus_engine import NexusMotor, ScheduleError, dt, intersects
from nexus_conecta import NexusConecta


class CalendarConflict(ScheduleError):
    """Outro agente alterou um evento ou ocupou o intervalo."""


class CalendarUncertain(ScheduleError):
    """Nao sabemos se a API recebeu uma tentativa de escrita."""


def _stamps(event):
    try:
        a = event['start']['dateTime']
        b = event['end']['dateTime']
        if dt(a) >= dt(b):
            raise ValueError('negative duration')
        return a, b
    except (KeyError, TypeError, ValueError) as exc:
        raise ScheduleError('Evento externo sem horario valido (dateTime)') from exc


def _marker(event):
    return event.get('extendedProperties', {}).get('private', {}).get('nexus_demo_operation')


class AgendaExternaFicticia:
    """Simula get / events.list / update condicional, sem acessar a internet."""
    def __init__(self):
        self.events: dict[tuple[str, str], dict] = {}
        self.failed_reads = False
        self.fail_before_put = False
        self.timeout_after_put = False
        self.put_count = 0

    def add(self, calendar_id, event_id, start, end, **kwargs):
        value = {'id': event_id, 'status': 'confirmed', 'transparency': 'opaque',
                 'eventType': 'default', 'etag': '"v1"',
                 'start': {'dateTime': start}, 'end': {'dateTime': end}}
        value.update(kwargs)
        self.events[(calendar_id, event_id)] = value

    def get(self, calendar_id, event_id):
        if self.failed_reads:
            raise CalendarUncertain('Agenda externa indisponivel para leitura')
        ev = self.events.get((calendar_id, event_id))
        if ev is None:
            raise CalendarUncertain('Evento externo nao encontrado')
        return copy.deepcopy(ev)

    def occupied(self, calendar_id, start, end, *, ignore_event_id=None):
        if self.failed_reads:
            raise CalendarUncertain('Consulta de conflitos indisponivel')
        for (cal, eid), ev in self.events.items():
            if cal != calendar_id or eid == ignore_event_id:
                continue
            if ev.get('status') == 'cancelled' or ev.get('transparency') == 'transparent':
                continue
            s, e = _stamps(ev)
            if intersects(start, end, s, e):
                return True
        return False

    def put(self, calendar_id, event_id, event, *, if_match):
        if self.fail_before_put:
            raise CalendarUncertain('Falha simulada antes do PUT')
        old = self.get(calendar_id, event_id)
        if old['etag'] != if_match:
            raise CalendarConflict('ETag mudou: HTTP 412 simulado')
        value = copy.deepcopy(event)
        value['id'] = event_id
        old_version = int(re.search(r'\d+', old['etag']).group())
        value['etag'] = f'"v{old_version+1}"'
        self.events[(calendar_id, event_id)] = value
        self.put_count += 1
        if self.timeout_after_put:
            self.timeout_after_put = False
            raise CalendarUncertain('Timeout simulado APOS gravar no servidor')
        return copy.deepcopy(value)


class GoogleEventsWriteAdapter:
    """Cliente HTTPS de referencia, DESARMADO por padrao.

    Para chamadas de producao, exige projeto OAuth/seguranca revisado.
    Nao e usado nos testes e nunca recebe credenciais embutidas nos arquivos.
    """
    ROOT = 'https://www.googleapis.com/calendar/v3/calendars/'

    def __init__(self, *, allowed_calendar_id: str, token: str | None = None,
                 enable_write: bool = False, http=None):
        if not allowed_calendar_id or allowed_calendar_id == 'primary':
            raise ScheduleError('Especifique agenda de testes por ID; nunca primary')
        self.allowed = allowed_calendar_id
        self.token = token or os.environ.get('NEXUS_GOOGLE_ACCESS_TOKEN')
        self.enable_write = enable_write
        self.http = http or self._http

    def _url(self, cal, event_id=None, qs=None):
        if cal != self.allowed:
            raise ScheduleError('Agenda nao autorizada')
        url = self.ROOT + urllib.parse.quote(cal, safe='') + '/events'
        if event_id is not None:
            url += '/' + urllib.parse.quote(event_id, safe='')
        if qs:
            url += '?' + urllib.parse.urlencode(qs)
        return url

    def _http(self, method, url, body=None, headers=None):
        if not self.token:
            raise ScheduleError('Token OAuth ausente, operacao bloqueada')
        req_headers = {'Authorization': 'Bearer ' + self.token,
                       'Accept': 'application/json'}
        if headers:
            req_headers.update(headers)
        payload = json.dumps(body).encode('utf-8') if body is not None else None
        if payload is not None:
            req_headers['Content-Type'] = 'application/json; charset=utf-8'
        request = urllib.request.Request(url, headers=req_headers, data=payload, method=method)
        try:
            with urllib.request.urlopen(request, timeout=12) as resp:
                return json.loads(resp.read().decode('utf-8'))
        except urllib.error.HTTPError as exc:
            if exc.code in (409, 412):
                raise CalendarConflict('Conflito remoto na agenda') from exc
            raise CalendarUncertain(f'Falha HTTP {exc.code} na agenda') from exc
        except (OSError, TimeoutError, json.JSONDecodeError) as exc:
            raise CalendarUncertain('Resposta indisponivel ou indefinida da agenda') from exc

    def get(self, cal, event_id):
        return self.http('GET', self._url(cal, event_id))

    def occupied(self, cal, start, end, *, ignore_event_id=None):
        query = {'timeMin': start, 'timeMax': end, 'singleEvents': 'true',
                 'showDeleted': 'false', 'maxResults': '2500'}
        visited = set()
        for _ in range(20):
            page = self.http('GET', self._url(cal, qs=query))
            if not isinstance(page, dict) or not isinstance(page.get('items'), list):
                raise CalendarUncertain('Lista de eventos incompleta')
            for ev in page['items']:
                if ev.get('id') == ignore_event_id or ev.get('status') == 'cancelled' or ev.get('transparency') == 'transparent':
                    continue
                a, b = _stamps(ev)
                if intersects(start, end, a, b):
                    return True
            token = page.get('nextPageToken')
            if not token:
                return False
            if token in visited:
                raise CalendarUncertain('Paginacao invalida')
            visited.add(token)
            query['pageToken'] = token
        raise CalendarUncertain('Paginacao excedida')

    def put(self, cal, event_id, event, *, if_match):
        if not self.enable_write:
            raise ScheduleError('Escrita no Google BLOQUEADA (enable_write=False)')
        if not if_match:
            raise ScheduleError('Falta ETag obrigatoria')
        return self.http('PUT', self._url(cal, event_id), event,
                         {'If-Match': if_match})


class NexusSyncV08:
    """Coordenador de uma remarcacao DEMO entre SQLite e uma agenda externa.

    Nunca consome mensagens reais. Um unico evento e atualizado no mesmo
    calendario / profissional; 2 eventos ou 2 calendarios requerem outro protocolo.
    Estado duravel permite reconciliar timeout ocorrido apos gravacao externa.
    """
    ACTIVE = ('prepared', 'uncertain', 'written')

    def __init__(self, motor: NexusMotor, menu: NexusConecta, agenda,
                 provider_to_calendar: dict[str, str], *, after_put_hook=None):
        self.motor = motor
        self.menu = menu
        self.db = motor.con
        self.agenda = agenda
        self.mapping = dict(provider_to_calendar)
        self.after_put_hook = after_put_hook
        # O fluxo automatizado v0.8 e estritamente demo; GoogleEventsWriteAdapter
        # documenta a API, mas nao pode ser habilitado por este coordenador.
        if not isinstance(agenda, AgendaExternaFicticia):
            raise ScheduleError('v0.8 so permite agenda EXTERNA FICTICIA')
        self.db.executescript('''
          CREATE TABLE IF NOT EXISTS nexus_sync_ops (
            request_id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL,
            patient_id TEXT NOT NULL, proposal_id INTEGER NOT NULL,
            option_number INTEGER NOT NULL, original_appointment_id INTEGER NOT NULL,
            src_slot_id TEXT NOT NULL, dest_slot_id TEXT NOT NULL,
            calendar_id TEXT NOT NULL, event_id TEXT NOT NULL,
            original_start TEXT NOT NULL, original_end TEXT NOT NULL,
            target_start TEXT NOT NULL, target_end TEXT NOT NULL,
            original_etag TEXT NOT NULL, marker TEXT NOT NULL UNIQUE,
            requested_at TEXT NOT NULL, state TEXT NOT NULL,
            new_appointment_id INTEGER, error_code TEXT
          );
          CREATE UNIQUE INDEX IF NOT EXISTS sync_pending_per_source
            ON nexus_sync_ops(original_appointment_id)
            WHERE state IN ('prepared','uncertain','written');
          CREATE UNIQUE INDEX IF NOT EXISTS sync_pending_per_dest
            ON nexus_sync_ops(dest_slot_id)
            WHERE state IN ('prepared','uncertain','written');
        ''')

    def _op(self, request_id):
        return self.db.execute('SELECT * FROM nexus_sync_ops WHERE request_id=?', (request_id,)).fetchone()

    def _state(self, req, state, code=None):
        with self.motor.tx():
            self.db.execute('UPDATE nexus_sync_ops SET state=?,error_code=? WHERE request_id=?', (state, code, req))

    def _result(self, req):
        op = self._op(req)
        return {'status': op['state'], 'request_id': req,
                'new_appointment_id': op['new_appointment_id'],
                'manual_review_required': op['state'] in ('uncertain','manual_review'),
                'messages_sent': 0}

    @staticmethod
    def _check_simple(event):
        if event.get('status') != 'confirmed' or event.get('transparency') == 'transparent':
            raise CalendarConflict('Evento de origem nao esta confirmado e ocupado')
        if event.get('eventType', 'default') != 'default' or event.get('recurrence') or event.get('recurringEventId'):
            raise CalendarConflict('Eventos recorrentes/especiais exigem revisao humana')
        if event.get('attendees'):
            raise CalendarConflict('Eventos com convidados exigem fluxo de notificacao separado')
        if not event.get('etag'):
            raise CalendarUncertain('Evento sem ETag')

    def accept_choice_demo(self, *, request_id, proposal_id, patient_id, option_number,
                           calendar_id, event_id, now):
        """Tenta confirmar uma escolha DE TESTE, sem envio de mensagens."""
        dt(now)
        if not all(isinstance(x, str) and x.startswith('demo:')
                   for x in (request_id, calendar_id, event_id)):
            raise ScheduleError('Somente identificadores demo:* sao aceitos')
        if type(option_number) is not int or option_number <= 0:
            raise ScheduleError('Opcao invalida')
        identity = [proposal_id, patient_id, option_number, calendar_id, event_id]
        digest = hashlib.sha256(json.dumps(identity).encode()).hexdigest()
        prev = self._op(request_id)
        if prev:
            if prev['fingerprint'] != digest:
                raise ScheduleError('ID de mensagem reutilizado para outra escolha')
            return self.reconcile_demo(request_id)
        with self.motor.tx():
            prop = self.db.execute('SELECT * FROM choice_proposals WHERE id=?', (proposal_id,)).fetchone()
            if not prop or prop['status'] != 'pending' or prop['patient_id'] != patient_id:
                raise ScheduleError('Proposta nao ativa ou identidade incorreta')
            if dt(now) >= dt(prop['expires_at']):
                raise ScheduleError('Resposta apos o vencimento da proposta')
            option = self.db.execute('''SELECT s.*,o.active FROM choice_options o
                JOIN slots s ON s.id=o.slot_id WHERE o.proposal_id=? AND o.option_number=?''',
                (proposal_id, option_number)).fetchone()
            if not option or not option['active']:
                raise ScheduleError('Opcao nao esta ativa')
            src = self.db.execute('''SELECT a.*,s.start_at old_start,s.end_at old_end,
                                      s.provider_id old_provider
                FROM appointments a JOIN slots s ON s.id=a.slot_id WHERE a.id=?''',
                (prop['appointment_id'],)).fetchone()
            if not src or src['status'] != 'scheduled' or src['patient_id'] != patient_id:
                raise ScheduleError('Agendamento original alterado')
            if option['provider_id'] != src['old_provider']:
                raise ScheduleError('Outro profissional exige fluxo de duas agendas')
            if self.mapping.get(src['old_provider']) != calendar_id:
                raise ScheduleError('Agenda do profissional incorreta')
            if not (dt(now) < dt(option['start_at']) < dt(src['old_start'])):
                raise ScheduleError('Nao e uma antecipacao valida')
            if not (self.motor._can_do(option, src['procedure'])
                    and self.motor._slot_free(option['id'])
                    and self.motor._patient_free(patient_id, option, src['id'])):
                raise ScheduleError('Conflito ou incompatibilidade na agenda local')
            if prop['windows_json'] and not self.motor._has_window(json.loads(prop['windows_json']), option):
                raise ScheduleError('Fora da disponibilidade informada pelo paciente')
            if self.agenda.occupied(calendar_id, option['start_at'], option['end_at'], ignore_event_id=event_id):
                raise CalendarConflict('Destino ocupado na agenda externa')
            event = self.agenda.get(calendar_id, event_id)
            self._check_simple(event)
            old_start, old_end = _stamps(event)
            if (dt(old_start) != dt(src['old_start']) or dt(old_end) != dt(src['old_end'])
                    or _marker(event)):
                raise CalendarConflict('Evento externo mudou ou ja esta marcado por outra operacao')
            marker = hashlib.sha256(('nexus-demo|' + request_id + '|' + digest).encode()).hexdigest()[:32]
            try:
                self.db.execute('''INSERT INTO nexus_sync_ops(
                    request_id,fingerprint,patient_id,proposal_id,option_number,
                    original_appointment_id,src_slot_id,dest_slot_id,calendar_id,event_id,
                    original_start,original_end,target_start,target_end,
                    original_etag,marker,requested_at,state)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'prepared')''',
                    (request_id,digest,patient_id,proposal_id,option_number,src['id'],src['slot_id'],
                     option['id'],calendar_id,event_id,old_start,old_end,option['start_at'],
                     option['end_at'],event['etag'],marker,now))
            except sqlite3.IntegrityError as exc:
                raise ScheduleError('Outra remarcacao ja esta pendente para a consulta ou vaga') from exc
        return self.reconcile_demo(request_id)

    def reconcile_demo(self, request_id):
        """Retoma uma operacao apos timeout, reinicio ou resposta repetida."""
        op = self._op(request_id)
        if not op:
            raise ScheduleError('Operacao nao encontrada')
        if op['state'] in ('completed','conflict','compensated','manual_review'):
            return self._result(request_id)
        try:
            ev = self.agenda.get(op['calendar_id'], op['event_id'])
            self._check_simple(ev)
            current_start, current_end = _stamps(ev)
            at_old = (dt(current_start) == dt(op['original_start']) and
                      dt(current_end) == dt(op['original_end']))
            at_new = (dt(current_start) == dt(op['target_start']) and
                      dt(current_end) == dt(op['target_end']))
            same_marker = (_marker(ev) == op['marker'])
            if at_new and same_marker:
                self._state(request_id, 'written')
                return self._finalize_demo(request_id)
            if not at_old or _marker(ev):
                self._state(request_id, 'manual_review', 'external_changed')
                return self._result(request_id)
            if ev['etag'] != op['original_etag']:
                self._state(request_id, 'conflict', 'etag_changed')
                return self._result(request_id)
            if self.agenda.occupied(op['calendar_id'], op['target_start'], op['target_end'],
                                    ignore_event_id=op['event_id']):
                self._state(request_id, 'conflict', 'slot_occupied')
                return self._result(request_id)
            # Modifica o MESMO evento, nao o apaga nem cria um segundo.
            value = copy.deepcopy(ev)
            value['start'] = {'dateTime': op['target_start']}
            value['end'] = {'dateTime': op['target_end']}
            ext = value.setdefault('extendedProperties', {}).setdefault('private', {})
            ext['nexus_demo_operation'] = op['marker']
            self.agenda.put(op['calendar_id'], op['event_id'], value, if_match=ev['etag'])
            if self.after_put_hook:
                self.after_put_hook()  # permite simular interrupcao ANTES da gravacao local
            self._state(request_id, 'written')
            return self._finalize_demo(request_id)
        except CalendarConflict:
            self._state(request_id, 'conflict', 'http_412')
            return self._result(request_id)
        except (CalendarUncertain, OSError):
            self._state(request_id, 'uncertain', 'remote_unavailable')
            return self._result(request_id)

    def _compensate_demo(self, request_id, error_code):
        """Tenta voltar o evento ao horario de origem se a alteracao local falhou."""
        op = self._op(request_id)
        try:
            ev = self.agenda.get(op['calendar_id'], op['event_id'])
            if _marker(ev) != op['marker']:
                raise CalendarConflict('Evento alterado por terceiro; nao sobrescrever')
            start, end = _stamps(ev)
            if (dt(start) != dt(op['target_start']) or dt(end) != dt(op['target_end'])):
                raise CalendarConflict('Evento remoto em outro horario; nao sobrescrever')
            if self.agenda.occupied(op['calendar_id'], op['original_start'], op['original_end'],
                                    ignore_event_id=op['event_id']):
                raise CalendarConflict('Origem ocupada; nao desfazer com conflito')
            value = copy.deepcopy(ev)
            value['start'] = {'dateTime': op['original_start']}
            value['end'] = {'dateTime': op['original_end']}
            value['extendedProperties']['private'].pop('nexus_demo_operation', None)
            self.agenda.put(op['calendar_id'], op['event_id'], value, if_match=ev['etag'])
            restored = self.agenda.get(op['calendar_id'], op['event_id'])
            a, b = _stamps(restored)
            if dt(a)!=dt(op['original_start']) or dt(b)!=dt(op['original_end']) or _marker(restored):
                raise CalendarUncertain('Nao comprovou reversao externa')
            self._state(request_id, 'compensated', error_code)
        except (CalendarConflict, CalendarUncertain, ScheduleError):
            self._state(request_id, 'manual_review', 'compensation_failed')
        return self._result(request_id)

    def _finalize_demo(self, request_id):
        op = self._op(request_id)
        try:
            if self.agenda.occupied(op['calendar_id'], op['target_start'], op['target_end'],
                                    ignore_event_id=op['event_id']):
                return self._compensate_demo(request_id, 'new_conflict_after_write')
            with self.motor.tx():
                src = self.db.execute('SELECT * FROM appointments WHERE id=?',
                                      (op['original_appointment_id'],)).fetchone()
                prop = self.db.execute('SELECT * FROM choice_proposals WHERE id=?',
                                       (op['proposal_id'],)).fetchone()
                slot = self.motor._slot(op['dest_slot_id'])
                valid = (src and src['status']=='scheduled' and src['slot_id']==op['src_slot_id']
                         and prop and prop['status'] in ('pending','expired')
                         and prop['appointment_id']==op['original_appointment_id']
                         and self.motor._slot_free(op['dest_slot_id'])
                         and self.motor._patient_free(op['patient_id'], slot, src['id'])
                         and self.motor._can_do(slot, src['procedure']))
                if not valid:
                    # Compensar FORA da transacao SQLite.
                    raise CalendarConflict('Agenda local mudou durante a sincronizacao')
                self.db.execute('UPDATE appointments SET status=? WHERE id=?',
                                ('moved', src['id']))
                appt_id = self.db.execute('''INSERT INTO appointments(
                   patient_id,slot_id,procedure,status,source,origin_id)
                   VALUES (?,?,?,'scheduled','early',?)''',
                   (op['patient_id'],op['dest_slot_id'],src['procedure'],src['id'])).lastrowid
                self.db.execute('''UPDATE choice_proposals
                   SET status='accepted',accepted_slot=? WHERE id=?''',
                   (op['dest_slot_id'], op['proposal_id']))
                self.db.execute('''UPDATE nexus_sync_ops SET state='completed',
                   new_appointment_id=?,error_code=NULL WHERE request_id=?''',
                   (appt_id, request_id))
        except (CalendarConflict, sqlite3.Error, ScheduleError):
            return self._compensate_demo(request_id, 'local_conflict')
        # A janela entre validacao externa e confirmacao interna nao e atomica.
        # Se detectarmos alteracao externa, solicitamos revisao (nao 'sucesso').
        try:
            ev = self.agenda.get(op['calendar_id'], op['event_id'])
            st, en = _stamps(ev)
            if (dt(st) != dt(op['target_start']) or dt(en) != dt(op['target_end'])
                    or _marker(ev) != op['marker'] or
                    self.agenda.occupied(op['calendar_id'], op['target_start'], op['target_end'],
                                         ignore_event_id=op['event_id'])):
                self._state(request_id, 'manual_review', 'post_commit_external_conflict')
        except (CalendarUncertain, ScheduleError):
            self._state(request_id, 'manual_review', 'post_commit_unverifiable')
        return self._result(request_id)

    def pending_review(self):
        """Painel tecnico resumido, sem dados de saúde."""
        return [dict(r) for r in self.db.execute('''SELECT request_id,state,error_code
            FROM nexus_sync_ops WHERE state IN ('uncertain','manual_review') ORDER BY request_id''')]
