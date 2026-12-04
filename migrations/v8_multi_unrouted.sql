-- V8 multi-patient: append-only mailbox for the FIRST message of a sender with no attendance yet.
--
-- The public receiver runs as nexus_v6_runtime and must stay unable to create attendances.
-- It may only INSERT signed bytes here. The private worker (owner role) opens the attendance
-- and moves the message into the normal intake inbox. Nothing here is readable or updatable
-- by the receiver role. Apply with the owner role only; this file grants nothing else.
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
-- Upgrade existing installations as well as fresh ones. Exact replay uses a
-- generated digest of the signed bytes; a different envelope with the same
-- provider identity must hit the original primary key, not the replay arbiter.
ALTER TABLE nexus_v7_test.v8_multi_unrouted_inbox
  DROP CONSTRAINT IF EXISTS v8_multi_unrouted_inbox_raw_body_check,
  ADD CONSTRAINT v8_multi_unrouted_inbox_raw_body_check CHECK (octet_length(raw_body) BETWEEN 1 AND 32768);
ALTER TABLE nexus_v7_test.v8_multi_unrouted_inbox
  ADD COLUMN IF NOT EXISTS raw_sha256 TEXT GENERATED ALWAYS AS (encode(sha256(raw_body),'hex')) STORED;
ALTER TABLE nexus_v7_test.v8_multi_unrouted_inbox
  DROP CONSTRAINT IF EXISTS v8_multi_unrouted_exact_replay;
-- Store the signed envelope fingerprint before inserting the canonical inbox row.
-- Different content for one identity is rejected by the primary key in the
-- canonical inbox via a regular INSERT; exact replay is recognized by the
-- separate receipt table with an untargeted ON CONFLICT DO NOTHING.
CREATE TABLE IF NOT EXISTS nexus_v7_test.v8_multi_unrouted_receipts (
  event_digest TEXT NOT NULL CHECK (event_digest ~ '^[0-9a-f]{64}

CREATE INDEX IF NOT EXISTS v8_multi_unrouted_by_sender
  ON nexus_v7_test.v8_multi_unrouted_inbox (sender_digest, message_at, event_digest);

-- Owner-only bookkeeping: what the worker did with each queued message. Rows are never read by the receiver.
CREATE TABLE IF NOT EXISTS nexus_v7_test.v8_multi_unrouted_done (
  event_digest TEXT PRIMARY KEY REFERENCES nexus_v7_test.v8_multi_unrouted_inbox(event_digest),
  outcome TEXT NOT NULL CHECK (outcome IN ('OPENED','ROUTED','EXPIRED','CAPPED','DENIED')),
  intake_id TEXT,
  done_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);

-- Durable wait/dead-letter queue: original signed bytes remain in the inbox.
-- No notification is represented as delivered until separately verified.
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
  ON nexus_v7_test.v8_multi_unrouted_recovery (retry_at) WHERE state='WAIT_CAPACITY';

REVOKE ALL ON nexus_v7_test.v8_multi_unrouted_inbox,nexus_v7_test.v8_multi_unrouted_done,
  nexus_v7_test.v8_multi_unrouted_recovery
  FROM PUBLIC,nexus_v6_runtime;
GRANT INSERT ON nexus_v7_test.v8_multi_unrouted_inbox TO nexus_v6_runtime;
COMMIT;
),
  raw_sha256 TEXT NOT NULL CHECK (raw_sha256 ~ '^[0-9a-f]{64}

CREATE INDEX IF NOT EXISTS v8_multi_unrouted_by_sender
  ON nexus_v7_test.v8_multi_unrouted_inbox (sender_digest, message_at, event_digest);

-- Owner-only bookkeeping: what the worker did with each queued message. Rows are never read by the receiver.
CREATE TABLE IF NOT EXISTS nexus_v7_test.v8_multi_unrouted_done (
  event_digest TEXT PRIMARY KEY REFERENCES nexus_v7_test.v8_multi_unrouted_inbox(event_digest),
  outcome TEXT NOT NULL CHECK (outcome IN ('OPENED','ROUTED','EXPIRED','CAPPED','DENIED')),
  intake_id TEXT,
  done_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);

-- Durable wait/dead-letter queue: original signed bytes remain in the inbox.
-- No notification is represented as delivered until separately verified.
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
  ON nexus_v7_test.v8_multi_unrouted_recovery (retry_at) WHERE state='WAIT_CAPACITY';

REVOKE ALL ON nexus_v7_test.v8_multi_unrouted_inbox,nexus_v7_test.v8_multi_unrouted_done,
  nexus_v7_test.v8_multi_unrouted_recovery
  FROM PUBLIC,nexus_v6_runtime;
GRANT INSERT ON nexus_v7_test.v8_multi_unrouted_inbox TO nexus_v6_runtime;
COMMIT;
),
  PRIMARY KEY(event_digest,raw_sha256),
  FOREIGN KEY(event_digest) REFERENCES nexus_v7_test.v8_multi_unrouted_inbox(event_digest) DEFERRABLE INITIALLY DEFERRED
);
INSERT INTO nexus_v7_test.v8_multi_unrouted_receipts(event_digest,raw_sha256)
  SELECT event_digest,raw_sha256 FROM nexus_v7_test.v8_multi_unrouted_inbox
  ON CONFLICT DO NOTHING;
REVOKE ALL ON nexus_v7_test.v8_multi_unrouted_receipts FROM PUBLIC,nexus_v6_runtime;
GRANT INSERT ON nexus_v7_test.v8_multi_unrouted_receipts TO nexus_v6_runtime;

CREATE INDEX IF NOT EXISTS v8_multi_unrouted_by_sender
  ON nexus_v7_test.v8_multi_unrouted_inbox (sender_digest, message_at, event_digest);

-- Owner-only bookkeeping: what the worker did with each queued message. Rows are never read by the receiver.
CREATE TABLE IF NOT EXISTS nexus_v7_test.v8_multi_unrouted_done (
  event_digest TEXT PRIMARY KEY REFERENCES nexus_v7_test.v8_multi_unrouted_inbox(event_digest),
  outcome TEXT NOT NULL CHECK (outcome IN ('OPENED','ROUTED','EXPIRED','CAPPED','DENIED')),
  intake_id TEXT,
  done_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);

-- Durable wait/dead-letter queue: original signed bytes remain in the inbox.
-- No notification is represented as delivered until separately verified.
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
  ON nexus_v7_test.v8_multi_unrouted_recovery (retry_at) WHERE state='WAIT_CAPACITY';

REVOKE ALL ON nexus_v7_test.v8_multi_unrouted_inbox,nexus_v7_test.v8_multi_unrouted_done,
  nexus_v7_test.v8_multi_unrouted_recovery
  FROM PUBLIC,nexus_v6_runtime;
GRANT INSERT ON nexus_v7_test.v8_multi_unrouted_inbox TO nexus_v6_runtime;
COMMIT;
