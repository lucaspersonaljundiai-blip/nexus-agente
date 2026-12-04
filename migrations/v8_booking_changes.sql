-- Inert, owner-applied native change journals. No source session is rewritten.
-- Ingress reuses v8_session_inbox. Runtime receives NO new privilege here.
BEGIN;

CREATE TABLE IF NOT EXISTS nexus_v7_test.v8_booking_current (
 session_id TEXT PRIMARY KEY REFERENCES nexus_v7_test.v8_session_booking_claims(session_id),
 origin_sha256 TEXT NOT NULL CHECK(origin_sha256 ~ '^[0-9a-f]{64}$'),
 origin_json JSONB NOT NULL CHECK(jsonb_typeof(origin_json)='object'),
 booking_id TEXT NOT NULL UNIQUE,
 calendar_id TEXT NOT NULL,
 event_id TEXT NOT NULL,
 booking_revision BIGINT NOT NULL DEFAULT 0 CHECK(booking_revision>=0),
 state TEXT NOT NULL DEFAULT 'ACTIVE' CHECK(state IN ('ACTIVE','CANCELLED')),
 starts_at TIMESTAMPTZ NOT NULL,
 ends_at TIMESTAMPTZ NOT NULL CHECK(ends_at>starts_at),
 etag TEXT NOT NULL CHECK(length(etag) BETWEEN 1 AND 512),
 provider_intent_sha256 TEXT CHECK(provider_intent_sha256 ~ '^[0-9a-f]{64}$'),
 source_change_id TEXT,
 pending_change_id TEXT,
 created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
 updated_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
 CHECK((booking_revision=0 AND source_change_id IS NULL AND state='ACTIVE')
     OR (booking_revision>0 AND source_change_id IS NOT NULL))
);

CREATE TABLE IF NOT EXISTS nexus_v7_test.v8_change_operations (
 change_id TEXT PRIMARY KEY,
 session_id TEXT NOT NULL REFERENCES nexus_v7_test.v8_booking_current(session_id),
 origin_sha256 TEXT NOT NULL CHECK(origin_sha256 ~ '^[0-9a-f]{64}$'),
 booking_revision BIGINT NOT NULL CHECK(booking_revision>=0),
 kind TEXT NOT NULL CHECK(kind IN ('CANCEL','RESCHEDULE')),
 request_event_digest TEXT NOT NULL UNIQUE CHECK(request_event_digest ~ '^[0-9a-f]{64}$'),
 intent_json JSONB NOT NULL CHECK(jsonb_typeof(intent_json)='object'),
 state_json JSONB NOT NULL CHECK(jsonb_typeof(state_json)='object'),
 phase TEXT NOT NULL CHECK(phase IN ('CANCEL_REVIEW','OFFERED','PATIENT_REVIEW',
   'PROFESSIONAL_REVIEW','READY','ATTEMPTED','UNKNOWN','APPLIED','REJECTED','CONFLICT','EXPIRED','ABORTED')),
 revision BIGINT NOT NULL DEFAULT 0 CHECK(revision>=0),
 expires_at TIMESTAMPTZ NOT NULL,
 write_intent_json JSONB,
 write_intent_sha256 TEXT CHECK(write_intent_sha256 ~ '^[0-9a-f]{64}$'),
 attempted_at TIMESTAMPTZ,
 result_json JSONB,
 created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
 updated_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
 UNIQUE(session_id,change_id),
 FOREIGN KEY(session_id,request_event_digest) REFERENCES nexus_v7_test.v8_session_inbox(session_id,event_digest),
 CHECK(expires_at>created_at),
 CHECK((attempted_at IS NULL AND write_intent_json IS NULL AND write_intent_sha256 IS NULL)
   OR (attempted_at IS NOT NULL AND write_intent_json IS NOT NULL AND write_intent_sha256 IS NOT NULL)),
 CHECK(phase NOT IN ('ATTEMPTED','UNKNOWN','APPLIED') OR attempted_at IS NOT NULL),
 CHECK(phase IN ('ATTEMPTED','UNKNOWN','APPLIED','REJECTED','CONFLICT') OR attempted_at IS NULL)
);
CREATE UNIQUE INDEX IF NOT EXISTS v8_change_one_pending ON nexus_v7_test.v8_change_operations(session_id)
 WHERE phase NOT IN ('APPLIED','REJECTED','CONFLICT','EXPIRED','ABORTED');

