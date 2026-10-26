"""Disabled-by-default WSGI boundary for an eventual Meta WhatsApp webhook.

This is NOT a production receiver. GET supports Meta's token challenge only
when explicitly enabled. POST validates the signature, JSON and clinic route,
then returns 503 by default. An optional gated lab-only handler may ACK\nonly the literal NEXUS TESTE message or status after Postgres commit.
Never enable a Meta subscription until a durable consent-aware inbox is wired.
Keep this separate from hosted_demo.py and its read-only public Render service.
"""
from __future__ import annotations

import json
import os
import logging

from .integration_envelope import inspect_signed_webhook
from .meta_webhook_handshake import verify_meta_subscription_query
# Import optional family modules at process start to catch syntax/import errors
# without enabling any inbound family pilot or performing outbound calls.
from . import family_contacts_pg as _family_contacts_module
from . import family_pilot_pg as _family_pilot_module
from . import family_pilot_send_once as _family_sender_module
from . import family_pilot_buttons as _family_buttons_module
from . import operator_whatsapp_send as _operator_whatsapp
from .meta_config_startup_audit import (
    emit_once as _audit_private_preflight,
    emit_database_once as _audit_private_database,
)

# Optional private worker-start audits. No public routes are added.
_audit_private_preflight(os.environ)
_audit_private_database(os.environ)
_operator_whatsapp.migrate_if_enabled(os.environ)

if os.environ.get("NEXUS_FAMILY_SMOKE_ENABLED") == "1":
    try:
        from .family_pilot_smoke import run_family_smoke
        report = run_family_smoke()
    except Exception:
        logging.getLogger("nexus.meta.family").warning(
            "NEXUS_FAMILY_SMOKE result=failed")
    else:
        logging.getLogger("nexus.meta.family").warning(
            "NEXUS_FAMILY_SMOKE result=passed patients=%s doctor_readonly=%s",
            report["patients_simulated"], str(report["doctor_readonly"]).lower())


# Opt-in database integration test: only fabricated roles, explicit ROLLBACK.
# Bootstrap schema is allowed; never calls Meta and never persists bookings.
if os.environ.get("NEXUS_FAMILY_PG_SMOKE_ENABLED") == "1":
    try:
        from .family_pilot_pg_smoke import run_postgres_family_smoke
        _family_pg_smoke = run_postgres_family_smoke(
            os.environ.get("NEXUS_META_POSTGRES_DSN", ""))
    except Exception:
        logging.getLogger("nexus.meta.family").warning(
            "NEXUS_FAMILY_PG_SMOKE result=failed")
    else:
        logging.getLogger("nexus.meta.family").warning(
            "NEXUS_FAMILY_PG_SMOKE result=passed patients=%s "
            "doctor_readonly=true conflict_rejected=true synthetic_rows=0",
            _family_pg_smoke["fictional_patients"])




if os.environ.get("NEXUS_FAMILY_WINDOW_SMOKE_ENABLED") == "1":
    try:
        from .family_pilot_window_smoke import run_window_smoke
        _window_report = run_window_smoke(
            os.environ.get("NEXUS_META_POSTGRES_DSN", ""))
    except Exception:
        logging.getLogger("nexus.meta.family").warning(
            "NEXUS_FAMILY_WINDOW_SMOKE result=failed")
    else:
        logging.getLogger("nexus.meta.family").warning(
            "NEXUS_FAMILY_WINDOW_SMOKE result=passed "
            "late_confirmation_denied=true operator_report_checked=true")


# Isolated record-tab smoke with a fabricated patient, temporary SQLite and
# zero external communication. Its only output is a categorical log entry.
if os.environ.get("NEXUS_MEDICAL_RECORD_SMOKE_ENABLED") == "1":
    try:
        from .medical_record_smoke import run_medical_record_smoke
        _medical_report = run_medical_record_smoke()
    except Exception:
        logging.getLogger("nexus.meta.family").warning(
            "NEXUS_MEDICAL_RECORD_SMOKE result=failed")
    else:
        logging.getLogger("nexus.meta.family").warning(
            "NEXUS_MEDICAL_RECORD_SMOKE result=passed doctor_only=true "
            "briefing_isolated=true real_patient_records=0")


