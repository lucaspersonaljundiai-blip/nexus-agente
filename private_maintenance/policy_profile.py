"""Explicit DB-approved private profile. None always preserves historical pins.

This object NEVER extends policies. Every READ/WRITE/scope row must already
have exactly authority_until; execution ends at execution_until (run close).
"""
from dataclasses import dataclass
from datetime import timedelta
from finite_refresh import aware
import provision_read_policy as historical

@dataclass(frozen=True,repr=False)
class PrivatePolicyProfile:
    approval_reference: str
    code_hash: str
    valid_from: object
    execution_until: object
    authority_until: object
    source_ref: str
    config_revision: int
    config_digest: str
    duration_seconds: int = 7200
    def validate(self):
        if (type(self.approval_reference) is not str or not self.approval_reference
                or type(self.source_ref) is not str or not self.source_ref
                or type(self.config_revision) is not int or self.config_revision<1
                or any(type(v) is not str or len(v)!=64 or any(c not in '0123456789abcdef' for c in v)
                       for v in (self.code_hash,self.config_digest))
                or type(self.duration_seconds) is not int or self.duration_seconds not in (300,600,7200)
                or not aware(self.execution_until)+timedelta(seconds=60)<aware(self.authority_until)<=self.execution_until+timedelta(seconds=120)
                or not self.execution_until-timedelta(seconds=self.duration_seconds,minutes=15)<=aware(self.valid_from)<self.execution_until):
            raise PermissionError('Exact finite approved policy profile required')
    def check_time(self,now):
        self.validate()
        if not self.valid_from<=aware(now)<self.execution_until:
            raise PermissionError('Approved private execution window closed')

def expected_expiry(profile):
    if profile is None:return historical.EXPIRES
    if type(profile) is not PrivatePolicyProfile:raise PermissionError('Unknown private profile')
    profile.validate();return profile.authority_until

def check_time(now,profile):
    if profile is None:return historical.check_time(now)
    if type(profile) is not PrivatePolicyProfile:raise PermissionError('Unknown private profile')
    profile.check_time(now)

def profile_pin(profile,legacy):
    if profile is None:return legacy
    if type(profile) is not PrivatePolicyProfile:raise PermissionError('Unknown private profile')
    profile.validate();return profile.source_ref,profile.config_revision,profile.config_digest
