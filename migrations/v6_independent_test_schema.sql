-- V6 isolated TEST schema. REVIEW AND APPLY MANUALLY to a disposable
-- PostgreSQL database inside the private Render network. No application
-- import or patient webhook should ever execute this DDL.
BEGIN;
CREATE SCHEMA IF NOT EXISTS nexus_v6_test;
REVOKE ALL ON SCHEMA nexus_v6_test FROM PUBLIC;

CREATE TABLE IF NOT EXISTS nexus_v6_test.runs (
  run_id TEXT PRIMARY KEY CHECK (run_id ~ '^nia-v6-[a-z0-9][a-z0-9-]{4,80}$'),
  clinic_id TEXT NOT NULL,
  calendar_id TEXT NOT NULL,
  opens_at TIMESTAMPTZ NOT NULL,
  closes_at TIMESTAMPTZ NOT NULL,
  authority_until TIMESTAMPTZ NOT NULL,
  fence_state TEXT NOT NULL CHECK (fence_state IN ('READY','RUNNING','HOLD','CLOSED')),
  relay_enabled BOOLEAN NOT NULL DEFAULT FALSE,
  consent_current BOOLEAN NOT NULL DEFAULT FALSE,
  calendar_exclusive BOOLEAN NOT NULL DEFAULT FALSE,
  created_at TIMESTAMPTZ NOT NULL DEFAULT CLOCK_TIMESTAMP(),
  CHECK (opens_at < closes_at AND closes_at <= authority_until),
  CHECK (lower(calendar_id) NOT IN ('primary','default','principal','personal'))
);

-- Exactly one non-closed V6 run can own a clinic's test calendar.
-- HOLD is intentionally included: an unknown remote Google effect must be
-- reconciled before the calendar may be reused by a new V6 test. This does
-- not reference V5 tables or block a separate exclusive V6 test calendar.
CREATE UNIQUE INDEX IF NOT EXISTS v6_one_unclosed_run_per_calendar
  ON nexus_v6_test.runs (clinic_id, calendar_id)
  WHERE fence_state IN ('READY', 'RUNNING', 'HOLD');

-- A narrow SECURITY DEFINER reader holds a row SHARE lock throughout
-- the caller's current SQL transaction. This lets the runtime role verify
-- consent/expiry without INSERT/UPDATE privileges on the protected runs table.
-- Functions are default-executable by PUBLIC in PostgreSQL: revoke it.
CREATE OR REPLACE FUNCTION nexus_v6_test.locked_run_state(p_run_id TEXT)
RETURNS TABLE (
  clinic_id TEXT,
  calendar_id TEXT,
  opens_at TIMESTAMPTZ,
  closes_at TIMESTAMPTZ,
  authority_until TIMESTAMPTZ,
  fence_state TEXT,
  relay_enabled BOOLEAN,
  consent_current BOOLEAN,
  calendar_exclusive BOOLEAN,
  checked_at TIMESTAMPTZ
)
LANGUAGE SQL
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
  SELECT r.clinic_id, r.calendar_id, r.opens_at, r.closes_at,
         r.authority_until, r.fence_state, r.relay_enabled,
         r.consent_current, r.calendar_exclusive, CLOCK_TIMESTAMP()
  FROM nexus_v6_test.runs AS r
  WHERE r.run_id = p_run_id
  FOR SHARE OF r
$$;
REVOKE ALL ON FUNCTION nexus_v6_test.locked_run_state(TEXT) FROM PUBLIC;

