"""Prepared request-bound Calendar BUSY evidence, no availability/offers/WRITE.

Explicit host observation interval is technical coverage, NOT patient preference,
configured candidate window or a claim that empty Calendar means bookable slots.
Resolve may persist a service selection before a later read fails; phases are not
atomic. Revalidation is read-only. No default networking, retry or shared-reader
mutation. Concurrent changes detected around ANY page discard ALL evidence.
"""
from dataclasses import dataclass, field
from datetime import timedelta, timezone
import hmac

from .google_service_request_policy import (
    GoogleServiceRequestPolicyReader, ConfiguredFictionalServiceRequest, _same_callable,
)
from .google_service_calendar_reader import GoogleServiceCalendarReader
from .google_service_delegation_pg import _aware
from .google_readonly import CalendarReadOnlyError


@dataclass(frozen=True, repr=False)
class RequestBoundBusyEvidence:
    request: ConfiguredFictionalServiceRequest
    busy: object
    availability_established: bool = field(default=False, init=False)
    booking_performed: bool = field(default=False, init=False)
    requires_fresh_revalidation: bool = field(default=True, init=False)


class GoogleServiceRequestBusyReader:
    def __init__(self, *, requests, calendar, enabled=False):
        if (type(requests) is not GoogleServiceRequestPolicyReader
                or type(calendar) is not GoogleServiceCalendarReader
                or type(enabled) is not bool):
            raise ValueError('Explicit request and Calendar readers required')
        credentials = calendar._credentials
        if (credentials._delegations is not requests._delegation
                or not _same_callable(calendar._clock, requests._clock)
                or not _same_callable(credentials._clock, requests._clock)):
            raise ValueError('Shared delegation and clock required')
        store = requests._store
        for source in (credentials._delegations._store, credentials._policies, credentials._vault):
            if (not _same_callable(source._connect, store._connect)
                    or source._cipher is not store._cipher
                    or not hmac.compare_digest(source._index_key, store._index_key)
                    or (hasattr(source, '_clock') and not _same_callable(source._clock, requests._clock))):
                raise ValueError('Shared protected read custody required')
        self._requests, self._calendar = requests, calendar
        self._clock, self._enabled = requests._clock, enabled

    def read(self, raw, signature, *, period_start, period_end):
        try:
            if not self._enabled or not self._requests._enabled or not self._calendar._enabled:
                raise ValueError()
            now = _aware(self._clock()).astimezone(timezone.utc)
            start = _aware(period_start).astimezone(timezone.utc)
            end = _aware(period_end).astimezone(timezone.utc)
            if not start < end or end-start > timedelta(days=46) or end <= now:
                raise ValueError()
            request = self._requests.resolve(raw, signature)
            content = request.approved_config.content
            route = self._requests._routing[(request.clinic_id, content.service_id)]
            scope = dict(clinic_id=request.clinic_id, service_id=content.service_id,
                **{k: getattr(route, k) for k in route.__dataclass_fields__})
            checked = request.checked_at

            def recheck():
                nonlocal checked
                if (not self._enabled or not self._calendar._enabled
                        or not self._calendar._credentials._enabled):
                    raise ValueError()
                current = self._requests.revalidate(raw, signature, expected=request)
                stamp = _aware(self._clock())
                if not checked <= current.checked_at <= stamp or stamp >= end:
                    raise ValueError()
                checked = stamp
                return current

            # Per-call wrapper; never replace/mutate the shared reader's loader.
            underlying = self._calendar._page
            def guarded_page(url, headers):
                recheck()
                page = underlying(url, headers)
                recheck()
                return page

            recheck()
            reader = GoogleServiceCalendarReader(credentials=self._calendar._credentials,
                page_loader=guarded_page, clock=self._clock, enabled=True)
            busy = reader.read(**scope, period_start=start, period_end=end)
            current = recheck()
            busy.require_fresh(now=checked, max_age=timedelta(minutes=2))
            if ((busy.calendar_id, busy.professional_id, busy.unit_id) !=
                    (request.approved_config.calendar_id, content.professional_id, content.unit_id)
                    or not busy.covers(start, end)):
                raise ValueError()
            return RequestBoundBusyEvidence(current, busy)
        except Exception:
            raise CalendarReadOnlyError('Current request-bound busy evidence unavailable') from None