# Full signed-envelope -> PostgreSQL dry-run with invalid, synthetic
# recipient numbers. No WhatsApp HTTP calls. Synthetic rows are deleted.
if os.environ.get("NEXUS_FAMILY_SIGNED_PG_SMOKE_ENABLED") == "1":
    try:
        from .family_pilot_signed_pg_smoke import run_signed_family_pilot_smoke
        _signed_smoke = run_signed_family_pilot_smoke(
            os.environ.get("NEXUS_META_POSTGRES_DSN", ""))
    except Exception:
        logging.getLogger("nexus.meta.family").warning(
            "NEXUS_FAMILY_SIGNED_PG_SMOKE result=failed")
    else:
        logging.getLogger("nexus.meta.family").warning(
            "NEXUS_FAMILY_SIGNED_PG_SMOKE result=passed "
            "signed_messages=%s duplicate_blocked=true "
            "doctor_view=true late_blocked=true meta_sends=0",
            _signed_smoke["signed_whatsapp_envelopes"])


# Read-only WhatsApp template status lookup. Never sends messages.
if os.environ.get("NEXUS_META_INVITE_TEMPLATE_PROBE") == "1":
    try:
        from .meta_invite_template_probe import check_templates
        _invite_probe = check_templates(os.environ)
    except Exception:
        logging.getLogger("nexus.meta.invite").warning(
            "NEXUS_INVITE_TEMPLATE_PROBE result=unavailable")
    else:
        logging.getLogger("nexus.meta.invite").warning(
            "NEXUS_INVITE_TEMPLATE_PROBE result=checked "
            "invite_template_exists=%s invite_approved=%s "
            "builtin_template_exists=%s more_pages=%s",
            str(_invite_probe["invite_template_exists"]).lower(),
            str(_invite_probe["specific_invite_approved"]).lower(),
            str(_invite_probe["hello_world_template_exists"]).lower(),
            str(_invite_probe["more_pages_not_checked"]).lower())


def _operator_approved_one_shot_on_start() -> None:
    """Run only the expressly approved lab reply; never on webhook requests.

    The Postgres claim is globally unique for this approval. It commits before
    the Meta call, so concurrent workers, retries and redeploys cannot send a
    duplicate. Logs report fixed result categories without exposing secrets.
    """
    if (os.environ.get("NEXUS_META_STARTUP_ONE_SHOT") != "1"
            or os.environ.get("NEXUS_META_REPLY_ONE_SHOT_ENABLED") != "1"
            or os.environ.get("NEXUS_META_OUTBOUND_OPERATOR_APPROVAL") != "1"):
        return
    logger = logging.getLogger("nexus.meta.lab_reply")
    try:
        from .meta_test_reply_once import send_operator_approved_test_reply
        outcome = send_operator_approved_test_reply(os.environ)
    except PermissionError:
        logger.warning("NEXUS_META_ONE_SHOT result=no_fresh_or_unclaimed_test_receipt")
    except Exception:
        logger.warning("NEXUS_META_ONE_SHOT result=blocked_without_send")
    else:
        logger.warning("NEXUS_META_ONE_SHOT result=%s",
                       "accepted_by_meta" if outcome.get("provider_accepted")
                       else "unknown_do_not_retry")


_operator_approved_one_shot_on_start()

