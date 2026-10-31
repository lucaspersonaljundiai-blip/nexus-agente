"""Explicit host composition for family pilot Calendar; disabled by default.

No WSGI mount, scheduler, database, policy, grant or transport is created here.
The trusted host owns webhook verification, enrollment, provider and authority.
Ingest stages a held confirmation; only an independently invoked worker can
process an already staged operation. Unknown outcomes must be reconciled by the
journal, never retried as a fresh CREATE. No method sends a WhatsApp message.
"""
from .family_calendar_write_pg import FamilyCalendarWritePG
from .family_pilot_pg import ingest_pilot_message


class FamilyCalendarPilotComposition:
    def __init__(self, *, calendar_provider, calendar_adapter, enabled=False, preference_enabled=False):
        if (type(enabled) is not bool or not callable(calendar_provider)
                or type(calendar_adapter) is not FamilyCalendarWritePG):
            raise ValueError('Explicit trusted calendar dependencies required')
        if type(preference_enabled) is not bool:raise ValueError("Explicit preference gate required")
        self._preference_enabled=preference_enabled
        self._provider=calendar_provider
        self._adapter=calendar_adapter
        self._enabled=enabled
        self._cancel=None
        self._doctor_menu=None
        self._history_reports=None
        self._offer_refresh=None  # Installed only by the active supervised host.

    def ingest(self, raw, *, clinic_id, digest_key, test_phone_number_id, dsn,
               offer_ttl_seconds, signature=None, app_secret=None):
        if self._enabled is not True:
            raise PermissionError('Calendar pilot unavailable')
        # This function MUST be invoked only after existing Meta signature/route
        # verification; no caller-supplied flags can select a weaker flow.
        from .patient_history_ingest_pg import is_report
        if self._history_reports is not None and is_report(raw):
            return self._history_reports.ingest(raw,signature=signature,app_secret=app_secret,
                clinic_id=clinic_id,digest_key=digest_key,test_phone_number_id=test_phone_number_id)
        from .family_calendar_provider_pg import OfferRefreshRequired
        def ingest():
            return ingest_pilot_message(raw,clinic_id=clinic_id,digest_key=digest_key,
                test_phone_number_id=test_phone_number_id,dsn=dsn,
                offer_ttl_seconds=offer_ttl_seconds,calendar_enabled=True,
                calendar_provider=self._provider,calendar_adapter=self._adapter,cancel_adapter=self._cancel,preference_enabled=self._preference_enabled,doctor_menu=self._doctor_menu)
        try:return ingest()
        except OfferRefreshRequired:
            # The original ingest transaction and common lock have unwound.
            # No network in _Scope.options; no committed turn is replayed here.
            if not callable(self._offer_refresh):raise
            self._offer_refresh(clinic_id)
        # Exactly one replay, including fresh consent/window/idempotency checks.
        # Refresh/commit uncertainty or a second stale result propagates closed.
        return ingest()

    def process_staged(self, *, clinic_id, operation_id):
        if self._enabled is not True:
            raise PermissionError('Calendar pilot unavailable')
        # Only an authenticated worker supplies these IDs from a durable
        # journal lookup. process rechecks immutable provenance and authority.
        return self._adapter.process(clinic_id,operation_id)
