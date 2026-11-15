"""Validate the real audit query in a new local-only PG16 standalone cluster.

No DSN or existing data directory input. Named-role privilege functions are
tested; standalone superuser mode is NOT runtime/RLS enforcement acceptance.
"""
import argparse
import json
from pathlib import Path
import re
import subprocess
import tempfile

import inspect_integrated_pilot_acl as audit


def run(bindir):
    version=subprocess.check_output([str(bindir/'postgres'),'--version'],text=True).strip()
    with tempfile.TemporaryDirectory(prefix='nexus-acl-catalog-') as temp:
        data=Path(temp)/'data'
        init=subprocess.run([str(bindir/'initdb'),'-D',str(data),'--no-locale','--encoding=UTF8',
            '--auth=reject','--username=agent'],text=True,capture_output=True,timeout=30)
        if init.returncode:raise RuntimeError('Disposable initdb failed')
        query=audit.table_query()
        for value in (audit.ROLE,)*5+('public','acl_fixture'):
            if not re.fullmatch('[a-z_0-9]+',value):raise ValueError('Fixture literal required')
            query=query.replace('%s',"'"+value+"'",1)
        if '%s' in query:raise ValueError('Incomplete fixed fixture binding')
        setup="""CREATE ROLE nexus_pilot_runtime_v1 NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE;
CREATE TABLE public.acl_fixture(a TEXT,b TEXT);
GRANT USAGE ON SCHEMA public TO nexus_pilot_runtime_v1;
GRANT SELECT(a),INSERT(a) ON public.acl_fixture TO nexus_pilot_runtime_v1;
ALTER TABLE public.acl_fixture ENABLE ROW LEVEL SECURITY;
CREATE POLICY fixture_scope ON public.acl_fixture FOR SELECT TO nexus_pilot_runtime_v1 USING(a='private-fixture-literal');
"""
        sql=setup+"SELECT encode(convert_to(payload::text,'UTF8'),'hex') AS audit_hex FROM ("+query+") q(payload);"
        sql=re.sub(r'(?m)^[ \t]*\n','',sql)
        proc=subprocess.run([str(bindir/'postgres'),'--single','-j','-D',str(data),'postgres'],
            input=sql+'\n\n',capture_output=True,text=True,timeout=20)
        output=proc.stdout+proc.stderr
        if proc.returncode or re.search(r'(ERROR|FATAL|PANIC):',output):raise RuntimeError('Audit query failed in actual PostgreSQL')
        match=re.search(r'audit_hex = "([0-9a-f]+)"',output)
        if not match:raise RuntimeError('No PostgreSQL metadata response')
        row=json.loads(bytes.fromhex(match.group(1)))
        assert row['table']['SELECT'] is False
        assert row['columns']['a']['SELECT'] is True and row['columns']['b']['SELECT'] is False
        assert row['columns']['a']['INSERT'] is True and row['columns']['b']['INSERT'] is False
        assert not audit.covered(dict(kind='relation',target='public.acl_fixture',operation='SELECT',column=None),{'public.acl_fixture':row})
        assert row['rls_enabled'] is True and len(row['policies'])==1
        assert row['policies'][0]['using_md5'] and 'private-fixture-literal' not in json.dumps(row)
        assert row['runtime_member_of_owner'] is False and row['grant_option'] is False
    return dict(status='PASS',postgres_version=version,checks=7,
        mode='new disposable standalone cluster, no sockets',temporary_cluster_removed=True,
        connected_database_modified=False,provider_called=False,
        runtime_acl_enforcement_proven=False)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--postgres-bin-dir',type=Path,required=True)
    args=parser.parse_args()
    print(json.dumps(run(args.postgres_bin_dir),indent=2))
