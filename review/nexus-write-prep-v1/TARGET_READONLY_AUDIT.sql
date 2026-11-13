-- Read-only prerequisite audit. No secret columns or participant records.
-- Must use already-authorized private route; never opens firewall or obtains credentials.
BEGIN READ ONLY;
SET LOCAL search_path=pg_catalog,public;
SET LOCAL statement_timeout='5s';
SELECT current_database(),current_user,session_user,version(),host(inet_server_addr()) AS server_address,inet_server_port() AS server_port;
SELECT pg_get_userbyid(datdba) AS database_owner FROM pg_database WHERE datname=current_database();
SELECT rolname,rolsuper,rolcreaterole,rolcreatedb,rolreplication,rolbypassrls FROM pg_roles WHERE rolname IN (current_user,'nexus_pilot_runtime_v1');
SELECT member.rolname AS member,granted.rolname AS granted_role,m.admin_option FROM pg_auth_members m JOIN pg_roles member ON member.oid=m.member JOIN pg_roles granted ON granted.oid=m.roleid WHERE member.rolname='nexus_pilot_runtime_v1';
SELECT nspname,pg_get_userbyid(nspowner) AS owner,nspacl FROM pg_namespace WHERE nspname='public' OR nspname IN ('nexus_google_write_policy_v1','nexus_google_write_oauth_v1','nexus_operator_pilot_scope_v1','nexus_approved_service_config_v1','morpheus_changes_v1');
SELECT pg_get_userbyid(d.defaclrole) AS grantor,COALESCE(n.nspname,'global') AS schema,d.defaclobjtype,d.defaclacl FROM pg_default_acl d LEFT JOIN pg_namespace n ON n.oid=d.defaclnamespace WHERE d.defaclrole=(SELECT oid FROM pg_roles WHERE rolname=current_user);
SELECT n.nspname,c.relname,c.relkind FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace JOIN pg_roles r ON r.oid=c.relowner WHERE r.rolname='nexus_pilot_runtime_v1';
SELECT n.nspname,p.proname,p.prosecdef FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace JOIN pg_roles r ON r.oid=p.proowner WHERE r.rolname='nexus_pilot_runtime_v1';
ROLLBACK;
