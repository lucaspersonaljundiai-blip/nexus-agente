"""Fail-closed laboratory participant policy. No activation or external I/O.

The legacy PAI pin remains mandatory for sending. An independently approved,
strict explicit allowlist can add known patient roles; never the doctor/owner.
"""
import os

PATIENT_ROLES = frozenset(('PAI', 'ESPOSA', 'MAE', 'IRMA'))

def allowed_patient_roles(env=None):
    env = os.environ if env is None else env
    raw = env.get('NEXUS_FAMILY_SEND_ALLOWED_ROLES')
    approved = env.get('NEXUS_FAMILY_MULTI_ROLE_APPROVED')
    if raw is None and approved is None:
        return ('PAI',)
    if approved != '1' or type(raw) is not str:
        raise PermissionError('Pilot multi-role policy not authorized')
    roles = raw.split(',')
    if (not roles or len(roles) != len(set(roles)) or
            not set(roles) <= PATIENT_ROLES or 'PAI' not in roles):
        raise PermissionError('Pilot multi-role policy not authorized')
    return tuple(sorted(roles))

def role_allowed(role, env=None):
    return role in allowed_patient_roles(env)
