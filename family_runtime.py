"""Single default-off host composition; no settings/credentials discovered.

The supplied provider owns the shared authority, never a second booking ledger.
Its authority MUST implement protected participant/binding checks and begin(cur)
using the existing canonical lock before row locks. Missing authority fails closed.
No constructor or import performs I/O. Production transports are used by default.
"""
from contextlib import closing
from nexus_adaptacao.family_calendar_provider_pg import FamilyCalendarProviderPG
from nexus_adaptacao.family_calendar_write_pg import FamilyCalendarWritePG,_decode
from nexus_adaptacao.family_pilot_pg import ingest_pilot_message,_digest
from nexus_adaptacao.family_pilot_send_once import send_prepared_reply_once
from nexus_adaptacao.integration_envelope import inspect_signed_webhook
from nexus_adaptacao.calendar_write_candidate import CalendarWriteCandidate
from nexus_adaptacao.google_calendar_http_transport import GoogleCalendarHttpTransport

class FamilyRuntime:
    def __init__(self,*,provider,grant_for_binding,clock,ingest_options,
                 app_secret,clinic_phone_ids,sender_environment=None,enabled=False,
                 transport_factory=None,read_grant_factory=None):
        if type(provider) is not FamilyCalendarProviderPG:
            raise ValueError('Existing persisted availability provider required')
        if type(enabled) is not bool or not callable(grant_for_binding) or not callable(clock):
            raise ValueError('Explicit host dependencies required')
        self.enabled=enabled;self.provider=provider
        self.options=dict(ingest_options);self.secret=app_secret;self.routes=dict(clinic_phone_ids)
        self.sender_environment=sender_environment
        self.read_grant_factory=read_grant_factory
        if set(self.options)!={'clinic_id','digest_key','test_phone_number_id','dsn','offer_ttl_seconds'}:
            raise ValueError('Exact fixed host ingestion configuration required')
        if self.routes.get(self.options['clinic_id'])!=self.options['test_phone_number_id']:
            raise ValueError('Host route mismatch')
        def candidate(binding,prewrite):
            grant=grant_for_binding(binding)
            transport=(transport_factory(grant) if transport_factory is not None
                else GoogleCalendarHttpTransport(grant,enabled=self.enabled))
            return CalendarWriteCandidate(grant,transport=transport,clock=clock,prewrite_check=prewrite)
        self.journal=FamilyCalendarWritePG(provider.connect,provider.write_authority,candidate,enabled=enabled)

    def _enabled(self):
        if self.enabled is not True:raise PermissionError('Family runtime disabled')

    def refresh(self,grant=None,start=None,end=None):
        self._enabled()
        if grant is None:
            if not callable(self.read_grant_factory):
                raise PermissionError('Protected READ custody required')
            grant=self.read_grant_factory()
        return self.provider.refresh(self.options['clinic_id'],grant,start,end)

    def ingest(self,raw,signature):
        self._enabled()
        verified=inspect_signed_webhook(raw,signature,app_secret=self.secret,clinic_phone_ids=self.routes)
        if verified['clinic_id']!=self.options['clinic_id']:raise ValueError('Wrong clinic')
        from family_button_authority import FamilyButtonAuthority
        if type(self.provider.authority) is not FamilyButtonAuthority:
            raise PermissionError('Protected button producer required')
        if self.provider.authority.key!=self.options['digest_key']:
            raise PermissionError('Digest custody mismatch')
        self.provider.authority.capture(raw,signature)
        return ingest_pilot_message(raw,**self.options,capture_confirmation=True,
            calendar_enabled=True,calendar_provider=self.provider,calendar_adapter=self.journal)

    def process(self,operation_id,*,sender=None,send=False):
        self._enabled()
        clinic=self.options['clinic_id']
        # Journal commits attempted before constructing the real candidate;
        # provider I/O is outside SQL; applied+existing outbox share final commit.
        progress=self.journal.process(clinic,operation_id)
        if not send:return dict(calendar=progress,delivery=None)
        if not (progress.persisted and progress.state=='applied' and progress.confirmation_queued):
            return dict(calendar=progress,delivery=None)
        if self.sender_environment is None:raise PermissionError('Explicit sender configuration required')
        # Re-read committed binding before passing the existing sender its event.
        with self.provider.connect() as conn,closing(conn.cursor()) as cur:
            row=self.journal._read(cur,clinic,operation_id)
            if not row or row[1]!='applied':raise ValueError('Applied commit unavailable')
            binding=_decode(row[0])
            if _digest(self.options['digest_key'],'family_contact',clinic,sender)!=binding.contact_digest:
                raise ValueError('Recipient differs from persisted binding')
        delivery=send_prepared_reply_once(self.sender_environment,clinic_id=clinic,
            sender=sender,event_digest=binding.source_event_digest)
        return dict(calendar=progress,delivery=delivery)
