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


# Keep historical worker-start hooks above; request implementation has no startup.
from .meta_webhook_application import (
    PATH, HEALTH_PATH, MAX_BODY, _COMMON, _answer, application,
)
