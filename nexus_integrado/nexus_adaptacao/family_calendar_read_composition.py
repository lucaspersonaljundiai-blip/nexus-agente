"""Explicit operator READ to persisted family evidence; disabled by default.

No login, grant, policy, credential, lock, connection or background job is made
here. The host must supply an authenticated same-cursor authorization verifier
and a common occupancy authority. The injected verifier must recheck the exact
operator/clinic/subject/calendar/professional/unit binding, consent, revocation,
credential validity and authorization in the transaction using protected data.
A boolean or test fixture alone is not production evidence.
"""
from dataclasses import replace
from datetime import timedelta
from .family_calendar_provider_pg import FamilyCalendarProviderPG, ApprovedConfiguration, ProviderUnavailable, _aware
from .google_operator_calendar_reader import GoogleOperatorCalendarReader


class OperatorSnapshotReader:
    """Adapt existing session-bound reader to family refresh, no caller grant.

    The trusted host supplies a real request/session and an independently
    approved server-side binding tuple; neither comes from request JSON. The
    operator session is re-resolved by the reader around each provider page.
    """
    def __init__(self, *, reader, environ, binding, enabled=False):
        if (enabled is not True or type(reader) is not GoogleOperatorCalendarReader
                or reader._enabled is not True or type(environ) is not dict
                or type(binding) is not tuple or len(binding)!=6
                or any(type(v) is not str or not 1<=len(v)<=512 for v in binding)):
            raise ValueError('Explicit operator READ binding required')
        self._reader=reader
        # Only the session resolver's required fields remain for supervised READ.
        # Callers must validate the complete cookie header before narrowing it.
        from .family_current_read_authority_pg import _cookie_digest
        from .google_oauth_operator_session import COOKIE_NAME
        _cookie_digest(environ)
        cookies=dict(part.strip(' ').split('=',1) for part in environ['HTTP_COOKIE'].split(';'))
        self._environ={'wsgi.url_scheme':environ.get('wsgi.url_scheme'),
                       'HTTP_HOST':environ.get('HTTP_HOST'),
                       'HTTP_COOKIE':COOKIE_NAME+'='+cookies[COOKIE_NAME]}
        self._binding=binding

    def _current(self, config):
        if type(config) is not ApprovedConfiguration: raise ValueError()
        context=self._reader._resolve(self._environ)
        policy=self._reader.check_read_authorization(self._environ)
        observed=(context.operator_id,context.clinic_id,context.calendar_id,
                  context.expected_google_account,policy.scope.professional_id,policy.scope.unit_id)
        if (observed!=self._binding or policy.operator_id!=context.operator_id
                or policy.clinic_id!=context.clinic_id or policy.google_account!=context.expected_google_account
                or policy.scope.calendar_id!=context.calendar_id
                or (config.clinic_id,config.calendar_id,config.practitioner.professional_id,config.unit_id)
                   != (context.clinic_id,context.calendar_id,policy.scope.professional_id,policy.scope.unit_id)):
            raise ValueError()
        return context,policy

    def __call__(self, config, grant, start, end, started):
        try:
            if grant is not None: raise ValueError()
            started=_aware(started)
            before=self._current(config)
            snapshot=self._reader.read(self._environ,period_start=start,period_end=end)
            after=self._current(config)
            if before!=after: raise ValueError()
            # Use the earlier DB timestamp as conservative evidence age. Never
            # backdate a read whose clocks are out of order or too far apart.
            fetched=_aware(snapshot.fetched_at)
            if fetched<started or fetched-started>timedelta(seconds=config.max_age_seconds): raise ValueError()
            return replace(snapshot,fetched_at=started)
        except Exception:
            raise ProviderUnavailable('Authenticated family READ unavailable') from None


def build_family_provider(*, connect, load_configuration, authenticate_configuration,
        verify_current_authority_on_cursor, occupancy_authority, snapshot_reader, binding, enabled=False):
    """Build existing provider with explicit same-cursor protected checks.

    verify_current_authority_on_cursor(cur, config, binding) is a separately
    authenticated host capability, not implemented by this module. It MUST
    enforce current binding, policy/consent, credential expiry/revocation and
    authorization before every offer/claim without network I/O in the cursor
    transaction. Missing capability keeps this composition unavailable.
    """
    if (enabled is not True or type(snapshot_reader) is not OperatorSnapshotReader
            or type(binding) is not tuple or binding!=snapshot_reader._binding
            or any(not callable(x) for x in (connect,load_configuration,authenticate_configuration,
                                             verify_current_authority_on_cursor,occupancy_authority))):
        raise ValueError('Explicit protected family READ dependencies required')
    def authenticate(cur,config):
        return (type(config) is ApprovedConfiguration and
                (config.clinic_id,config.calendar_id,config.practitioner.professional_id,config.unit_id)
                    == (binding[1],binding[2],binding[4],binding[5]) and
                authenticate_configuration(cur,config) is True and
                verify_current_authority_on_cursor(cur,config,binding) is True)
    return FamilyCalendarProviderPG(connect,load_configuration,authenticate,occupancy_authority,
        reader=snapshot_reader,enabled=True)


def build_current_family_provider(*, connect, load_configuration, authenticate_configuration,
        current_read_authority, occupancy_authority, snapshot_reader, binding, enabled=False):
    """Use the concrete session-bound same-cursor verifier, without provisioning."""
    from .family_current_read_authority_pg import CurrentOperatorReadAuthority, _cookie_digest
    if (enabled is not True or type(current_read_authority) is not CurrentOperatorReadAuthority
            or type(snapshot_reader) is not OperatorSnapshotReader
            or current_read_authority._binding!=binding
            or current_read_authority._store._connect!=connect
            or current_read_authority._reader is not snapshot_reader._reader
            or current_read_authority._digest!=_cookie_digest(snapshot_reader._environ)):
        raise ValueError('Current protected operator authority required')
    provider=build_family_provider(connect=connect,load_configuration=load_configuration,
        authenticate_configuration=authenticate_configuration,
        verify_current_authority_on_cursor=current_read_authority,
        occupancy_authority=occupancy_authority,snapshot_reader=snapshot_reader,
        binding=binding,enabled=True)
    provider._current_read_authority=current_read_authority
    return provider
