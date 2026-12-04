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
  raw_body BYTEA NOT NULL CHECK (octet_length(raw_body) BETWEEN 1 AND 16384),
  signature TEXT NOT NULL CHECK (signature ~ '^sha256=[0-9a-f]{64}$'),
  message_at TIMESTAMPTZ NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX IF NOT EXISTS v8_multi_unrouted_by_sender
  ON nexus_v7_test.v8_multi_unrouted_inbox (sender_digest, message_at, event_digest);

-- Owner-only bookkeeping: what the worker did with each queued message. Rows are never read by the receiver.
CREATE TABLE IF NOT EXISTS nexus_v7_test.v8_multi_unrouted_done (
  event_digest TEXT PRIMARY KEY REFERENCES nexus_v7_test.v8_multi_unrouted_inbox(event_digest),
  outcome TEXT NOT NULL CHECK (outcome IN ('OPENED','ROUTED','EXPIRED','CAPPED','DENIED')),
  intake_id TEXT,
  done_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);

REVOKE ALL ON nexus_v7_test.v8_multi_unrouted_inbox,nexus_v7_test.v8_multi_unrouted_done
  FROM PUBLIC,nexus_v6_runtime;
GRANT INSERT ON nexus_v7_test.v8_multi_unrouted_inbox TO nexus_v6_runtime;
COMMIT;