DO $$ BEGIN
 IF NOT EXISTS(SELECT 1 FROM pg_constraint WHERE conname='v8_current_pending_change'
   AND conrelid='nexus_v7_test.v8_booking_current'::regclass) THEN
  ALTER TABLE nexus_v7_test.v8_booking_current ADD CONSTRAINT v8_current_pending_change
   FOREIGN KEY(session_id,pending_change_id) REFERENCES nexus_v7_test.v8_change_operations(session_id,change_id)
   DEFERRABLE INITIALLY DEFERRED;
 END IF;
 IF NOT EXISTS(SELECT 1 FROM pg_constraint WHERE conname='v8_current_source_change'
   AND conrelid='nexus_v7_test.v8_booking_current'::regclass) THEN
  ALTER TABLE nexus_v7_test.v8_booking_current ADD CONSTRAINT v8_current_source_change
   FOREIGN KEY(session_id,source_change_id) REFERENCES nexus_v7_test.v8_change_operations(session_id,change_id)
   DEFERRABLE INITIALLY DEFERRED;
 END IF;
END $$;

CREATE TABLE IF NOT EXISTS nexus_v7_test.v8_change_inbox (
 change_id TEXT NOT NULL REFERENCES nexus_v7_test.v8_change_operations(change_id),
 session_id TEXT NOT NULL,
 event_digest TEXT NOT NULL UNIQUE CHECK(event_digest ~ '^[0-9a-f]{64}$'),
 raw BYTEA NOT NULL CHECK(octet_length(raw) BETWEEN 1 AND 32768),
 signature TEXT NOT NULL CHECK(signature ~ '^sha256=[0-9a-f]{64}$'),
 received_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(change_id,event_digest),
 FOREIGN KEY(session_id,change_id) REFERENCES nexus_v7_test.v8_change_operations(session_id,change_id),
 FOREIGN KEY(session_id,event_digest) REFERENCES nexus_v7_test.v8_session_inbox(session_id,event_digest)
);
CREATE TABLE IF NOT EXISTS nexus_v7_test.v8_change_events (
 change_id TEXT NOT NULL REFERENCES nexus_v7_test.v8_change_operations(change_id),
 event_ref TEXT NOT NULL,
 event_kind TEXT NOT NULL,
 event_digest TEXT,
 data_json JSONB NOT NULL CHECK(jsonb_typeof(data_json)='object'),
 created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(change_id,event_ref),
 FOREIGN KEY(change_id,event_digest) REFERENCES nexus_v7_test.v8_change_inbox(change_id,event_digest)
);
CREATE TABLE IF NOT EXISTS nexus_v7_test.v8_change_outbox (
 change_id TEXT NOT NULL REFERENCES nexus_v7_test.v8_change_operations(change_id),
 message_key TEXT NOT NULL,
 phase TEXT NOT NULL,
 operation_revision BIGINT NOT NULL CHECK(operation_revision>=0),
 kind TEXT NOT NULL,
 payload_json JSONB NOT NULL CHECK(jsonb_typeof(payload_json)='object'),
 actions_json JSONB NOT NULL CHECK(jsonb_typeof(actions_json)='array'),
 presentation_json JSONB NOT NULL CHECK(jsonb_typeof(presentation_json)='object'),
 plan_sha256 TEXT NOT NULL CHECK(plan_sha256 ~ '^[0-9a-f]{64}$'),
 state TEXT NOT NULL DEFAULT 'PLANNED' CHECK(state IN ('PLANNED','ATTEMPTED','ACCEPTED','REJECTED','UNKNOWN')),
 provider_id TEXT UNIQUE,
 expires_at TIMESTAMPTZ NOT NULL,
 attempted_at TIMESTAMPTZ,
 completed_at TIMESTAMPTZ,
 created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(change_id,message_key),
 CHECK((state='ACCEPTED' AND provider_id IS NOT NULL) OR (state<>'ACCEPTED' AND provider_id IS NULL)),
 CHECK(state='PLANNED' OR attempted_at IS NOT NULL)
);

