"""Bridge: historical OAuth + multiespecialty reader. Never writes Google."""
from datetime import timedelta
from nexus_google_v09 import validate_calendar_id, get_readonly_credentials, READ_SCOPES
from .google_readonly import fetch_google_busy_snapshot, CalendarReadOnlyError
from .dashboard import SlotState


def read_with_historical_oauth(*, state_dir, calendar_id, professional_id,
                              unit_id, period_start, period_end,
                              credential_provider=get_readonly_credentials,
                              page_loader=None, fetched_at=None):
    calendar_id = validate_calendar_id(calendar_id)
    credentials = credential_provider(state_dir=state_dir, interactive=False)
    scopes = set(getattr(credentials, 'granted_scopes', None) or
                 getattr(credentials, 'scopes', ()) or ())
    if scopes != set(READ_SCOPES):
        raise CalendarReadOnlyError('Exigir credencial exclusiva de leitura')
    return fetch_google_busy_snapshot(
        calendar_id=calendar_id, professional_id=professional_id, unit_id=unit_id,
        period_start=period_start, period_end=period_end,
        bearer_token=credentials.token, page_loader=page_loader, fetched_at=fetched_at)


def persist_configured_scope(store, snapshot, slots, *, clinic_id, specialty, now):
    """Persist a COMPLETE configured single-professional specialty scope.

    Do not call with fragments of a specialty: replace_snapshot replaces its scope.
    Unknown/out-of-window slots fail closed; Google emptiness creates no slots.
    These are occupancy indicators, never transactional booking authorization.
    """
    snapshot.require_fresh(now=now)
    batch = []
    for slot in slots:
        if (slot.professional_id != snapshot.professional_id or
                slot.unit_id != snapshot.unit_id or not snapshot.covers(slot.start, slot.end)):
            raise CalendarReadOnlyError('Vaga fora do escopo da leitura')
        busy = any(b.start < slot.end and slot.start < b.end for b in snapshot.blockers)
        state = 'bloqueado' if slot.status != 'available' else ('ocupado' if busy else 'livre')
        batch.append(SlotState(slot.slot_id, clinic_id, slot.start, specialty, state))
    return store.replace_snapshot(clinic_id=clinic_id, specialty=specialty,
                                  slots=batch, observed_at=snapshot.fetched_at)


def make_historical_scope_reader(*, state_dir, lookahead_days=45,
                                 credential_provider=get_readonly_credentials,
                                 page_loader=None):
    """Reader injetável para GoogleReadOnlyGate / SchedulingService.

    Reusa OAuth existente exclusivamente de leitura e consulta janela fechada
    antes de cada operação local. A falta de cobertura futura bloqueia a operação.
    Requer autorização externa prévia, não inicia navegador ou cria eventos.
    """
    from datetime import timedelta
    if not isinstance(lookahead_days, int) or isinstance(lookahead_days, bool) or not 1 <= lookahead_days <= 365:
        raise ValueError('Horizonte de leitura deve ter entre 1 e 365 dias')

    def read(scope, now):
        from .rules import _ensure_aware
        from .google_gate import CalendarScope
        if not isinstance(scope, CalendarScope):
            raise CalendarReadOnlyError('Escopo do calendário inválido')
        _ensure_aware(now)
        return read_with_historical_oauth(
            state_dir=state_dir, calendar_id=scope.calendar_id,
            professional_id=scope.professional_id, unit_id=scope.unit_id,
            period_start=now-timedelta(hours=24),
            period_end=now+timedelta(days=lookahead_days),
            credential_provider=credential_provider,
            page_loader=page_loader, fetched_at=now)
    return read
