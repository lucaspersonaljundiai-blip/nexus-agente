-- SPEC ONLY: apply in a separately authorized migration. No runtime DDL.
-- Prerequisite: family_confirmation_provenance_v1.sql. No legacy backfill.
-- This is an operation journal, NOT a second occupancy authority or WhatsApp queue.
BEGIN;
CREATE TABLE nexus_family_calendar_writes (
  clinic_id TEXT NOT NULL,
  operation_id TEXT NOT NULL,
  booking_id TEXT NOT NULL,
  slot_id TEXT NOT NULL,
  contact_digest TEXT NOT NULL CHECK (contact_digest ~ '^[0-9a-f]{64}$'),
  source_event_digest TEXT NOT NULL CHECK (source_event_digest ~ '^[0-9a-f]{64}$'),
  binding_json TEXT NOT NULL CHECK (jsonb_typeof(binding_json::jsonb) = 'object'),
  fingerprint TEXT NOT NULL CHECK (fingerprint ~ '^[0-9a-f]{64}$'),
  state TEXT NOT NULL CHECK (state IN ('staged','attempted','unknown','applied','conflict','rejected')),
  revision BIGINT NOT NULL DEFAULT 0 CHECK (revision >= 0),
  attempted_at TIMESTAMPTZ,
  updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
  event_id TEXT,
  etag TEXT,
  PRIMARY KEY (clinic_id,operation_id),
  UNIQUE (clinic_id,booking_id),
  UNIQUE (clinic_id,source_event_digest),
  UNIQUE (clinic_id,slot_id),
  FOREIGN KEY (clinic_id,slot_id) REFERENCES nexus_family_pilot_bookings(clinic_id,slot_id),
  FOREIGN KEY (clinic_id,source_event_digest,contact_digest)
    REFERENCES nexus_family_pilot_events(clinic_id,event_digest,sender_digest),
  CHECK ((state='staged' AND attempted_at IS NULL AND revision=0)
      OR (state<>'staged' AND attempted_at IS NOT NULL AND revision>0)),
  CHECK (state<>'applied' OR (event_id IS NOT NULL AND etag IS NOT NULL))
);
CREATE FUNCTION nexus_family_calendar_immutable_v1() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  IF (NEW.clinic_id,NEW.operation_id,NEW.booking_id,NEW.slot_id,NEW.contact_digest,
      NEW.source_event_digest,NEW.binding_json,NEW.fingerprint)
     IS DISTINCT FROM
     (OLD.clinic_id,OLD.operation_id,OLD.booking_id,OLD.slot_id,OLD.contact_digest,
      OLD.source_event_digest,OLD.binding_json,OLD.fingerprint)
     OR (OLD.attempted_at IS NOT NULL AND NEW.attempted_at IS DISTINCT FROM OLD.attempted_at)
     OR NEW.revision < OLD.revision
     OR (OLD.state<>'staged' AND NEW.state='staged')
     OR (NEW.state='attempted' AND OLD.state<>'staged')
     OR (OLD.state IN ('applied','conflict','rejected') AND NEW IS DISTINCT FROM OLD) THEN
    RAISE EXCEPTION 'Immutable Calendar intent or terminal state';
  END IF;
  RETURN NEW;
END;
$$;
CREATE TRIGGER family_calendar_immutable_v1 BEFORE UPDATE ON nexus_family_calendar_writes
  FOR EACH ROW EXECUTE FUNCTION nexus_family_calendar_immutable_v1();
-- Existing reservations remain blocking in every uncertain/review state.
-- Shared interval/buffer exclusion must be supplied by the host's existing
-- authority across CREATE/change lanes (PR87). Slot uniqueness is NOT that proof.
-- Existing ingest MUST hold real-mode confirmation before sender sees queued.
-- No integration flag, privileges, grants, cleanup or sender is installed here.
COMMIT;