CREATE OR REPLACE FUNCTION nexus_v7_test.v8_change_immutable_history() RETURNS TRIGGER
LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'immutable change history'; END $$;
CREATE OR REPLACE FUNCTION nexus_v7_test.v8_change_operation_guard() RETURNS TRIGGER
LANGUAGE plpgsql AS $$
BEGIN
 IF TG_OP='DELETE' THEN RAISE EXCEPTION 'immutable change operation'; END IF;
 IF TG_OP='INSERT' THEN
  IF NEW.revision<>0 OR NEW.phase IS DISTINCT FROM (CASE WHEN NEW.kind='CANCEL' THEN 'CANCEL_REVIEW' ELSE 'OFFERED' END)
   OR NEW.attempted_at IS NOT NULL OR NEW.result_json IS NOT NULL
   OR NEW.intent_json->>'change_id' IS DISTINCT FROM NEW.change_id
   OR NEW.intent_json->>'session_id' IS DISTINCT FROM NEW.session_id
   OR NEW.intent_json->>'origin_sha256' IS DISTINCT FROM NEW.origin_sha256
   OR NEW.intent_json->>'kind' IS DISTINCT FROM NEW.kind
   OR NEW.intent_json->>'request_event_digest' IS DISTINCT FROM NEW.request_event_digest
   OR (NEW.intent_json->>'booking_revision')::bigint IS DISTINCT FROM NEW.booking_revision
   OR (NEW.intent_json->>'expires_at')::timestamptz IS DISTINCT FROM NEW.expires_at
   OR NOT EXISTS(SELECT 1 FROM nexus_v7_test.v8_booking_current c WHERE c.session_id=NEW.session_id
     AND c.origin_sha256=NEW.origin_sha256 AND c.booking_revision=NEW.booking_revision
     AND c.state='ACTIVE' AND c.pending_change_id IS NULL
     AND c.booking_id=NEW.intent_json->>'booking_id' AND c.event_id=NEW.intent_json->>'event_id'
     AND c.etag=NEW.intent_json->>'expected_etag') THEN
   RAISE EXCEPTION 'new change request requires current booking';
  END IF;
  RETURN NEW;
 END IF;
 IF (NEW.change_id,NEW.session_id,NEW.origin_sha256,NEW.booking_revision,NEW.kind,
     NEW.request_event_digest,NEW.intent_json,NEW.expires_at,NEW.created_at)
   IS DISTINCT FROM (OLD.change_id,OLD.session_id,OLD.origin_sha256,OLD.booking_revision,OLD.kind,
     OLD.request_event_digest,OLD.intent_json,OLD.expires_at,OLD.created_at)
   OR NEW.revision<>OLD.revision+1
   OR OLD.phase IN ('APPLIED','REJECTED','CONFLICT','EXPIRED','ABORTED') THEN
  RAISE EXCEPTION 'change identity or revision changed';
 END IF;
 IF NOT ((OLD.phase='CANCEL_REVIEW' AND NEW.phase IN ('READY','EXPIRED','ABORTED'))
  OR (OLD.phase='OFFERED' AND NEW.phase IN ('PATIENT_REVIEW','EXPIRED','ABORTED'))
  OR (OLD.phase='PATIENT_REVIEW' AND NEW.phase IN ('PROFESSIONAL_REVIEW','EXPIRED','ABORTED'))
  OR (OLD.phase='PROFESSIONAL_REVIEW' AND NEW.phase IN ('READY','REJECTED','EXPIRED'))
  OR (OLD.phase='READY' AND NEW.phase IN ('ATTEMPTED','EXPIRED'))
  OR (OLD.phase='ATTEMPTED' AND NEW.phase IN ('APPLIED','REJECTED','CONFLICT','UNKNOWN'))
  OR (OLD.phase='UNKNOWN' AND NEW.phase='APPLIED' AND OLD.kind='RESCHEDULE')) THEN
  RAISE EXCEPTION 'illegal change transition';
 END IF;
 IF OLD.attempted_at IS NOT NULL AND (NEW.attempted_at,NEW.write_intent_json,NEW.write_intent_sha256,NEW.state_json)
  IS DISTINCT FROM (OLD.attempted_at,OLD.write_intent_json,OLD.write_intent_sha256,OLD.state_json) THEN
  RAISE EXCEPTION 'attempt cannot be rewritten';
 END IF;
 IF OLD.attempted_at IS NULL AND NEW.attempted_at IS NOT NULL AND NOT
  (OLD.phase='READY' AND NEW.phase='ATTEMPTED' AND NEW.write_intent_json IS NOT NULL
   AND NEW.write_intent_sha256 IS NOT NULL AND NEW.state_json=OLD.state_json) THEN
  RAISE EXCEPTION 'attempt requires ready intent';
 END IF;
 IF NEW.attempted_at IS NOT NULL AND (
  NEW.write_intent_json->>'intent_sha256' IS DISTINCT FROM NEW.write_intent_sha256
  OR NEW.write_intent_json->>'change_id' IS DISTINCT FROM NEW.change_id
  OR NEW.write_intent_json->>'session_id' IS DISTINCT FROM NEW.session_id
  OR NEW.write_intent_json->>'kind' IS DISTINCT FROM NEW.kind
  OR NEW.write_intent_json->>'origin_sha256' IS DISTINCT FROM NEW.origin_sha256
  OR (NEW.write_intent_json->>'booking_revision')::bigint IS DISTINCT FROM NEW.booking_revision
  OR NEW.write_intent_json->>'booking_id' IS DISTINCT FROM NEW.intent_json->>'booking_id'
  OR NEW.write_intent_json->>'event_id' IS DISTINCT FROM NEW.intent_json->>'event_id'
  OR NEW.write_intent_json->>'calendar_id' IS DISTINCT FROM NEW.intent_json->>'calendar_id'
  OR NEW.write_intent_json->>'expected_etag' IS DISTINCT FROM NEW.intent_json->>'expected_etag'
  OR NEW.write_intent_json->>'expected_provider_fingerprint' IS DISTINCT FROM NEW.intent_json->>'expected_provider_fingerprint'
  OR (NEW.write_intent_json->>'old_starts_at')::timestamptz IS DISTINCT FROM (NEW.intent_json->>'old_starts_at')::timestamptz
  OR (NEW.write_intent_json->>'old_ends_at')::timestamptz IS DISTINCT FROM (NEW.intent_json->>'old_ends_at')::timestamptz
  OR (NEW.write_intent_json->>'expires_at')::timestamptz IS DISTINCT FROM NEW.expires_at) THEN
  RAISE EXCEPTION 'attempt intent must bind exact original request';
 END IF;
 IF NEW.phase='APPLIED' AND (NEW.result_json->>'state' IS DISTINCT FROM 'APPLIED'
  OR NEW.result_json->>'operation_sha256' IS DISTINCT FROM NEW.write_intent_sha256
  OR NEW.result_json->>'event_id' IS DISTINCT FROM NEW.intent_json->>'event_id'
  OR (NEW.result_json ?& ARRAY['state','event_id','etag','starts_at','ends_at','operation_sha256',
       'observed_at','provider_fingerprint']) IS NOT TRUE
  OR NEW.result_json->>'observed_at' IS NULL
  OR (NEW.kind='CANCEL' AND (NEW.result_json->>'starts_at' IS NOT NULL OR NEW.result_json->>'ends_at' IS NOT NULL))
  OR (NEW.kind='RESCHEDULE' AND (
    (NEW.result_json->>'provider_fingerprint' ~ '^[0-9a-f]{64}$') IS NOT TRUE
    OR (length(NEW.result_json->>'etag') BETWEEN 1 AND 512) IS NOT TRUE
    OR NEW.result_json->>'etag' ~ E'[\\r\\n]'
    OR NEW.write_intent_json->>'target_starts_at' IS NULL OR NEW.write_intent_json->>'target_ends_at' IS NULL
    OR (NEW.result_json->>'starts_at')::timestamptz IS DISTINCT FROM (NEW.write_intent_json->>'target_starts_at')::timestamptz
    OR (NEW.result_json->>'ends_at')::timestamptz IS DISTINCT FROM (NEW.write_intent_json->>'target_ends_at')::timestamptz))) THEN
  RAISE EXCEPTION 'applied result needs own identity';
 END IF;
 RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION nexus_v7_test.v8_booking_current_guard() RETURNS TRIGGER
