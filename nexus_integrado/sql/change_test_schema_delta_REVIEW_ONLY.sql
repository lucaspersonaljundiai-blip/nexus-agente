-- REVIEW ONLY: observed mixed TEST schema, never runtime bootstrap.
-- Preserves the already-updated bookings/operations occupancy constraints.
-- Adds two DEFAULT FALSE policy columns; does not activate any policy.
-- Creates protected confirmations and updates only the CREATE-origin constraint.
-- No grants, data backfill, consent changes, provider calls or supervisor START.
-- Requires exact current-schema comparison, an exclusive migration window,
-- transactional validation and separate explicit owner authorization to commit.
-- REVIEW ONLY. Never executed by runtime. No grants, approvals, backfill or credentials.
-- Requires morpheus_changes_base_extracted.sql, morpheus_changes_occupancy_v2.sql,
-- pilot_shared_create_occupancy_v3.sql and family_calendar_write_v1.sql.
-- Also requires google_write_policy_pg.SCHEMA_SQL and the existing family base
-- tables, followed by family_confirmation_provenance_v1.sql (sender UNIQUE/FKs).
-- CREATE origin chain starts at /sql/trinity_test_booking_claim.sql, then
-- trinity_test_booking_claim_confirmed_v2.sql, origin_release_v1, shared v3.
-- Full static dependency map and pending real-PG scenarios: ../CANCEL_PG_VALIDATION_PLAN.txt.
-- All writers must use v3/common lock; pause writers during separately approved migration.
BEGIN;
ALTER TABLE nexus_google_write_policy_v1.policies
 ADD COLUMN cancel_authorized BOOLEAN NOT NULL DEFAULT FALSE;
CREATE TABLE public.nexus_family_cancel_confirmations (
 clinic_id TEXT NOT NULL,
 contact_digest TEXT NOT NULL CHECK(contact_digest ~ '^[0-9a-f]{64}$'),
 challenge TEXT NOT NULL CHECK(challenge ~ '^[0-9a-f]{32}$'),
 snapshot_json TEXT NOT NULL CHECK(jsonb_typeof(snapshot_json::jsonb)='object'),
 requested_event TEXT NOT NULL,
 expires_at TIMESTAMPTZ NOT NULL,
 confirmation_event TEXT,
 confirmation_digest TEXT,
 operation_id TEXT,
 PRIMARY KEY(clinic_id,contact_digest),
 UNIQUE(clinic_id,operation_id),
 UNIQUE(clinic_id,confirmation_event),
 FOREIGN KEY(clinic_id,requested_event,contact_digest)
   REFERENCES public.nexus_family_pilot_events(clinic_id,event_digest,sender_digest) DEFERRABLE INITIALLY DEFERRED,
 FOREIGN KEY(clinic_id,confirmation_event,contact_digest)
   REFERENCES public.nexus_family_pilot_events(clinic_id,event_digest,sender_digest) DEFERRABLE INITIALLY DEFERRED,
 CHECK((confirmation_event IS NULL AND confirmation_digest IS NULL AND operation_id IS NULL)
   OR COALESCE(confirmation_event ~ '^[0-9a-f]{64}$'
     AND confirmation_digest ~ '^[0-9a-f]{64}$' AND operation_id ~ '^[0-9a-f]{64}$',FALSE))
);
CREATE FUNCTION public.nexus_family_cancel_immutable_v3() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF OLD.confirmation_event IS NOT NULL THEN
   IF TG_OP='DELETE' THEN RAISE EXCEPTION 'Confirmed cancellation is immutable'; END IF;
   IF NEW IS DISTINCT FROM OLD THEN RAISE EXCEPTION 'Confirmed cancellation is immutable'; END IF;
 END IF;
 IF TG_OP='DELETE' THEN RETURN OLD; END IF;
 IF (NEW.clinic_id,NEW.contact_digest) IS DISTINCT FROM (OLD.clinic_id,OLD.contact_digest) THEN
   RAISE EXCEPTION 'Cancellation owner is immutable';
 END IF;
 RETURN NEW;
END;
$$;
CREATE TRIGGER family_cancel_immutable_v3 BEFORE UPDATE OR DELETE ON public.nexus_family_cancel_confirmations
 FOR EACH ROW EXECUTE FUNCTION public.nexus_family_cancel_immutable_v3();



ALTER TABLE nexus_google_write_policy_v1.policies
 ADD COLUMN reschedule_authorized BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE public.trinity_test_booking_claim
 DROP CONSTRAINT create_origin_release_v1_shape,
 ADD CONSTRAINT create_origin_release_v1_shape CHECK (
  (occupancy_version IS NULL AND occupancy_revision IS NULL AND occupancy_state IS NULL
   AND buffer_policy_revision IS NULL AND buffer_policy_digest IS NULL
   AND occupancy_digest IS NULL AND occupancy_release_json IS NULL)
  OR
  (occupancy_version IS NOT NULL AND occupancy_version IN (2,3)
   AND schema_version IS NOT DISTINCT FROM 2
   AND occupancy_revision IS NOT NULL AND occupancy_revision>0
   AND occupancy_state IS NOT NULL AND occupancy_state IN ('held','superseded','cancelled')
   AND buffer_policy_revision IS NOT NULL AND octet_length(buffer_policy_revision) BETWEEN 1 AND 250
   AND buffer_policy_digest IS NOT NULL AND buffer_policy_digest ~ '^[0-9a-f]{64}$'
   AND occupancy_digest IS NOT NULL AND occupancy_digest ~ '^[0-9a-f]{64}$'
   AND ((occupancy_state='held' AND occupancy_release_json IS NULL)
     OR ((occupancy_version=2 AND occupancy_state IN ('superseded','cancelled')
         OR occupancy_version=3 AND occupancy_state IN ('cancelled','superseded') AND occupancy_revision=2)
         AND occupancy_revision>=2 AND state='applied' AND occupancy_release_json IS NOT NULL
         AND octet_length(occupancy_release_json) BETWEEN 1 AND 8192))
   AND (occupancy_version=2 OR occupancy_state='held' AND occupancy_revision=1
        OR occupancy_state IN ('cancelled','superseded') AND occupancy_revision=2)));

-- REVIEW DEFAULT: separate explicit migration approval required to commit.

ROLLBACK;
