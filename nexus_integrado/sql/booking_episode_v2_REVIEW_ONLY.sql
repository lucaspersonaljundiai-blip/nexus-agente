-- LOCAL REVIEW ONLY. Never run by runtime; no grants or activation.
-- Requires family_confirmation_provenance_v1, family_calendar_write_v1,
-- family_cancel_integration_v3, family_cancel_after_reschedule_REVIEW_ONLY.
-- Stop every writer before a separately authorized migration. Old binaries are
-- NOT compatible: missing episode_id/booking_id must fail, not invent an ID.
-- Existing binding_json, fingerprints, IDs, offers and snapshots stay unchanged.
BEGIN;
SET LOCAL lock_timeout='2s';
SET LOCAL statement_timeout='30s';
DO $$ BEGIN
 IF current_setting('server_version_num')::integer <> 160015 THEN
  RAISE EXCEPTION 'Review acceptance requires PostgreSQL 16.15';
 END IF;
END $$;
LOCK TABLE public.nexus_family_pilot_bookings,
 public.nexus_family_calendar_writes,
 public.nexus_family_cancel_confirmations IN ACCESS EXCLUSIVE MODE;

-- No fabricated provenance for legacy fictional/null confirmations. Abort the
-- whole review if any source cannot identify one immutable historical episode.
DO $$ BEGIN
 IF EXISTS (SELECT 1 FROM public.nexus_family_pilot_bookings
   WHERE confirmation_event_digest IS NULL OR confirmation_offer_snapshot IS NULL)
 OR EXISTS (SELECT 1 FROM public.nexus_family_pilot_bookings
   GROUP BY clinic_id,confirmation_event_digest HAVING count(*)<>1) THEN
  RAISE EXCEPTION 'Historical episode provenance missing or ambiguous';
 END IF;
 IF EXISTS (SELECT 1 FROM public.nexus_family_calendar_writes j
   LEFT JOIN public.nexus_family_pilot_bookings b
    ON b.clinic_id=j.clinic_id AND b.slot_id=j.slot_id
    AND b.contact_digest=j.contact_digest
    AND b.confirmation_event_digest=j.source_event_digest
   WHERE b.clinic_id IS NULL) THEN
  RAISE EXCEPTION 'Historical CREATE source does not match exactly';
 END IF;
 IF EXISTS (SELECT 1 FROM public.nexus_family_cancel_confirmations c
   WHERE jsonb_typeof(c.snapshot_json::jsonb->'origin') IS DISTINCT FROM 'string'
    OR ((c.snapshot_json::jsonb->>'origin')::jsonb->>'clinic_id') IS DISTINCT FROM c.clinic_id
    OR NOT EXISTS (SELECT 1 FROM public.nexus_family_calendar_writes j
      WHERE j.clinic_id=c.clinic_id AND j.contact_digest=c.contact_digest
       AND j.booking_id=((c.snapshot_json::jsonb->>'origin')::jsonb->>'booking_id'))) THEN
  RAISE EXCEPTION 'Historical cancellation source does not match exactly';
 END IF;
END $$;

ALTER TABLE public.nexus_family_pilot_bookings ADD COLUMN episode_id TEXT;
UPDATE public.nexus_family_pilot_bookings
 SET episode_id='v1:'||confirmation_event_digest;
ALTER TABLE public.nexus_family_pilot_bookings
 ALTER COLUMN episode_id SET NOT NULL,
 ALTER COLUMN confirmation_event_digest SET NOT NULL,
 ALTER COLUMN confirmation_offer_snapshot SET NOT NULL,
 ADD CONSTRAINT family_episode_id_shape CHECK(episode_id ~ '^(v1|ep2):[0-9a-f]{64}$'),
 ADD CONSTRAINT family_legacy_episode_source CHECK(
   episode_id NOT LIKE 'v1:%' OR episode_id='v1:'||confirmation_event_digest),
 ADD CONSTRAINT family_episode_source_unique UNIQUE(clinic_id,confirmation_event_digest);
ALTER TABLE public.nexus_family_calendar_writes
 DROP CONSTRAINT nexus_family_calendar_writes_clinic_id_slot_id_fkey,
 DROP CONSTRAINT nexus_family_calendar_writes_clinic_id_slot_id_key;