LANGUAGE plpgsql AS $$
DECLARE claim nexus_v7_test.v8_session_booking_claims%ROWTYPE; op nexus_v7_test.v8_change_operations%ROWTYPE;
BEGIN
 IF TG_OP='DELETE' THEN RAISE EXCEPTION 'immutable booking projection'; END IF;
 IF TG_OP='INSERT' THEN
  SELECT * INTO claim FROM nexus_v7_test.v8_session_booking_claims WHERE session_id=NEW.session_id;
  IF NOT FOUND OR claim.status<>'CONFIRMED' OR claim.event_id<>NEW.event_id
   OR NEW.booking_id<>claim.run_id||':'||claim.operation_ref OR NEW.booking_revision<>0
   OR NEW.state<>'ACTIVE' OR NEW.source_change_id IS NOT NULL OR NEW.pending_change_id IS NOT NULL
   OR NEW.session_id='v8s-solo-20261119-a'
   OR NEW.origin_json->>'origin_sha256' IS DISTINCT FROM NEW.origin_sha256
   OR NEW.origin_json->>'session_id' IS DISTINCT FROM NEW.session_id
   OR NEW.origin_json->>'event_id' IS DISTINCT FROM NEW.event_id
   OR NEW.origin_json->>'calendar_id' IS DISTINCT FROM NEW.calendar_id
   OR NEW.starts_at IS DISTINCT FROM (NEW.origin_json->>'starts_at')::timestamptz
   OR NEW.ends_at IS DISTINCT FROM (NEW.origin_json->>'ends_at')::timestamptz THEN
   RAISE EXCEPTION 'verified original booking required';
  END IF;
  RETURN NEW;
 END IF;
 IF (NEW.session_id,NEW.origin_sha256,NEW.origin_json,NEW.booking_id,NEW.calendar_id,NEW.event_id,NEW.created_at)
  IS DISTINCT FROM (OLD.session_id,OLD.origin_sha256,OLD.origin_json,OLD.booking_id,OLD.calendar_id,OLD.event_id,OLD.created_at)
  OR OLD.state='CANCELLED' THEN RAISE EXCEPTION 'immutable booking origin'; END IF;
 IF NEW.booking_revision=OLD.booking_revision THEN
  IF (NEW.state,NEW.starts_at,NEW.ends_at,NEW.etag,NEW.provider_intent_sha256,NEW.source_change_id)
    IS DISTINCT FROM (OLD.state,OLD.starts_at,OLD.ends_at,OLD.etag,OLD.provider_intent_sha256,OLD.source_change_id)
    OR (OLD.pending_change_id IS NOT NULL AND NEW.pending_change_id IS NOT NULL
      AND OLD.pending_change_id<>NEW.pending_change_id) THEN
   RAISE EXCEPTION 'projection requires completed change';
  END IF;
  IF OLD.pending_change_id IS NOT NULL AND NEW.pending_change_id IS NULL AND NOT EXISTS
   (SELECT 1 FROM nexus_v7_test.v8_change_operations WHERE change_id=OLD.pending_change_id
     AND phase IN ('REJECTED','CONFLICT','EXPIRED','ABORTED')) THEN
   RAISE EXCEPTION 'pending effect cannot be discarded';
  END IF;
  IF OLD.pending_change_id IS NULL AND NEW.pending_change_id IS NOT NULL AND NOT EXISTS
   (SELECT 1 FROM nexus_v7_test.v8_change_operations WHERE change_id=NEW.pending_change_id
     AND session_id=NEW.session_id AND booking_revision=NEW.booking_revision
     AND phase IN ('CANCEL_REVIEW','OFFERED')) THEN
   RAISE EXCEPTION 'pending change must belong to current booking';
  END IF;
 ELSE
  SELECT * INTO op FROM nexus_v7_test.v8_change_operations WHERE change_id=OLD.pending_change_id;
  IF NEW.booking_revision<>OLD.booking_revision+1 OR NOT FOUND OR op.phase<>'APPLIED'
   OR op.booking_revision<>OLD.booking_revision OR NEW.source_change_id<>op.change_id
   OR NEW.pending_change_id IS NOT NULL
   OR (op.kind='CANCEL' AND (NEW.state<>'CANCELLED' OR NEW.starts_at<>OLD.starts_at OR NEW.ends_at<>OLD.ends_at
     OR NEW.etag IS DISTINCT FROM OLD.etag OR NEW.provider_intent_sha256 IS DISTINCT FROM OLD.provider_intent_sha256))
   OR (op.kind='RESCHEDULE' AND (NEW.state<>'ACTIVE'
     OR NEW.starts_at IS DISTINCT FROM (op.result_json->>'starts_at')::timestamptz
     OR NEW.ends_at IS DISTINCT FROM (op.result_json->>'ends_at')::timestamptz
     OR NEW.etag IS DISTINCT FROM op.result_json->>'etag'
     OR NEW.provider_intent_sha256 IS DISTINCT FROM op.result_json->>'provider_fingerprint')) THEN
   RAISE EXCEPTION 'projection/result mismatch';
  END IF;
 END IF;
 RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION nexus_v7_test.v8_change_outbox_once() RETURNS TRIGGER
