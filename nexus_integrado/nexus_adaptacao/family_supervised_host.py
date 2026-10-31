"""Explicit same-process laboratory consumer; no thread or I/O on import.

Call create_supervised_host with already authenticated short-lived operator
capabilities. Gunicorn post_worker_init starts it after fork; worker_exit stops
it. WSGI iteration completion is not evidence of delivery to the client.
"""
import logging
import os
from time import monotonic
from datetime import datetime
from threading import Event, Lock, Thread, Timer
from .family_calendar_pilot_composition import FamilyCalendarPilotComposition
from .family_ephemeral_recipient import EphemeralRecipientHandoff
from .family_operator_write_factory import OperatorWriteCandidateFactory
from .family_reserved_queue import ReservedQueue, QueueUnavailable
from .family_supervised_calendar_worker import SupervisedCalendarWorker
from .google_integration_runtime import GoogleIntegrationRuntime
from .meta_webhook_application import bind_integrated_pilot, _answer


class SupervisedHost:
    def __init__(self, *, google_runtime, worker, clock, capacity, enabled=False):
        if (enabled is not True or type(google_runtime) is not GoogleIntegrationRuntime
                or type(worker) is not SupervisedCalendarWorker or not callable(clock)
                or type(worker._composition) is not FamilyCalendarPilotComposition
                or type(worker._composition._adapter._candidate) is not OperatorWriteCandidateFactory
                or getattr(worker._composition._adapter._candidate,'_supervised_owner',None) is not None):
            raise ValueError('Explicit operator-supervised host required')
        self._pid=os.getpid();self._lock=Lock();self._active=Event();self._ready=Event();self._thread=None;self._closed=False;self._starting=False
        self._clock=clock;self._timers=set();self._queue=ReservedQueue(capacity=capacity,enabled=True)
        self._briefing=None;self._briefing_delivery=None;self._next_briefing=0.0
        self._runtime=google_runtime
        self._worker=worker;worker._composition._adapter._candidate._can_execute=self._allow_write
        worker._composition._adapter._candidate._supervised_owner=self
        worker._composition._offer_refresh=lambda clinic: worker.refresh_before_offer(
            clinic_id=clinic,still_active=lambda: os.getpid()==self._pid
                and self._active.is_set() and self._ready.is_set() and not self._closed)
        self._handoff=EphemeralRecipientHandoff(worker=worker,schedule_expiry=self._schedule,
            clock=clock,can_execute=self._active.is_set,enabled=True)
        self._app=bind_integrated_pilot(google_runtime=google_runtime,calendar_pilot=worker._composition,
            recipient_handoff=self._handoff,pilot_queue=self._queue,enabled=True)

    def __repr__(self):return 'SupervisedHost(<protected>)'

    def _allow_write(self):
        if not self._active.is_set():return False
        return self._starting or self._handoff.permits_write()

    def _schedule(self, deadline, callback):
        now=self._clock()
        if (type(deadline) is not datetime or now.tzinfo is None or deadline.tzinfo is None
                or not 0<(deadline-now).total_seconds()<=60):raise ValueError('Invalid expiry')
        def fire():
            with self._lock:self._timers.discard(timer)
            callback()
        timer=Timer((deadline-now).total_seconds(),fire);timer.daemon=True
        with self._lock:
            if not self._active.is_set() or self._closed:raise ValueError('Supervisor unavailable')
            self._timers={item for item in self._timers if item.is_alive()}
            self._timers.add(timer)
        try:timer.start()
        except Exception:
            with self._lock:self._timers.discard(timer)
            raise
        with self._lock:
            if self._closed or not self._active.is_set():
                timer.cancel();self._timers.discard(timer);raise ValueError('Supervisor unavailable')
        # Timer.cancel uses Event.set and never waits for a callback or thread.
        return timer

    def start(self):
        with self._lock:
            if os.getpid()!=self._pid or self._closed:raise PermissionError('Supervisor unavailable')
            if self._thread is not None:
                if self._thread.is_alive():return
                raise PermissionError('Supervisor unavailable')
            if self._starting:raise PermissionError('Supervisor unavailable')
            self._starting=True;self._active.set()
        try:
            factory=self._worker._composition._adapter._candidate
            factory.check_ready()
        except Exception:
            with self._lock:self._starting=False;self._active.clear()
            raise
        with self._lock:
            if self._closed:
                self._starting=False;self._active.clear();raise PermissionError('Supervisor unavailable')
            self._starting=False
            thread=Thread(target=self._consume,name='nexus-family-consumer',daemon=True)
            self._thread=thread
        try:thread.start()
        except Exception:
            with self._lock:self._active.clear();self._thread=None
            raise
        with self._lock:
            if self._closed:
                self._active.clear();raise PermissionError('Supervisor unavailable')
            self._ready.set()

    def _prepare_briefings(self):
        if (self._briefing is None or os.getpid()!=self._pid or self._closed
                or not self._active.is_set() or not self._ready.is_set()):return
        now=monotonic()
        if now<self._next_briefing:return
        self._next_briefing=now+30
        try:
            self._briefing.tick()
            if self._briefing_delivery is not None:self._briefing_delivery.drain_once()
        except Exception:
            # No patient answers, identities, timestamps or exception text in logs.
            logging.getLogger('nexus.meta.family').warning('NEXUS_BRIEFING result=unavailable')

    def _consume(self):
        while self._active.is_set():
            self._prepare_briefings()
            try:task=self._queue.take_wait(0.5)
            except QueueUnavailable:
                break
            if task is None:continue
            if not self._active.is_set():break
            try:task()
            except Exception:
                logging.getLogger('nexus.meta.family').warning('NEXUS_FAMILY_JOB result=reconciliation_required')

    def stop(self, timeout=1.0):
        if type(timeout) not in (int,float) or not 0<=timeout<=2:raise ValueError('Bounded shutdown required')
        with self._lock:
            if os.getpid()!=self._pid:raise PermissionError('Supervisor unavailable')
            if self._closed:return self._thread is None or not self._thread.is_alive()
            self._closed=True;self._ready.clear();self._active.clear();timers=list(self._timers);self._timers.clear();thread=self._thread
        for timer in timers:timer.cancel()
        try:self._queue.shutdown()
        except Exception:logging.getLogger('nexus.meta.family').warning('NEXUS_FAMILY_SHUTDOWN result=reconciliation_required')
        try:self._handoff.cancel()
        except Exception:logging.getLogger('nexus.meta.family').warning('NEXUS_FAMILY_SHUTDOWN result=reconciliation_required')
        if thread is not None and thread.is_alive():thread.join(timeout)
        # Python cannot interrupt an in-flight HTTP request. False is a bounded,
        # explicit shutdown result, not proof that an external effect stopped.
        return thread is None or not thread.is_alive()

    def __call__(self, environ, start_response):
        if os.getpid()!=self._pid or not self._ready.is_set():
            return _answer(start_response,'503 Service Unavailable',b'supervisor_unavailable')
        return self._app(environ,start_response)


