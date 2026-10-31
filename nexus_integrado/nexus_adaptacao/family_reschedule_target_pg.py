"""First reschedule target from existing approved slots/read evidence/occupancy.
No new queue, reader, connection or network. Caller owns common lock and policy.
"""
from datetime import timedelta,datetime
from .pilot_occupancy_evidence_v3 import OccupancyV3
from .pilot_occupancy_projection_v3 import read_occupancy_v3_in_transaction,candidate_conflicts
from .rules import OfferRequest,evaluate_slot
from .pilot_cancel_finalize_v3 import _target_check


def decode_target(data):
    if type(data) is not dict:raise ValueError('Invalid reschedule target')
    value=dict(data)
    value['start']=datetime.fromisoformat(value['start']);value['end']=datetime.fromisoformat(value['end'])
    target=OccupancyV3(**value)
    if target.data()!=data:raise ValueError('Noncanonical target')
    return target


def choose_target(scope,cur,ref,*,expected=None,pending_operation=None,after=None,evidence_id=None):
    """Re-evaluate existing rule engine and latest retained Google evidence.

    Source hold is never removed. Only the exact verified pending destination
    may be excluded when rechecking this SAME operation before PATCH.
    """
    scope.begin(cur)
    c,sha,evidence,started,snap,now=scope._load(cur,for_offer=True)
    if after is not None and not after<started<=now:
        raise PermissionError('Read must start after confirmed selection')
    if evidence_id is not None and evidence!=evidence_id:
        raise PermissionError('Refreshed evidence not retained')
    if (c.clinic_id,c.calendar_id,c.practitioner.professional_id,c.unit_id,c.service.service_id,
        c.revision,c.service.buffer_before_minutes*60,c.service.buffer_after_minutes*60)!=(
        ref.clinic_id,ref.calendar_id,ref.professional_id,ref.unit_id,ref.service_id,
        ref.buffer_policy_revision,ref.buffer_before_seconds,ref.buffer_after_seconds):
        raise PermissionError('Reschedule configuration changed')
    holds=read_occupancy_v3_in_transaction(cur,clinic_id=ref.clinic_id,professional_id=ref.professional_id,enabled=True)
    if pending_operation:
        own=[h for h in holds if h.lane=='change-destination' and h.evidence_id==pending_operation and h.occupancy==expected]
        if len(own)!=1:raise PermissionError('Pending destination mismatch')
        holds=tuple(h for h in holds if h is not own[0])
    req=OfferRequest(c.service.service_id,scope.digest,True,
        allowed_professional_ids=frozenset([ref.professional_id]),allowed_unit_ids=frozenset([ref.unit_id]))
    for slot in sorted(c.slots,key=lambda s:(s.start,s.slot_id)):
        target=OccupancyV3(ref.clinic_id,ref.professional_id,ref.calendar_id,ref.unit_id,ref.service_id,
            ref.booking_id,ref.buffer_policy_revision,slot.start,slot.start+timedelta(minutes=c.service.duration_minutes),
            ref.buffer_before_seconds,ref.buffer_after_seconds)
        if expected is not None and target!=expected:continue
        try:_target_check(ref,target)
        except ValueError:continue
        template=scope._template(c,slot,evidence)
        if (scope.owner.check(cur,template) is True and not candidate_conflicts(target,holds)
                and evaluate_slot(req,c.service,c.practitioner,slot,snap.blockers,now=now).permitted):
            return target
    raise PermissionError('No currently available reschedule target')
