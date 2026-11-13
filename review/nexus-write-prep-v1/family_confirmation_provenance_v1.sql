-- SPECIFICATION ONLY: separately authorized migration; never request-time DDL.
-- Fictional family confirmation evidence, NOT Google/write consent or a job.
-- Legacy NULL rows remain unproven; no backfill. No expiry/cleanup/release rules.
-- A missing/incompatible source schema aborts this entire transaction.
BEGIN;
ALTER TABLE nexus_family_pilot_bookings
  ADD COLUMN confirmation_event_digest TEXT,
  ADD COLUMN confirmation_offer_snapshot TEXT,
  ADD CONSTRAINT family_confirmation_shape CHECK (
    (confirmation_event_digest IS NULL AND confirmation_offer_snapshot IS NULL)
    OR (confirmation_event_digest IS NOT NULL AND confirmation_offer_snapshot IS NOT NULL
      AND confirmation_event_digest ~ '^[0-9a-f]{64}$'
      AND jsonb_typeof(confirmation_offer_snapshot::jsonb) = 'object'
      AND (confirmation_offer_snapshot::jsonb->>'clinic') IS NOT DISTINCT FROM clinic_id
      AND (confirmation_offer_snapshot::jsonb->>'contact') IS NOT DISTINCT FROM contact_digest
      AND (confirmation_offer_snapshot::jsonb->>'v') IS NOT DISTINCT FROM '1'
      AND (confirmation_offer_snapshot::jsonb->>'id') IS NOT NULL
      AND (confirmation_offer_snapshot::jsonb->>'id') ~ '^[A-F0-9]{32}$'));
-- Bind to both tenant AND sender; a digest alone is not source authentication.
ALTER TABLE nexus_family_pilot_events
  ADD CONSTRAINT family_event_sender_identity UNIQUE(clinic_id,event_digest,sender_digest);
ALTER TABLE nexus_family_pilot_bookings
  ADD CONSTRAINT family_confirmation_event_fk
    FOREIGN KEY(clinic_id,confirmation_event_digest,contact_digest)
    REFERENCES nexus_family_pilot_events(clinic_id,event_digest,sender_digest)
    DEFERRABLE INITIALLY DEFERRED;
-- Event/outbox is inserted after booking in the same existing outer transaction.
-- A missing event fails COMMIT: no acknowledged booking without its source.
CREATE FUNCTION nexus_family_confirmation_immutable_v1() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.confirmation_event_digest IS DISTINCT FROM OLD.confirmation_event_digest
     OR NEW.confirmation_offer_snapshot IS DISTINCT FROM OLD.confirmation_offer_snapshot
     OR (OLD.confirmation_event_digest IS NOT NULL AND
         (NEW.clinic_id,NEW.contact_digest,NEW.slot_id) IS DISTINCT FROM
         (OLD.clinic_id,OLD.contact_digest,OLD.slot_id)) THEN
    RAISE EXCEPTION 'Fictional confirmation provenance is immutable';
  END IF;
  RETURN NEW;
END;
$$;
CREATE TRIGGER family_confirmation_immutable_v1
  BEFORE UPDATE ON nexus_family_pilot_bookings
  FOR EACH ROW EXECUTE FUNCTION nexus_family_confirmation_immutable_v1();
-- No Morpheus booking/change tables are modified; mutable lifecycle belongs to
-- its owner. Trusted DB administration/ACLs remain deployment prerequisites.
COMMIT;

