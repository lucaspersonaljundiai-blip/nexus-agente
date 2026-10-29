-- REVIEW/INSTALL ONLY. Requires separate approval; never executed by the app.
-- Prerequisite: existing google_service_config_admin_v1.sql schema spec applied.
-- Install as owner of grant/config tables in nexus_whatsapp_test_inbox.
-- No password generated here. Dedicated login activation/secret custody is a
-- separately approved private operator step. Ordinary runtime stays unchanged.
BEGIN;
DO $$
BEGIN
 IF current_database()<>'nexus_whatsapp_test_inbox' THEN RAISE EXCEPTION 'wrong database'; END IF;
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
GRANT CONNECT ON DATABASE nexus_whatsapp_test_inbox TO nexus_pilot_config_approver_v1;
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
COMMIT;
