"""Request-only legacy WSGI callable, without worker-start side effects.

Importing this module does not inspect environment, connect, audit, send or run
smokes. Requests retain the existing environment gates and provider behavior;
this is not a dry-run adapter and configuration is not external authorization.
Use meta_webhook_wsgi only when the separate legacy startup hooks are intended.
"""
from __future__ import annotations

import json
import os
import logging

from .integration_envelope import inspect_signed_webhook
from .meta_webhook_handshake import verify_meta_subscription_query
from . import operator_whatsapp_send as _operator_whatsapp

PATH = "/webhooks/whatsapp"
# Public liveness only. Never equate this route with Meta verification,
# successful Postgres writes, or authorization to process patients.
HEALTH_PATH = "/healthz"
MAX_BODY = 256_000
_COMMON = [
    ("Cache-Control", "no-store"),
    ("X-Content-Type-Options", "nosniff"),
    ("Referrer-Policy", "no-referrer"),
    ("X-Robots-Tag", "noindex, nofollow"),
]


def _family_registration_reason(error: Exception) -> str:
    """Finite operator-only categories; never return exception/input content.

    Unknown errors deliberately stay unclassified. These labels describe the
    validation that failed, not consent, delivery or booking success.
    """
    return {
        "Sandbox configuration missing": "config_digest_key_or_clinic",
        "Owner not configured": "config_owner",
        "Database not configured": "config_database",
        "Only the pinned Meta test number": "config_test_phone",
        "Invalid signed body": "event_body",
        "Invalid event ID": "event_id",
        "Message ID collision": "event_id_collision",
        "Invalid family enrollment command": "command_syntax",
        "Invalid test role or contact": "command_role_or_contact",
        "Data ou hora invalida": "command_datetime",
        "Horario local inexistente": "command_datetime",
        "Start must be in the future, within 30 days": "window_start_rejected",
        "Wrong test phone": "request_test_phone",
        "Only the designated operator may enroll participants": "request_sender",
        "Owner is not one of the five test recipients": "request_owner_as_recipient",
    }.get(str(error), "unclassified_validation")


def _answer(start_response, status: str, body: bytes, *,
            kind: str = "text/plain; charset=utf-8",
            extra: tuple = ()):
    headers = [("Content-Type", kind), ("Content-Length", str(len(body)))]
    start_response(status, headers + _COMMON + list(extra))
    return [body]


class _QueuedResponse:
    """Release a committed task only after response iteration completes."""
    def __init__(self, response, queue, ticket):
        self._iterator=iter(response);self._queue=queue;self._ticket=ticket;self._done=False
    def __iter__(self):return self
    def __next__(self):
        if self._done:raise StopIteration
        try:return next(self._iterator)
        except StopIteration:
            try:self._queue.release(self._ticket)
            except Exception:
                self._queue.abandon(self._ticket);self._done=True
                logging.getLogger('nexus.meta.family').warning('NEXUS_FAMILY_HANDOFF result=reconciliation_required')
                raise
            self._done=True
            raise
        except BaseException:
            self.close();raise
    def close(self):
        if not self._done:
            self._done=True;self._queue.abandon(self._ticket)