LANGUAGE plpgsql AS $$ BEGIN
 IF TG_OP='DELETE' OR (to_jsonb(NEW)-ARRAY['state','provider_id','attempted_at','completed_at'])
  IS DISTINCT FROM (to_jsonb(OLD)-ARRAY['state','provider_id','attempted_at','completed_at']) THEN
  RAISE EXCEPTION 'immutable change message'; END IF;
 IF NOT ((OLD.state='PLANNED' AND NEW.state='ATTEMPTED' AND OLD.attempted_at IS NULL AND NEW.attempted_at IS NOT NULL)
  OR (OLD.state='ATTEMPTED' AND NEW.state IN ('ACCEPTED','REJECTED','UNKNOWN') AND NEW.attempted_at=OLD.attempted_at))
  THEN RAISE EXCEPTION 'change message attempted once'; END IF;
 RETURN NEW;
END $$;

DROP TRIGGER IF EXISTS v8_booking_current_guard ON nexus_v7_test.v8_booking_current;
CREATE TRIGGER v8_booking_current_guard BEFORE INSERT OR UPDATE OR DELETE ON nexus_v7_test.v8_booking_current
 FOR EACH ROW EXECUTE FUNCTION nexus_v7_test.v8_booking_current_guard();
DROP TRIGGER IF EXISTS v8_change_operation_guard ON nexus_v7_test.v8_change_operations;
CREATE TRIGGER v8_change_operation_guard BEFORE INSERT OR UPDATE OR DELETE ON nexus_v7_test.v8_change_operations
 FOR EACH ROW EXECUTE FUNCTION nexus_v7_test.v8_change_operation_guard();
