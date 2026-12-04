BEGIN;

-- V8 verified cancellation: retain the original immutable booking receipt;
-- only its occupancy is released. Existing rows remain blocking by default.
-- This is an owner migration, never an authorization to call a provider.
ALTER TABLE nexus_v6_test.bookings
 ADD COLUMN IF NOT EXISTS released_at TIMESTAMPTZ,
 ADD COLUMN IF NOT EXISTS release_change_id TEXT;
ALTER TABLE nexus_v6_test.bookings
 DROP CONSTRAINT IF EXISTS v8_booking_release_pair,
 ADD CONSTRAINT v8_booking_release_pair CHECK (
   (released_at IS NULL AND release_change_id IS NULL) OR
   (released_at IS NOT NULL AND release_change_id IS NOT NULL AND state='CONFIRMED')
 );
CREATE UNIQUE INDEX IF NOT EXISTS v8_one_occupying_slot
 ON nexus_v6_test.bookings(clinic_id,calendar_id,slot_id) WHERE released_at IS NULL;
ALTER TABLE nexus_v6_test.bookings DROP CONSTRAINT IF EXISTS bookings_clinic_id_calendar_id_slot_id_key;

CREATE OR REPLACE FUNCTION nexus_v7_test.v8_legacy_slot_release_guard()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,pg_temp AS $$
BEGIN
 IF TG_OP='INSERT' THEN
   IF NEW.released_at IS NOT NULL OR NEW.release_change_id IS NOT NULL THEN
      RAISE EXCEPTION 'new_booking_cannot_be_released' USING ERRCODE='23514';
   END IF;
   RETURN NEW;
 END IF;
 IF (NEW.released_at,NEW.release_change_id) IS NOT DISTINCT FROM (OLD.released_at,OLD.release_change_id) THEN
   IF OLD.released_at IS NOT NULL AND (NEW.run_id,NEW.operation_ref,NEW.clinic_id,NEW.calendar_id,NEW.slot_id,NEW.state,NEW.event_id)
      IS DISTINCT FROM (OLD.run_id,OLD.operation_ref,OLD.clinic_id,OLD.calendar_id,OLD.slot_id,OLD.state,OLD.event_id) THEN
      RAISE EXCEPTION 'released_booking_identity_immutable' USING ERRCODE='23514';
   END IF;
   RETURN NEW;
 END IF;
 IF OLD.released_at IS NOT NULL OR NEW.released_at IS NULL OR NEW.release_change_id IS NULL
    OR OLD.state<>'CONFIRMED' OR OLD.event_id IS NULL
    OR (NEW.run_id,NEW.operation_ref,NEW.clinic_id,NEW.calendar_id,NEW.slot_id,NEW.state,NEW.event_id)
       IS DISTINCT FROM (OLD.run_id,OLD.operation_ref,OLD.clinic_id,OLD.calendar_id,OLD.slot_id,OLD.state,OLD.event_id)
    OR NOT EXISTS (
      SELECT 1 FROM nexus_v7_test.v8_booking_current p
      JOIN nexus_v7_test.v8_change_operations o ON o.change_id=p.source_change_id AND o.session_id=p.session_id
      JOIN nexus_v6_test.runs r ON r.run_id=OLD.run_id
      WHERE o.change_id=NEW.release_change_id AND o.kind='CANCEL' AND o.phase='APPLIED'
        AND p.state='CANCELLED' AND p.pending_change_id IS NULL AND p.booking_revision=1
        AND o.booking_revision=0 AND p.booking_id=OLD.run_id||':'||OLD.operation_ref
        AND p.calendar_id=OLD.calendar_id AND p.event_id=OLD.event_id
        AND p.origin_json->>'clinic_id'=OLD.clinic_id AND p.origin_json->>'slot_id'=OLD.slot_id
        AND p.origin_json->>'run_id'=OLD.run_id AND p.origin_json->>'operation_ref'=OLD.operation_ref
        AND o.result_json->>'state'='APPLIED' AND o.result_json->>'event_id'=OLD.event_id
        AND o.result_json->>'operation_sha256'=o.write_intent_sha256
        AND r.clinic_id=OLD.clinic_id AND r.calendar_id=OLD.calendar_id
        AND r.fence_state='CLOSED' AND r.relay_enabled=false
        AND NOT EXISTS(SELECT 1 FROM nexus_v6_test.leases l WHERE l.run_id=r.run_id AND l.state='ACTIVE')
    ) THEN RAISE EXCEPTION 'verified_cancel_release_required' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END;
