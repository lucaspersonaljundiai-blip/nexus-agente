"""Isolated WhatsApp Cloud API outbound for consenting fictional family pilot.

NOT enabled by registering a contact. Requires BOTH explicit environment
switches before any network attempt. The system first commits a durable
single-use claim to PostgreSQL; it NEVER retries ambiguous outcomes. Only
a message already prepared by the signed family pilot event processor can
be sent, to that event's authenticated sender in the Meta test number.
No medical advice, real calendar changes or paid AI model invocation.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import urllib.error
import urllib.request

_MSG = re.compile(r"[0-9a-f]{64}\Z")
_TO = re.compile(r"[0-9]{10,15}\Z")
_VERSION = re.compile(r"v[0-9]{1,2}\.[0-9]{1,2}\Z")
_TEST_PHONE = "1368227223044885"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def send_prepared_reply_once(env: dict, *, clinic_id: str, sender: str,
                             event_digest: str, pre_http_check=None) -> dict:
    """Claim -> commit -> one provider attempt -> record accepted/unknown.

    Returning 'accepted' proves Meta accepted a send, NOT device delivery.
    Passing a stale/replayed event cannot send a second reply.
    """
    if pre_http_check is not None and not callable(pre_http_check):
        raise ValueError('Invalid pre-send check')
    if (env.get("NEXUS_META_FAMILY_PILOT_ENABLED") != "1" or
            env.get("NEXUS_META_FAMILY_PILOT_SEND_ENABLED") != "1" or
            env.get("NEXUS_META_FAMILY_SEND_APPROVED") != "1"):
        raise PermissionError("No pilot sending authorization")
    allowed_role = env.get("NEXUS_FAMILY_SEND_ALLOWED_ROLE", "")
    # Preserve the legacy PAI pin. Additional patient roles require the
    # separate explicit policy below; this never changes enrolled contacts.
    if allowed_role != "PAI":
        raise PermissionError("Pilot outbound target role not authorized")
    from .family_role_policy import allowed_patient_roles
    allowed_roles = allowed_patient_roles(env)
    owner = env.get('NEXUS_META_ALLOWED_TEST_SENDER')
    if isinstance(sender, str) and isinstance(owner, str) and hmac.compare_digest(sender, owner):
        from .solo_test_recipient_policy import permits_owner_patient
        if not permits_owner_patient(env,clinic_id=clinic_id,sender=sender):
            raise PermissionError('Owner is not a pilot recipient')
    if not isinstance(clinic_id,str) or not clinic_id:
        raise ValueError("Missing clinic")
    if type(sender) is not str or not _TO.fullmatch(sender):
        raise ValueError("Invalid pilot sender")
    if type(event_digest) is not str or not _MSG.fullmatch(event_digest):
        raise ValueError("Invalid event digest")
    phone = env.get("NEXUS_META_TEST_PHONE_NUMBER_ID", "")
    if phone != _TEST_PHONE:
        raise PermissionError("Only Meta test number")
    key = env.get("NEXUS_META_EVENT_DIGEST_KEY", "")
    token = env.get("NEXUS_META_ACCESS_TOKEN", "")
    version = env.get("NEXUS_META_GRAPH_VERSION", "")
    dsn = env.get("NEXUS_META_POSTGRES_DSN", "")
    if (not isinstance(key,str) or len(key.encode("utf-8")) < 32 or
            not isinstance(token,str) or len(token) < 32 or
            any(c.isspace() for c in token) or
            not isinstance(version,str) or not _VERSION.fullmatch(version) or
            not isinstance(dsn,str) or not dsn.startswith(("postgresql://","postgres://"))):
        raise ValueError("Incomplete pilot configuration")
    sender_digest = hmac.new(key.encode("utf-8"),
        ("family_contact\0" + clinic_id + "\0" + sender).encode("utf-8"),
        hashlib.sha256).hexdigest()
    from .google_service_scram_pg import connect_service

    with connect_service(dsn, connect_timeout=5,
            options="-c statement_timeout=5000 -c lock_timeout=2000") as conn:
        with conn.cursor() as cur:
            # Verify the pre-migrated lab ledger before committing a send claim.
            # A schema failure cannot cause an untrackable external attempt.
            from .family_pilot_receipts import require_schema
            require_schema(cur, clinic_id=clinic_id)
            cur.execute("""SELECT e.reply_text,e.delivery_state,e.reply_payload FROM
                nexus_family_pilot_events e JOIN nexus_family_pilot_contacts c
                ON c.clinic_id=e.clinic_id AND c.contact_digest=e.sender_digest
                WHERE e.clinic_id=%s AND e.event_digest=%s
                  AND e.sender_digest=%s AND c.consent_confirmed=TRUE
                  AND c.role IN (""" + ",".join(["%s"] * len(allowed_roles)) + """)
                  FOR UPDATE OF e""",
                (clinic_id,event_digest,sender_digest,*allowed_roles))
            row=cur.fetchone()
            if not row or row[1] != "queued" or not row[0]:
                raise PermissionError("No fresh reply claim")
            reply=row[0]
            if len(reply) > 4096:
                raise ValueError("Reply too long")
            # Validate the exact persisted plan before consuming the claim.
            # Disabled/malformed slot messages never become text or leak IDs.
            from .family_pilot_buttons import build_prepared_reply_payload
            outbound = build_prepared_reply_payload(sender, reply, row[2],
                interactive=env.get("NEXUS_META_FAMILY_INTERACTIVE_BUTTONS_ENABLED") == "1",
                home_menu_enabled=env.get('NEXUS_NIA_HOME_MENU_ENABLED') == '1')
            cur.execute("""UPDATE nexus_family_pilot_events
                SET delivery_state='attempted'
                WHERE clinic_id=%s AND event_digest=%s
                  AND delivery_state='queued'""", (clinic_id,event_digest))
            if cur.rowcount != 1:
                raise PermissionError("Already attempted")
    # Claim committed before HTTP. A connection exception will never retry.
    req = urllib.request.Request(
        "https://graph.facebook.com/" + version + "/" + phone + "/messages",
        data=json.dumps(outbound,separators=(",",":"),ensure_ascii=True).encode("ascii"),
        method="POST", headers={
            "Authorization":"Bearer " + token,
            "Content-Type":"application/json", "Accept":"application/json",
        })
    accepted=False
    provider_id=None
    try:
        if pre_http_check is not None:
            try: permitted=pre_http_check() is True
            except Exception: permitted=False
            if not permitted:raise OSError('Pre-send authorization unavailable')
        with urllib.request.build_opener(_NoRedirect).open(req,timeout=10) as response:
            if response.status == 200:
                raw_response=response.read(4097)
                from .integration_envelope import _reject_duplicate_json_fields
                if len(raw_response)>4096:
                    raise ValueError("Oversize provider response")
                payload=json.loads(raw_response, object_pairs_hook=_reject_duplicate_json_fields)
                messages=payload.get("messages") if type(payload) is dict else None
                from .family_pilot_receipts import _PROVIDER
                accepted=(type(messages) is list and len(messages)==1 and
                          type(messages[0]) is dict and
                          type(messages[0].get("id")) is str and
                          _PROVIDER.fullmatch(messages[0]["id"]) is not None)
                if accepted:
                    provider_id=messages[0]["id"]
    except (urllib.error.URLError, OSError, ValueError, TypeError,
            json.JSONDecodeError):
        pass
    correlation=None
    persisted=False
    try:
        with connect_service(dsn, connect_timeout=5,
            options="-c statement_timeout=5000 -c lock_timeout=2000") as conn:
            with conn.cursor() as cur:
                if accepted:
                    from .family_pilot_receipts import bind_accepted_reply
                    correlation=bind_accepted_reply(cur, event_digest=event_digest,
                        clinic_id=clinic_id, phone_id=phone, sender_digest=sender_digest,
                        provider_id=provider_id, digest_key=key.encode("utf-8"))
                cur.execute("""UPDATE nexus_family_pilot_events
                    SET delivery_state=%s
                    WHERE clinic_id=%s AND event_digest=%s
                    AND delivery_state='attempted'""",
                    ("accepted" if accepted else "unknown",clinic_id,event_digest))
                if cur.rowcount != 1:
                    raise RuntimeError("Reply claim changed")
        persisted=True
    except Exception:
        # Network outcome may already have succeeded. Never retry.
        pass
    result = {"meta_accepted":accepted,
            "receipt_link_persisted":persisted and accepted,
            "delivery_confirmed":bool(persisted and correlation and
                                      correlation["delivery_confirmed"]),
            "external_attempts":1,"automatic_patient_service":False,
            "retry_allowed":False}
    if (accepted and persisted and env.get('NEXUS_FAMILY_RECORDED_AUDIO_ENABLED') == '1'):
        if env.get('NEXUS_NIA_WELCOME_IMAGE_ENABLED') == '1':
            from .nia_welcome_image import send_after_text_once as send_image
            result['welcome_image'] = send_image(env,clinic_id=clinic_id,
                sender=sender,event_digest=event_digest)
        try:
            from .family_recorded_audio import send_after_text_once
            result['recorded_audio'] = send_after_text_once(env,clinic_id=clinic_id,
                sender=sender,event_digest=event_digest)
        except Exception:
            # The text has already been accepted. An optional audio error must
            # not turn it into a new text attempt or trigger webhook redelivery.
            result['recorded_audio'] = {'state':'audio_unconfirmed_text_preserved','retry_allowed':False}
    return result


