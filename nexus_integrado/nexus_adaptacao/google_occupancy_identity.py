"""Shared proposed occupancy lock identity: pure serialization, not a lock.

Protocol: JSON array ["nexus-occupancy-v2", clinic_id, professional_id], UTF-8,
ensure_ascii=True, separators=(',', ':'). Identity labels are 1..250 printable
ASCII characters excluding space, exactly as CREATE's canonical label contract.
Quotes and backslashes are permitted and escaped by JSON, never concatenated.

The participating transaction's agreed SQL is SHARED_OCCUPANCY_LOCK_SQL with
(occupancy_lock_key(clinic_id, professional_id),) as bound parameters. PostgreSQL
hashtextextended uses seed 0; Python hashes and the tests' SHA-256 fingerprints
are NOT replacement advisory-lock keys.

No SQL, connection, lock, authority or occupancy query is performed here. Neither
CREATE nor Morpheus is wired to this helper yet. A common key alone cannot stop
cross-lane conflicts: every writer must use a common occupancy projection in the
same PostgreSQL authority, read in a separate statement AFTER acquiring the lock
under READ COMMITTED, and retain the lock through hold persistence and COMMIT.
"""
import json


SHARED_OCCUPANCY_LOCK_SQL = 'SELECT pg_advisory_xact_lock(hashtextextended(%s,0))'


def occupancy_lock_key(clinic_id: str, professional_id: str) -> str:
    """Return canonical text only; calendar/unit must not partition capacity."""
    for identity in (clinic_id, professional_id):
        if (type(identity) is not str or not 1 <= len(identity) <= 250
                or any(not 33 <= ord(character) <= 126 for character in identity)):
            raise ValueError('Invalid occupancy identity')
    return json.dumps(['nexus-occupancy-v2', clinic_id, professional_id],
                      ensure_ascii=True, separators=(',', ':'))
