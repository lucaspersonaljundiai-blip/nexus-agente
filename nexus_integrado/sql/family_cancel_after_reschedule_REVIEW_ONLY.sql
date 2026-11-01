-- LOCAL REVIEW ONLY. Requires stopped writers and separately approved migration.
-- This is NOT compatible with the old ON CONFLICT(clinic_id,contact_digest)
-- producer while active. Rollback to the old binary requires gates OFF; do not
-- delete revision1 rows or reset consumed confirmations to restore compatibility.
-- No existing snapshot/confirmation payload or consent is rewritten.
BEGIN;
SET LOCAL lock_timeout='2s';
SET LOCAL statement_timeout='30s';
LOCK TABLE public.nexus_family_cancel_confirmations IN ACCESS EXCLUSIVE MODE;
ALTER TABLE public.nexus_family_cancel_confirmations
 ADD COLUMN booking_revision INTEGER NOT NULL DEFAULT 0 CHECK(booking_revision IN (0,1));
ALTER TABLE public.nexus_family_cancel_confirmations
 DROP CONSTRAINT nexus_family_cancel_confirmations_pkey,
 ADD PRIMARY KEY(clinic_id,contact_digest,booking_revision),
 ADD CONSTRAINT family_cancel_current_revision_shape CHECK(COALESCE((
  booking_revision=0 AND COALESCE((snapshot_json::jsonb)->>'booking_revision','0')='0'
  OR booking_revision=1 AND (snapshot_json::jsonb)->>'booking_revision'='1'
   AND jsonb_typeof((snapshot_json::jsonb)->'current')='object'
   AND jsonb_typeof((snapshot_json::jsonb)->'first_change')='string'
   AND NOT (snapshot_json::jsonb ? 'target')),FALSE));
-- Preserve existing UNIQUE operation/confirmation IDs and provenance FKs/RLS.
CREATE OR REPLACE FUNCTION public.nexus_family_cancel_immutable_v3() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF OLD.confirmation_event IS NOT NULL THEN
   IF TG_OP='DELETE' THEN RAISE EXCEPTION 'Confirmed cancellation is immutable'; END IF;
   IF NEW IS DISTINCT FROM OLD THEN RAISE EXCEPTION 'Confirmed cancellation is immutable'; END IF;
 END IF;
 IF TG_OP='DELETE' THEN RETURN OLD; END IF;
 IF (NEW.clinic_id,NEW.contact_digest,NEW.booking_revision) IS DISTINCT FROM
    (OLD.clinic_id,OLD.contact_digest,OLD.booking_revision) THEN
   RAISE EXCEPTION 'Cancellation owner/revision is immutable';
 END IF;
 RETURN NEW;
END;
$$;
-- Separate activation privilege review: existing runtime SELECT covers the new
-- column. INSERT(booking_revision) is required; NEVER grant UPDATE on this key.
-- No grants are executed in this review migration.
ROLLBACK;
