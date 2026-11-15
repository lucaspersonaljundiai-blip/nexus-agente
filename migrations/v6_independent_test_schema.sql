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
COMMIT;
