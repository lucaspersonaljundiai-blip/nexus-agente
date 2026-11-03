"""Closed diagnostic vocabulary; never serialize exceptions or provider bodies."""
import math
import time
CATEGORIES=frozenset(('COMMIT_UNCERTAIN_DO_NOT_RETRY_PRIVATE_RECONCILIATION','PROVIDER_OUTCOME_UNCERTAIN_LOCK_RETAINED_DO_NOT_RETRY','NO_EXCHANGE_LOCK_RETAINED_PRIVATE_RECONCILIATION','MARKER_COMMIT_UNCERTAIN_NO_EXCHANGE_DO_NOT_RETRY','PRECHECK_FAILED_NO_EXCHANGE_NO_COMMIT_ATTEMPTED'))
REASONS=frozenset(('maintenance_deadline_exceeded',))
def safe_fields(value):
    if type(value) is not dict:return {}
    out={}
    for key,allowed in (('category',CATEGORIES),('reason',REASONS)):
        v=value.get(key)
        if type(v) is str and v in allowed:out[key]=v
    v=value.get('cycle_elapsed_ms')
    if type(v) is int and 0<=v<=86400000:out['cycle_elapsed_ms']=v
    return out
def elapsed(start):
    try:
        delta=time.monotonic()-start
        if math.isfinite(delta) and 0<=delta<=86400:return {'cycle_elapsed_ms':int(delta*1000)}
    except Exception:pass
    return {}
def reason(exc):
    from nexus_adaptacao.pilot_refresh_fence_pg import MaintenanceDeadlineExceeded
    return 'maintenance_deadline_exceeded' if type(exc) is MaintenanceDeadlineExceeded else ''
