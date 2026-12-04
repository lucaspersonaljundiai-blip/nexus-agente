-- Owner-only V8 first-message mailbox and durable recovery.
-- Public receiver has INSERT only on inbox and exact replay receipts.
BEGIN;

CREATE TABLE IF NOT EXISTS nexus_v7_test.v8_multi_unrouted_inbox (
  event_digest TEXT PRIMARY KEY CHECK (event_digest ~ '^[0-9a-f]{64}$'),
  clinic_id TEXT NOT NULL CHECK (length(clinic_id) BETWEEN 1 AND 200),
  sender_digest TEXT NOT NULL CHECK (sender_digest ~ '^[0-9a-f]{64}$'),
  phone_id TEXT NOT NULL CHECK (phone_id ~ '^[0-9]{5,40}$'),
  raw_body BYTEA NOT NULL CHECK (octet_length(raw_body) BETWEEN 1 AND 32768),
  signature TEXT NOT NULL CHECK (signature ~ '^sha256=[0-9a-f]{64}$'),
  message_at TIMESTAMPTZ NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
ALTER TABLE nexus_v7_test.v8_multi_unrouted_inbox
  DROP CONSTRAINT IF EXISTS v8_multi_unrouted_inbox_raw_body_check,
  ADD CONSTRAINT v8_multi_unrouted_inbox_raw_body_check CHECK (octet_length(raw_body) BETWEEN 1 AND 32768);
ALTER TABLE nexus_v7_test.v8_multi_unrouted_inbox
  ADD COLUMN IF NOT EXISTS raw_sha256 TEXT GENERATED ALWAYS AS (encode(sha256(raw_body),'hex')) STORED;
-- Keep the replay identity and digest, but permit owner-only pruning of
-- redundant raw bytes once a matching immutable intake copy is verified.
ALTER TABLE nexus_v7_test.v8_multi_unrouted_inbox
  ALTER COLUMN raw_sha256 DROP EXPRESSION IF EXISTS,
  ALTER COLUMN raw_sha256 SET NOT NULL,
  ALTER COLUMN raw_body DROP NOT NULL,
  ALTER COLUMN signature DROP NOT NULL,
  ADD COLUMN IF NOT EXISTS archived_at TIMESTAMPTZ;
ALTER TABLE nexus_v7_test.v8_multi_unrouted_inbox
  DROP CONSTRAINT IF EXISTS v8_multi_unrouted_archive_guard,
  ADD CONSTRAINT v8_multi_unrouted_archive_guard CHECK (
    (archived_at IS NULL AND raw_body IS NOT NULL AND signature IS NOT NULL
     AND raw_sha256=encode(sha256(raw_body),'hex'))
    OR (archived_at IS NOT NULL AND raw_body IS NULL AND signature IS NULL)
  );
CREATE OR REPLACE FUNCTION nexus_v7_test.v8_multi_unrouted_fingerprint()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,pg_temp AS $$
BEGIN
  IF NEW.archived_at IS NOT NULL OR NEW.raw_body IS NULL OR NEW.signature IS NULL THEN
    RAISE EXCEPTION 'v8_signed_envelope_required' USING ERRCODE='23514';
  END IF;
  NEW.raw_sha256 := encode(sha256(NEW.raw_body),'hex');
  RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION nexus_v7_test.v8_multi_unrouted_fingerprint() FROM PUBLIC,nexus_v6_runtime;
DROP TRIGGER IF EXISTS v8_multi_unrouted_fingerprint ON nexus_v7_test.v8_multi_unrouted_inbox;
CREATE TRIGGER v8_multi_unrouted_fingerprint BEFORE INSERT ON nexus_v7_test.v8_multi_unrouted_inbox
  FOR EACH ROW EXECUTE FUNCTION nexus_v7_test.v8_multi_unrouted_fingerprint();
CREATE UNIQUE INDEX IF NOT EXISTS v8_multi_unrouted_content_key
  ON nexus_v7_test.v8_multi_unrouted_inbox(event_digest,raw_sha256);
CREATE INDEX IF NOT EXISTS v8_multi_unrouted_by_sender
  ON nexus_v7_test.v8_multi_unrouted_inbox(sender_digest,message_at,event_digest);

-- Exact duplicates can be detected without SELECT or UPDATE permission.
-- A receipt cannot survive without its matching durable signed envelope.
CREATE TABLE IF NOT EXISTS nexus_v7_test.v8_multi_unrouted_receipts (
  event_digest TEXT NOT NULL CHECK (event_digest ~ '^[0-9a-f]{64}$'),
  raw_sha256 TEXT NOT NULL CHECK (raw_sha256 ~ '^[0-9a-f]{64}$'),
  PRIMARY KEY(event_digest,raw_sha256),
  FOREIGN KEY(event_digest,raw_sha256) REFERENCES nexus_v7_test.v8_multi_unrouted_inbox(event_digest,raw_sha256)
    DEFERRABLE INITIALLY DEFERRED
);
INSERT INTO nexus_v7_test.v8_multi_unrouted_receipts(event_digest,raw_sha256)
  SELECT event_digest,raw_sha256 FROM nexus_v7_test.v8_multi_unrouted_inbox ON CONFLICT DO NOTHING;

CREATE TABLE IF NOT EXISTS nexus_v7_test.v8_multi_unrouted_done (
  event_digest TEXT PRIMARY KEY REFERENCES nexus_v7_test.v8_multi_unrouted_inbox(event_digest),
  outcome TEXT NOT NULL CHECK (outcome IN ('OPENED','ROUTED','EXPIRED','CAPPED','DENIED')),
  intake_id TEXT,
  done_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);

CREATE TABLE IF NOT EXISTS nexus_v7_test.v8_multi_unrouted_recovery (
  event_digest TEXT PRIMARY KEY REFERENCES nexus_v7_test.v8_multi_unrouted_inbox(event_digest),
  state TEXT NOT NULL CHECK (state IN ('WAIT_CAPACITY','WAIT_RETRY','DEAD_LETTER','RECOVERED')),
  reason TEXT NOT NULL CHECK (reason IN ('CAPACITY','EXPIRED','DENIED','ROUTING_FAILED','ROUTING_UNKNOWN')),
  retry_at TIMESTAMPTZ,
  notice_state TEXT NOT NULL DEFAULT 'PENDING' CHECK (notice_state IN ('PENDING','ATTEMPTED','ACCEPTED','UNKNOWN','REJECTED')),
  created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
  attempt_count INTEGER NOT NULL DEFAULT 0 CHECK (attempt_count BETWEEN 0 AND 3),
  CHECK ((state IN ('WAIT_CAPACITY','WAIT_RETRY')) = (retry_at IS NOT NULL))
);
ALTER TABLE nexus_v7_test.v8_multi_unrouted_recovery
  ADD COLUMN IF NOT EXISTS attempt_count INTEGER NOT NULL DEFAULT 0 CHECK (attempt_count BETWEEN 0 AND 3);
ALTER TABLE nexus_v7_test.v8_multi_unrouted_recovery
  DROP CONSTRAINT IF EXISTS v8_multi_unrouted_recovery_state_check,
  DROP CONSTRAINT IF EXISTS v8_multi_unrouted_recovery_reason_check,
  DROP CONSTRAINT IF EXISTS v8_multi_unrouted_recovery_check,
  ADD CONSTRAINT v8_multi_unrouted_recovery_state_check CHECK (state IN ('WAIT_CAPACITY','WAIT_RETRY','DEAD_LETTER','RECOVERED')),
  ADD CONSTRAINT v8_multi_unrouted_recovery_reason_check CHECK (reason IN ('CAPACITY','EXPIRED','DENIED','ROUTING_FAILED','ROUTING_UNKNOWN')),
  ADD CONSTRAINT v8_multi_unrouted_recovery_check CHECK ((state IN ('WAIT_CAPACITY','WAIT_RETRY')) = (retry_at IS NOT NULL));
-- Old CAPPED outcomes remain historical facts; their signed bodies become
-- visible in the owner-only DLQ, without manufacturing new authorizations.
INSERT INTO nexus_v7_test.v8_multi_unrouted_recovery(event_digest,state,reason)
  SELECT event_digest,'DEAD_LETTER','CAPACITY' FROM nexus_v7_test.v8_multi_unrouted_done
  WHERE outcome='CAPPED' ON CONFLICT DO NOTHING;
CREATE INDEX IF NOT EXISTS v8_multi_recovery_retry
  ON nexus_v7_test.v8_multi_unrouted_recovery(retry_at) WHERE state='WAIT_CAPACITY';
CREATE INDEX IF NOT EXISTS v8_multi_recovery_routing_retry ON nexus_v7_test.v8_multi_unrouted_recovery(retry_at) WHERE state='WAIT_RETRY';

REVOKE ALL ON nexus_v7_test.v8_multi_unrouted_inbox,nexus_v7_test.v8_multi_unrouted_done,
  nexus_v7_test.v8_multi_unrouted_recovery,nexus_v7_test.v8_multi_unrouted_receipts
  FROM PUBLIC,nexus_v6_runtime;
GRANT INSERT ON nexus_v7_test.v8_multi_unrouted_inbox,nexus_v7_test.v8_multi_unrouted_receipts TO nexus_v6_runtime;

-- Indexed cross-attendance lookup, without a text/time-bucket dedupe.
CREATE INDEX IF NOT EXISTS v8_intake_event_history ON nexus_v7_test.v8_intake_inbox(event_digest);
CREATE INDEX IF NOT EXISTS v8_session_event_history ON nexus_v7_test.v8_session_inbox(event_digest);

-- The restricted webhook may ask only whether its already-authenticated
-- envelope matches the durable mailbox. It gets no body, route or identity.
-- All callers serialize by event digest before this check and their insert.
CREATE OR REPLACE FUNCTION nexus_v7_test.v8_mailbox_replay_status(
  event_key TEXT, body_hash TEXT, clinic_key TEXT, sender_key TEXT, phone_key TEXT
) RETURNS TEXT LANGUAGE sql STABLE SECURITY DEFINER
SET search_path=pg_catalog,pg_temp AS $receipt$
 SELECT COALESCE((
   SELECT CASE WHEN (u.raw_sha256,u.clinic_id,u.sender_digest,u.phone_id)=
                    (body_hash,clinic_key,sender_key,phone_key)
                    THEN 'MATCH' ELSE 'CONFLICT' END
   FROM nexus_v7_test.v8_multi_unrouted_inbox u WHERE u.event_digest=event_key
 ),'NOT_FOUND')
$receipt$;
REVOKE ALL ON FUNCTION nexus_v7_test.v8_mailbox_replay_status(TEXT,TEXT,TEXT,TEXT,TEXT) FROM PUBLIC,nexus_v6_runtime;
GRANT EXECUTE ON FUNCTION nexus_v7_test.v8_mailbox_replay_status(TEXT,TEXT,TEXT,TEXT,TEXT) TO nexus_v6_runtime;


-- Owner-only review journal. Raw signed messages remain in their inboxes.
-- A worker failure survives process restarts, without replaying provider I/O.
CREATE TABLE IF NOT EXISTS nexus_v7_test.v8_attendance_review (
 attendance_id TEXT PRIMARY KEY,
 kind TEXT NOT NULL CHECK(kind IN ('INTAKE','SESSION')),
 clinic_id TEXT NOT NULL,
 calendar_id TEXT NOT NULL,
 phone_id TEXT NOT NULL,
 failure_code TEXT NOT NULL CHECK(failure_code ~ '^[A-Za-z0-9_]{1,64}$'),
 created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
CREATE TABLE IF NOT EXISTS nexus_v7_test.v8_expired_intake_review (
 intake_id TEXT NOT NULL,
 event_digest TEXT NOT NULL,
 reason TEXT NOT NULL DEFAULT 'INTAKE_EXPIRED' CHECK(reason='INTAKE_EXPIRED'),
 created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(intake_id,event_digest),
 FOREIGN KEY(intake_id,event_digest) REFERENCES nexus_v7_test.v8_intake_inbox(intake_id,event_digest)
);
ALTER TABLE nexus_v7_test.v8_expired_intake_review DROP CONSTRAINT IF EXISTS v8_expired_intake_review_reason_check;
ALTER TABLE nexus_v7_test.v8_expired_intake_review ADD CONSTRAINT v8_expired_intake_review_reason_check
 CHECK(reason IN ('INTAKE_EXPIRED','PROMOTED_INTAKE_UNCONSUMED'));
REVOKE ALL ON nexus_v7_test.v8_attendance_review,nexus_v7_test.v8_expired_intake_review FROM PUBLIC,nexus_v6_runtime;

-- A committed attempt precedes execution; a crash leaves an owner-only hold.
CREATE TABLE IF NOT EXISTS nexus_v7_test.v8_attendance_attempt (
 attendance_id TEXT PRIMARY KEY,
 kind TEXT NOT NULL CHECK(kind IN ('INTAKE','SESSION')),
 clinic_id TEXT NOT NULL,
 calendar_id TEXT NOT NULL,
 phone_id TEXT NOT NULL,
 attempt_id TEXT NOT NULL CHECK(attempt_id ~ '^[0-9a-f]{32}
 created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX IF NOT EXISTS v8_attendance_attempt_scope_idx
 ON nexus_v7_test.v8_attendance_attempt(clinic_id,calendar_id,phone_id,attendance_id);
REVOKE ALL ON nexus_v7_test.v8_attendance_attempt FROM PUBLIC,nexus_v6_runtime;
COMMIT;
),
 created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX IF NOT EXISTS v8_attendance_attempt_scope_idx
 ON nexus_v7_test.v8_attendance_attempt(clinic_id,calendar_id,phone_id,attendance_id);
REVOKE ALL ON nexus_v7_test.v8_attendance_attempt FROM PUBLIC,nexus_v6_runtime;
COMMIT;
