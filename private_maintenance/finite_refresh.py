"""Explicit finite administrative approval; construction is NOT authorization.

No secrets, grants, env loading or I/O. Trusted private integration must bind this
record to independently verified approval, live policy and exact fenced run.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta


def aware(v):
    if type(v) is not datetime or v.tzinfo is None or v.utcoffset() is None:
        raise PermissionError('Aware administrative deadline required')
    return v


@dataclass(frozen=True, repr=False)
class FiniteRefreshApproval:
    reference: str
    group_id: bytes
    run_id: str
    owner_nonce: str
    custodian_nonce: str
    policy_binding_hash: bytes
    read_binding_hash: bytes
    write_binding_hash: bytes
    valid_from: datetime
    until: datetime
    run_closes_at: datetime
    run_opens_at: datetime
    read_authorized: bool
    write_authorized: bool
    early_seconds: int = 180
    duration_seconds: int = 7200

    def check(self,now,*,kind=None,locator=None,policy=None):
        if (any(type(v) is not str or not 1<=len(v)<=256 for v in
                (self.reference,self.run_id,self.owner_nonce,self.custodian_nonce))
                or any(len(v)!=64 or any(c not in '0123456789abcdef' for c in v)
                       for v in (self.owner_nonce,self.custodian_nonce))
                or type(self.group_id) is not bytes or len(self.group_id)!=32
                or self.group_id!=self.read_binding_hash
                or type(self.early_seconds) is not int or self.early_seconds!=180
                or any(type(v) is not bytes or len(v)!=32 for v in
                       (self.policy_binding_hash,self.read_binding_hash,self.write_binding_hash))
                or self.read_authorized is not True or self.write_authorized is not True
                or not aware(self.valid_from)<=aware(now)<aware(self.until)<=aware(self.run_closes_at)
                or type(self.duration_seconds) is not int or self.duration_seconds not in (300,600,7200)
                or aware(self.run_closes_at)-aware(self.run_opens_at)!=timedelta(seconds=self.duration_seconds)
                or self.valid_from<self.run_opens_at-timedelta(minutes=15)
                or self.until-self.valid_from>timedelta(seconds=self.duration_seconds,minutes=15)):
            raise PermissionError('Finite refresh approval unavailable')
        if kind is not None:
            if kind not in ('read','write') or locator!=getattr(self,kind+'_binding_hash'):
                raise PermissionError('Refresh binding mismatch')
        if policy is not None:
            if (policy.binding_hash!=self.policy_binding_hash or policy.refresh_authorized is not True
                    or policy.valid_until<self.until):
                raise PermissionError('Live refresh policy mismatch')

    def allows_due(self,kind,now,expires_at,locator):
        self.check(now,kind=kind,locator=locator)
        if aware(expires_at)>now+timedelta(seconds=self.early_seconds):
            raise PermissionError('Credential is not due for finite refresh')
