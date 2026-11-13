-- SPEC ONLY. No automatic migration or grants. Prerequisite: pilot provenance.
-- Immutable evidence, not another occupancy owner, booking queue or sender.
BEGIN;
CREATE TABLE nexus_family_calendar_configurations (
  clinic_id TEXT NOT NULL, revision TEXT NOT NULL, configuration_sha TEXT NOT NULL,
  configuration_json TEXT NOT NULL,
  PRIMARY KEY(clinic_id,revision), UNIQUE(clinic_id,configuration_sha),
  CHECK(configuration_sha ~ '^[0-9a-f]{64}$'),
  CHECK(jsonb_typeof(configuration_json::jsonb)='object')
);
CREATE TABLE nexus_family_calendar_evidence (
  clinic_id TEXT NOT NULL, evidence_id TEXT NOT NULL, configuration_sha TEXT NOT NULL,
  query_started_at TIMESTAMPTZ NOT NULL, observed_at TIMESTAMPTZ NOT NULL,
  snapshot_json TEXT NOT NULL,
  PRIMARY KEY(clinic_id,evidence_id),
  UNIQUE(clinic_id,configuration_sha,query_started_at),
  FOREIGN KEY(clinic_id,configuration_sha)
    REFERENCES nexus_family_calendar_configurations(clinic_id,configuration_sha),
  CHECK(evidence_id ~ '^[0-9a-f]{64}$'), CHECK(observed_at>=query_started_at),
  CHECK(jsonb_typeof(snapshot_json::jsonb)='object')
);
CREATE TABLE nexus_family_calendar_selections (
  clinic_id TEXT NOT NULL, contact_digest TEXT NOT NULL, offer_id TEXT NOT NULL,
  slot_id TEXT NOT NULL, selection_event_digest TEXT NOT NULL, selected_at TIMESTAMPTZ NOT NULL,
  PRIMARY KEY(clinic_id,contact_digest,offer_id),
  UNIQUE(clinic_id,contact_digest,offer_id,selected_at),
  FOREIGN KEY(clinic_id,selection_event_digest,contact_digest)
    REFERENCES nexus_family_pilot_events(clinic_id,event_digest,sender_digest)
    DEFERRABLE INITIALLY DEFERRED
);
CREATE TABLE nexus_family_calendar_revalidations (
  clinic_id TEXT NOT NULL, source_event_digest TEXT NOT NULL, contact_digest TEXT NOT NULL,
  offer_id TEXT NOT NULL, evidence_id TEXT NOT NULL, selected_at TIMESTAMPTZ NOT NULL,
  binding_fingerprint TEXT NOT NULL,
  PRIMARY KEY(clinic_id,source_event_digest),
  FOREIGN KEY(clinic_id,contact_digest,offer_id,selected_at)
    REFERENCES nexus_family_calendar_selections(clinic_id,contact_digest,offer_id,selected_at),
  FOREIGN KEY(clinic_id,evidence_id) REFERENCES nexus_family_calendar_evidence(clinic_id,evidence_id),
  FOREIGN KEY(clinic_id,source_event_digest,contact_digest)
    REFERENCES nexus_family_pilot_events(clinic_id,event_digest,sender_digest)
    DEFERRABLE INITIALLY DEFERRED,
  CHECK(binding_fingerprint ~ '^[0-9a-f]{64}$')
);
CREATE FUNCTION nexus_family_calendar_evidence_immutable_v1() RETURNS trigger
LANGUAGE plpgsql AS $$ BEGIN
  RAISE EXCEPTION 'Immutable Calendar evidence';
END; $$;
CREATE TRIGGER calendar_configuration_immutable BEFORE UPDATE OR DELETE ON nexus_family_calendar_configurations
 FOR EACH ROW EXECUTE FUNCTION nexus_family_calendar_evidence_immutable_v1();
CREATE TRIGGER calendar_evidence_immutable BEFORE UPDATE OR DELETE ON nexus_family_calendar_evidence
 FOR EACH ROW EXECUTE FUNCTION nexus_family_calendar_evidence_immutable_v1();
CREATE TRIGGER calendar_selection_immutable BEFORE UPDATE OR DELETE ON nexus_family_calendar_selections
 FOR EACH ROW EXECUTE FUNCTION nexus_family_calendar_evidence_immutable_v1();
CREATE TRIGGER calendar_revalidation_immutable BEFORE UPDATE OR DELETE ON nexus_family_calendar_revalidations
 FOR EACH ROW EXECUTE FUNCTION nexus_family_calendar_evidence_immutable_v1();
-- Host-owned ACLs and authenticated configuration/producer must be reviewed.
-- No token storage, scheduler, grants, cleanup, backfill or shared owner here.
COMMIT;