def application(environ, start_response, *, calendar_pilot=None, google_runtime=None, recipient_handoff=None, pilot_queue=None):
    """WSGI callable for isolated OFFLINE integration testing only.

    Required for the GET challenge: NEXUS_META_PROBE_ENABLED=1,
    NEXUS_META_VERIFY_TOKEN (a separately generated high-entropy value).
    Required for POST inspection: NEXUS_META_APP_SECRET,
    NEXUS_META_CLINIC_PHONE_IDS_JSON, e.g. {"test-clinic":"12345678901"}.
    POST ACK is disabled by default; a separate explicit test-only Postgres gate exists.
    """
    if environ.get("PATH_INFO") in _operator_whatsapp.ROUTES:
        return _operator_whatsapp.application(environ, start_response, os.environ)
    from .google_integration_runtime import ROUTES, WRITE_ENROLLMENT_ROUTES, application as default_google_application
    if environ.get("PATH_INFO") in ROUTES or environ.get("PATH_INFO") in WRITE_ENROLLMENT_ROUTES:
        return (default_google_application if google_runtime is None else google_runtime)(environ, start_response)
    if environ.get("PATH_INFO") == HEALTH_PATH:
        # Independent of NEXUS_META_PROBE_ENABLED and all credentials.
        # Zero database, signature verification or outbound Meta calls.
        if environ.get("QUERY_STRING", ""):
            return _answer(start_response, "400 Bad Request", b"bad_request")
        method = environ.get("REQUEST_METHOD")
        if method not in ("GET", "HEAD"):
            return _answer(start_response, "405 Method Not Allowed",
                           b"method_not_allowed", extra=(("Allow", "GET, HEAD"),))
        return _answer(start_response, "200 OK", b"" if method == "HEAD" else b"alive")
    if environ.get("PATH_INFO") != PATH:
        return _answer(start_response, "404 Not Found", b"not_found")
    if os.environ.get("NEXUS_META_PROBE_ENABLED") != "1":
        return _answer(start_response, "503 Service Unavailable", b"disabled",
                       extra=(("Retry-After", "300"),))
    method = environ.get("REQUEST_METHOD")
    if method == "GET":
        try:
            result = verify_meta_subscription_query(
                raw_query=environ.get("QUERY_STRING", ""),
                configured_verify_token=os.environ.get("NEXUS_META_VERIFY_TOKEN", ""))
        except (ValueError, PermissionError):
            return _answer(start_response, "403 Forbidden", b"forbidden")
        return _answer(start_response, "200 OK", result["body"].encode("ascii"))

    if method != "POST":
        return _answer(start_response, "405 Method Not Allowed", b"method_not_allowed",
                       extra=(("Allow", "GET, POST"),))

    if environ.get("QUERY_STRING", ""):
        return _answer(start_response, "400 Bad Request", b"bad_request")
    content_type = environ.get("CONTENT_TYPE", "").lower().strip()
    if content_type not in ("application/json", "application/json; charset=utf-8"):
        return _answer(start_response, "415 Unsupported Media Type", b"unsupported_media_type")
    length = environ.get("CONTENT_LENGTH", "")
    if not isinstance(length, str) or not length.isascii() or not length.isdecimal():
        return _answer(start_response, "411 Length Required", b"length_required")
    # Never convert an attacker-controlled, arbitrarily long integer.
    if len(length) > 8:
        return _answer(start_response, "413 Content Too Large", b"payload_too_large")
    size = int(length)
    if size > MAX_BODY:
        return _answer(start_response, "413 Content Too Large", b"payload_too_large")
    if size <= 0:
        return _answer(start_response, "400 Bad Request", b"bad_request")
    body_stream = environ.get("wsgi.input")
    if not hasattr(body_stream, "read"):
        return _answer(start_response, "400 Bad Request", b"bad_request")
    raw = body_stream.read(size)
    if not isinstance(raw, bytes) or len(raw) != size:
        return _answer(start_response, "400 Bad Request", b"bad_request")

    secret = os.environ.get("NEXUS_META_APP_SECRET", "")
    routes_raw = os.environ.get("NEXUS_META_CLINIC_PHONE_IDS_JSON", "")
    if len(secret) < 32 or not routes_raw:
        return _answer(start_response, "503 Service Unavailable", b"not_configured",
                       extra=(("Retry-After", "300"),))
    try:
        routes = json.loads(routes_raw)
        if not isinstance(routes, dict) or not routes:
            raise ValueError("missing routes")
        inspected = inspect_signed_webhook(
            raw, environ.get("HTTP_X_HUB_SIGNATURE_256", ""),
            app_secret=secret.encode("utf-8"), clinic_phone_ids=routes)
    except PermissionError as exc:
        # Operator-only categorical log. Never log the signed body, credential,
        # sender number, request headers or provider message identifiers.
        reason = {
            "Assinatura ausente": "signature_missing",
            "Assinatura incorreta": "signature_mismatch",
            "Canal não vinculado": "unbound_phone_id",
            "Lote entre clínicas não permitido": "cross_clinic_batch",
        }.get(str(exc), "route_denied")
        logging.getLogger("nexus.meta.lab").warning(
            "NEXUS_META_REJECT stage=signature_or_route reason=%s", reason)
        return _answer(start_response, "403 Forbidden", b"forbidden")
    except ValueError as exc:
        # Log only a fixed category, never the raw exception, event, or sender.
        reason = {
            "Webhook inválido": "invalid_body",
            "Chave inadequada": "invalid_app_secret",
            "Rotas não configuradas": "invalid_routes",
            "Telefone associado a mais de uma clínica": "duplicate_phone_route",
            "Rota inválida": "invalid_route",
            "Webhook com chave JSON duplicada": "duplicate_json_keys",
            "Objeto inesperado": "unexpected_object",
            "Entradas inválidas": "invalid_entries",
            "Alterações inválidas": "invalid_changes",
            "Evento inesperado": "unexpected_field",
            "Plataforma inesperada": "unexpected_product",
            "Mensagens inválidas": "invalid_items",
            "Lote grande demais": "oversize_batch",
            "Corpo assinado malformado": "malformed_envelope",
        }.get(str(exc), "other_invalid_envelope")
        logging.getLogger("nexus.meta.lab").warning(
            "NEXUS_META_REJECT stage=envelope reason=%s", reason)
        return _answer(start_response, "400 Bad Request", b"bad_request")
    except (UnicodeError, TypeError, json.JSONDecodeError):
        logging.getLogger("nexus.meta.lab").warning(
            "NEXUS_META_REJECT stage=envelope reason=invalid_structure")
        return _answer(start_response, "400 Bad Request", b"bad_request")

    # This observer runs ONLY after the existing Meta HMAC and clinic checks.
    # Consume matched operator receipts; leave unrelated pilot events intact.
    try:
        if _operator_whatsapp.record_verified_statuses(raw, inspected["clinic_id"], os.environ):
            return _answer(start_response, "200 OK", b"ok")
    except _operator_whatsapp.ReceiptBatchUnavailable:
        logging.getLogger("nexus.operator.whatsapp").warning(
            "NEXUS_OPERATOR_WHATSAPP receipt=batch_unavailable")
        return _answer(start_response, "503 Service Unavailable", b"receipt_batch_unavailable",
                       extra=(("Retry-After", "300"),))
    except Exception:
        logging.getLogger("nexus.operator.whatsapp").warning(
            "NEXUS_OPERATOR_WHATSAPP receipt=storage_or_runtime_unavailable")

    if os.environ.get('NEXUS_FAMILY_RECORDED_AUDIO_ENABLED') == '1':
        try:
            from .family_recorded_audio import record_verified_audio_status
            if record_verified_audio_status(raw,inspected['clinic_id'],os.environ):
                return _answer(start_response,'200 OK',b'ok')
        except Exception:
            logging.getLogger('nexus.meta.family').warning('NEXUS_FAMILY_AUDIO receipt=unconfirmed')
            return _answer(start_response,'503 Service Unavailable',b'audio_receipt_unconfirmed')

    # Operator-only registration of the five consenting participants for a
    # later fictional pilot. Distinct from the one-shot outbound permissions.
    # Runs ONLY after inspect_signed_webhook validates the Meta signature.
    # Never stores phone numbers or sends replies; keeps legacy NEXUS TESTE.
    if os.environ.get("NEXUS_META_FAMILY_CONTACTS_ENABLED") == "1":
        from .family_contacts_pg import ingest_owner_command, NotFamilyCommand
        try:
            info = ingest_owner_command(
                raw, clinic_id=inspected["clinic_id"],
                digest_key=os.environ.get("NEXUS_META_EVENT_DIGEST_KEY", "").encode("utf-8"),
                test_phone_number_id=os.environ.get("NEXUS_META_TEST_PHONE_NUMBER_ID", ""),
                allowed_test_sender=os.environ.get("NEXUS_META_ALLOWED_TEST_SENDER", ""),
                dsn=os.environ.get("NEXUS_META_POSTGRES_DSN", ""))
        except NotFamilyCommand:
            # Not a registration; let the pre-existing sandbox handle it.
            pass
        except PermissionError as exc:
            logging.getLogger("nexus.meta.family").warning(
                "NEXUS_FAMILY_REGISTRATION result=unauthorized reason=%s",
                _family_registration_reason(exc))
            return _answer(start_response, "403 Forbidden", b"forbidden")
        except (ValueError, UnicodeError, TypeError, KeyError, json.JSONDecodeError) as exc:
            logging.getLogger("nexus.meta.family").warning(
                "NEXUS_FAMILY_REGISTRATION result=invalid_request reason=%s",
                _family_registration_reason(exc))
            return _answer(start_response, "400 Bad Request", b"invalid_request")
        except Exception:
            logging.getLogger("nexus.meta.family").warning(
                "NEXUS_FAMILY_REGISTRATION result=storage_unavailable")
            return _answer(start_response, "503 Service Unavailable", b"inbox_unavailable",
                           extra=(("Retry-After", "300"),))
        else:
            logging.getLogger("nexus.meta.family").warning(
                "NEXUS_FAMILY_REGISTRATION result=accepted action=%s role=%s",
                info["action"], info["role"] or "NONE")
            if info["action"] == "report" and not info.get("duplicate"):
                # Aggregated metrics and finite role labels only.
                # Never log phone numbers, patient identifiers, notes or HMACs.
                summary = info["report"]
                outcomes = summary["appointments"]["participants"]
                tech = summary["technical"]
                logging.getLogger("nexus.meta.family").warning(
                    "NEXUS_FAMILY_TECHNICAL_REPORT window=%s "
                    "booked=%s family_status=%s "
                    "conflicts=%s before_open=%s after_close=%s "
                    "meta_accepted=%s pending=%s unknown=%s "
                    "correlated_delivery_receipts=%s",
                    summary["window"]["status"],
                    summary["appointments"]["fictional_confirmed"],
                    ",".join(
                        role + ":" + ("yes" if status["confirmed"] else "no")
                        for role, status in sorted(outcomes.items())),
                    tech["simultaneous_slot_conflicts"],
                    tech["before_open_rejections"],
                    tech["after_close_rejections"],
                    tech["outbound_meta_accepted"],
                    tech["outbound_pending"],
                    tech["outbound_unknown"],
                    tech["responses_with_delivery_receipt"])
            return _answer(start_response, "200 OK", b"ok")

    # Entirely fictional pilot, gated separately from owner registration.
    # Only enrolled people may enter. The signed payload never reaches the
    # production clinic or patient scheduling engines.
    if os.environ.get("NEXUS_META_FAMILY_PILOT_ENABLED") == "1":
        from .family_pilot_pg import ingest_pilot_message, NotPilotMessage, _parse
        from .family_calendar_provider_pg import ProviderUnavailable, SelectionRefreshPending
        from .google_readonly import CalendarReadOnlyError
        if calendar_pilot is not None and pilot_queue is None:
            return _answer(start_response,'503 Service Unavailable',b'supervisor_required')
        reservation=None
        if pilot_queue is not None:
            try:
                from .family_reserved_queue import ReservedQueue
                from .family_ephemeral_recipient import EphemeralRecipientHandoff
                if (type(pilot_queue) is not ReservedQueue or type(recipient_handoff) is not EphemeralRecipientHandoff
                        or recipient_handoff._worker._composition is not calendar_pilot):raise ValueError()
                reservation=pilot_queue.reserve()
            except Exception:
                return _answer(start_response,'503 Service Unavailable',b'reconciliation_required')
        try:
            if calendar_pilot is None:
                ingest = ingest_pilot_message
            else:
                from .family_calendar_pilot_composition import FamilyCalendarPilotComposition
                if type(calendar_pilot) is not FamilyCalendarPilotComposition:
                    raise PermissionError('Explicit calendar pilot composition required')
                ingest = calendar_pilot.ingest
            audio_options = ({'audio_preferences_enabled':True}
                if os.environ.get('NEXUS_FAMILY_RECORDED_AUDIO_ENABLED') == '1' else {})
            if os.environ.get('NEXUS_NIA_HOME_MENU_ENABLED') == '1':
                audio_options['home_menu_enabled'] = True
            turn = ingest(
                raw, clinic_id=inspected["clinic_id"],
                offer_ttl_seconds=300,
                digest_key=os.environ.get("NEXUS_META_EVENT_DIGEST_KEY", "").encode("utf-8"),
                test_phone_number_id=os.environ.get("NEXUS_META_TEST_PHONE_NUMBER_ID", ""),
                dsn=os.environ.get("NEXUS_META_POSTGRES_DSN", ""), **audio_options)
        except NotPilotMessage:
            if reservation is not None:pilot_queue.cancel(reservation)
            # Non-enrolled sender or legacy owner-status: fail closed via
            # the existing single-sender lab receiver.
            pass
        except PermissionError:
            if reservation is not None:pilot_queue.cancel(reservation)
            logging.getLogger("nexus.meta.family").warning(
                "NEXUS_FAMILY_PILOT result=unauthorized")
            return _answer(start_response,"403 Forbidden",b"forbidden")
        except SelectionRefreshPending:
            if reservation is not None:pilot_queue.cancel(reservation)
            logging.getLogger("nexus.meta.family").warning("NEXUS_FAMILY_PILOT result=calendar_refresh_pending")
            return _answer(start_response,"503 Service Unavailable",b"inbox_unavailable")
        except (ProviderUnavailable, CalendarReadOnlyError):
            if reservation is not None:pilot_queue.cancel(reservation)
            logging.getLogger("nexus.meta.family").warning("NEXUS_FAMILY_PILOT result=calendar_unavailable")
            return _answer(start_response,"503 Service Unavailable",b"inbox_unavailable")
        except (ValueError,TypeError,UnicodeError,KeyError,json.JSONDecodeError):
            if reservation is not None:pilot_queue.cancel(reservation)
            logging.getLogger("nexus.meta.family").warning(
                "NEXUS_FAMILY_PILOT result=unsupported_event")
            return _answer(start_response,"400 Bad Request",b"unsupported_event")
        except Exception:
            if reservation is not None:pilot_queue.cancel(reservation)
            logging.getLogger("nexus.meta.family").warning(
                "NEXUS_FAMILY_PILOT result=persistence_failure")
            return _answer(start_response,"503 Service Unavailable",b"inbox_unavailable",
                           extra=(("Retry-After","300"),))
        else:
            if reservation is not None:
                cleanup=None
                try:
                    parsed=_parse(raw,phone_id=os.environ.get('NEXUS_META_TEST_PHONE_NUMBER_ID',''))
                    replay=(turn.get('new') is False and turn.get('kind')=='message' and
                            parsed.get('input_kind') in ('button_reply','list_reply'))
                    args=dict(raw=raw,clinic_id=inspected['clinic_id'],
                        digest_key=os.environ.get('NEXUS_META_EVENT_DIGEST_KEY','').encode('utf-8'),
                        phone_id=os.environ.get('NEXUS_META_TEST_PHONE_NUMBER_ID',''),
                        signature=environ.get('HTTP_X_HUB_SIGNATURE_256',''),app_secret=secret.encode('utf-8'),routes=routes)
                    selection=turn.get('_private_selection')
                    recovered_confirmation=False
                    if replay and parsed.get('input_kind')=='button_reply':
                        try:
                            recipient_handoff.recover_redelivery(**args);recovered_confirmation=True
                        except PermissionError:
                            if (recipient_handoff.completed_confirmation(send_env=os.environ,**args) or
                                    recipient_handoff.completed_change(send_env=os.environ,**args)):
                                pilot_queue.cancel(reservation);reservation=None
                                return _answer(start_response,'200 OK',b'ok')
                            if os.environ.get('NEXUS_BOOKING_PROFESSIONAL_NOTICE_RECOVERY_ENABLED')=='1':
                                recipient_handoff.recover_professional_notice(send_env=os.environ,**args)
                                recovered_confirmation=True
                    if replay and not recovered_confirmation:
                        from .family_pilot_pg import _digest
                        contact=_digest(args['digest_key'],'family_contact',inspected['clinic_id'],parsed['sender'])
                        selection=recipient_handoff._worker.recover_selection(clinic_id=inspected['clinic_id'],
                            contact_digest=contact,event_digest=turn['event_digest'],choice=parsed['body'],
                            digest_key=args['digest_key'])
                    if selection is not None:
                        if (type(selection) is not tuple or len(selection)!=4 or selection[0]!=inspected['clinic_id']
                                or selection[3]!=turn.get('event_digest')):raise ValueError()
                        recipient_handoff.capture_selection(selection=selection,**args)
                    elif turn.get('_private_staged') is not None or turn.get('_private_cancel') is not None:
                        recipient_handoff.capture(turn=turn,**args)
                    elif recovered_confirmation:
                        pass
                    else:
                        pilot_queue.cancel(reservation);reservation=None
                    if reservation is not None:
                        task,cleanup=recipient_handoff.queue_task(send_env=os.environ)
                        pilot_queue.publish(reservation,task,cleanup)
                        response=_answer(start_response,'200 OK',b'ok')
                        return _QueuedResponse(response,pilot_queue,reservation)
                except Exception:
                    try:
                        if cleanup is not None:cleanup()
                    except Exception:
                        pass
                    try:pilot_queue.abandon(reservation)
                    except Exception:pass
                    logging.getLogger('nexus.meta.family').warning('NEXUS_FAMILY_HANDOFF result=reconciliation_required')
                    return _answer(start_response,'503 Service Unavailable',b'reconciliation_required')
            # The signed, routed event and committed staged locator are passed
            # only to an explicitly injected same-process, memory-only handoff.
            # Capture does not run the worker, provider or sender in this request.
            if recipient_handoff is not None and turn.get('_private_staged') is not None:
                try:
                    from .family_ephemeral_recipient import EphemeralRecipientHandoff
                    if (type(recipient_handoff) is not EphemeralRecipientHandoff or
                            recipient_handoff._worker._composition is not calendar_pilot):
                        raise ValueError('Wrong protected handoff')
                    recipient_handoff.capture(raw=raw,turn=turn,clinic_id=inspected['clinic_id'],
                        digest_key=os.environ.get('NEXUS_META_EVENT_DIGEST_KEY','').encode('utf-8'),
                        phone_id=os.environ.get('NEXUS_META_TEST_PHONE_NUMBER_ID',''),
                        signature=environ.get('HTTP_X_HUB_SIGNATURE_256',''),
                        app_secret=secret.encode('utf-8'),routes=routes)
                except Exception:
                    logging.getLogger('nexus.meta.family').warning('NEXUS_FAMILY_HANDOFF result=unavailable')
                    return _answer(start_response,'503 Service Unavailable',b'reconciliation_required')
            # The response is claimed once, in the same Postgres sandbox.
            # Never send on a duplicate incoming webhook.
            if (turn.get("new") is True and turn.get("reply") and
                    os.environ.get("NEXUS_META_FAMILY_PILOT_SEND_ENABLED") == "1" and
                    os.environ.get("NEXUS_META_FAMILY_SEND_APPROVED") == "1"):
                try:
                    from .family_pilot_send_once import send_prepared_reply_once
                    delivery = send_prepared_reply_once(
                        os.environ, clinic_id=inspected["clinic_id"],
                        sender=turn["sender"],event_digest=turn["event_digest"])
                except Exception:
                    logging.getLogger("nexus.meta.family").warning(
                        "NEXUS_FAMILY_SEND result=blocked_or_unknown")
                else:
                    logging.getLogger("nexus.meta.family").info(
                        "NEXUS_FAMILY_SEND result=%s",
                        "accepted_by_meta" if delivery["meta_accepted"] else "unknown")
            logging.getLogger("nexus.meta.family").warning(
                "NEXUS_FAMILY_PILOT result=accepted kind=%s new=%s",
                turn["kind"],str(turn["new"]).lower())
            return _answer(start_response,"200 OK",b"ok")

    # Optional, deliberately narrow lab receiver. Never enable in real
    # clinics. Only the pinned Meta test number + the literal NEXUS TESTE
    # message can reach durable metadata storage; no patient automation.
    if os.environ.get("NEXUS_META_SANDBOX_ACK") == "1":
        test_phone = os.environ.get("NEXUS_META_TEST_PHONE_NUMBER_ID", "")
        allowed_sender = os.environ.get("NEXUS_META_ALLOWED_TEST_SENDER", "")
        digest_key = os.environ.get("NEXUS_META_EVENT_DIGEST_KEY", "").encode("utf-8")
        dsn = os.environ.get("NEXUS_META_POSTGRES_DSN", "")
        if (len(routes) != 1 or list(routes.values()) != [test_phone]
                or len(digest_key) < 32 or
                not 5 <= len(allowed_sender) <= 20 or
                not allowed_sender.isascii() or
                not allowed_sender.isdecimal() or
                not dsn.startswith(("postgresql://", "postgres://"))):
            return _answer(start_response, "503 Service Unavailable", b"not_configured",
                           extra=(("Retry-After", "300"),))
        try:
            from .meta_test_pg_inbox import ingest_test_message
            result = ingest_test_message(
                raw, clinic_id=inspected["clinic_id"], digest_key=digest_key,
                test_phone_number_id=test_phone,
                allowed_test_sender=allowed_sender, dsn=dsn)
            if result.get("ack_authorized") is not True:
                raise RuntimeError("No durable acknowledgment")
        except PermissionError:
            logging.getLogger("nexus.meta.lab").warning(
                "NEXUS_META_REJECT stage=sandbox_test_sender reason=unauthorized_sender")
            return _answer(start_response, "403 Forbidden", b"forbidden")
        except (ValueError, TypeError, UnicodeError) as exc:
            # Operator-only fixed categories: no message bodies, phone numbers,
            # provider identifiers or untrusted exception text in logs.
            reason = {
                "Unexpected envelope": "unexpected_envelope",
                "Invalid entries": "invalid_entries",
                "Invalid change": "invalid_change",
                "Unexpected field": "unexpected_field",
                "Invalid product": "invalid_product",
                "Unsupported or mixed batch": "unsupported_or_mixed_batch",
                "Invalid event": "invalid_event",
                "Invalid event identity": "invalid_event_identity",
                "Invalid event id format": "invalid_event_id_format",
                "Invalid event timestamp format": "invalid_event_timestamp_format",
                "Only the explicit NEXUS TESTE message is accepted": "nonliteral_test_message",
                "Unknown status": "unknown_status",
                "Invalid delivery status recipient": "invalid_status_recipient",
                "Empty batch": "empty_batch",
                "Oversize batch": "oversize_batch",
                "Provider message identity collision": "identity_collision",
            }.get(str(exc), "other_unsupported_test_event")
            logging.getLogger("nexus.meta.lab").warning(
                "NEXUS_META_REJECT stage=test_inbox reason=%s", reason)
            return _answer(start_response, "400 Bad Request", b"unsupported_test_event")
        except Exception as exc:
            # Only fixed categories. Never log exception text, SQL, tokens, DSNs,
            # phone numbers, signed payloads, provider IDs or user content.
            try:
                import psycopg
                if isinstance(exc, psycopg.errors.InsufficientPrivilege):
                    reason = "db_permission_denied"
                elif isinstance(exc, psycopg.errors.UndefinedTable):
                    reason = "db_table_missing"
                elif isinstance(exc, psycopg.errors.InvalidSchemaName):
                    reason = "db_schema_missing"
                elif isinstance(exc, psycopg.errors.UniqueViolation):
                    reason = "db_unique_conflict"
                elif isinstance(exc, psycopg.OperationalError):
                    reason = "db_operational_failure"
                elif isinstance(exc, psycopg.DatabaseError):
                    reason = "db_sql_failure"
                elif isinstance(exc, RuntimeError):
                    reason = "commit_not_confirmed"
                else:
                    reason = "unexpected_inbox_failure"
            except Exception:
                reason = "unclassified_inbox_failure"
            logging.getLogger("nexus.meta.lab").warning(
                "NEXUS_META_REJECT stage=inbox_persist reason=%s", reason)
            # No 2xx acknowledgment until the test event commits to Postgres.
            return _answer(start_response, "503 Service Unavailable", b"inbox_unavailable",
                           extra=(("Retry-After", "300"),))
        return _answer(start_response, "200 OK", b"ok")

    # Default fail-closed: no durable patient inbox, consent or replay workflow.
    # A 2xx would tell Meta the event can be discarded. Retriable 503 is safer.
    return _answer(start_response, "503 Service Unavailable", b"inbox_not_ready",
                   extra=(("Retry-After", "300"),))



