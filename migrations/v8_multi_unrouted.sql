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
  state TEXT NOT NULL CHECK (state IN ('WAIT_CAPACITY','DEAD_LETTER','RECOVERED')),
  reason TEXT NOT NULL CHECK (reason IN ('CAPACITY','EXPIRED','DENIED')),
  retry_at TIMESTAMPTZ,
  notice_state TEXT NOT NULL DEFAULT 'PENDING' CHECK (notice_state IN ('PENDING','ATTEMPTED','ACCEPTED','UNKNOWN','REJECTED')),
  created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
  CHECK ((state='WAIT_CAPACITY') = (retry_at IS NOT NULL))
);
CREATE INDEX IF NOT EXISTS v8_multi_recovery_retry
  ON nexus_v7_test.v8_multi_unrouted_recovery(retry_at) WHERE state='WAIT_CAPACITY';

REVOKE ALL ON nexus_v7_test.v8_multi_unrouted_inbox,nexus_v7_test.v8_multi_unrouted_done,
  nexus_v7_test.v8_multi_unrouted_recovery,nexus_v7_test.v8_multi_unrouted_receipts
  FROM PUBLIC,nexus_v6_runtime;
GRANT INSERT ON nexus_v7_test.v8_multi_unrouted_inbox,nexus_v7_test.v8_multi_unrouted_receipts TO nexus_v6_runtime;
COMMIT;
