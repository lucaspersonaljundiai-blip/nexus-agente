"""Read-only local readiness inventory. Never prints private values or starts providers."""
import json,sys
from pathlib import Path
import psycopg
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT/'scripts'))
import local_pilot_preflight as preflight
EXPECTED=['nexus_operator_v1.principals','nexus_operator_v1.sessions','nexus_oauth_v1.tokens','nexus_google_write_oauth_v1.intents','nexus_google_write_oauth_v1.credentials','nexus_google_write_policy_v1.policies','nexus_calendar_policy_v1.policies','nexus_operator_pilot_scope_v1.scopes','nexus_approved_service_config_v1.heads','nexus_approved_service_config_v1.revisions','nexus_service_config_admin_v1.grants']
def main():
 env=preflight.load_private_environment('/home/lucas/.config/nexus/pilot.json')
 hypothetical=dict(env,NEXUS_OPERATOR_SUPERVISOR_ENABLED='1',NEXUS_GOOGLE_OAUTH_ENABLED='1')
 result=preflight.check_environment(hypothetical)
 with psycopg.connect(env[preflight.RUNTIME_DSN]) as c:
  assert c.execute('SELECT current_database(),current_user').fetchone()==('nexus_pilot_local','nexus_pilot_runtime_v1')
  found={a+'.'+b for a,b in c.execute("SELECT schemaname,tablename FROM pg_tables WHERE schemaname NOT IN ('pg_catalog','information_schema')")}
  state={t:'PRESENT' if t in found else 'MISSING' for t in EXPECTED}
  can_read=c.execute("SELECT has_table_privilege(current_user, 'nexus_google_write_policy_v1.policies', 'SELECT')").fetchone()[0]
  rows=c.execute("SELECT count(*) FROM nexus_google_write_policy_v1.policies").fetchone()[0] if can_read else "ACCESS_DENIED"
  c.rollback()
 print(json.dumps({'supervisor_enabled':env.get('NEXUS_OPERATOR_SUPERVISOR_ENABLED')=='1','oauth_enabled':env.get('NEXUS_GOOGLE_OAUTH_ENABLED')=='1','hypothetical_missing_settings':result['missing_settings'],'hypothetical_failed_checks':[k for k,v in result['checks'].items() if not v],'required_relations':state,'visible_write_policy_rows':rows,'provider_calls':0,'start_called':False},sort_keys=True))
if __name__=='__main__':main()