CREATE TABLE IF NOT EXISTS nexus_v6_test.bookings (
  run_id TEXT NOT NULL REFERENCES nexus_v6_test.runs(run_id),
  clinic_id TEXT NOT NULL,
  calendar_id TEXT NOT NULL,
  operation_ref TEXT NOT NULL,
  slot_id TEXT NOT NULL,
  state TEXT NOT NULL CHECK
    (state IN ('CLAIMED','WRITE_ATTEMPTED','CONFIRMED','PENDING_RECONCILIATION')),
  write_attempted_at TIMESTAMPTZ,
  event_id TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT CLOCK_TIMESTAMP(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT CLOCK_TIMESTAMP(),
  PRIMARY KEY (run_id, operation_ref),
  UNIQUE (clinic_id, calendar_id, slot_id),
  CHECK ((state <> 'CONFIRMED') OR (event_id IS NOT NULL)),
  CHECK ((state <> 'WRITE_ATTEMPTED') OR (write_attempted_at IS NOT NULL))
);
REVOKE ALL ON TABLE nexus_v6_test.runs FROM PUBLIC;
REVOKE ALL ON TABLE nexus_v6_test.bookings FROM PUBLIC;

-- Active provider calls require an explicit durable lease; expiry does not
-- silently turn an in-flight external request into a confirmed STOP.
CREATE TABLE IF NOT EXISTS nexus_v6_test.leases (
  run_id TEXT NOT NULL REFERENCES nexus_v6_test.runs(run_id),
  lease_ref TEXT NOT NULL,
  state TEXT NOT NULL CHECK (state IN ('ACTIVE', 'RELEASED')),
  created_at TIMESTAMPTZ NOT NULL DEFAULT CLOCK_TIMESTAMP(),
  released_at TIMESTAMPTZ,
  PRIMARY KEY (run_id, lease_ref),
  CHECK ((state = 'ACTIVE' AND released_at IS NULL)
       OR (state = 'RELEASED' AND released_at IS NOT NULL))
);
REVOKE ALL ON TABLE nexus_v6_test.leases FROM PUBLIC;
-- Keep the existing V6 offer/menu logic; this table only persists its
-- immutable snapshot and the two distinct authenticated selection steps.
-- Event digests are one-way HMACs, not WhatsApp message IDs.
CREATE TABLE IF NOT EXISTS nexus_v6_test.offers (
  run_id TEXT NOT NULL REFERENCES nexus_v6_test.runs(run_id),
  clinic_id TEXT NOT NULL,
  sender_digest TEXT NOT NULL CHECK (sender_digest ~ '^[0-9a-f]{64}$'),
  offer_ref TEXT NOT NULL,
  expires_at TIMESTAMPTZ NOT NULL,
  options_json JSONB NOT NULL,
  state TEXT NOT NULL DEFAULT 'OFFERED'
    CHECK (state IN ('OFFERED','SELECTED','CONFIRMED')),
  selected_slot TEXT,
  selection_event_digest TEXT UNIQUE,
  confirmation_event_digest TEXT UNIQUE,
  created_at TIMESTAMPTZ NOT NULL DEFAULT CLOCK_TIMESTAMP(),
  PRIMARY KEY (run_id, offer_ref),
  CHECK (
    (state='OFFERED' AND selected_slot IS NULL
      AND selection_event_digest IS NULL AND confirmation_event_digest IS NULL)
    OR
    (state='SELECTED' AND selected_slot IS NOT NULL
      AND selection_event_digest IS NOT NULL AND confirmation_event_digest IS NULL)
    OR
    (state='CONFIRMED' AND selected_slot IS NOT NULL
      AND selection_event_digest IS NOT NULL AND confirmation_event_digest IS NOT NULL)
  )
);
-- Only one pending/current offer per sender in a run. New offers require
-- explicit lifecycle handling, never silent replacement of selected offers.
CREATE UNIQUE INDEX IF NOT EXISTS v6_one_offer_per_sender
  ON nexus_v6_test.offers (run_id, clinic_id, sender_digest);
REVOKE ALL ON TABLE nexus_v6_test.offers FROM PUBLIC;

-- Durable single-attempt outbound menu bookkeeping. No patient phone/body:
-- only an HMAC recipient binding and a payload digest are retained.
-- Provider transport is ALWAYS outside SQL transactions. A worker crash
-- leaves ATTEMPTED as UNKNOWN-to-operator and NEVER permits auto retry.
CREATE TABLE IF NOT EXISTS nexus_v6_test.outbound_attempts (
  run_id TEXT NOT NULL REFERENCES nexus_v6_test.runs(run_id),
  clinic_id TEXT NOT NULL,
  sender_digest TEXT NOT NULL CHECK (sender_digest ~ '^[0-9a-f]{64}$'),
  offer_ref TEXT NOT NULL,
  message_ref TEXT NOT NULL,
  menu_kind TEXT NOT NULL CHECK (menu_kind IN ('SLOT','CONFIRM')),
  payload_digest TEXT NOT NULL CHECK (payload_digest ~ '^[0-9a-f]{64}$'),
  state TEXT NOT NULL CHECK
    (state IN ('ATTEMPTED','ACCEPTED','REJECTED','UNKNOWN')),
  provider_digest TEXT CHECK
    (provider_digest IS NULL OR provider_digest ~ '^[0-9a-f]{64}$'),
  claimed_at TIMESTAMPTZ NOT NULL DEFAULT CLOCK_TIMESTAMP(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT CLOCK_TIMESTAMP(),
  PRIMARY KEY (run_id, message_ref),
  FOREIGN KEY (run_id, offer_ref)
    REFERENCES nexus_v6_test.offers(run_id, offer_ref),
  CHECK ((state='ACCEPTED' AND provider_digest IS NOT NULL)
      OR (state <> 'ACCEPTED' AND provider_digest IS NULL))
);
CREATE UNIQUE INDEX IF NOT EXISTS v6_one_menu_per_offer_kind
  ON nexus_v6_test.outbound_attempts (run_id, offer_ref, menu_kind);
REVOKE ALL ON TABLE nexus_v6_test.outbound_attempts FROM PUBLIC;

COMMIT;
