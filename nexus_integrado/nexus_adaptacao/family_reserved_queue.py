"""Explicit bounded in-process reservation queue; no threads or import-time work.

The host reserves before ingest, publishes after its commit and releases a task
only after WSGI response iteration. Process death loses the queue: signed replay
must reacquire only a still-staged journal entry. No phone number is queued.
"""
from threading import Lock, Condition
from collections import deque

class QueueUnavailable(PermissionError):pass

class ReservedQueue:
    def __init__(self, *, capacity, enabled=False, admission=None):
        if enabled is not True or type(capacity) is not int or not 1<=capacity<=128:
            raise ValueError('Explicit bounded queue required')
        self._admission=admission
        self._capacity=capacity;self._lock=Lock();self._reserved=set();self._ready=deque();self._published={};self._closed=False
        self._changed=Condition(self._lock)
    def reserve(self):
        with self._lock:
            if self._closed or len(self._reserved)+len(self._published)+len(self._ready)>=self._capacity:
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
                try:
                    with self._admission.operation(kind='worker',expected_generation=generation):
                        return original()
                except BaseException:
                    cleanup()
                    raise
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
    def take(self):
        with self._lock:
            if self._closed or not self._ready:raise QueueUnavailable('Queue unavailable')
            task,_=self._ready.popleft();return task
    def take_wait(self,timeout):
        if type(timeout) not in (int,float) or not 0<timeout<=1:raise ValueError('Bounded wait required')
        with self._changed:
            if not self._ready and not self._closed:self._changed.wait(timeout)
            if self._closed:raise QueueUnavailable('Queue unavailable')
            if not self._ready:return None
            task,_=self._ready.popleft();return task
    def shutdown(self):
        with self._lock:
            self._closed=True;items=list(self._published.values())+list(self._ready)
            self._reserved.clear();self._published.clear();self._ready.clear()
            self._changed.notify_all()
        for _,cleanup in items:cleanup()

