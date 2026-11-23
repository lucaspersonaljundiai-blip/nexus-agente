-- Apply separately with the private schema owner, never from an import/webhook.
-- Additive only; existing V6 bookings/offers and grants remain untouched.
BEGIN;
CREATE SCHEMA IF NOT EXISTS nexus_v7_test;
REVOKE ALL ON SCHEMA nexus_v7_test FROM PUBLIC;
CREATE TABLE IF NOT EXISTS nexus_v7_test.conversations (
  run_id TEXT NOT NULL REFERENCES nexus_v6_test.runs(run_id),
  clinic_id TEXT NOT NULL,
  sender_digest TEXT NOT NULL CHECK (sender_digest ~ '^[0-9a-f]{64}$'),
  state_json JSONB NOT NULL CHECK (jsonb_typeof(state_json) = 'object'),
  created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
  PRIMARY KEY (run_id, clinic_id, sender_digest)
);
CREATE TABLE IF NOT EXISTS nexus_v7_test.outbox (
  run_id TEXT NOT NULL,
  clinic_id TEXT NOT NULL,
  sender_digest TEXT NOT NULL,
  revision INTEGER NOT NULL CHECK (revision >= 0),
  stage TEXT NOT NULL,
  kind TEXT NOT NULL CHECK (kind IN ('image', 'text', 'audio')),
  payload_digest TEXT NOT NULL CHECK (payload_digest ~ '^[0-9a-f]{64}$'),
  state TEXT NOT NULL DEFAULT 'PREPARED'
    CHECK (state IN ('PREPARED', 'ATTEMPTED', 'ACCEPTED', 'REJECTED', 'UNKNOWN')),
  provider_id TEXT CHECK (provider_id IS NULL OR
    (length(provider_id) BETWEEN 7 AND 496 AND
     provider_id ~ '^wamid\.[A-Za-z0-9._:+/=-]+$')),
  claimed_at TIMESTAMPTZ,
  completed_at TIMESTAMPTZ,
  PRIMARY KEY (run_id, clinic_id, sender_digest, revision),
  FOREIGN KEY (run_id, clinic_id, sender_digest)
    REFERENCES nexus_v7_test.conversations(run_id, clinic_id, sender_digest),
  CHECK ((state = 'ACCEPTED' AND provider_id IS NOT NULL)
      OR (state <> 'ACCEPTED' AND provider_id IS NULL)),
  CHECK (state = 'PREPARED' OR claimed_at IS NOT NULL)
);
CREATE TABLE IF NOT EXISTS nexus_v7_test.inbox (
  run_id TEXT NOT NULL,
  clinic_id TEXT NOT NULL,
  sender_digest TEXT NOT NULL,
  event_digest TEXT NOT NULL CHECK (event_digest ~ '^[0-9a-f]{64}$'),
  event_kind TEXT NOT NULL DEFAULT 'answer' CHECK (event_kind IN ('start', 'answer')),
  prompt_revision INTEGER NOT NULL CHECK (prompt_revision >= -1),
  choice TEXT NOT NULL CHECK (choice IN ('1', '2', '3', '__START__')),
  created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
  PRIMARY KEY (run_id, event_digest),
  FOREIGN KEY (run_id, clinic_id, sender_digest)
    REFERENCES nexus_v7_test.conversations(run_id, clinic_id, sender_digest)
);
REVOKE ALL ON ALL TABLES IN SCHEMA nexus_v7_test FROM PUBLIC;
-- Backfill/upgrade path for a database where the original V7 migration was already applied.
ALTER TABLE nexus_v7_test.inbox
  ADD COLUMN IF NOT EXISTS event_kind TEXT NOT NULL DEFAULT 'answer';
ALTER TABLE nexus_v7_test.inbox DROP CONSTRAINT IF EXISTS inbox_prompt_revision_check;
ALTER TABLE nexus_v7_test.inbox DROP CONSTRAINT IF EXISTS inbox_choice_check;
ALTER TABLE nexus_v7_test.inbox DROP CONSTRAINT IF EXISTS inbox_event_kind_check;
ALTER TABLE nexus_v7_test.inbox
  ADD CONSTRAINT inbox_event_kind_check CHECK (event_kind IN ('start', 'answer'));
ALTER TABLE nexus_v7_test.inbox
  ADD CONSTRAINT inbox_prompt_revision_check CHECK (prompt_revision >= -1);
ALTER TABLE nexus_v7_test.inbox
  ADD CONSTRAINT inbox_choice_check CHECK (choice IN ('1', '2', '3', '__START__'));

CREATE UNIQUE INDEX IF NOT EXISTS v7_one_start_per_conversation
  ON nexus_v7_test.inbox (run_id, clinic_id, sender_digest)
  WHERE event_kind = 'start';
CREATE TABLE IF NOT EXISTS nexus_v7_test.media_assets (
  phone_id TEXT NOT NULL CHECK (phone_id ~ '^[0-9]{5,40}$'),
  asset_sha256 TEXT NOT NULL CHECK (asset_sha256 ~ '^[0-9a-f]{64}$'),
  asset_size INTEGER NOT NULL CHECK (asset_size>0 AND asset_size<=16000000),
  state TEXT NOT NULL CHECK (state IN ('ATTEMPTED','READY','REJECTED','UNKNOWN')),
  media_id TEXT CHECK (media_id IS NULL OR media_id ~ '^[0-9]{5,40}$'),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
  PRIMARY KEY (phone_id,asset_sha256),
  CHECK ((state='READY' AND media_id IS NOT NULL) OR (state<>'READY' AND media_id IS NULL))
);
REVOKE ALL ON nexus_v7_test.media_assets FROM PUBLIC;
-- Runtime role receives only these three tables, and the existing locked-run
-- reader. No ownership, DDL or UPDATE of the protected V6 run table is required.
GRANT USAGE ON SCHEMA nexus_v7_test TO nexus_v6_runtime;
GRANT SELECT, INSERT, UPDATE ON nexus_v7_test.conversations, nexus_v7_test.outbox
  TO nexus_v6_runtime;
GRANT SELECT, INSERT ON nexus_v7_test.inbox TO nexus_v6_runtime;
GRANT SELECT ON nexus_v7_test.media_assets TO nexus_v6_runtime;
COMMIT;
