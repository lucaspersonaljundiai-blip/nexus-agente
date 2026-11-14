-- Explicit current-test proposal: inert NOLOGIN config approver structure only.
-- No password, role membership, scope/consent grant, content row or pilot START.
BEGIN;
SET LOCAL search_path=pg_catalog;
SET LOCAL statement_timeout='10s';
SET LOCAL lock_timeout='1s';
SET LOCAL transaction_timeout='30s';
DO $target$
BEGIN
 IF current_database()<>'nexus_whatsapp_inbox_teste' OR current_user<>'nexus_inbox_teste' OR session_user<>current_user
 OR current_setting('server_version_num')::int NOT BETWEEN 180000 AND 189999
 OR NOT COALESCE((SELECT ssl FROM pg_stat_ssl WHERE pid=pg_backend_pid()),false)
 OR NOT (SELECT rolcreaterole FROM pg_roles WHERE rolname=current_user)
 THEN RAISE EXCEPTION 'fixed current test owner/transport/version required'; END IF;
 IF to_regnamespace('nexus_service_config_admin_v1') IS NOT NULL
 OR to_regrole('nexus_pilot_config_approver_v1') IS NOT NULL
 THEN RAISE EXCEPTION 'preexisting authority must not be replaced'; END IF;
 IF NOT (SELECT count(*)=2 AND bool_and(relowner=current_user::regrole)
 FROM pg_class WHERE oid IN (to_regclass('nexus_approved_service_config_v1.heads'),to_regclass('nexus_approved_service_config_v1.revisions')))
 THEN RAISE EXCEPTION 'private owned config prerequisites required'; END IF;
 IF NOT EXISTS(SELECT 1 FROM pg_roles WHERE rolname='nexus_pilot_runtime_v1' AND NOT rolsuper AND NOT rolbypassrls)
 OR pg_has_role('nexus_pilot_runtime_v1',current_user,'MEMBER')
 THEN RAISE EXCEPTION 'ordinary runtime must remain isolated'; END IF;
END;
$target$;
-- REVIEW SPECIFICATION ONLY. No runtime migration or provisioning is supplied.
-- Separate protected administrative role grants, NOT approved configuration,
-- Google consent, Calendar WRITE, worker delegation, or booking confirmation.
-- Existing login/link permissions are NEVER backfilled into these grants.
CREATE SCHEMA nexus_service_config_admin_v1;
CREATE SEQUENCE nexus_service_config_admin_v1.revision_seq AS BIGINT NO CYCLE;
CREATE TABLE nexus_service_config_admin_v1.grants (
 binding_hash BYTEA PRIMARY KEY CHECK(octet_length(binding_hash)=32),
 revision BIGINT NOT NULL CHECK(revision>0),
 valid_from TIMESTAMPTZ NOT NULL,
 valid_until TIMESTAMPTZ NOT NULL CHECK(valid_until>valid_from),
 permission_enabled BOOLEAN NOT NULL DEFAULT FALSE,
 paused BOOLEAN NOT NULL DEFAULT TRUE,
 revoked BOOLEAN NOT NULL DEFAULT TRUE,
 key_id TEXT NOT NULL,
 nonce BYTEA NOT NULL CHECK(octet_length(nonce)=12),
 ciphertext BYTEA NOT NULL
);
CREATE FUNCTION nexus_service_config_admin_v1.bump_revision() RETURNS trigger
 LANGUAGE plpgsql SET search_path=pg_catalog AS $$
BEGIN
 NEW.revision := nextval('nexus_service_config_admin_v1.revision_seq'::regclass);
 RETURN NEW;
END;
$$;
CREATE TRIGGER grant_revision BEFORE INSERT OR UPDATE
 ON nexus_service_config_admin_v1.grants FOR EACH ROW
 EXECUTE FUNCTION nexus_service_config_admin_v1.bump_revision();
-- revision is the authorization fence; it advances on EVERY update and survives
-- delete/reinsert via the noncycling sequence. Never reset/restart the sequence.
-- HMAC uses existing operator custody: purpose service-config-administrator-v1,
-- ordered [issuer,subject,operator_id,clinic_id,calendar_id,service_id,
-- professional_id,unit_id]. Cipher purpose is the same, locator=binding_hash.
-- Exact encrypted keys: these 8 binding fields, grant_ref, permission.
-- permission must equal approve_service_config. No wildcard scope or fallback.
-- Subject must be verified Google OIDC sub; never email or caller account input.
-- Runtime role: SELECT only, no sequence, table/schema ownership, INSERT/UPDATE,
-- DELETE, trigger-disable or administrative rights. Administrative provisioning
-- requires separately authenticated authorized clinic authority and audit.
-- No such provisioning or real role grant is implemented/executed here.
-- Existing independent AES/HMAC key custody is reused; no keys stored in SQL.
-- Connections require bounded TLS/timeouts, READ COMMITTED and redacted logging.