DROP TRIGGER IF EXISTS v8_change_inbox_immutable ON nexus_v7_test.v8_change_inbox;
CREATE TRIGGER v8_change_inbox_immutable BEFORE UPDATE OR DELETE ON nexus_v7_test.v8_change_inbox
 FOR EACH ROW EXECUTE FUNCTION nexus_v7_test.v8_change_immutable_history();
DROP TRIGGER IF EXISTS v8_change_events_immutable ON nexus_v7_test.v8_change_events;
CREATE TRIGGER v8_change_events_immutable BEFORE UPDATE OR DELETE ON nexus_v7_test.v8_change_events
 FOR EACH ROW EXECUTE FUNCTION nexus_v7_test.v8_change_immutable_history();
DROP TRIGGER IF EXISTS v8_change_outbox_once ON nexus_v7_test.v8_change_outbox;
CREATE TRIGGER v8_change_outbox_once BEFORE UPDATE OR DELETE ON nexus_v7_test.v8_change_outbox
 FOR EACH ROW EXECUTE FUNCTION nexus_v7_test.v8_change_outbox_once();

REVOKE ALL ON nexus_v7_test.v8_booking_current,nexus_v7_test.v8_change_operations,
 nexus_v7_test.v8_change_inbox,nexus_v7_test.v8_change_events,nexus_v7_test.v8_change_outbox FROM PUBLIC,nexus_v6_runtime;