def create_supervised_host(*, google_runtime, worker, clock, capacity, enabled=False):
    return SupervisedHost(google_runtime=google_runtime,worker=worker,clock=clock,capacity=capacity,enabled=enabled)


def create_operator_supervised_host(*, google_runtime, provider, authority, snapshot_reader,
        policies, vault, transport_factory, clock, capacity, enabled=False, cancel_enabled=False, reschedule_enabled=False,
        briefing_enabled=False, briefing_doctor_digest=None, briefing_delivery_enabled=False,
        briefing_recipient_resolver=None, briefing_transport=None, briefing_digest_key=None, preference_enabled=False, doctor_menu_enabled=False, doctor_menu_binding=None, history_enabled=False, history_report_enabled=False):
    """Compose the existing WRITE journal and consumer from protected inputs."""
    from .family_operator_write_factory import build_operator_write_pilot
    if enabled is not True:raise ValueError('Explicit operator-supervised host required')
    _,worker=build_operator_write_pilot(provider=provider,authority=authority,
        snapshot_reader=snapshot_reader,policies=policies,vault=vault,
        transport_factory=transport_factory,clock=clock,enabled=True)
    if type(history_report_enabled) is not bool or (history_report_enabled and not history_enabled):raise ValueError('Reports require explicit scoped history host')
    if type(history_enabled) is not bool or (history_enabled and not doctor_menu_enabled):raise ValueError('History requires explicit doctor menu')
    if type(doctor_menu_enabled) is not bool:raise ValueError("Explicit doctor menu gate required")
    if type(preference_enabled) is not bool:raise ValueError("Explicit preference gate required")
    worker._composition._preference_enabled=preference_enabled
    if type(cancel_enabled) is not bool or type(reschedule_enabled) is not bool:raise ValueError('Explicit change gates required')
    if type(briefing_enabled) is not bool or type(briefing_delivery_enabled) is not bool:
        raise ValueError('Explicit briefing gate required')
    if briefing_delivery_enabled and not briefing_enabled:raise ValueError('Briefing preparation required')
    if cancel_enabled is True or reschedule_enabled is True or briefing_enabled is True or doctor_menu_enabled is True:
        from .family_cancel_integration_pg import FamilyCancelIntegrationPG, stage_initial_booking
        adapter=worker._composition._adapter
        worker._composition._cancel=FamilyCancelIntegrationPG(provider=provider,
            factory=adapter._candidate,enabled=True,reschedule_enabled=reschedule_enabled,cancel_enabled=cancel_enabled)
        worker._composition._cancel._refresh=lambda clinic,active: worker.refresh_before_offer(
            clinic_id=clinic,still_active=active)
        adapter._stage_initial_booking=stage_initial_booking
    elif cancel_enabled is not False:
        raise ValueError('Explicit cancellation gate required')
    host=create_supervised_host(google_runtime=google_runtime,worker=worker,
                                  clock=clock,capacity=capacity,enabled=True)
    if doctor_menu_enabled:
        from .family_doctor_menu_pg import FamilyDoctorMenuPG,DoctorMenuBinding
        if (type(doctor_menu_binding) is not DoctorMenuBinding
                or doctor_menu_binding.clinic!=authority._binding[1]):
            raise ValueError('Explicit clinician assignment for host clinic required')
        worker._composition._doctor_menu=FamilyDoctorMenuPG(binding=doctor_menu_binding,
            agenda=worker._composition._cancel,enabled=True,
            still_active=lambda:os.getpid()==host._pid and host._active.is_set()
                and host._ready.is_set() and not host._closed)
    if history_enabled:
        from .scoped_history_pg import ScopedHistoryPG
        menu=worker._composition._doctor_menu
        menu._history=ScopedHistoryPG(binding=doctor_menu_binding,still_active=menu.active,enabled=True)
    if history_report_enabled:
        from .patient_history_ingest_pg import PatientHistoryIngestPG
        worker._composition._history_reports=PatientHistoryIngestPG(provider=provider,
            clinic=doctor_menu_binding.clinic,professional=doctor_menu_binding.professional,
            still_active=menu.active,enabled=True)
    if briefing_enabled:
        from .family_briefing_pg import FamilyBriefingPG,invalidate_in_transaction
        host._briefing=FamilyBriefingPG(provider=provider,clinic=authority._binding[1],
            doctor_digest=briefing_doctor_digest,enabled=True,
            still_active=lambda:os.getpid()==host._pid and host._active.is_set()
                and host._ready.is_set() and not host._closed)
        worker._composition._cancel._briefing_invalidate=invalidate_in_transaction
        if briefing_delivery_enabled:
            from .family_doctor_briefing_delivery import DoctorBriefingDelivery
            host._briefing_delivery=DoctorBriefingDelivery(preparer=host._briefing,
                resolve_recipient=briefing_recipient_resolver,transport=briefing_transport,
                digest_key=briefing_digest_key,enabled=True)
    return host
