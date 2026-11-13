-- REVIEW ONLY, NOT EXECUTED. Exact LIVE source constants. No grants/rows/activation.
BEGIN;
SET LOCAL lock_timeout='2s';
SET LOCAL statement_timeout='10s';
CREATE TABLE IF NOT EXISTS nexus_family_pilot_contacts (
    clinic_id TEXT NOT NULL,
    role TEXT NOT NULL,
    contact_digest TEXT NOT NULL,
    registered_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    consent_confirmed BOOLEAN NOT NULL DEFAULT FALSE,
    PRIMARY KEY(clinic_id, role),
    UNIQUE(clinic_id, contact_digest)
);
CREATE TABLE IF NOT EXISTS nexus_family_pilot_admin_events (
    clinic_id TEXT NOT NULL,
    message_digest TEXT NOT NULL,
    command_digest TEXT NOT NULL,
    recorded_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (clinic_id,message_digest)
);
CREATE TABLE IF NOT EXISTS nexus_family_pilot_sessions (
  clinic_id TEXT NOT NULL, contact_digest TEXT NOT NULL,
  stage TEXT NOT NULL, motive TEXT, visit_kind TEXT, exams TEXT,
  exam_kind TEXT, selected_slot TEXT, offer_snapshot TEXT,
  PRIMARY KEY(clinic_id, contact_digest)
);
CREATE TABLE IF NOT EXISTS nexus_family_pilot_bookings (
  clinic_id TEXT NOT NULL, slot_id TEXT NOT NULL,
  contact_digest TEXT NOT NULL, role TEXT NOT NULL,
  motive TEXT NOT NULL, visit_kind TEXT NOT NULL,
  exams TEXT NOT NULL, exam_kind TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  PRIMARY KEY(clinic_id, slot_id),
  UNIQUE(clinic_id, contact_digest)
);
CREATE TABLE IF NOT EXISTS nexus_family_pilot_events (
  clinic_id TEXT NOT NULL, event_digest TEXT NOT NULL,
  sender_digest TEXT NOT NULL, reply_text TEXT NOT NULL, reply_payload JSONB,
  delivery_state TEXT NOT NULL DEFAULT 'queued'
   CHECK(delivery_state IN ('queued','attempted','accepted','unknown','none')),
  recorded_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  PRIMARY KEY(clinic_id,event_digest)
);
CREATE TABLE IF NOT EXISTS nexus_family_pilot_meta_statuses (
  clinic_id TEXT NOT NULL, event_digest TEXT NOT NULL,
  provider_state TEXT NOT NULL
    CHECK(provider_state IN ('sent','delivered','read','failed')),
  recorded_at TIMESTAMPTZ NOT NULL DEFAULT CLOCK_TIMESTAMP(),
  PRIMARY KEY(clinic_id,event_digest)
);
ALTER TABLE nexus_family_pilot_sessions
    ADD COLUMN IF NOT EXISTS offer_snapshot TEXT;
ALTER TABLE nexus_family_pilot_events
    ADD COLUMN IF NOT EXISTS reply_payload JSONB;
CREATE TABLE IF NOT EXISTS nexus_family_pilot_window (
    clinic_id TEXT PRIMARY KEY,
    opens_at TIMESTAMPTZ NOT NULL,
    closes_at TIMESTAMPTZ NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CLOCK_TIMESTAMP(),
    duration_seconds INTEGER NOT NULL DEFAULT 300,
    active_run_id TEXT,
    CONSTRAINT finite_duration_only CHECK (duration_seconds IN (300,7200)
        AND closes_at=opens_at + duration_seconds * INTERVAL '1 second')
);
CREATE TABLE IF NOT EXISTS nexus_family_pilot_audit (
    clinic_id TEXT NOT NULL,
    event_digest TEXT NOT NULL,
    role TEXT NOT NULL,
    event_kind TEXT NOT NULL
      CHECK(event_kind IN ('patient','doctor','status')),
    outcome TEXT NOT NULL
      CHECK(outcome IN (
        'before_open','after_close','waiting_consent',
        'consented','opted_out','prompt','confirmed',
        'slot_conflict','doctor_view','delivery_status')),
    recorded_at TIMESTAMPTZ NOT NULL DEFAULT CLOCK_TIMESTAMP(),
    PRIMARY KEY(clinic_id,event_digest)
);
CREATE TABLE IF NOT EXISTS nexus_family_reply_refs (
        clinic_id TEXT NOT NULL,
        provider_ref TEXT NOT NULL,
        event_digest TEXT NOT NULL,
        PRIMARY KEY (clinic_id, provider_ref),
        UNIQUE (clinic_id, event_digest),
        FOREIGN KEY (clinic_id, event_digest)
          REFERENCES nexus_family_pilot_events (clinic_id, event_digest)
    );
CREATE TABLE IF NOT EXISTS nexus_family_reply_receipts (
        clinic_id TEXT NOT NULL,
        provider_ref TEXT NOT NULL,
        provider_state TEXT NOT NULL
          CHECK (provider_state IN ('sent','delivered','read','failed')),
        PRIMARY KEY (clinic_id, provider_ref, provider_state)
    );
COMMIT;