REVOKE ALL ON FUNCTION nexus_v7_test.v8_change_immutable_history(),nexus_v7_test.v8_change_operation_guard(),
 nexus_v7_test.v8_booking_current_guard(),nexus_v7_test.v8_change_outbox_once() FROM PUBLIC,nexus_v6_runtime;

-- Receiver-only identity routing; no raw input, actions, result or origin evidence.
CREATE OR REPLACE VIEW nexus_v7_test.v8_change_receipt_routes WITH (security_barrier=true) AS
 SELECT o.provider_id,p.session_id,p.intent_json->>'clinic_id' AS clinic_id,
        p.intent_json->>'phone_id' AS phone_id,o.payload_json->>'to' AS recipient
 FROM nexus_v7_test.v8_change_outbox o JOIN nexus_v7_test.v8_change_operations p USING(change_id)
 WHERE o.state='ACCEPTED' AND o.provider_id IS NOT NULL;
REVOKE ALL ON nexus_v7_test.v8_change_receipt_routes FROM PUBLIC,nexus_v6_runtime;
GRANT SELECT ON nexus_v7_test.v8_change_receipt_routes TO nexus_v6_runtime;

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
 -- Reserve a freed slot for its eligible cohort even before an offer exists.
 -- This is deliberately conservative: a direct legacy claim must not win
 -- merely because a clinical-priority attempt has not committed yet.
 IF EXISTS(
   SELECT 1 FROM nexus_v7_test.v8_change_events e
   JOIN nexus_v7_test.v8_change_operations o USING(change_id)
   JOIN nexus_v7_test.v8_session_sessions source ON source.session_id=o.session_id
   JOIN nexus_v7_test.v8_session_sessions s
     ON s.clinic_id=NEW.clinic_id AND s.calendar_id=NEW.calendar_id
    AND s.binding_json->>'professional_id'=e.data_json->>'professional_id'
    AND s.binding_json->>'unit_id'=e.data_json->>'unit_id'
    AND s.binding_json->>'phone_id'=source.binding_json->>'phone_id'
    AND s.binding_json->>'professional_sender'=source.binding_json->>'professional_sender'
   WHERE e.event_kind='SLOT_FREED' AND e.event_ref='slot-release'
     AND o.kind='CANCEL' AND o.phase='APPLIED'
     AND e.data_json->>'clinic_id'=NEW.clinic_id
     AND e.data_json->>'calendar_id'=NEW.calendar_id
     AND e.data_json->>'original_slot_id'=NEW.slot_id
     AND (e.data_json->>'starts_at')::timestamptz>clock_timestamp()+interval '10 minutes'
     AND (e.data_json->>'ends_at')::timestamptz<=clock_timestamp()+interval '2 days'
     AND NOT EXISTS(SELECT 1 FROM nexus_v7_test.v8_slot_waitlist_offers w WHERE w.change_id=e.change_id)
     AND s.session_id<>'v8s-solo-20261119-a'
     AND s.sender_digest<>source.sender_digest AND s.phase='NEEDS_OFFER'
     AND s.origin_kind='FRESH_INTAKE' AND s.self_review_approved
     AND s.state_json->>'access_status'='NO_FREE_TEST_SLOTS'
     AND COALESCE(s.state_json->>'initial_query_only','false')<>'true'
     AND (s.state_json->>'last_user_at')::timestamptz>clock_timestamp()-interval '24 hours'
     AND s.expires_at>clock_timestamp()+interval '5 minutes'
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
