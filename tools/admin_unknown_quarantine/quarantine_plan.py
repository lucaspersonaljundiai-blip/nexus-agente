"""LOCAL REVIEW ONLY: pure planner, no connection/provider/CLI or authority issuance.

Observation is an input contract, NOT proof of administrative authorization.
A future separately reviewed executor must obtain these observations itself,
verify authenticated owner/executor exclusion, acquire canonical locks, recheck
all bindings/ACL/config/journals in the SAME transaction, execute the returned
statement exactly once, and require commit ACK plus independent readback.
No executor is supplied. SQL alone is not a safe operational entrypoint.
"""
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
import hashlib
import json
import re

CODE='62b86a8ca43f1e6c5c3915527852718b5ce2ecc3'
HISTORICAL='INDETERMINATE_NOT_REPLAYED'
BLOCKED='CLOSED_QUARANTINED_NOT_OPERATIONAL'


def require(v):
    if not v:raise ValueError('Quarantine contract rejected')

def nonce(v):return type(v) is str and re.fullmatch('[0-9a-f]{64}',v) is not None

def aware(v):return type(v) is datetime and v.tzinfo is not None and v.utcoffset() is not None

def digest(v):
    return hashlib.sha256(json.dumps(v,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()

@dataclass(frozen=True,repr=False)
class Fence:
    group: bytes
    clinic: str
    run: str
    generation: int
    owner: str
    custodian: str
    maintenance_until: datetime
    authority_until: datetime
    state: str='UNKNOWN'
    readiness: object=None
    lock_anchor: bool=True

@dataclass(frozen=True,repr=False)
class Observation:
    fence: Fence
    observed_at: datetime
    execution_claim: str
    read_binding: bytes
    write_binding: bytes
    policy_binding: bytes
    policy_revision: int
    create_enabled: bool
    read_expires: datetime
    write_expires: datetime
    # Fixed assertions attest only what a trusted future reader must establish.
    assertions: frozenset
    read_result: str
    evidence: tuple  # (kind, SHA256); hashes only, no raw credential material

ASSERTIONS=frozenset({'executors_excluded','private_owner_custody','no_inflight',
    'no_read_lock','no_write_lock','no_pending_journals','policy_config_scope_bound',
    'read_aead_binding_scopes_valid','write_aead_binding_scopes_client_valid',
    'claim_consumed_unchanged','history_preserved','external_archive_readback_verified'})
EVIDENCE=frozenset({'exclusion','fence_claim_policy_preimage','read_metadata',
    'write_metadata','read_real_result','journal_occupancy','external_archive','approval'})

@dataclass(frozen=True,repr=False)
class Plan:
    sql: str
    params: dict
    fence_after: Fence
    historical_outcome: str=HISTORICAL
    operational: bool=False
    executable_without_verified_adapter: bool=False


def plan(o,*,reconciliation_id,now,allow_expired_access=False):
    require(type(allow_expired_access) is bool)
    require(type(o) is Observation and type(o.fence) is Fence)
    f=o.fence
    require(aware(now) and aware(o.observed_at) and o.observed_at<=now<o.observed_at+timedelta(seconds=30))
    require(nonce(reconciliation_id) and all(nonce(v) for v in (f.owner,f.custodian,o.execution_claim)))
    require(reconciliation_id not in (f.owner,f.custodian,o.execution_claim))
    require(f.state=='UNKNOWN' and f.readiness is None and f.lock_anchor is True)
    require(type(f.generation) is int and f.generation>0 and aware(f.maintenance_until) and aware(f.authority_until))
    require(f.maintenance_until<=now) # no still-live attempt may be closed
    require(all(type(v) is str and 1<=len(v)<=256 for v in (f.clinic,f.run)))
    require(all(type(v) is bytes and len(v)==32 for v in (f.group,o.read_binding,o.write_binding,o.policy_binding)))
    require(o.read_binding==f.group and type(o.policy_revision) is int and o.policy_revision>0 and o.create_enabled is False)
    require(all(aware(v) for v in (o.read_expires,o.write_expires)))
    if not allow_expired_access:
        require(all(v>now+timedelta(seconds=120) for v in (o.read_expires,o.write_expires)))
    require(type(o.assertions) is frozenset and o.assertions==ASSERTIONS)
    require(o.read_result=='READ_24H_SUCCESS_NOT_AVAILABILITY_NOT_WRITE')
    require(type(o.evidence) is tuple and len(o.evidence)==len(EVIDENCE))
    require(all(type(pair) is tuple and len(pair)==2 and pair[0] in EVIDENCE and nonce(pair[1]) for pair in o.evidence))
    evidence=dict(o.evidence);require(set(evidence)==EVIDENCE)
    after=replace(f,state='CLOSED') # only change; owners/generation/expiry retained
    params=dict(reconciliation_id=reconciliation_id,group_id=f.group,clinic=f.clinic,run=f.run,
      generation=f.generation,owner=f.owner,custodian=f.custodian,maintenance=f.maintenance_until,
      authority=f.authority_until,read_binding=o.read_binding,write_binding=o.write_binding,
      policy_binding=o.policy_binding,policy_revision=o.policy_revision,execution_claim=o.execution_claim,
      evidence_json=json.dumps(evidence,sort_keys=True),observed_at=o.observed_at,
      observation_deadline=o.observed_at+timedelta(seconds=30))
    return Plan(SQL,params,after)

# This statement NEVER restores CREATE or clears a claim/nonce/lease/history.
# A duplicate audit key raises, rolling back the fence UPDATE in same statement.
SQL="""WITH candidate AS (
 SELECT * FROM nexus_pilot_refresh_v1.fences
 WHERE group_id=%(group_id)s AND clinic_id=%(clinic)s AND run_id=%(run)s
 AND generation=%(generation)s AND state='UNKNOWN' AND owner_nonce=%(owner)s
 AND custodian_nonce=%(custodian)s AND maintenance_until=%(maintenance)s
 AND authority_until=%(authority)s AND refresh_ready_until IS NULL AND lock_anchor
 AND read_refresh_authorized AND write_refresh_authorized
 AND clock_timestamp()>=%(observed_at)s AND clock_timestamp()<%(observation_deadline)s
 AND EXISTS(SELECT 1 FROM nexus_admin_recovery_v1.attempts q
   WHERE q.authority_id=%(reconciliation_id)s AND q.purpose='CLOSE_UNKNOWN_ONLY' AND q.phase='close' AND q.group_id=%(group_id)s
   AND q.run_id=%(run)s AND q.generation=%(generation)s)
 AND EXISTS(SELECT 1 FROM nexus_pilot_refresh_v1.private_approvals a WHERE a.group_id=%(group_id)s
   AND a.run_id=%(run)s AND a.custodian_nonce=%(custodian)s
   AND a.execution_claim_nonce=%(execution_claim)s AND a.execution_claimed_at IS NOT NULL)
 AND NOT EXISTS(SELECT 1 FROM public.trinity_test_booking_claim WHERE clinic_id=%(clinic)s
   AND (state IS NULL OR state NOT IN ('applied','conflict','rejected')))
 AND NOT EXISTS(SELECT 1 FROM public.nexus_family_calendar_writes WHERE clinic_id=%(clinic)s
   AND (state IS NULL OR state NOT IN ('applied','conflict','rejected')))
 AND NOT EXISTS(SELECT 1 FROM morpheus_changes_v1.operations WHERE clinic=%(clinic)s
   AND (state IS NULL OR state NOT IN ('applied','conflict','rejected')))
 AND NOT EXISTS(SELECT 1 FROM morpheus_changes_v1.bookings WHERE clinic=%(clinic)s AND pending IS NOT NULL)
 AND NOT EXISTS(SELECT 1 FROM nexus_pilot_refresh_v1.operations WHERE group_id=%(group_id)s)
 AND NOT EXISTS(SELECT 1 FROM nexus_oauth_v1.enrollment_locks WHERE binding_hash=%(read_binding)s)
 AND NOT EXISTS(SELECT 1 FROM nexus_google_write_oauth_v1.credential_locks WHERE binding_hash=%(write_binding)s)
 AND EXISTS(SELECT 1 FROM nexus_google_write_policy_v1.policies WHERE binding_hash=%(policy_binding)s
   AND revision=%(policy_revision)s AND create_authorized=FALSE)
 FOR UPDATE
), closed AS (
 UPDATE nexus_pilot_refresh_v1.fences f SET state='CLOSED' FROM candidate c
 WHERE f.group_id=c.group_id AND f.generation=c.generation AND f.state='UNKNOWN'
 RETURNING f.group_id,f.clinic_id,f.run_id,f.generation,f.owner_nonce,f.custodian_nonce
)
INSERT INTO nexus_admin_recovery_v1.audit
 (authority_id,purpose,phase,group_id,clinic_id,run_id,generation,owner_nonce,custodian_nonce,
  recorded_at,historical_outcome,operational,evidence)
SELECT %(reconciliation_id)s,'CLOSE_UNKNOWN_ONLY','close',group_id,clinic_id,run_id,generation,owner_nonce,custodian_nonce,
 clock_timestamp(),'INDETERMINATE_NOT_REPLAYED',FALSE,%(evidence_json)s::jsonb FROM closed
RETURNING authority_id,historical_outcome,operational
"""


def classify_completion(*,commit_acknowledged,readback_matches):
    require(type(commit_acknowledged) is bool and type(readback_matches) is bool)
    # Even a known successful administrative close is NOT operational success.
    return BLOCKED if commit_acknowledged and readback_matches else 'HELD_UNCERTAIN_NO_RETRY'
