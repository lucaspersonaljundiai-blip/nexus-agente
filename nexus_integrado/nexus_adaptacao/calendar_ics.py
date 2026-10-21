"""Importação conservadora de bloqueios de um calendário ICS para testes *offline*.

Nenhuma chamada de rede, leitura de credenciais ou escrita em calendário real.
Somente eventos de horário ocupado, não armazena SUMMARY/DESCRIPTION/ATTENDEE.
Cada arquivo ICS representa a agenda de UM profissional informado pelo chamador.
A recorrência é rejeitada (fail closed) até existir expansão confiável.
"""
from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
from hashlib import sha256
from zoneinfo import ZoneInfo

from .rules import Appointment


class CalendarImportError(ValueError):
    """Não use dados de um ICS parcial/incompatível como agenda livre."""


def _unfold(ics: str) -> list[str]:
    if len(ics) > 5_000_000:
        raise CalendarImportError("Arquivo ICS excede limite de tamanho")
    result: list[str] = []
    for raw in ics.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if raw.startswith((" ", "\t")):
            if not result:
                raise CalendarImportError("Quebra de linha ICS inválida")
            result[-1] += raw[1:]
        elif raw:
            result.append(raw)
    return result


def _properties(lines: list[str]) -> dict[str, tuple[str, dict[str, str]]]:
    props: dict[str, tuple[str, dict[str, str]]] = {}
    for line in lines:
        if ":" not in line:
            raise CalendarImportError("Propriedade ICS inválida")
        left, value = line.split(":", 1)
        parts = left.split(";")
        key = parts[0].upper()
        opts: dict[str, str] = {}
        for param in parts[1:]:
            if "=" not in param:
                raise CalendarImportError("Parâmetro ICS inválido")
            k, v = param.split("=", 1)
            opts[k.upper()] = v.strip('"')
        # Propriedades repetidas de horário têm semântica ambígua: não adivinhar.
        if key in props and key in {"UID", "DTSTART", "DTEND", "DURATION", "STATUS", "TRANSP"}:
            raise CalendarImportError(f"Propriedade ICS repetida: {key}")
        props[key] = (value, opts)
    return props


def _read_date(prop: tuple[str, dict[str, str]], default_timezone: ZoneInfo) -> tuple[datetime, bool]:
    raw, options = prop
    tzid = options.get("TZID")
    is_date = options.get("VALUE", "").upper() == "DATE" or (len(raw) == 8 and raw.isdigit())
    if is_date:
        if tzid or raw.endswith("Z") or len(raw) != 8:
            raise CalendarImportError("Data de dia inteiro inválida")
        try:
            day = datetime.strptime(raw, "%Y%m%d").date()
            return datetime.combine(day, time.min, default_timezone), True
        except ValueError as error:
            raise CalendarImportError("Data ICS inválida") from error
    if raw.endswith("Z"):
        if tzid:
            raise CalendarImportError("UTC e TZID ao mesmo tempo")
        zone = timezone.utc
        raw = raw[:-1]
    else:
        try:
            zone = ZoneInfo(tzid) if tzid else default_timezone
        except (KeyError, ValueError) as error:
            raise CalendarImportError("Fuso horário ICS não reconhecido") from error
    fmt = "%Y%m%dT%H%M%S" if len(raw) == 15 else "%Y%m%dT%H%M" if len(raw) == 13 else None
    if not fmt:
        raise CalendarImportError("Horário ICS não suportado")
    try:
        parsed = datetime.strptime(raw, fmt).replace(tzinfo=zone)
    except ValueError as error:
        raise CalendarImportError("Horário ICS inválido") from error
    # Detectar horários locais inexistentes (e.g. transição para horário de verão).
    if isinstance(zone, ZoneInfo):
        back = parsed.astimezone(timezone.utc).astimezone(zone)
        if back.replace(fold=parsed.fold) != parsed:
            raise CalendarImportError("Horário local inexistente")
        other = parsed.replace(fold=1)
        if other.utcoffset() != parsed.utcoffset():
            raise CalendarImportError("Horário local ambíguo durante mudança de fuso")
    return parsed, False


def import_ics_busy_events(
    ics_text: str, *, professional_id: str, unit_id: str,
    default_timezone: str = "America/Sao_Paulo",
) -> tuple[Appointment, ...]:
    """Converte VEVENT ocupado em intervalos bloqueados para um profissional.

    Não interpreta texto clínico, não expande recorrência e não grava nada.
    Falha completamente se houver um evento ambíguo, evitando falsa disponibilidade.
    """
    if not professional_id or not unit_id:
        raise CalendarImportError("Profissional e unidade são necessários")
    try:
        zone = ZoneInfo(default_timezone)
    except (KeyError, ValueError) as error:
        raise CalendarImportError("Fuso padrão desconhecido") from error
    lines = _unfold(ics_text)
    if "BEGIN:VCALENDAR" not in lines or "END:VCALENDAR" not in lines:
        raise CalendarImportError("Arquivo não é um VCALENDAR completo")
    in_event = False
    raw_event: list[str] = []
    found: dict[str, Appointment] = {}
    n = 0
    for line in lines:
        if line.upper() == "BEGIN:VEVENT":
            if in_event:
                raise CalendarImportError("VEVENT aninhado")
            in_event = True
            raw_event = []
        elif line.upper() == "END:VEVENT":
            if not in_event:
                raise CalendarImportError("Fechamento VEVENT isolado")
            in_event = False
            n += 1
            if n > 5000:
                raise CalendarImportError("Eventos demais no arquivo")
            p = _properties(raw_event)
            if any(name in p for name in ("RRULE", "RDATE", "EXDATE", "RECURRENCE-ID")):
                raise CalendarImportError("Recorrência ICS ainda não suportada: não assumir vaga livre")
            if p.get("STATUS", ("", {}))[0].upper() == "CANCELLED":
                continue
            if p.get("TRANSP", ("OPAQUE", {}))[0].upper() == "TRANSPARENT":
                continue
            if "UID" not in p or "DTSTART" not in p:
                raise CalendarImportError("Evento ocupado sem UID ou início")
            uid = p["UID"][0]
            if not uid:
                raise CalendarImportError("UID vazio")
            start, all_day = _read_date(p["DTSTART"], zone)
            if "DTEND" in p:
                end, end_all_day = _read_date(p["DTEND"], zone)
                if all_day != end_all_day:
                    raise CalendarImportError("Início e fim de tipos incompatíveis")
            elif all_day:
                end = start + timedelta(days=1)
            else:
                raise CalendarImportError("Evento com horário sem DTEND")
            if end <= start:
                raise CalendarImportError("Evento com período não positivo")
            digest = sha256(uid.encode("utf-8")).hexdigest()[:24]
            block = Appointment(
                appointment_id=f"ics:{digest}", patient_token=f"bloqueio:{digest}",
                professional_id=professional_id, unit_id=unit_id,
                start=start, end=end, status="confirmed",
            )
            if uid in found and found[uid] != block:
                raise CalendarImportError("UID com períodos conflitantes")
            found[uid] = block
        elif in_event:
            raw_event.append(line)
    if in_event:
        raise CalendarImportError("VEVENT sem fechamento")
    return tuple(sorted(found.values(), key=lambda e: (e.start, e.appointment_id)))
