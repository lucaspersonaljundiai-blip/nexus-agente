"""Trusted host callable, default execution off; no env discovery or CLI secrets.

The private owner runner supplies existing concrete PrivateRuntimeWiring and
existing provider/operator credentials to the bridge. Never runs inside the
public WEB worker or accepts request JSON for authorization. No authority/DDL
provisioning is hidden in this entrypoint.
"""
from authenticated_bridge import AuthenticatedBridge
from concrete_custody import ConcreteCustody,implementation_digest
from transactional_adapter import QuarantineAdapter

def close_authorized_attempt(*,wiring,bridge,reconciliation_id,expected_owner,expected_implementation_sha256,execute=False):
    if execute is not True:raise PermissionError('Execution explicitly disabled')
    if type(bridge) is not AuthenticatedBridge:raise PermissionError('Concrete authenticated bridge required')
    if implementation_digest()!=expected_implementation_sha256:raise PermissionError('Candidate changed')
    custody=ConcreteCustody(wiring=wiring,render_reader=bridge,implementation_sha256=expected_implementation_sha256,expected_owner=expected_owner)
    return QuarantineAdapter(custody).close_once(reconciliation_id)
