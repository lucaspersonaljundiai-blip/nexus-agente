"""Opt-in CREATE-to-professional notice on the existing restricted test line.

No schema, scheduler, policy, credential or patient-role change. The trusted
handoff supplies a live authority check; the committed journal supplies identity.
Claims and delivery receipts belong to operator_whatsapp_send. A crash or an
unknown provider result never authorizes retry. This is not a recovery daemon.
"""
import hashlib
import hmac
import json
import re

from . import operator_whatsapp_send as sender

NOTICE_TEXT = ('NEXUS: agendamento de teste confirmado. '
               'Consulte a agenda autorizada. Nenhuma consulta clinica real.')
_ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}\Z')
_HEX = re.compile(r'[0-9a-f]{64}\Z')


def booking_notice_request_id(clinic_id, operation_id):
    if any(type(v) is not str or not _ID.fullmatch(v) for v in (clinic_id, operation_id)):
        raise sender.SendError('invalid_booking_notice')
    identity = json.dumps([clinic_id, operation_id], separators=(',', ':'), ensure_ascii=True)
    return 'booking-notice-v1-' + hashlib.sha256(identity.encode()).hexdigest()


def notify_applied_booking(env, *, clinic_id, operation_id, source_event_digest,
                           contact_digest, current_authority):
    """Trusted host only; never mounted as a caller-controlled HTTP endpoint.

    The fixed versioned text and recipient digest are immutable at the first
    durable claim. A changed recipient/payload conflicts instead of resending.
    Authority and the exact applied CREATE are checked again after the claim,
    immediately before HTTP. Success is acceptance, not proof of delivery.
    """
    if env.get('NEXUS_BOOKING_PROFESSIONAL_NOTICE_ENABLED') != '1':
        return {'state': 'disabled', 'external_attempts_this_call': 0}
    if (not callable(current_authority)
            or any(type(v) is not str or not _ID.fullmatch(v)
                   for v in (clinic_id, operation_id))
            or any(type(v) is not str or not _HEX.fullmatch(v)
                   for v in (source_event_digest, contact_digest))):
        raise sender.SendError('invalid_booking_notice')
    config = sender._config(env)
    if config['clinic'] != clinic_id:
        raise sender.SendError('notice_clinic_mismatch', '403 Forbidden')
    recipient_contact = hmac.new(config['key'], '\0'.join(
        ['family_contact', clinic_id, config['recipient']]).encode(), hashlib.sha256).hexdigest()
    if hmac.compare_digest(recipient_contact, contact_digest):
        raise sender.SendError('professional_must_differ_from_patient', '403 Forbidden')

    def ready():
        if current_authority() is not True:
            return False
        with sender._connect(config) as conn:
            with conn.cursor() as cur:
                cur.execute('''SELECT j.state,j.event_id,j.etag
                    FROM nexus_family_calendar_writes j
                    JOIN nexus_family_pilot_bookings b ON b.clinic_id=j.clinic_id
                      AND b.slot_id=j.slot_id AND b.contact_digest=j.contact_digest
                      AND b.confirmation_event_digest=j.source_event_digest
                    JOIN nexus_family_pilot_events e ON e.clinic_id=j.clinic_id
                      AND e.event_digest=j.source_event_digest AND e.sender_digest=j.contact_digest
                    WHERE j.clinic_id=%s AND j.operation_id=%s
                      AND j.source_event_digest=%s AND j.contact_digest=%s''',
                    (clinic_id, operation_id, source_event_digest, contact_digest))
                row = cur.fetchone()
                if (row is None or cur.fetchone() is not None or row[0] != 'applied'
                        or any(type(v) is not str or not v for v in row[1:])):
                    return False
        return current_authority() is True

    if not ready():
        raise sender.SendError('booking_notice_not_ready', '503 Service Unavailable')
    # A booking can have multiple lifecycle operations; never key by booking_id.
    document = {'request_id': booking_notice_request_id(clinic_id, operation_id),
                'to': config['recipient'], 'text': NOTICE_TEXT}
    return sender.send_once(config, document, pre_http_check=ready)
