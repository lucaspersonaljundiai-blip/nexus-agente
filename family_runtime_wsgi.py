"""Explicit host adapter. Import/construction do not activate or perform I/O.

Wrap a host-supplied legacy WSGI callable; never import its startup module here.
An enabled POST belongs exclusively to the protected FamilyRuntime. Rejections
must not fall through to a different authority or acknowledge discarded input.
This adapter neither dispatches Calendar nor sends WhatsApp in the request.
"""
from contextlib import closing
import re

from family_runtime import FamilyRuntime
from nexus_adaptacao.family_pilot_pg import NotPilotMessage

PATH = '/webhooks/whatsapp'
MAX_BODY = 256000


def _runtime(factory):
    if not callable(factory):
        raise RuntimeError('Host runtime factory missing')
    runtime = factory()  # No request fields, environment, or credential discovery.
    if type(runtime) is not FamilyRuntime or runtime.enabled is not True:
        raise RuntimeError('Enabled protected runtime required')
    return runtime


def _answer(start_response, status, body):
    start_response(status, [('Content-Type', 'text/plain; charset=utf-8'),
        ('Content-Length', str(len(body))), ('Cache-Control', 'no-store'),
        ('X-Content-Type-Options', 'nosniff')])
    return [body]


def build_application(*, legacy_application, runtime_factory=None, enabled=False):
    """Host opt-in only; factory must supply reviewed protected dependencies.

    Disabled mode and other routes/methods are passed untouched to legacy.
    Factory unavailability is 503, never permission to use legacy on this POST.
    Factory must construct/retrieve dependencies only, not dispatch providers.
    """
    if type(enabled) is not bool or not callable(legacy_application):
        raise ValueError('Explicit mode and legacy callable required')

    def application(environ, start_response):
        if (not enabled or environ.get('PATH_INFO') != PATH
                or environ.get('REQUEST_METHOD') != 'POST'):
            return legacy_application(environ, start_response)
        if environ.get('QUERY_STRING', ''):
            return _answer(start_response, '400 Bad Request', b'bad_request')
        if environ.get('CONTENT_TYPE', '').strip().lower() not in (
                'application/json', 'application/json; charset=utf-8'):
            return _answer(start_response, '415 Unsupported Media Type', b'unsupported_media_type')
        length = environ.get('CONTENT_LENGTH', '')
        if type(length) is not str or not length.isascii() or not length.isdecimal():
            return _answer(start_response, '411 Length Required', b'length_required')
        if len(length) > 8 or int(length) > MAX_BODY:
            return _answer(start_response, '413 Content Too Large', b'payload_too_large')
        if int(length) == 0:
            return _answer(start_response, '400 Bad Request', b'bad_request')
        try:
            runtime = _runtime(runtime_factory)
        except Exception:
            return _answer(start_response, '503 Service Unavailable', b'host_unavailable')
        try:
            stream = environ.get('wsgi.input')
            if not callable(getattr(stream, 'read', None)):
                raise ValueError('Missing body stream')
            raw = stream.read(int(length))
            if type(raw) is not bytes or len(raw) != int(length):
                raise ValueError('Incomplete body')
            # Real runtime checks original-byte HMAC, fixed route, protected
            # participant/configuration and event shape. SQL commit precedes return.
            turn = runtime.ingest(raw, environ.get('HTTP_X_HUB_SIGNATURE_256', ''))
            if (type(turn) is not dict or turn.get('ack_authorized') is not True
                    or type(turn.get('new')) is not bool
                    or turn.get('kind') not in ('message', 'status')
                    or type(turn.get('event_digest')) is not str
                    or re.fullmatch('[0-9a-f]{64}', turn['event_digest']) is None):
                raise RuntimeError('No durable acknowledgment')
        except (NotPilotMessage, PermissionError):
            return _answer(start_response, '403 Forbidden', b'event_not_authorized')
        except (ValueError, TypeError, UnicodeError, KeyError):
            return _answer(start_response, '400 Bad Request', b'unsupported_event')
        except Exception:
            # Includes rollback, missing schema and lost commit acknowledgment.
            return _answer(start_response, '503 Service Unavailable', b'ingest_unconfirmed')
        # No response body contains sender, message, operation ID or credentials.
        return _answer(start_response, '200 OK', b'ok')
    return application


def execute_persisted_event(*, runtime_factory, event_digest, sender=None, send=False):
    """Existing host executor calls this after ingest, or on restart.

    Uses the existing journal only. The lookup transaction closes before
    process(), whose attempted commit precedes Calendar and whose applied commit
    precedes the existing sender. No scheduler, second queue or new intent.
    Host must provide recipient through protected custody when send=True.
    """
    if (type(send) is not bool or type(event_digest) is not str
            or re.fullmatch('[0-9a-f]{64}', event_digest) is None):
        raise ValueError('Exact persisted event required')
    runtime = _runtime(runtime_factory)
    with runtime.provider.connect() as conn, closing(conn.cursor()) as cur:
        cur.execute('''SELECT operation_id FROM nexus_family_calendar_writes
            WHERE clinic_id=%s AND source_event_digest=%s''',
            (runtime.options['clinic_id'], event_digest))
        row = cur.fetchone()
        if not row or cur.fetchone() is not None:
            raise ValueError('Unique existing Calendar intent required')
        operation_id = row[0]
    return runtime.process(operation_id, sender=sender, send=send)
