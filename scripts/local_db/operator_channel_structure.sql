SET LOCAL search_path=public,pg_catalog;
DO $$ BEGIN
IF current_database()<>'nexus_pilot_local' OR current_user<>'postgres' THEN RAISE EXCEPTION 'wrong local target'; END IF;
IF to_regclass('public.nexus_operator_whatsapp_attempts') IS NOT NULL OR to_regclass('public.nexus_operator_whatsapp_receipts') IS NOT NULL THEN RAISE EXCEPTION 'operator structures already present'; END IF;
IF NOT EXISTS(SELECT 1 FROM pg_roles WHERE rolname='nexus_pilot_runtime_v1' AND NOT rolsuper AND NOT rolbypassrls AND NOT rolcreaterole AND NOT rolcreatedb) THEN RAISE EXCEPTION 'unsafe runtime'; END IF;
END $$;
CREATE TABLE IF NOT EXISTS nexus_operator_whatsapp_attempts (
       clinic_id TEXT NOT NULL, request_id TEXT NOT NULL,
       recipient_digest TEXT NOT NULL, payload_digest TEXT NOT NULL,
       claimed_at BIGINT NOT NULL, state TEXT NOT NULL
         CHECK(state IN ('attempted','accepted','rejected','unknown')),
       provider_digest TEXT, error_code BIGINT,
       PRIMARY KEY(clinic_id,request_id), UNIQUE(clinic_id,provider_digest)
    );
CREATE TABLE IF NOT EXISTS nexus_operator_whatsapp_receipts (
       clinic_id TEXT NOT NULL, provider_digest TEXT NOT NULL,
       recipient_digest TEXT NOT NULL, provider_state TEXT NOT NULL
         CHECK(provider_state IN ('sent','delivered','read','failed')),
       observed_at BIGINT NOT NULL, error_code BIGINT,
       PRIMARY KEY(clinic_id,provider_digest,recipient_digest,provider_state)
    );
ALTER TABLE nexus_operator_whatsapp_attempts ENABLE ROW LEVEL SECURITY;
ALTER TABLE nexus_operator_whatsapp_attempts FORCE ROW LEVEL SECURITY;
REVOKE ALL ON nexus_operator_whatsapp_attempts FROM PUBLIC;
CREATE POLICY local_operator_clinic ON nexus_operator_whatsapp_attempts TO nexus_pilot_runtime_v1 USING (clinic_id='nexus-piloto') WITH CHECK (clinic_id='nexus-piloto');
GRANT SELECT,INSERT ON nexus_operator_whatsapp_attempts TO nexus_pilot_runtime_v1;
ALTER TABLE nexus_operator_whatsapp_receipts ENABLE ROW LEVEL SECURITY;
ALTER TABLE nexus_operator_whatsapp_receipts FORCE ROW LEVEL SECURITY;
REVOKE ALL ON nexus_operator_whatsapp_receipts FROM PUBLIC;
CREATE POLICY local_operator_clinic ON nexus_operator_whatsapp_receipts TO nexus_pilot_runtime_v1 USING (clinic_id='nexus-piloto') WITH CHECK (clinic_id='nexus-piloto');
GRANT SELECT,INSERT ON nexus_operator_whatsapp_receipts TO nexus_pilot_runtime_v1;
GRANT UPDATE(state,provider_digest,error_code) ON nexus_operator_whatsapp_attempts TO nexus_pilot_runtime_v1;
