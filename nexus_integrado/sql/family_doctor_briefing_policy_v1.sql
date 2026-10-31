-- REVIEW ONLY: no operational policy, recipient, permission or credential created.
-- Separate authorization from patient outbound and Calendar WRITE permissions.
-- Requires existing family contacts/events/receipt schema and briefing preparation.
BEGIN;
CREATE TABLE nexus_family_doctor_briefing_policy_v1 (
 clinic_id TEXT NOT NULL,
 professional_id TEXT NOT NULL,
 doctor_digest TEXT NOT NULL CHECK (doctor_digest ~ '^[0-9a-f]{64}$'),
 purpose TEXT NOT NULL CHECK (purpose='fictional_three_field_preconsult_briefing'),
 authorized BOOLEAN NOT NULL DEFAULT FALSE,
 consent_confirmed BOOLEAN NOT NULL DEFAULT FALSE,
 valid_until TIMESTAMPTZ NOT NULL,
 revision BIGINT NOT NULL CHECK (revision>0),
 approval_ref TEXT NOT NULL CHECK (length(approval_ref) BETWEEN 1 AND 250),
 PRIMARY KEY (clinic_id,professional_id,doctor_digest,purpose),
 FOREIGN KEY (clinic_id,doctor_digest) REFERENCES nexus_family_pilot_contacts(clinic_id,contact_digest),
 CHECK (isfinite(valid_until))
);
-- No INSERT, GRANT, default authorization, raw phone or patient role expansion.
COMMIT;
