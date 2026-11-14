"""Read-only comparison of fixed migration dependencies; never applies SQL."""
import json
from pathlib import Path

import inspect_integrated_pilot_schema as base
from change_schema_catalog import CATALOG_SQL, RELATIONS, fingerprint, logical_catalog

EXPECTED = Path(__file__).resolve().parents[1]/'docs/evidence/change-schema-expected-catalog-20261114.json'
COMMIT = 'c6f62460b74880c54cea356b0260f12434167c21'


def compare_catalog(current, expected):
    if set(current) != set(RELATIONS):
        raise ValueError('Invalid inventory')
    phases = ('before_changes','after_cancel','after_reschedule')
    if set(expected['snapshots']) != set(phases) or expected['source_commit'] != COMMIT:
        raise ValueError('Unexpected source baseline')
    for phase in phases:
        if set(expected['snapshots'][phase]) != set(RELATIONS):
            raise ValueError('Incomplete source baseline')
    comparison = {}
    for name in RELATIONS:
        actual = current[name]
        # Raw default/constraint/function bodies are never emitted.
        source = expected['snapshots']['before_changes'][name]
        actual_constraints={k['name']:k for k in (actual or {}).get('constraints',[])}
        source_constraints={k['name']:k for k in (source or {}).get('constraints',[])}
        comparison[name] = dict(exists=actual is not None,
            matching_phases=[phase for phase in phases if actual == expected['snapshots'][phase][name]],
            current_catalog_sha256=fingerprint(actual),
            logical_matching_phases=[phase for phase in phases if logical_catalog(actual)==logical_catalog(expected['snapshots'][phase][name])],
            columns_match_prechange=(actual or {}).get('columns')==(source or {}).get('columns'),
            triggers_match_prechange=(actual or {}).get('triggers')==(source or {}).get('triggers'),
            extra_prechange_constraints=[dict(name=k['name'],type=k['type'],validated=k['validated'],enforced=k['enforced'])
                for k in actual_constraints.values() if k['name'] not in source_constraints],
            missing_prechange_constraints=sorted(set(source_constraints)-set(actual_constraints)),
            changed_prechange_constraints=sorted(k for k in source_constraints if k in actual_constraints and source_constraints[k]!=actual_constraints[k]),
            missing_prechange_columns=sorted({v['name'] for v in (source or {}).get('columns',[])}-
                {v['name'] for v in (actual or {}).get('columns',[])}),
            extra_prechange_columns=sorted({v['name'] for v in (actual or {}).get('columns',[])}-
                {v['name'] for v in (source or {}).get('columns',[])}))
    return dict(status='CHANGE_PREREQUISITES_INSPECTED', relations=comparison,
        globally_matching_phases=[phase for phase in phases if current==expected['snapshots'][phase]],
        globally_logical_matching_phases=[phase for phase in phases if all(
            logical_catalog(current[name])==logical_catalog(expected['snapshots'][phase][name]) for name in RELATIONS)],
        source_commit=COMMIT, database_written=False, application_rows_read=False,
        provider_called=False, operational_readiness_proven=False,
        migration_authorized=False, runtime_write_acl_verified=False)


def inspect(connection, *, expected_user):
    # The existing exact service/database/user/read-only guards remain mandatory.
    preliminary = base.inspect(connection, expected_user=expected_user)
    if preliminary['status'] != 'CATALOG_INSPECTED':
        return preliminary
    result = dict(status='NOT_VERIFIED',stage='change_catalog',database_written=False,
                  provider_called=False,operational_readiness_proven=False)
    try:
        expected = json.loads(EXPECTED.read_text())
        with connection.cursor() as cur:
            cur.execute('SHOW transaction_read_only')
            if cur.fetchone()!=('on',): raise ValueError()
            cur.execute(CATALOG_SQL)
            row=cur.fetchone()
            if row is None or len(row)!=1 or type(row[0]) is not dict or cur.fetchone() is not None:
                raise ValueError()
            result=compare_catalog(row[0],expected)
    except Exception:
        pass
    finally:
        try: connection.rollback()
        except Exception:
            result=dict(status='NOT_VERIFIED',stage='rollback',database_written=False,
                        provider_called=False,operational_readiness_proven=False)
    return result


if __name__=='__main__':
    raise SystemExit(base.main(inspector=inspect))
