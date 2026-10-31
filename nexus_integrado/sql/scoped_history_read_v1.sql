-- REVIEW ONLY. No seed/backfill, operational grants or runtime DDL.
-- Requires existing contacts, family events/writes and morpheus booking schema.
BEGIN;
CREATE TABLE nexus_history_patients_v1 (
 clinic_id TEXT NOT NULL, patient_ref TEXT NOT NULL, contact_digest TEXT NOT NULL,
 association_ref TEXT NOT NULL CHECK(length(association_ref) BETWEEN 1 AND 128),
 verified BOOLEAN NOT NULL DEFAULT FALSE,
 PRIMARY KEY(clinic_id,patient_ref),
 FOREIGN KEY(clinic_id,contact_digest) REFERENCES nexus_family_pilot_contacts(clinic_id,contact_digest)
);
CREATE TABLE nexus_history_access_v1 (
 clinic_id TEXT NOT NULL, professional_id TEXT NOT NULL, doctor_digest TEXT NOT NULL,
 patient_ref TEXT NOT NULL, purpose TEXT NOT NULL CHECK(purpose='professional_history_read'),
 fields TEXT[] NOT NULL CHECK(cardinality(fields)>0 AND fields <@ ARRAY['motivo_informado','exames_previstos','exames_trazidos','observacao_retorno']::text[] AND array_position(fields,NULL) IS NULL),
 assignment_ref TEXT NOT NULL CHECK(length(assignment_ref) BETWEEN 1 AND 128),
 consent_ref TEXT NOT NULL CHECK(length(consent_ref) BETWEEN 1 AND 128),
 revision BIGINT NOT NULL CHECK(revision>0),
 valid_from TIMESTAMPTZ NOT NULL, valid_until TIMESTAMPTZ NOT NULL,
 authorized BOOLEAN NOT NULL DEFAULT FALSE, consent_confirmed BOOLEAN NOT NULL DEFAULT FALSE,
 PRIMARY KEY(clinic_id,professional_id,doctor_digest,patient_ref,purpose),
 FOREIGN KEY(clinic_id,patient_ref) REFERENCES nexus_history_patients_v1(clinic_id,patient_ref),
 FOREIGN KEY(clinic_id,doctor_digest) REFERENCES nexus_family_pilot_contacts(clinic_id,contact_digest),
 CHECK(isfinite(valid_from) AND isfinite(valid_until) AND valid_until>valid_from)
);
CREATE TABLE nexus_history_appointments_v1 (
 clinic_id TEXT NOT NULL, professional_id TEXT NOT NULL, patient_ref TEXT NOT NULL,
 appointment_ref TEXT NOT NULL, booking_id TEXT NOT NULL,
 PRIMARY KEY(clinic_id,professional_id,patient_ref,appointment_ref),
 UNIQUE(clinic_id,booking_id),
 FOREIGN KEY(clinic_id,patient_ref) REFERENCES nexus_history_patients_v1(clinic_id,patient_ref),
 FOREIGN KEY(clinic_id,booking_id) REFERENCES morpheus_changes_v1.bookings(clinic,booking)
);
CREATE TABLE nexus_history_entries_v1 (
 clinic_id TEXT NOT NULL, professional_id TEXT NOT NULL, patient_ref TEXT NOT NULL,
 appointment_ref TEXT NOT NULL, entry_ref TEXT NOT NULL,
 field TEXT NOT NULL CHECK(field IN ('motivo_informado','exames_previstos','exames_trazidos','observacao_retorno')),
 content TEXT NOT NULL CHECK(length(btrim(content)) BETWEEN 1 AND 500),
 source TEXT NOT NULL CHECK(source IN ('paciente','profissional')),
 occurred_at TIMESTAMPTZ NOT NULL CHECK(isfinite(occurred_at)),
 source_event_digest TEXT NOT NULL, source_sender_digest TEXT NOT NULL,
 provenance_ref TEXT NOT NULL CHECK(provenance_ref ~ '^[0-9a-f]{64}$'),
 provenance_verified BOOLEAN NOT NULL DEFAULT FALSE,
 recorded_at TIMESTAMPTZ NOT NULL DEFAULT CLOCK_TIMESTAMP(),
 PRIMARY KEY(clinic_id,entry_ref),
 FOREIGN KEY(clinic_id,professional_id,patient_ref,appointment_ref)
 REFERENCES nexus_history_appointments_v1(clinic_id,professional_id,patient_ref,appointment_ref),
 FOREIGN KEY(clinic_id,source_event_digest,source_sender_digest)
 REFERENCES nexus_family_pilot_events(clinic_id,event_digest,sender_digest),
 CHECK(occurred_at<=recorded_at)
);
CREATE FUNCTION nexus_history_entry_immutable_v1() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'History entry immutable'; END $$;
CREATE TRIGGER nexus_history_entry_immutable_v1 BEFORE UPDATE OR DELETE ON nexus_history_entries_v1
FOR EACH ROW EXECUTE FUNCTION nexus_history_entry_immutable_v1();
CREATE INDEX nexus_history_read_scope_v1 ON nexus_history_entries_v1
(clinic_id,professional_id,patient_ref,occurred_at,entry_ref);
COMMIT;
