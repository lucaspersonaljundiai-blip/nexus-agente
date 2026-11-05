"""Real-PG adversarial acceptance; every database is exclusive and disposable.
Insert an unrelated same-clinic row after precheck. Verify preservation after
success, intermediate failure and another execution. No persistent pilot SQL.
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


class SyntheticInterruption(Exception):
    pass


def main():
    cfg = json.loads(Path('/home/lucas/.config/nexus/pilot.json').read_text())
    private_dsn = cfg['NEXUS_GOOGLE_ENROLLMENT_POSTGRES_DSN']
    token = 'unrelated-' + uuid.uuid4().hex
    expected = []
    cases = {}
    removed = []
    with ephemeral_database(private_dsn) as (other_dsn, other_database):
        for case in ('normal', 'intermediate_failure', 'repeat'):
            inserted = False
            executed = []
            output = io.StringIO()
            own_token = token + '-' + case
            try:
                with ephemeral_database(private_dsn) as (dsn, database):
                    assert database != other_database
                    def intercept(sql, target='postgres'):
                        nonlocal inserted
                        executed.append((sql, target))
                        seed = sql.startswith('INSERT INTO nexus_family_pilot_contacts')
                        if seed:
                            assert not inserted
                            assert sum(q.startswith('SELECT count(*)') for q, _ in executed) == len(journey.TABLES)
                            with psycopg.connect(other_dsn) as c:
                                c.execute("INSERT INTO nexus_family_pilot_bookings(clinic_id,slot_id,contact_digest,role,motive,visit_kind,exams) VALUES ('nexus-piloto',%s,%s,'PAI','synthetic independent writer','first','no')", (own_token, own_token))
                            expected.append((own_token, own_token, 'synthetic independent writer'))
                            inserted = True
                        result = maintenance(sql, target)
                        if seed and case == 'intermediate_failure':
                            raise SyntheticInterruption()
                        return result
                    with patch.object(journey, 'maintenance', side_effect=intercept), contextlib.redirect_stdout(output):
                        journey.run_journey(dsn, database)
                    assert case != 'intermediate_failure'
                    assert all(json.loads(output.getvalue())['checks'].values())
            except SyntheticInterruption:
                assert case == 'intermediate_failure'
            assert inserted and all(target == database for _, target in executed)
            with psycopg.connect(other_dsn) as c:
                assert sorted(c.execute("SELECT slot_id,contact_digest,motive FROM nexus_family_pilot_bookings WHERE clinic_id='nexus-piloto'").fetchall()) == sorted(expected)
            assert maintenance("SELECT count(*) FROM pg_database WHERE datname='" + database + "';") == '0'
            removed.append(database)
            cases[case] = {'independent_row_inserted_after_precheck': True,
                           'all_independent_rows_preserved': True,
                           'execution_database_removed': True}
    removed.append(other_database)
    assert len(set(removed)) == 4
    assert all(maintenance("SELECT count(*) FROM pg_database WHERE datname='" + db + "';") == '0' for db in removed)
    print(json.dumps({'checks': cases, 'exclusive_databases_removed': 4,
                      'persistent_pilot_database_written': False}, sort_keys=True))


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print(json.dumps({'pass': False, 'error_type': type(exc).__name__}))
        raise SystemExit(1) from None