-- REVIEW/INSTALL ONLY. Requires separate approval; never executed by the app.
-- Prerequisite: existing google_service_config_admin_v1.sql schema spec applied.
-- Install as owner of grant/config tables in nexus_whatsapp_inbox_teste.
-- No password generated here. Dedicated login activation/secret custody is a
-- separately approved private operator step. Ordinary runtime stays unchanged.
DO $$
BEGIN
 IF current_database()<>'nexus_whatsapp_inbox_teste' THEN RAISE EXCEPTION 'wrong database'; END IF;
 IF EXISTS(SELECT 1 FROM pg_catalog.pg_roles WHERE rolname='nexus_pilot_config_approver_v1') THEN
   RAISE EXCEPTION 'approver role already exists; review instead of overwrite';
 END IF;
 IF EXISTS(SELECT 1 FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
   WHERE (n.nspname,c.relname) IN (('nexus_service_config_admin_v1','grants'),
     ('nexus_approved_service_config_v1','heads'),('nexus_approved_service_config_v1','revisions'))
   AND c.relowner<>(SELECT oid FROM pg_catalog.pg_roles WHERE rolname=current_user)) THEN
   RAISE EXCEPTION 'table owner required';
 END IF;
END;
$$;
CREATE ROLE nexus_pilot_config_approver_v1 NOLOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
GRANT CONNECT ON DATABASE nexus_whatsapp_inbox_teste TO nexus_pilot_config_approver_v1;
GRANT USAGE ON SCHEMA nexus_operator_v1,nexus_service_config_admin_v1,nexus_approved_service_config_v1 TO nexus_pilot_config_approver_v1;
GRANT SELECT ON TABLE nexus_operator_v1.principals,nexus_operator_v1.sessions,
 nexus_service_config_admin_v1.grants,nexus_approved_service_config_v1.heads,
 nexus_approved_service_config_v1.revisions TO nexus_pilot_config_approver_v1;
GRANT INSERT (binding_hash,revision,source_ref,config_digest,valid_from,valid_until,approved_at,supersedes_revision,key_id,nonce,ciphertext)
 ON TABLE nexus_approved_service_config_v1.revisions TO nexus_pilot_config_approver_v1;
GRANT INSERT (binding_hash,source_ref,revision,updated_at)
 ON TABLE nexus_approved_service_config_v1.heads TO nexus_pilot_config_approver_v1;
-- Only this non-grant head column is needed for SELECT FOR UPDATE. The UI is
-- first-only; UPDATE(updated_at) is deliberately absent, so replacement fails.
GRANT UPDATE (revision) ON TABLE nexus_approved_service_config_v1.heads TO nexus_pilot_config_approver_v1;
GRANT USAGE ON SEQUENCE nexus_approved_service_config_v1.revision_seq TO nexus_pilot_config_approver_v1;
CREATE FUNCTION nexus_service_config_admin_v1.lock_grant_for_approval(expected_binding BYTEA)
 RETURNS TABLE(revision BIGINT,valid_from TIMESTAMPTZ,valid_until TIMESTAMPTZ,
   permission_enabled BOOLEAN,paused BOOLEAN,revoked BOOLEAN,key_id TEXT,nonce BYTEA,ciphertext BYTEA)
 LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path=pg_catalog
 AS $$ SELECT g.revision,g.valid_from,g.valid_until,g.permission_enabled,g.paused,g.revoked,g.key_id,g.nonce,g.ciphertext
   FROM nexus_service_config_admin_v1.grants g
   WHERE g.binding_hash=expected_binding AND octet_length(expected_binding)=32 FOR SHARE OF g $$;
REVOKE ALL ON FUNCTION nexus_service_config_admin_v1.lock_grant_for_approval(BYTEA) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION nexus_service_config_admin_v1.lock_grant_for_approval(BYTEA) TO nexus_pilot_config_approver_v1;

REVOKE ALL ON SCHEMA nexus_service_config_admin_v1 FROM PUBLIC;
REVOKE ALL ON ALL TABLES IN SCHEMA nexus_service_config_admin_v1 FROM PUBLIC;
REVOKE ALL ON ALL SEQUENCES IN SCHEMA nexus_service_config_admin_v1 FROM PUBLIC;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA nexus_service_config_admin_v1 FROM PUBLIC;
DO $post$
BEGIN
 IF NOT EXISTS(SELECT 1 FROM pg_roles WHERE rolname='nexus_pilot_config_approver_v1'
 AND NOT rolcanlogin AND NOT rolinherit AND NOT rolsuper AND NOT rolbypassrls
 AND NOT rolcreatedb AND NOT rolcreaterole AND NOT rolreplication)
 OR pg_has_role('nexus_pilot_runtime_v1','nexus_pilot_config_approver_v1','MEMBER')
 OR EXISTS(SELECT 1 FROM nexus_service_config_admin_v1.grants)
 OR has_table_privilege('nexus_pilot_runtime_v1','nexus_service_config_admin_v1.grants','SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
 OR has_any_column_privilege('nexus_pilot_runtime_v1','nexus_service_config_admin_v1.grants','SELECT,INSERT,UPDATE,REFERENCES')
 OR EXISTS(SELECT 1 FROM pg_proc p CROSS JOIN LATERAL aclexplode(COALESCE(p.proacl,acldefault('f',p.proowner))) a
 WHERE p.oid='nexus_service_config_admin_v1.lock_grant_for_approval(bytea)'::regprocedure AND a.grantee=0 AND a.privilege_type='EXECUTE')
 THEN RAISE EXCEPTION 'inert authority postimage refused'; END IF;
END;
$post$;
SELECT true AS inert_config_authority_verified;
ROLLBACK;
