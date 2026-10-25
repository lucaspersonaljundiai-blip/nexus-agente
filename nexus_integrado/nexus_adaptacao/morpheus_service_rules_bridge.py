"""Pure, unwired conversion into existing rules; NOT an approval boundary.

Every rule must be supplied explicitly from independently authorized sources.
The caller retains scope/source/revision/digest and revalidates them; the returned
ServiceProfile carries no provenance, consent, availability or WRITE authority.
"""
from .rules import ServiceProfile


def exact_buffer_minutes(seconds):
    """Never round, truncate, coerce booleans or infer a missing buffer as zero."""
    if type(seconds) is not int or not 0 <= seconds <= 86400 or seconds % 60:
        raise ValueError("Buffer requires exact whole minutes within policy bounds")
    return seconds // 60


def _text(value):
    if (type(value) is not str or not 1 <= len(value) <= 250
            or value != value.strip() or any(ord(c) < 32 or ord(c) == 127 for c in value)):
        raise ValueError("Explicit rule label required")


def service_profile_from_explicit_fields(*, service_id, specialty, duration_minutes,
        buffer_before_seconds, buffer_after_seconds, required_resources,
        minimum_notice_minutes, first_visit_allowed, requires_human_approval):
    """No defaults: unknown resources/notice/eligibility must not become permissive.

    Duration already uses minutes in ServiceConfigContent; only buffers convert.
    An explicit empty resource set is representable, but this function cannot
    establish that the source is complete/approved. No policy hash is recomputed.
    """
    _text(service_id)
    _text(specialty)
    if type(duration_minutes) is not int or not 1 <= duration_minutes <= 1440:
        raise ValueError("Explicit valid duration required")
    if type(minimum_notice_minutes) is not int or minimum_notice_minutes < 0:
        raise ValueError("Explicit valid notice required")
    if type(required_resources) is not frozenset:
        raise ValueError("Explicit immutable resource set required")
    for resource in required_resources:
        _text(resource)
    if type(first_visit_allowed) is not bool or type(requires_human_approval) is not bool:
        raise ValueError("Explicit eligibility flags required")
    return ServiceProfile(
        service_id=service_id, specialty=specialty, duration_minutes=duration_minutes,
        required_resources=required_resources,
        buffer_before_minutes=exact_buffer_minutes(buffer_before_seconds),
        buffer_after_minutes=exact_buffer_minutes(buffer_after_seconds),
        minimum_notice_minutes=minimum_notice_minutes,
        first_visit_allowed=first_visit_allowed,
        requires_human_approval=requires_human_approval,
    )
