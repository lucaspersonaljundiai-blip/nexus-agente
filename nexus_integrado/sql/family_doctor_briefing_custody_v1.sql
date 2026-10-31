-- REVIEW ONLY: requires family_doctor_briefing_policy_v1.sql.
-- No approved template/name/language/recipient/token is seeded here.
BEGIN;
ALTER TABLE nexus_family_doctor_briefing_policy_v1
 ADD COLUMN recipient_key_id TEXT,
 ADD COLUMN recipient_nonce BYTEA,
 ADD COLUMN recipient_ciphertext BYTEA,
 ADD COLUMN template_approved BOOLEAN NOT NULL DEFAULT FALSE,
 ADD COLUMN template_name TEXT,
 ADD COLUMN template_language TEXT,
 ADD COLUMN template_body TEXT,
 ADD COLUMN meta_phone_id TEXT,
 ADD COLUMN template_components JSONB,
 ADD CONSTRAINT doctor_recipient_envelope_shape CHECK (
   (recipient_key_id IS NULL AND recipient_nonce IS NULL AND recipient_ciphertext IS NULL)
   OR (recipient_key_id IS NOT NULL AND length(recipient_key_id) BETWEEN 1 AND 128
       AND recipient_nonce IS NOT NULL AND octet_length(recipient_nonce)=12
       AND recipient_ciphertext IS NOT NULL AND octet_length(recipient_ciphertext)>16)),
 ADD CONSTRAINT doctor_template_approval_shape CHECK (NOT template_approved OR COALESCE(
   template_name ~ '^[a-z][a-z0-9_]{0,127}$'
   AND template_language ~ '^[a-z]{2}(_[A-Z]{2})?$'
   AND template_body=E'Motivo: {{1}}\nConsulta: {{2}}\nExames: {{3}}'
   AND template_components=jsonb_build_array(jsonb_build_object('type','BODY','text',E'Motivo: {{1}}\nConsulta: {{2}}\nExames: {{3}}'))
   AND meta_phone_id='1368227223044885',FALSE));
COMMIT;
