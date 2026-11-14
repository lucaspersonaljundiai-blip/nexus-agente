"""Five-minute compatibility preview; no grants, migration, refresh or START.

A five-minute window exists in family_pilot_window. This does not assert that
private two-hour custody or the integrated supervisor supports it.
"""
from datetime import datetime,timedelta

def preview(*,opens_at,configuration_until,session_until,policy_until,scope_until):
    values=(opens_at,configuration_until,session_until,policy_until,scope_until)
    if any(type(v) is not datetime or v.tzinfo is None or v.utcoffset() is None for v in values):raise ValueError()
    closes=opens_at+timedelta(minutes=5);authority=closes+timedelta(seconds=90)
    limits=dict(configuration=configuration_until,session=session_until,write_policy=policy_until,operator_scope=scope_until)
    return dict(duration_seconds=300,opens_at=opens_at,closes_at=closes,
        required_authority_until=authority,coverage_sufficient=all(t>=authority for t in limits.values()),
        incompatible_components=('private_approval_twohour_constraint','finite_refresh_approval','fenced_maintenance_window_check','supervisor_two_hour_deadline','window_transition_7200'),
        integrated_supported=False,scheduled=False,pilot_started=False)
