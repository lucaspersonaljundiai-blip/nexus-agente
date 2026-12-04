"""Bounded retry for local, rollback-safe PostgreSQL transactions only.

Never decorate a function which can call Meta/Google, consume a remote lease,
or hide an uncertain commit. A PostgreSQL 40P01 explicitly aborts the victim
transaction; transport errors and all other SQLSTATEs are never retried here.
"""
from functools import wraps
from random import random
from time import sleep


def retry_transaction(action, *, on_retry=None):
    for attempt in range(1,4):
        try:
            return action()
        except Exception as error:
            if getattr(error,'sqlstate',None) != '40P01' or attempt==3:
                raise
            if on_retry is not None:
                on_retry(attempt)
            sleep(0.025*(2**(attempt-1)) + random()*0.025)


def rollback_safe(fn):
    @wraps(fn)
    def guarded(*args,**kwargs):
        return retry_transaction(lambda:fn(*args,**kwargs),
                                 on_retry=lambda _:print('V8_DB_DEADLOCK_RETRY_40P01',flush=True))
    return guarded