def bind_calendar_pilot(composition):
    """Explicit host-only mount; default application never enables Calendar."""
    from .family_calendar_pilot_composition import FamilyCalendarPilotComposition
    if type(composition) is not FamilyCalendarPilotComposition or composition._enabled is not True:
        raise ValueError('Enabled trusted calendar composition required')
    def bound(environ, start_response):
        return application(environ, start_response, calendar_pilot=composition)
    return bound


def bind_integrated_pilot(*, google_runtime, calendar_pilot, recipient_handoff=None, pilot_queue=None, enabled=False):
    """Explicit host-only composition, never enabled through a request."""
    from .google_integration_runtime import GoogleIntegrationRuntime
    from .family_calendar_pilot_composition import FamilyCalendarPilotComposition
    if (enabled is not True or type(google_runtime) is not GoogleIntegrationRuntime
            or not callable(google_runtime._read_reader_factory)
            or type(calendar_pilot) is not FamilyCalendarPilotComposition
            or calendar_pilot._enabled is not True):
        raise ValueError('Explicit trusted integrated host required')
    if recipient_handoff is not None:
        from .family_ephemeral_recipient import EphemeralRecipientHandoff
        if (type(recipient_handoff) is not EphemeralRecipientHandoff
                or recipient_handoff._worker._composition is not calendar_pilot):
            raise ValueError('Matching protected handoff required')
    if pilot_queue is not None:
        from .family_reserved_queue import ReservedQueue
        if type(pilot_queue) is not ReservedQueue or recipient_handoff is None:
            raise ValueError('Explicit bounded queue and handoff required')
    def bound(environ, start_response):
        return application(environ, start_response, calendar_pilot=calendar_pilot,
                           google_runtime=google_runtime, recipient_handoff=recipient_handoff,pilot_queue=pilot_queue)
    return bound


