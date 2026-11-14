"""Build the review-only delta for the observed mixed test schema.

Never connects to a DB. Existing booking/operation constraints are preserved.
The reviewed source bodies are combined; the result still ends in ROLLBACK.
"""
import argparse
import hashlib
from pathlib import Path
import re

CANCEL_BLOB='bc3e62c20d39f67f72dc222ed50f81c701f9afb0'
MOVE_BLOB='47aa15fbc46f11af4537635167ee0233f2dce97c'


def read_verified(path, expected):
    data=path.read_bytes()
    if hashlib.sha1(b'blob '+str(len(data)).encode()+b'\0'+data).hexdigest()!=expected:
        raise ValueError('Reviewed source blob mismatch')
    return data.decode()


def build(root):
    source=root/'nexus_integrado/sql'
    cancel=read_verified(source/'family_cancel_integration_v3.sql',CANCEL_BLOB)
    move=read_verified(source/'family_reschedule_integration_v3.sql',MOVE_BLOB)
    marker='ALTER TABLE morpheus_changes_v1.bookings'
    if cancel.count(marker)!=1 or move.count('BEGIN;')!=1:
        raise ValueError('Unexpected migration layout')
    prefix=cancel.split(marker)[0]
    body=move.split('BEGIN;',1)[1]
    body,count=re.subn(r'ROLLBACK;\s*$','',body)
    if count!=1:raise ValueError('Expected terminal review rollback')
    result=('''-- REVIEW ONLY: observed mixed TEST schema, never runtime bootstrap.
-- Preserves the already-updated bookings/operations occupancy constraints.
-- Adds two DEFAULT FALSE policy columns; does not activate any policy.
-- Creates protected confirmations and updates only the CREATE-origin constraint.
-- No grants, data backfill, consent changes, provider calls or supervisor START.
-- Requires exact current-schema comparison, an exclusive migration window,
-- transactional validation and separate explicit owner authorization to commit.
'''+prefix+'\n'+body+'\nROLLBACK;\n')
    for old,new in (
        ('CREATE TABLE nexus_family_cancel_confirmations','CREATE TABLE public.nexus_family_cancel_confirmations'),
        ('REFERENCES nexus_family_pilot_events','REFERENCES public.nexus_family_pilot_events'),
        ('CREATE FUNCTION nexus_family_cancel_immutable_v3()','CREATE FUNCTION public.nexus_family_cancel_immutable_v3()'),
        ('ON nexus_family_cancel_confirmations','ON public.nexus_family_cancel_confirmations'),
        ('EXECUTE FUNCTION nexus_family_cancel_immutable_v3()','EXECUTE FUNCTION public.nexus_family_cancel_immutable_v3()'),
        ('ALTER TABLE trinity_test_booking_claim','ALTER TABLE public.trinity_test_booking_claim'),
    ):
        if old not in result:raise ValueError('Expected source element absent')
        result=result.replace(old,new)
    if 'ALTER TABLE morpheus_changes_v1.' in result:
        raise ValueError('Delta must preserve existing change constraints')
    return result


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source-root',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(build(args.source_root))