from .google_integration_runtime import audit_configuration as _audit_google
_audit_google(os.environ)
if os.environ.get("NEXUS_PUBLISHED_INTEGRATION_PG_SMOKE") == "1":
    try:
        from .published_integration_pg_smoke import run as _run_published_pg
        _published_pg = _run_published_pg(os.environ.get("NEXUS_META_POSTGRES_DSN", ""))
    except Exception:
        logging.getLogger("nexus.integration").warning("NEXUS_PUBLISHED_PG result=failed")
    else:
        logging.getLogger("nexus.integration").warning(
            "NEXUS_PUBLISHED_PG %s", json.dumps(_published_pg, sort_keys=True))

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


def _answer(start_response, status: str, body: bytes, *,
            kind: str = "text/plain; charset=utf-8",
            extra: tuple = ()):
    headers = [("Content-Type", kind), ("Content-Length", str(len(body)))]
    start_response(status, headers + _COMMON + list(extra))
    return [body]


def application(environ, start_response):
    """WSGI callable for isolated OFFLINE integration testing only.

    Required for the GET challenge: NEXUS_META_PROBE_ENABLED=1,
    NEXUS_META_VERIFY_TOKEN (a separately generated high-entropy value).
    Required for POST inspection: NEXUS_META_APP_SECRET,
    NEXUS_META_CLINIC_PHONE_IDS_JSON, e.g. {"test-clinic":"12345678901"}.
    POST ACK is disabled by default; a separate explicit test-only Postgres gate exists.
    """
    if environ.get("PATH_INFO") in _operator_whatsapp.ROUTES:
        return _operator_whatsapp.application(environ, start_response, os.environ)
    from .google_integration_runtime import ROUTES, application as google_application
    if environ.get("PATH_INFO") in ROUTES:
        return google_application(environ, start_response)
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
    except Exception:
        logging.getLogger("nexus.operator.whatsapp").warning(
            "NEXUS_OPERATOR_WHATSAPP receipt=storage_or_runtime_unavailable")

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
        except PermissionError:
            logging.getLogger("nexus.meta.family").warning(
                "NEXUS_FAMILY_REGISTRATION result=unauthorized")
            return _answer(start_response, "403 Forbidden", b"forbidden")
        except (ValueError, UnicodeError, TypeError, KeyError, json.JSONDecodeError):
            logging.getLogger("nexus.meta.family").warning(
                "NEXUS_FAMILY_REGISTRATION result=invalid_request")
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
        from .family_pilot_pg import ingest_pilot_message, NotPilotMessage
        try:
            turn = ingest_pilot_message(
                raw, clinic_id=inspected["clinic_id"],
                digest_key=os.environ.get("NEXUS_META_EVENT_DIGEST_KEY", "").encode("utf-8"),
                test_phone_number_id=os.environ.get("NEXUS_META_TEST_PHONE_NUMBER_ID", ""),
                dsn=os.environ.get("NEXUS_META_POSTGRES_DSN", ""))
        except NotPilotMessage:
            # Non-enrolled sender or legacy owner-status: fail closed via
            # the existing single-sender lab receiver.
            pass
        except PermissionError:
            logging.getLogger("nexus.meta.family").warning(
                "NEXUS_FAMILY_PILOT result=unauthorized")
            return _answer(start_response,"403 Forbidden",b"forbidden")
        except (ValueError,TypeError,UnicodeError,KeyError,json.JSONDecodeError):
            logging.getLogger("nexus.meta.family").warning(
                "NEXUS_FAMILY_PILOT result=unsupported_event")
            return _answer(start_response,"400 Bad Request",b"unsupported_event")
        except Exception:
            logging.getLogger("nexus.meta.family").warning(
                "NEXUS_FAMILY_PILOT result=persistence_failure")
            return _answer(start_response,"503 Service Unavailable",b"inbox_unavailable",
                           extra=(("Retry-After","300"),))
        else:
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
                allowed_test_sender=allowed_sender, dsn=dsn,
                correlate_receipts=(
                    os.environ.get("NEXUS_META_TEST_RECEIPT_CORRELATION_ENABLED") == "1"))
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


