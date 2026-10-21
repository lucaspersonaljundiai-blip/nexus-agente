"""Clickable option contracts for the LOCAL pilot; no messaging transport."""
from dataclasses import dataclass
from zoneinfo import ZoneInfo
from datetime import date


@dataclass(frozen=True)
class PollOption:
    id: str
    label: str


@dataclass(frozen=True)
class Poll:
    question: str
    options: tuple[PollOption, ...]
    offer_id: str | None = None


class PreferencePolls:
    def __init__(self, agenda, *, refresh, timezone='America/Sao_Paulo'):
        self.agenda = agenda
        self.refresh = refresh
        self.zone = ZoneInfo(timezone)

    def begin(self, patient, *, now):
        self.refresh(now)
        available = self.agenda.available_for(patient, now=now)
        if not available:
            return Poll('Não encontrei vagas disponíveis; deseja falar com a equipe?',
                        (PollOption('team', 'Falar com a equipe'),))
        return Poll('Consultei a agenda; há algum dia ou horário melhor para você?',
                    (PollOption('day', 'Escolher dia'), PollOption('time', 'Escolher horário'),
                     PollOption('any', 'Sem preferência')))


    def filters(self, patient, *, mode, now):
        """One-click menu: actual available days OR clock times, not free text."""
        if mode not in ('day', 'time'):
            raise ValueError('Priority must be day or time')
        self.refresh(now)
        available = self.agenda.available_for(patient, now=now)
        if mode == 'time':
            times = sorted({s.start.astimezone(self.zone).strftime('%H:%M') for s in available})
            return Poll('Qual horário é melhor para você?',
                        tuple(PollOption(t, t) for t in times))
        names=('segunda', 'terça', 'quarta', 'quinta', 'sexta', 'sábado', 'domingo')
        days = sorted({s.start.astimezone(self.zone).date() for s in available})
        return Poll('Qual dia é melhor para você?',
                    tuple(PollOption(d.isoformat(), f'{names[d.weekday()]}, {d:%d/%m/%Y}')
                          for d in days))

    def choose(self, patient, *, now, day=None, time=None):
        if day is not None and time is not None:
            raise ValueError('Selecione uma prioridade')
        self.refresh(now)
        with self.agenda.lock:
            available = self.agenda.available_for(patient, now=now)
            selected = [s for s in available if
                        (day is None or s.start.astimezone(self.zone).date() == day) and
                        (time is None or s.start.astimezone(self.zone).strftime('%H:%M') == time)]
            if not selected:
                return Poll('Não há vagas para essa preferência; escolha outra.', ())
            # Supersede prior pending menus so old clicks cannot book a hidden option.
            for prior in self.agenda.offers.values():
                if prior.patient_token == patient and prior.status == 'pending':
                    prior.status = 'stale'
            offer = self.agenda.create_offer(patient, now=now)
            offer.option_ids = tuple(s.slot_id for s in selected)
            offer.slot_snapshots = {s.slot_id: s for s in selected}
            options = tuple(PollOption(s.slot_id, s.start.astimezone(self.zone).strftime(
                '%H:%M' if day else '%d/%m/%Y às %H:%M')) for s in selected)
            return Poll('Selecione uma opção disponível:', options, offer.offer_id)

    def click(self, patient, poll, option_id, *, now):
        if poll.offer_id is None or option_id not in {o.id for o in poll.options}:
            raise ValueError('Opção inválida')
        with self.agenda.lock:
            offer = self.agenda.offers[poll.offer_id]
            if offer.patient_token != patient:
                raise PermissionError('Oferta de outro paciente')
            self.refresh(now)
            return self.agenda.respond(poll.offer_id, option_id, now=now)


def professional_menu():
    return Poll('O que deseja consultar?', (
        PollOption('briefing', 'Ver briefing'), PollOption('history', 'Abrir histórico'),
        PollOption('team', 'Falar com a equipe')))
