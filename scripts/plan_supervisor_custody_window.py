"""Pure preview of the existing fixed two-hour private custody contract.

No approvals, run scheduling, database, secrets, provider calls or START.
"""
from datetime import datetime,timedelta

def preview(*,opens_at,configuration_until,session_until,policy_until,scope_until):
    values=(opens_at,configuration_until,session_until,policy_until,scope_until)
    if any(type(t) is not datetime or t.tzinfo is None or t.utcoffset() is None for t in values):raise ValueError('Aware instants required')
    closes_at=opens_at+timedelta(hours=2)
    # private_approvals requires authority strictly > closes+60s, <= closes+120s.
    authority_until=closes_at+timedelta(seconds=90)
    limits=dict(configuration=configuration_until,session=session_until,write_policy=policy_until,operator_scope=scope_until)
    missing=tuple(k for k,v in limits.items() if v<authority_until)
    return dict(status='FIXED_TWOHOUR_COVERAGE_AVAILABLE' if not missing else 'FIXED_TWOHOUR_COVERAGE_INSUFFICIENT',
        opens_at=opens_at,closes_at=closes_at,required_authority_until=authority_until,
        insufficient=missing,scheduled=False,approved=False,pilot_started=False)