$$;
DROP TRIGGER IF EXISTS v8_legacy_slot_release_guard ON nexus_v6_test.bookings;
CREATE TRIGGER v8_legacy_slot_release_guard BEFORE INSERT OR UPDATE ON nexus_v6_test.bookings
 FOR EACH ROW EXECUTE FUNCTION nexus_v7_test.v8_legacy_slot_release_guard();

CREATE OR REPLACE FUNCTION nexus_v7_test.v8_publish_slot_release()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,pg_temp AS $$
DECLARE changed integer; kind text;
BEGIN
 -- Only a proven first cancellation releases the exact original V6 slot.
 -- A rescheduled booking needs a separate interval ledger; never guess.
 IF OLD.state='ACTIVE' AND NEW.state='CANCELLED' AND NEW.booking_revision=1 THEN
   UPDATE nexus_v6_test.bookings b SET released_at=clock_timestamp(),release_change_id=NEW.source_change_id
    WHERE b.run_id=NEW.origin_json->>'run_id' AND b.operation_ref=NEW.origin_json->>'operation_ref'
      AND b.clinic_id=NEW.origin_json->>'clinic_id' AND b.calendar_id=NEW.calendar_id
      AND b.slot_id=NEW.origin_json->>'slot_id' AND b.event_id=NEW.event_id
      AND b.state='CONFIRMED' AND b.released_at IS NULL
      AND EXISTS(SELECT 1 FROM nexus_v6_test.runs r WHERE r.run_id=b.run_id AND r.clinic_id=b.clinic_id
         AND r.calendar_id=b.calendar_id AND r.fence_state='CLOSED' AND r.relay_enabled=false
         AND NOT EXISTS(SELECT 1 FROM nexus_v6_test.leases l WHERE l.run_id=r.run_id AND l.state='ACTIVE'));
   GET DIAGNOSTICS changed=ROW_COUNT;
   kind=CASE WHEN changed=1 THEN 'SLOT_FREED' ELSE 'SLOT_RELEASE_REVIEW' END;
 ELSIF OLD.state='ACTIVE' AND NEW.state='CANCELLED' THEN
   kind='SLOT_RELEASE_REVIEW';
 ELSE
   RETURN NEW;
 END IF;
 INSERT INTO nexus_v7_test.v8_change_events(change_id,event_ref,event_kind,data_json)
 VALUES(NEW.source_change_id,'slot-release',kind,jsonb_build_object(
   'clinic_id',NEW.origin_json->>'clinic_id','calendar_id',NEW.calendar_id,
   'professional_id',NEW.origin_json->>'professional_id','unit_id',NEW.origin_json->>'unit_id',
   'starts_at',OLD.starts_at,'ends_at',OLD.ends_at,'original_slot_id',NEW.origin_json->>'slot_id'));
 RETURN NEW;
END;
$$;
DROP TRIGGER IF EXISTS v8_publish_slot_release ON nexus_v7_test.v8_booking_current;
CREATE TRIGGER v8_publish_slot_release AFTER UPDATE ON nexus_v7_test.v8_booking_current
 FOR EACH ROW EXECUTE FUNCTION nexus_v7_test.v8_publish_slot_release();
REVOKE ALL ON FUNCTION nexus_v7_test.v8_legacy_slot_release_guard(),nexus_v7_test.v8_publish_slot_release() FROM PUBLIC,nexus_v6_runtime;


-- One cancellation event may notify only one patient. Expired offers remain
-- as immutable deduplication evidence; expiry removes the temporary hold.
CREATE TABLE IF NOT EXISTS nexus_v7_test.v8_slot_waitlist_offers (
 change_id TEXT PRIMARY KEY,
 event_ref TEXT NOT NULL CHECK(event_ref='slot-release'),
 session_id TEXT NOT NULL REFERENCES nexus_v7_test.v8_session_sessions(session_id),
 generation INTEGER NOT NULL CHECK(generation>0),
 clinic_id TEXT NOT NULL,
 calendar_id TEXT NOT NULL,
 slot_id TEXT NOT NULL,
 starts_at TIMESTAMPTZ NOT NULL,
 ends_at TIMESTAMPTZ NOT NULL,
 expires_at TIMESTAMPTZ NOT NULL,
 created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
 UNIQUE(session_id,generation),
 FOREIGN KEY(change_id,event_ref) REFERENCES nexus_v7_test.v8_change_events(change_id,event_ref),
 CHECK(ends_at=starts_at+interval '30 minutes'),
 CHECK(expires_at<=starts_at-interval '5 minutes' AND expires_at>created_at
       AND expires_at<=created_at+interval '5 minutes')
);
CREATE INDEX IF NOT EXISTS v8_waitlist_by_interval
 ON nexus_v7_test.v8_slot_waitlist_offers(calendar_id,starts_at,ends_at,expires_at);
