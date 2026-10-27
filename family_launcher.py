"""Explicit, default-off WSGI entrypoint for the existing protected family host.

Importing ``family_launcher:application`` does not import the legacy startup
module, discover environment/credentials, connect, migrate, read Google or send.
A trusted process bootstrap must call configure_host() once before serving.
Its values must come from approved custody; Python flags are not patient consent
or grants. Existing host readers/owner revalidate those persisted authorities.

READ, Calendar WRITE and WhatsApp SEND are independent local execution gates.
run_once(send=False) can WRITE Calendar: it always requires calendar_write=True.
No scheduler/queue is installed and WSGI ingestion never calls run_once().
"""
import threading

_lock = threading.Lock()
_state = None
_BOOTSTRAP_KEYS = frozenset({
    'connect', 'cipher', 'index_key', 'clock', 'app_secret', 'clinic_phone_ids',
    'routing_revision', 'read_scope', 'write_scope', 'pins', 'ingest_options',
    'max_age_seconds',
})


class _Host:
    # No repr containing bootstrap, DSN, tokens or keys.
    def __init__(self, enabled, read, write, send, factory=None, application=None):
        self.enabled, self.read, self.write, self.send = enabled, read, write, send
        self.factory, self.application = factory, application


def configure_host(*, legacy_application=None, bootstrap=None, enabled=False,
                   calendar_read=False, calendar_write=False, whatsapp_send=False):
    """Install once from trusted startup code, never HTTP/request fields.

    No custom import path, environment parser, secret loader or arbitrary grant
    is accepted. Disabled configuration needs no bootstrap and does no imports.
    Enabling requires the exact existing host contract. Runtime creation is lazy
    and remains subject to the existing protected DB readers and CREATE owner.
    Any configuration change requires process restart, not hot replacement.
    """
    global _state
    if any(type(v) is not bool for v in
           (enabled, calendar_read, calendar_write, whatsapp_send)):
        raise ValueError('Explicit boolean execution gates required')
    if not enabled and any((calendar_read, calendar_write, whatsapp_send)):
        raise ValueError('Disabled host cannot enable external effects')
    if whatsapp_send and not calendar_write:
        # run_once may encounter a Calendar intent before reaching the sender.
        raise ValueError('Sender dispatch also requires Calendar WRITE gate')
    with _lock:
        if _state is not None:
            raise RuntimeError('Host already configured; restart required')
        if not enabled:
            _state = _Host(False, False, False, False)
            return
        if not callable(legacy_application) or type(bootstrap) is not dict:
            raise ValueError('Explicit legacy callable and protected bootstrap required')
        keys = set(bootstrap)
        if not _BOOTSTRAP_KEYS <= keys or keys - _BOOTSTRAP_KEYS - {'sender_environment'}:
            raise ValueError('Exact existing host bootstrap fields required')
        if whatsapp_send and bootstrap.get('sender_environment') is None:
            raise ValueError('Protected sender configuration required')
        # Deliberately preserve separate READ/WRITE scope and credential_ref.
        # Do not reinterpret OAuth profiles, construct grants or replace owner.
        from family_host import build_runtime_factory
        from family_runtime_wsgi import build_application
        factory = build_runtime_factory(**bootstrap, enabled=True)
        app = build_application(legacy_application=legacy_application,
                                runtime_factory=factory, enabled=True)
        _state = _Host(True, calendar_read, calendar_write, whatsapp_send, factory, app)


def _enabled_host():
    state = _state
    if state is None or state.enabled is not True:
        raise PermissionError('Family launcher disabled or not configured')
    return state


def application(environ, start_response):
    """Gunicorn module entrypoint; unconfigured/disabled is fail-closed 503."""
    state = _state
    if state is None or state.enabled is not True:
        body = b'family_host_disabled'
        start_response('503 Service Unavailable', [
            ('Content-Type', 'text/plain; charset=utf-8'),
            ('Content-Length', str(len(body))), ('Cache-Control', 'no-store'),
            ('X-Content-Type-Options', 'nosniff'),
        ])
        return [body]
    # Existing adapter owns routing/HMAC/ACK. No provider dispatch in this call.
    return state.application(environ, start_response)


def refresh(*, period_start, period_end):
    """Explicit bounded READ using existing protected read_grant_factory.

    This gate limits the external effect, not initialization prerequisites:
    the existing host factory still requires both READ and CREATE custody.
    """
    state = _enabled_host()
    if state.read is not True:
        raise PermissionError('Explicit Calendar READ gate required')
    runtime = state.factory()
    # No caller-supplied grant/credential; actual host verifies READ custody.
    return runtime.refresh(start=period_start, end=period_end)


def run_once(*, event_digest, send=False):
    """Process one persisted event after commit; NOT a dry-run when send=False.

    Calendar WRITE must be enabled even if WhatsApp is disabled. The existing
    host opens the protected recipient itself; callers cannot supply a sender.
    """
    if type(send) is not bool:
        raise ValueError('Explicit send mode required')
    state = _enabled_host()
    if state.write is not True:
        raise PermissionError('Explicit Calendar WRITE gate required; send=False is not dry-run')
    if send and state.send is not True:
        raise PermissionError('Explicit WhatsApp SEND gate required')
    from family_host import run_once as execute
    return execute(runtime_factory=state.factory, event_digest=event_digest, send=send)
