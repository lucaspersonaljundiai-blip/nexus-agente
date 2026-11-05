"""Adversarial real-PG acceptance; both databases are disposable.
A concurrent same-clinic row is inserted after the journey precheck into a second,
independent database. No SQL is sent to the persistent nexus_pilot_local database.
"""
import contextlib
import io
import json
from pathlib import Path
import uuid
from unittest.mock import patch
import psycopg
from ephemeral_local import ephemeral_database, maintenance
import validate_signed_local as journey


def main():
    cfg = json.loads(Path('/home/lucas/.config/nexus/pilot.json').read_text())
    private_dsn = cfg['NEXUS_GOOGLE_ENROLLMENT_POSTGRES_DSN']
    token = 'unrelated-' + uuid.uuid4().hex
    inserted = False
    executed = []
    output = io.StringIO()
    with ephemeral_database(private_dsn) as (other_dsn, other_database):
        with ephemeral_database(private_dsn) as (dsn, database):
            assert database != other_database
            def intercept(sql, target='postgres'):
                nonlocal inserted
                executed.append((sql, target))
                if sql.startswith('INSERT INTO nexus_family_pilot_contacts'):
                    # This executes only AFTER all nine empty-fixture checks.
                    assert not inserted
                    assert sum(q.startswith('SELECT count(*)') for q, _ in executed) == len(journey.TABLES)
                    with psycopg.connect(other_dsn) as c:
                        c.execute("INSERT INTO nexus_family_pilot_bookings(clinic_id,slot_id,contact_digest,role,motive,visit_kind,exams) VALUES ('nexus-piloto',%s,%s,'PAI','synthetic independent writer','first','no')", (token, token))
                    inserted = True
                return maintenance(sql, target)
            with patch.object(journey, 'maintenance', side_effect=intercept), contextlib.redirect_stdout(output):
                journey.run_journey(dsn, database)
            assert inserted
            assert all(target == database for _, target in executed)
            result = json.loads(output.getvalue())
            assert all(result['checks'].values())
        # Cleanup of the tested journey has completed; the independent row survives.
        with psycopg.connect(other_dsn) as c:
            assert c.execute("SELECT slot_id,contact_digest,motive FROM nexus_family_pilot_bookings WHERE clinic_id='nexus-piloto'").fetchall() == [(token, token, 'synthetic independent writer')]
        assert maintenance("SELECT count(*) FROM pg_database WHERE datname='" + database + "';") == '0'
    assert maintenance("SELECT count(*) FROM pg_database WHERE datname IN ('" + database + "','" + other_database + "');") == '0'
    print(json.dumps({'checks': {'same_clinic_row_inserted_after_precheck': inserted,
                                'independent_row_survives_journey_cleanup': True,
                                'both_exclusive_databases_removed': True,
                                'persistent_pilot_database_written': False},
                      'journey': result}, sort_keys=True))


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print(json.dumps({'pass': False, 'error_type': type(exc).__name__}))
        raise SystemExit(1) from None