ALTER TABLE public.nexus_family_pilot_bookings
 DROP CONSTRAINT nexus_family_pilot_bookings_pkey,
 DROP CONSTRAINT nexus_family_pilot_bookings_clinic_id_contact_digest_key,
 ADD PRIMARY KEY(clinic_id,episode_id);
ALTER TABLE public.nexus_family_calendar_writes
 ADD CONSTRAINT family_calendar_episode_source_fk
 FOREIGN KEY(clinic_id,source_event_digest)
 REFERENCES public.nexus_family_pilot_bookings(clinic_id,confirmation_event_digest),
 ADD CONSTRAINT family_calendar_episode_owner_unique UNIQUE(clinic_id,booking_id,contact_digest);

CREATE FUNCTION public.nexus_family_episode_immutable_v2() RETURNS trigger
LANGUAGE plpgsql AS $$ BEGIN
 IF TG_OP='DELETE' THEN RAISE EXCEPTION 'Reservation history is immutable'; END IF;
 IF NEW IS DISTINCT FROM OLD THEN
  RAISE EXCEPTION 'Reservation episode and provenance are immutable';
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER family_episode_immutable_v2 BEFORE UPDATE OR DELETE
 ON public.nexus_family_pilot_bookings FOR EACH ROW
 EXECUTE FUNCTION public.nexus_family_episode_immutable_v2();

ALTER TABLE public.nexus_family_cancel_confirmations ADD COLUMN booking_id TEXT;
-- Existing confirmed-row trigger rejects ANY changed row. Replace it only
-- within this locked rollback transaction; payload bytes never change.
DROP TRIGGER family_cancel_immutable_v3 ON public.nexus_family_cancel_confirmations;
UPDATE public.nexus_family_cancel_confirmations
 SET booking_id=(snapshot_json::jsonb->>'origin')::jsonb->>'booking_id';
ALTER TABLE public.nexus_family_cancel_confirmations
 ALTER COLUMN booking_id SET NOT NULL,
 DROP CONSTRAINT nexus_family_cancel_confirmations_pkey,
 ADD PRIMARY KEY(clinic_id,contact_digest,booking_id,booking_revision),
 ADD CONSTRAINT family_cancel_episode_owner_fk
 FOREIGN KEY(clinic_id,booking_id,contact_digest)
 REFERENCES public.nexus_family_calendar_writes(clinic_id,booking_id,contact_digest),
 ADD CONSTRAINT family_cancel_episode_snapshot CHECK(COALESCE(
   jsonb_typeof(snapshot_json::jsonb->'origin')='string'
   AND ((snapshot_json::jsonb->>'origin')::jsonb->>'booking_id')=booking_id
   AND ((snapshot_json::jsonb->>'origin')::jsonb->>'clinic_id')=clinic_id,FALSE));
CREATE OR REPLACE FUNCTION public.nexus_family_cancel_immutable_v3() RETURNS trigger
LANGUAGE plpgsql AS $$ BEGIN
 IF OLD.confirmation_event IS NOT NULL THEN
  IF TG_OP='DELETE' THEN RAISE EXCEPTION 'Confirmed cancellation is immutable'; END IF;
  IF NEW IS DISTINCT FROM OLD THEN RAISE EXCEPTION 'Confirmed cancellation is immutable'; END IF;
 END IF;
 IF TG_OP='DELETE' THEN RETURN OLD; END IF;
 IF (NEW.clinic_id,NEW.contact_digest,NEW.booking_id,NEW.booking_revision)
   IS DISTINCT FROM (OLD.clinic_id,OLD.contact_digest,OLD.booking_id,OLD.booking_revision) THEN
  RAISE EXCEPTION 'Cancellation episode/revision is immutable';
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER family_cancel_immutable_v3 BEFORE UPDATE OR DELETE
 ON public.nexus_family_cancel_confirmations FOR EACH ROW
 EXECUTE FUNCTION public.nexus_family_cancel_immutable_v3();
-- No ACL relaxation. INSERT on new keys requires a separate privilege review.
-- Shared occupancy projection/locks remain mandatory; keys are NOT availability.
-- Runtime feature remains default OFF; no backward-binary rollback after commit.
ROLLBACK;
