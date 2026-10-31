-- REVIEW ONLY. No real identities, authorization rows, grants or backfill.
-- A protected provisioning process must verify original identity evidence;
-- contact enrollment, same phone, family role and self-declaration are insufficient.
BEGIN;
CREATE TABLE nexus_history_titular_v1 (
 clinic_id TEXT NOT NULL, professional_id TEXT NOT NULL, patient_ref TEXT NOT NULL,
 contact_digest TEXT NOT NULL, appointment_ref TEXT NOT NULL,
 purpose TEXT NOT NULL CHECK(purpose='patient_history_report'),
 fields TEXT[] NOT NULL CHECK(cardinality(fields)>0 AND fields <@ ARRAY['motivo_informado','exames_previstos','exames_trazidos','observacao_retorno']::text[] AND array_position(fields,NULL) IS NULL),
 identity_ref TEXT NOT NULL CHECK(length(identity_ref) BETWEEN 1 AND 128),
 evidence_digest TEXT NOT NULL CHECK(evidence_digest ~ '^[0-9a-f]{64}$'),
 verifier_ref TEXT NOT NULL CHECK(length(verifier_ref) BETWEEN 1 AND 128),
 verification_method TEXT NOT NULL CHECK(verification_method='reviewed_external_identity'),
 consent_ref TEXT NOT NULL CHECK(length(consent_ref) BETWEEN 1 AND 128),
 revision BIGINT NOT NULL CHECK(revision>0),
 valid_from TIMESTAMPTZ NOT NULL,valid_until TIMESTAMPTZ NOT NULL,
 titular_verified BOOLEAN NOT NULL DEFAULT FALSE,
 authorized BOOLEAN NOT NULL DEFAULT FALSE,consent_confirmed BOOLEAN NOT NULL DEFAULT FALSE,
 PRIMARY KEY(clinic_id,professional_id,patient_ref,contact_digest,appointment_ref,purpose),
 FOREIGN KEY(clinic_id,professional_id,patient_ref,appointment_ref)
 REFERENCES nexus_history_appointments_v1(clinic_id,professional_id,patient_ref,appointment_ref),
 FOREIGN KEY(clinic_id,contact_digest) REFERENCES nexus_family_pilot_contacts(clinic_id,contact_digest),
 CHECK(isfinite(valid_from) AND isfinite(valid_until) AND valid_until>valid_from)
);
CREATE INDEX nexus_history_titular_route_v1 ON nexus_history_titular_v1(clinic_id,professional_id,contact_digest,purpose);
COMMIT;
