"""Unrouted, default-off host factory for the existing confirmed CREATE flow.

Construction is not readiness, consent, confirmation or durability evidence.
No connection, clock, provider, process, schema or provisioning call is made.
Owner/schedule authority and process-host acceptance remain explicit host inputs.
"""
from datetime import datetime, timezone
import json
from types import MappingProxyType
from urllib.parse import unquote, urlsplit


def build_google_create_booking(env, *, schedule_source, owner, transports,
        enabled=False, connect=None, page_loader=None,
        clock=lambda: datetime.now(timezone.utc)):
    """Compose existing adapters, with one resolver and a copied configuration.

    transports is an exact calendar->already-enabled ProcessTransport mapping;
    this factory NEVER sets its process-host acceptance or enables a transport.
    schedule_source must be an independently authorized host repository callable.
    The existing local SQLite pilot requires explicit source flag and opt-in.
    Neither function parameters nor typed owner methods prove durable authority.
    """
    try:
        if (type(env) is not dict or type(enabled) is not bool or enabled is not True
                or env.get('NEXUS_GOOGLE_CALENDAR_CREATE_ENABLED') != '1'
                or env.get('NEXUS_GOOGLE_CALENDAR_READ_ENABLED') != '1'):
            raise ValueError()
        config = dict(env)
        # Missing reviewed team dependencies fail before constructing repositories
        # or accepting a claim. No fixture or substitute is loaded automatically.
        from .calendar_write_candidate import CalendarWriteCandidate, HttpRequest
        from trinity_calendar_adapter import CandidateWriterAdapter
        from trinity_booking_boundary import coordinate_booking
        if not all(callable(value) for value in
                   (CalendarWriteCandidate, CandidateWriterAdapter, coordinate_booking)):
            raise ValueError()
        if (not callable(schedule_source) or not callable(clock)
                or any(not callable(getattr(owner, name, None)) for name in
                       ('claim_confirmed', 'still_claimed', 'finalize_confirmed'))
                or type(transports) is not dict):
            raise ValueError()
        from .google_calendar_process_transport import GoogleCalendarProcessTransport
        from .google_operator_schedule_source import DurableAgendaScheduleSource
        kind = config.get('NEXUS_GOOGLE_CREATE_SCHEDULE_SOURCE')
        if isinstance(schedule_source, DurableAgendaScheduleSource):
            if (kind != 'local_pilot_sqlite'
                    or type(schedule_source) is not DurableAgendaScheduleSource
                    or schedule_source._enabled is not True):
                raise ValueError()
        elif kind != 'host_repository':
            raise ValueError()
        from .google_integration_runtime import build_calendar_reader
        from .google_operator_availability import GoogleOperatorAvailability
        from .google_oauth_pg_storage import PostgresOAuthStorage
        from .google_write_policy_pg import PostgresWritePolicyRepository
        from .google_oauth_write_vault_pg import PostgresWriteCredentialVault
        from .google_create_authorization import GoogleCurrentCreateAuthorizationVerifier
        from .google_create_booking import GoogleCreateBooking
        reader = build_calendar_reader(config, enabled=True, connect=connect,
                                       page_loader=page_loader, clock=clock)
        # The read factory has validated this SAME copied config and captured its
        # exact allowlist. This is not a new enrollment or a second mapping source.
        bindings = frozenset(tuple(row) for row in json.loads(config['NEXUS_GOOGLE_BINDINGS_JSON']))
        calendars = frozenset(row[2] for row in bindings)
        selected = dict(transports)
        if (set(selected) != calendars or any(
                type(value) is not GoogleCalendarProcessTransport
                or value._calendar != calendar or value._enabled is not True
                for calendar, value in selected.items())):
            raise ValueError()
        selected = MappingProxyType(selected)
        # Explicit version-bound internal composition. Reuse connection/cipher/
        # index custody, NOT readonly credential data or readonly grant flags.
        read_vault = getattr(reader._credential, '__self__', None)
        if type(read_vault) is not PostgresOAuthStorage:
            raise ValueError()
        policy = PostgresWritePolicyRepository(read_vault._connect, read_vault._cipher,
            index_key=read_vault._index_key, clock=clock)
        vault = PostgresWriteCredentialVault(read_vault._connect, read_vault._cipher,
            index_key=read_vault._index_key, clock=clock)
        verifier = GoogleCurrentCreateAuthorizationVerifier(policy_repository=policy,
            credential_vault=vault, clock=clock, enabled=True)

        def verify(context, command):
            if (context.operator_id, context.clinic_id, context.calendar_id,
                    context.expected_google_account) not in bindings:
                raise PermissionError('Configured CREATE binding required')
            return verifier(context, command)

        def transport(request):
            if type(request) is not HttpRequest:
                raise ValueError('Prepared CREATE request required')
            pieces = urlsplit(request.url).path.split('/')
            if len(pieces) not in (6, 7) or pieces[1:4] != ['calendar', 'v3', 'calendars']:
                raise ValueError('Prepared CREATE target required')
            calendar = unquote(pieces[4], errors='strict')
            # Selected concrete transport revalidates full URL/method/body and
            # exact calendar. No fallback transport or request-selected factory.
            return selected[calendar](request)

        availability = GoogleOperatorAvailability(reader=reader,
            resolve_operator=reader._resolve, load_read_policy=reader._policy,
            load_schedule=schedule_source, clock=clock, enabled=True)
        return GoogleCreateBooking(availability=availability, resolve_operator=reader._resolve,
            verify_write_authorization=verify, owner=owner, transport=transport,
            clock=clock, enabled=True)
    except Exception:
        raise ValueError('Prepared CREATE configuration unavailable') from None
