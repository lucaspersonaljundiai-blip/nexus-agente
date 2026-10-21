"""Fail-closed, transport-free calendar preference/slot contract.

This module cannot read a provider calendar or confirm appointments. Callers must
supply a recent authorized calendar view and MUST re-read the real calendar and
use the protected separate confirmation transaction before writing any event.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
import base64
import hashlib
import hmac
import json
import re

from .channel_presentation import MenuChoice, plan_interactive_menu

_ID = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$')
_ZONE = ZoneInfo('America/Sao_Paulo')


def _aware(t: datetime) -> bool:
    return isinstance(t, datetime) and t.tzinfo is not None and t.utcoffset() is not None


def _identifier(value: str) -> str:
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise ValueError('Identificador inválido')
    return value


@dataclass(frozen=True)
class CalendarSlot:
    slot_id: str
    professional_id: str
    begins_at: datetime
    ends_at: datetime

    def __post_init__(self):
        _identifier(self.slot_id)
        _identifier(self.professional_id)
        if not _aware(self.begins_at) or not _aware(self.ends_at):
            raise ValueError('Vaga sem fuso horário')
        if not timedelta(minutes=5) <= self.ends_at - self.begins_at <= timedelta(hours=8):
            raise ValueError('Duração da vaga inválida')


@dataclass(frozen=True)
class CalendarView:
    clinic_id: str
    fetched_at: datetime
    slots: tuple[CalendarSlot, ...]

    def __post_init__(self):
        _identifier(self.clinic_id)
        if not _aware(self.fetched_at) or not isinstance(self.slots, tuple) or len(self.slots) > 200:
            raise ValueError('Fotografia de agenda inválida')
        if any(not isinstance(s, CalendarSlot) for s in self.slots):
            raise ValueError('Vaga incorreta')
        if len({s.slot_id for s in self.slots}) != len(self.slots):
            raise ValueError('Vaga duplicada')
        # Two overlapping choices for the same professional are ambiguous.
        by_professional: dict[str, list[CalendarSlot]] = {}
        for slot in self.slots:
            by_professional.setdefault(slot.professional_id, []).append(slot)
        for group in by_professional.values():
            ordered = sorted(group, key=lambda s: s.begins_at)
            if any(a.ends_at > b.begins_at for a, b in zip(ordered, ordered[1:])):
                raise ValueError('Horários conflitantes no mesmo profissional')


def _fresh_slots(view: CalendarView, *, now: datetime, max_age_seconds: int) -> tuple[CalendarSlot, ...]:
    if not isinstance(view, CalendarView) or not _aware(now):
        raise ValueError('Agenda ou relógio inválido')
    if type(max_age_seconds) is not int or not 1 <= max_age_seconds <= 900:
        raise ValueError('Validade inadequada')
    age = (now - view.fetched_at).total_seconds()
    if age < -30 or age > max_age_seconds:
        raise ValueError('Fotografia de agenda vencida ou futura')
    return tuple(sorted((s for s in view.slots if s.begins_at > now), key=lambda s: (s.begins_at, s.slot_id)))


def preference_prompt(view: CalendarView, *, now: datetime) -> dict:
    """Availability was supplied by caller, not fetched here. No actual offers yet."""
    options = _fresh_slots(view, now=now, max_age_seconds=300)
    if not options:
        return {'kind': 'no_availability', 'message': 'Não encontrei horários. Deseja falar com a equipe?',
                'revalidated_externally': False, 'booking_performed': False}
    menu = plan_interactive_menu('Consultei os horários informados pela agenda. Prefere algum dia ou horário?', (
        MenuChoice('priority.day', 'Prefiro um dia'),
        MenuChoice('priority.time', 'Prefiro um horário'),
        MenuChoice('priority.any', 'Sem preferência'),
    ))
    menu['availability_is_caller_supplied'] = True
    menu['must_refresh_before_confirmation'] = True
    return menu


def preference_options(view: CalendarView, *, now: datetime, mode: str, page: int = 0) -> dict:
    options = _fresh_slots(view, now=now, max_age_seconds=300)
    if not options:
        return {'kind': 'no_availability', 'booking_performed': False}
    if mode == 'day':
        values = sorted({s.begins_at.astimezone(_ZONE).date().isoformat() for s in options})
        menu_choices = tuple(MenuChoice('day:' + d, d[8:10] + '/' + d[5:7] + '/' + d[:4]) for d in values)
        question = 'Qual dia fica melhor para você?'
    elif mode == 'time':
        values = sorted({s.begins_at.astimezone(_ZONE).strftime('%H:%M') for s in options})
        menu_choices = tuple(MenuChoice('time:' + h, h) for h in values)
        question = 'Qual horário fica melhor para você?'
    else:
        raise ValueError('Prioridade inválida')
    result = plan_interactive_menu(question, menu_choices, page=page)
    result['availability_is_caller_supplied'] = True
    result['booking_performed'] = False
    return result


def slots_for_choice(view: CalendarView, *, now: datetime, mode: str,
                     chosen: str, page: int = 0) -> dict:
    """Make clickable slots from a fresh view, not from an old poll.

    Do not call this with a stale provider snapshot or treat the returned IDs as
    a confirmation: the actual second click and calendar write are separate.
    """
    options = _fresh_slots(view, now=now, max_age_seconds=300)
    if mode == 'day' and isinstance(chosen, str) and re.fullmatch(r'day:\d{4}-\d{2}-\d{2}', chosen):
        relevant = [s for s in options if s.begins_at.astimezone(_ZONE).date().isoformat() == chosen[4:]]
        label = lambda s: s.begins_at.astimezone(_ZONE).strftime('%H:%M')
    elif mode == 'time' and isinstance(chosen, str) and re.fullmatch(r'time:[0-2]\d:[0-5]\d', chosen):
        relevant = [s for s in options if s.begins_at.astimezone(_ZONE).strftime('%H:%M') == chosen[5:]]
        label = lambda s: s.begins_at.astimezone(_ZONE).strftime('%d/%m %H:%M')
    elif mode == 'any' and chosen == 'priority.any':
        relevant = list(options)
        label = lambda s: s.begins_at.astimezone(_ZONE).strftime('%d/%m %H:%M')
    else:
        raise ValueError('Escolha de preferência inválida')
    if not relevant:
        return {'kind': 'no_availability', 'booking_performed': False, 'must_refresh': True}
    result = plan_interactive_menu('Escolha uma vaga disponível. A confirmação virá em seguida.',
                                   tuple(MenuChoice(s.slot_id, label(s)) for s in relevant), page=page)
    # Off-page IDs are never selectable replies.
    result['slot_ids'] = list(result['choice_ids'])
    result['total_matching_slots'] = len(relevant)
    result['fetched_at'] = view.fetched_at.isoformat()
    result['booking_performed'] = False
    result['requires_separate_confirmation'] = True
    return result


def _unique_selection_json_fields(pairs: list[tuple[str, object]]) -> dict:
    """Even a validly signed mock capability cannot contain ambiguous claims."""
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError('Campo duplicado no token de seleção')
        obj[key] = value
    return obj


def _reject_nonfinite_selection_constant(value: str):
    raise ValueError('Número não finito no token de seleção')


def _secret(value: bytes) -> bytes:
    if not isinstance(value, bytes) or len(value) < 32:
        raise ValueError('Segredo insuficiente')
    return value


def _patient_digest(secret: bytes, clinic: str, patient_reference: str) -> str:
    if not isinstance(patient_reference, str) or not 1 <= len(patient_reference) <= 256 or not patient_reference.strip():
        raise ValueError('Paciente inválido')
    return hmac.new(secret, (clinic + '\0' + patient_reference).encode('utf-8'), hashlib.sha256).hexdigest()


def seal_slot_selection(view: CalendarView, *, slot_id: str, patient_reference: str,
                        now: datetime, secret: bytes, lifetime_seconds: int = 300) -> str:
    """Server-held first-click capability, not a WhatsApp reply ID or booking token."""
    secret = _secret(secret)
    if type(lifetime_seconds) is not int or not 1 <= lifetime_seconds <= 600:
        raise ValueError('Expiração inválida')
    slots = _fresh_slots(view, now=now, max_age_seconds=300)
    slot = next((s for s in slots if s.slot_id == slot_id), None)
    if slot is None:
        raise ValueError('Opção indisponível')
    # v3 binds the *professional* too. Previously a provider reassignment
    # keeping slot ID/time unchanged could pass post-click revalidation.
    # Old v2 first-click capabilities must be rejected and reissued.
    data = {'v': 3, 'clinic': view.clinic_id, 'patient': _patient_digest(secret, view.clinic_id, patient_reference),
            'slot': slot.slot_id, 'professional': slot.professional_id,
            'start': slot.begins_at.astimezone(timezone.utc).isoformat(),
            'end': slot.ends_at.astimezone(timezone.utc).isoformat(),
            'issued': now.astimezone(timezone.utc).isoformat(),
            'snapshot': view.fetched_at.astimezone(timezone.utc).isoformat(),
            'expires': (now.astimezone(timezone.utc) + timedelta(seconds=lifetime_seconds)).isoformat()}
    payload = base64.urlsafe_b64encode(json.dumps(data, sort_keys=True, separators=(',', ':')).encode()).rstrip(b'=').decode()
    sig = hmac.new(secret, payload.encode('ascii'), hashlib.sha256).hexdigest()
    return payload + '.' + sig


def revalidate_slot_selection(token: str, view: CalendarView, *, patient_reference: str,
                              now: datetime, secret: bytes) -> dict:
    """Checks first click against NEW calendar view; never confirms a booking."""
    secret = _secret(secret)
    if not isinstance(token, str) or len(token) > 4096 or not _aware(now):
        raise ValueError('Seleção inválida')
    try:
        payload, signature = token.rsplit('.', 1)
        if not re.fullmatch(r'[A-Za-z0-9_-]+', payload) or not re.fullmatch(r'[0-9a-f]{64}', signature):
            raise ValueError('Token inválido')
        if not hmac.compare_digest(hmac.new(secret, payload.encode('ascii'), hashlib.sha256).hexdigest(), signature):
            raise PermissionError('Assinatura inválida')
        data = json.loads(base64.urlsafe_b64decode(payload + '=' * (-len(payload) % 4)),
                          object_pairs_hook=_unique_selection_json_fields,
                          parse_constant=_reject_nonfinite_selection_constant)
        if type(data) is not dict or set(data) != {'v', 'clinic', 'patient', 'slot', 'professional', 'start', 'end', 'issued', 'snapshot', 'expires'} or data['v'] != 3:
            raise ValueError('Formato inválido')
        if data['clinic'] != view.clinic_id or not hmac.compare_digest(data['patient'], _patient_digest(secret, view.clinic_id, patient_reference)):
            raise PermissionError('Clínica ou paciente diferente')
        issued = datetime.fromisoformat(data['issued'])
        original_snapshot = datetime.fromisoformat(data['snapshot'])
        expires = datetime.fromisoformat(data['expires'])
        if (not all(_aware(t) for t in (issued, original_snapshot, expires))
                or original_snapshot > issued or now < issued or now >= expires
                or expires <= issued or expires - issued > timedelta(minutes=10)):
            raise ValueError('Seleção vencida ou inconsistente')
        # A fresh-by-age cache is not proof of a read after the first click.
        if (view.fetched_at.astimezone(timezone.utc) <= issued.astimezone(timezone.utc)
                or view.fetched_at.astimezone(timezone.utc) <= original_snapshot.astimezone(timezone.utc)):
            raise ValueError('Agenda não atualizada após a escolha')
        slots = _fresh_slots(view, now=now, max_age_seconds=300)
        current = next((s for s in slots if s.slot_id == data['slot']), None)
        if (current is None or current.professional_id != data['professional']
                or current.begins_at.astimezone(timezone.utc).isoformat() != data['start']
                or current.ends_at.astimezone(timezone.utc).isoformat() != data['end']):
            raise ValueError('Horário modificado ou indisponível')
        return {'slot_id': current.slot_id, 'first_click_valid': True,
                'booking_confirmed': False, 'requires_separate_explicit_confirmation': True,
                'external_calendar_revalidated_by_this_module': False}
    except (ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
        raise ValueError('Token ou seleção inválidos') from exc
