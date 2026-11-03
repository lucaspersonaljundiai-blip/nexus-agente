"""Explicit bounded in-process reservation queue; no threads or import-time work.

The host reserves before ingest, publishes after its commit and releases a task
only after WSGI response iteration. Running tasks keep their capacity lease until
cleanup completes. Process death loses the queue: signed replay must reacquire
only a still-staged journal entry. No phone number is queued.
"""
from threading import Lock, Condition
from collections import deque

class QueueUnavailable(PermissionError):pass

class ReservedQueue:
    def __init__(self, *, capacity, enabled=False, admission=None, single_flight=False):
        if (enabled is not True or type(capacity) is not int or not 1<=capacity<=128
                or type(single_flight) is not bool):
            raise ValueError('Explicit bounded queue required')
        self._admission=admission
        self._capacity=1 if single_flight else capacity
        self._lock=Lock();self._reserved=set();self._ready=deque();self._published={};self._running={};self._closed=False
        self._changed=Condition(self._lock)
    def reserve(self):
        with self._lock:
            if self._closed or len(self._reserved)+len(self._published)+len(self._ready)+len(self._running)>=self._capacity:
                raise QueueUnavailable('Queue unavailable; reconcile privately')
            ticket=object();self._reserved.add(ticket);return ticket
    def cancel(self,ticket):
        with self._lock:
            self._reserved.discard(ticket)
    def publish(self,ticket,task,cleanup):
        if not callable(task) or not callable(cleanup):raise QueueUnavailable('Queue unavailable')
        if self._admission is not None:
            generation=self._admission.current_generation()
            original=task
            def task():
                with self._admission.operation(kind='worker',expected_generation=generation):
                    return original()
        with self._lock:
            if self._closed or ticket not in self._reserved:raise QueueUnavailable('Queue unavailable')
            self._reserved.remove(ticket);self._published[ticket]=(task,cleanup)
    def release(self,ticket):
        with self._lock:
            item=self._published.pop(ticket,None)
            if item is None:raise QueueUnavailable('Queue unavailable; reconcile privately')
            if not self._closed:self._ready.append(item);self._changed.notify();return
        item[1]();raise QueueUnavailable('Queue unavailable; reconcile privately')
    def abandon(self,ticket):
        with self._lock:
            self._reserved.discard(ticket);item=self._published.pop(ticket,None)
        if item is not None:item[1]()
    def _take_locked(self):
        task,cleanup=self._ready.popleft()
        lease=object();entry={'started':False,'cleanup':cleanup}
        self._running[lease]=entry
        def run():
            with self._lock:
                if self._closed or self._running.get(lease) is not entry or entry['started']:
                    raise QueueUnavailable('Queue unavailable; reconcile privately')
                entry['started']=True
            try:
                return task()
            finally:
                try:cleanup()
                finally:
                    with self._lock:
                        self._running.pop(lease,None);self._changed.notify_all()
        return run
    def take(self):
        with self._lock:
            if self._closed or not self._ready:raise QueueUnavailable('Queue unavailable')
            return self._take_locked()
    def take_wait(self,timeout):
        if type(timeout) not in (int,float) or not 0<timeout<=1:raise ValueError('Bounded wait required')
        with self._changed:
            if not self._ready and not self._closed:self._changed.wait(timeout)
            if self._closed:raise QueueUnavailable('Queue unavailable')
            if not self._ready:return None
            return self._take_locked()
    def shutdown(self):
        with self._lock:
            self._closed=True;cleanups=[cleanup for _,cleanup in list(self._published.values())+list(self._ready)]
            self._reserved.clear();self._published.clear();self._ready.clear()
            # Dequeued but not started tasks cannot run after shutdown. Active
            # HTTP cannot be interrupted; its wrapper releases in finally.
            for lease,entry in list(self._running.items()):
                if not entry['started']:
                    cleanups.append(entry['cleanup']);del self._running[lease]
            self._changed.notify_all()
        error=None
        for cleanup in cleanups:
            try:cleanup()
            except BaseException as exc:
                if error is None:error=exc
        if error is not None:raise error