REVOKE ALL ON nexus_v7_test.v8_slot_waitlist_offers FROM PUBLIC,nexus_v6_runtime;
DROP TRIGGER IF EXISTS v8_waitlist_immutable ON nexus_v7_test.v8_slot_waitlist_offers;
CREATE TRIGGER v8_waitlist_immutable BEFORE UPDATE OR DELETE ON nexus_v7_test.v8_slot_waitlist_offers
 FOR EACH ROW EXECUTE FUNCTION nexus_v7_test.v8_change_immutable_history();

-- Narrow trigger: the restricted V6 booking writer can only receive a
-- normal conflict, not SELECT the waitlist or any patient's identity.
CREATE OR REPLACE FUNCTION nexus_v7_test.v8_waitlist_occupancy_guard()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $waitlist$
BEGIN
 PERFORM b.run_id FROM nexus_v6_test.bookings b
  WHERE b.clinic_id=NEW.clinic_id AND b.calendar_id=NEW.calendar_id AND b.slot_id=NEW.slot_id
    AND b.released_at IS NOT NULL ORDER BY b.released_at DESC,b.run_id DESC LIMIT 1 FOR UPDATE;
 IF EXISTS(
   SELECT 1 FROM nexus_v7_test.v8_slot_waitlist_offers w
   WHERE w.calendar_id=NEW.calendar_id AND w.slot_id=NEW.slot_id AND w.expires_at>clock_timestamp()
   AND NOT EXISTS(SELECT 1 FROM nexus_v7_test.v8_session_booking_claims c
     JOIN nexus_v7_test.v8_session_sessions s USING(session_id)
     WHERE c.session_id=w.session_id AND c.generation=w.generation AND c.run_id=NEW.run_id
       AND c.operation_ref=NEW.operation_ref AND s.clinic_id=NEW.clinic_id AND s.calendar_id=NEW.calendar_id
       AND s.state_json->>'selected_slot'=NEW.slot_id
       AND s.state_json->>'waitlist_change_id'=w.change_id)
 ) THEN RETURN NULL; END IF;
 RETURN NEW;
END;
$waitlist$;
REVOKE ALL ON FUNCTION nexus_v7_test.v8_waitlist_occupancy_guard() FROM PUBLIC,nexus_v6_runtime;
DROP TRIGGER IF EXISTS v8_waitlist_occupancy_guard ON nexus_v6_test.bookings;
CREATE TRIGGER v8_waitlist_occupancy_guard BEFORE INSERT ON nexus_v6_test.bookings
 FOR EACH ROW EXECUTE FUNCTION nexus_v7_test.v8_waitlist_occupancy_guard();


-- Clinical ranking is an explicit private operator decision, not an NLP
-- diagnosis or a patient-controlled field. No free text or patient details.
CREATE TABLE IF NOT EXISTS nexus_v7_test.v8_waitlist_priority (
 session_id TEXT NOT NULL REFERENCES nexus_v7_test.v8_session_sessions(session_id),
 decision_ref TEXT NOT NULL CHECK(decision_ref ~ '^[0-9a-f]{64}$'),
 binding_hash TEXT NOT NULL CHECK(binding_hash ~ '^[0-9a-f]{64}$'),
 urgency_level SMALLINT NOT NULL CHECK(urgency_level BETWEEN 1 AND 3),
 created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
 expires_at TIMESTAMPTZ NOT NULL,
 PRIMARY KEY(session_id,decision_ref),
 CHECK(expires_at>created_at AND expires_at<=created_at+interval '24 hours')
);
CREATE INDEX IF NOT EXISTS v8_waitlist_priority_latest
 ON nexus_v7_test.v8_waitlist_priority(session_id,created_at DESC,decision_ref DESC);
REVOKE ALL ON nexus_v7_test.v8_waitlist_priority FROM PUBLIC,nexus_v6_runtime;
DROP TRIGGER IF EXISTS v8_waitlist_priority_immutable ON nexus_v7_test.v8_waitlist_priority;
CREATE TRIGGER v8_waitlist_priority_immutable BEFORE UPDATE OR DELETE ON nexus_v7_test.v8_waitlist_priority
 FOR EACH ROW EXECUTE FUNCTION nexus_v7_test.v8_change_immutable_history();

COMMIT;
