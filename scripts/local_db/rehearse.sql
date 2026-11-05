\set ON_ERROR_STOP on
BEGIN;
SET LOCAL search_path=public,pg_catalog;
DO $$ BEGIN
IF current_database()<>'nexus_pilot_local' OR current_user<>'postgres' THEN RAISE EXCEPTION 'wrong local target'; END IF;
IF EXISTS(SELECT 1 FROM pg_tables WHERE schemaname NOT IN ('pg_catalog','information_schema')) THEN RAISE EXCEPTION 'target not empty'; END IF;
IF NOT EXISTS(SELECT 1 FROM pg_roles WHERE rolname='nexus_pilot_runtime_v1' AND NOT rolsuper AND NOT rolbypassrls AND NOT rolcreaterole AND NOT rolcreatedb) THEN RAISE EXCEPTION 'unsafe runtime'; END IF;
END $$;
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

CREATE SCHEMA nexus_google_write_policy_v1;
CREATE SEQUENCE nexus_google_write_policy_v1.revision_seq AS BIGINT NO CYCLE;
CREATE TABLE nexus_google_write_policy_v1.policies (
 binding_hash BYTEA PRIMARY KEY CHECK (octet_length(binding_hash)=32),
 revision BIGINT NOT NULL CHECK (revision>0),
 valid_until TIMESTAMPTZ NOT NULL,
 write_enrollment_authorized BOOLEAN NOT NULL DEFAULT FALSE,
 clinic_write_consented BOOLEAN NOT NULL DEFAULT FALSE,
 create_authorized BOOLEAN NOT NULL DEFAULT FALSE,
 refresh_authorized BOOLEAN NOT NULL DEFAULT FALSE,
 paused BOOLEAN NOT NULL DEFAULT TRUE, revoked BOOLEAN NOT NULL DEFAULT TRUE,
 key_id TEXT NOT NULL, nonce BYTEA NOT NULL CHECK (octet_length(nonce)=12),
 ciphertext BYTEA NOT NULL
);
CREATE FUNCTION nexus_google_write_policy_v1.bump_revision() RETURNS trigger
 LANGUAGE plpgsql SET search_path=pg_catalog AS $$
BEGIN
 NEW.revision := nextval('nexus_google_write_policy_v1.revision_seq'::regclass);
 RETURN NEW;
END;
$$;
CREATE TRIGGER policy_revision BEFORE INSERT OR UPDATE
 ON nexus_google_write_policy_v1.policies FOR EACH ROW
 EXECUTE FUNCTION nexus_google_write_policy_v1.bump_revision();
CREATE TABLE nexus_family_pilot_window(clinic_id TEXT PRIMARY KEY,opens_at timestamptz NOT NULL,closes_at timestamptz NOT NULL,created_at timestamptz NOT NULL DEFAULT clock_timestamp(),CONSTRAINT five_minutes_only CHECK(closes_at=opens_at+interval '5 minutes'));
-- TEST DATABASE ONLY. Apply manually after review; never against production.
-- Slot identity must include professional and normalized interval in the trusted caller.
CREATE TABLE IF NOT EXISTS trinity_test_booking_claim (
    clinic_id TEXT NOT NULL,
    booking_id TEXT NOT NULL,
    slot_key TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('claimed','applied','conflict','rejected','unknown')),
    event_id TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (clinic_id, booking_id),
    UNIQUE (clinic_id, slot_key),
    CHECK (state <> 'applied' OR event_id IS NOT NULL)
);
-- Claims remain reserved after unknown/conflict: do not automatically release slots.
-- No lease, reconciliation or cleanup job is installed by this migration.;
-- SPECIFICATION ONLY: NOT executed, deployed or automatically applied.
-- Extends PR65's EXISTING isolated test table; not a production booking schema.
-- Pinned source: ed1396edf5c4d421d163b4da83f135f1fffdc305,
-- sql/trinity_test_booking_claim.sql blob 516f874529971d28452f82538156d0ce18bbe010.
-- Its inline state CHECK is UNNAMED. The DROP below uses PostgreSQL's expected
-- generated name, not an explicitly named source constraint. A migration reviewer
-- MUST verify pg_constraint/name/definition on the authorized target beforehand;
-- no catalog lookup or migration execution has been performed by this package.
-- Requires reviewed migration/ACLs and an empty or reconciled laboratory.
-- Legacy rows are not upgraded: the consumer rejects their entire clinic.
-- A future separately reviewed authenticated producer must persist explicit
-- immutable confirmation before the consumer runs. No producer is provided.
--
-- ALL producers/consumers MUST hold the same transaction advisory lock:
-- hashtextextended(compact JSON ["nexus-confirmed-create-v2",clinic,professional],0)
-- before checking/creating/changing occupancy across calendars and units.
-- Overlap uses [starts_at-before, ends_at+after). EVERY row retains occupancy,
-- including expired, unknown, rejected/conflict and applied records. No expiry
-- release or cleanup is supplied. Producer must check overlaps under this lock
-- BEFORE inserting confirmation. This is a serialization protocol, NOT an
-- EXCLUDE constraint; raw writes must not bypass the owner. No extensions.
-- Real PG concurrency/privileges are unverified. Morpheus changes do NOT share
-- this boundary: isolated CREATE-only tests, never live mixed-lane scheduling.
ALTER TABLE trinity_test_booking_claim
    ADD COLUMN schema_version INTEGER,
    ADD COLUMN confirmation_json TEXT,
    ADD COLUMN confirmation_ref TEXT,
    ADD COLUMN professional_id TEXT,
    ADD COLUMN starts_at TIMESTAMPTZ,
    ADD COLUMN ends_at TIMESTAMPTZ,
    ADD COLUMN buffer_before_seconds INTEGER,
    ADD COLUMN buffer_after_seconds INTEGER,
    ADD COLUMN execution_id TEXT,
    ADD COLUMN execution_fence BIGINT,
    ADD COLUMN policy_version TEXT,
    ADD COLUMN execution_expires_at TIMESTAMPTZ;
ALTER TABLE trinity_test_booking_claim
    DROP CONSTRAINT trinity_test_booking_claim_state_check,
    ADD CONSTRAINT trinity_test_booking_claim_state_check
        CHECK (state IN ('confirmed','claimed','applied','conflict','rejected','unknown')),
    ADD CONSTRAINT confirmed_create_v2_shape CHECK (
        schema_version IS NULL OR (schema_version = 2
        AND confirmation_json IS NOT NULL AND octet_length(confirmation_json) BETWEEN 1 AND 16384
        AND confirmation_ref IS NOT NULL AND professional_id IS NOT NULL
        AND starts_at IS NOT NULL AND ends_at IS NOT NULL AND ends_at > starts_at
        AND buffer_before_seconds IS NOT NULL AND buffer_before_seconds BETWEEN 0 AND 86400
        AND buffer_after_seconds IS NOT NULL AND buffer_after_seconds BETWEEN 0 AND 86400
        AND execution_id IS NOT NULL AND execution_fence IS NOT NULL AND execution_fence > 0
        AND policy_version IS NOT NULL AND execution_expires_at IS NOT NULL)),
    ADD CONSTRAINT confirmed_create_v2_required
        CHECK (state <> 'confirmed' OR schema_version IS NOT DISTINCT FROM 2);
-- Existing PK(clinic_id,booking_id) and UNIQUE(clinic_id,slot_key) remain.
-- v2 slot_key equals stable idempotency_key; it is not an overlap approximation.
-- confirmation_json is exact canonical v2 command text. Its digest binds the
-- external verifier execution but is NOT itself proof of patient consent.
-- Provision consumer SELECT and state/event/timestamp UPDATE only, no INSERT,
-- DELETE or confirmation/execution/buffer UPDATE. Producer/recovery rights are
-- separate. No automatic worker, schema bootstrap or production grants supplied.;
-- SPECIFICATION ONLY. NOT executed, provisioned, or runtime-wired.
-- Add to the EXISTING confirmed-v2 claim table; no new journal/ledger.
-- Requires separately reviewed migration/ACLs and protected immutable producers.
-- Legacy rows remain NULL and unavailable to mixed-lane projection/release.
-- No backfill, default approval, automatic expiry release or DELETE is provided.
ALTER TABLE trinity_test_booking_claim
 ADD COLUMN occupancy_version INTEGER,
 ADD COLUMN occupancy_revision BIGINT,
 ADD COLUMN occupancy_state TEXT,
 ADD COLUMN buffer_policy_revision TEXT,
 ADD COLUMN buffer_policy_digest TEXT,
 ADD COLUMN occupancy_digest TEXT,
 ADD COLUMN occupancy_release_json TEXT,
 ADD CONSTRAINT create_origin_release_v1_shape CHECK (
  (occupancy_version IS NULL AND occupancy_revision IS NULL AND occupancy_state IS NULL
   AND buffer_policy_revision IS NULL AND buffer_policy_digest IS NULL
   AND occupancy_digest IS NULL AND occupancy_release_json IS NULL)
  OR
  (occupancy_version IS NOT NULL AND occupancy_version=2
   AND schema_version IS NOT DISTINCT FROM 2
   AND occupancy_revision IS NOT NULL AND occupancy_revision>0
   AND occupancy_state IS NOT NULL AND occupancy_state IN ('held','superseded','cancelled')
   AND buffer_policy_revision IS NOT NULL AND octet_length(buffer_policy_revision) BETWEEN 1 AND 250
   AND buffer_policy_digest IS NOT NULL AND buffer_policy_digest ~ '^[0-9a-f]{64}$'
   AND occupancy_digest IS NOT NULL AND occupancy_digest ~ '^[0-9a-f]{64}$'
   AND ((occupancy_state='held' AND occupancy_release_json IS NULL)
     OR (occupancy_state IN ('superseded','cancelled') AND occupancy_revision>=2 AND state='applied'
         AND occupancy_release_json IS NOT NULL
         AND octet_length(occupancy_release_json) BETWEEN 1 AND 8192))));
-- Producer explicitly stores occupancy_revision=1, occupancy_state='held',
-- immutable original buffer-policy evidence and occupancy digest. No default.
-- Hook may UPDATE only occupancy_state/revision/release_json/updated_at, and only
-- on exact applied-row CAS within the SAME ChangeStore transaction. Original
-- state='applied', canonical confirmation, event, execution/fence and buffers stay.
-- Typed hashes/references are NOT authenticated human consent or policy proof.
-- Caller must acquire resource lock BEFORE booking/operation row locks or CAS.
-- Hook lock reacquisition is defensive/reentrant, not a lock-order repair.
-- All participating writers must use shared clinic/professional lock, separate
-- post-lock projection SELECT, and the same READ COMMITTED PostgreSQL authority.
-- Shared projection is NOT implemented here; current CREATE owner counts every
-- row and remains isolated. Morpheus future columns/immutable applied-event ACLs,
-- digest producer/golden vectors, real PG concurrency and rollback remain gates.
-- Missing data/provenance fails closed. Unknown provider result cannot release.
-- Lost final COMMIT ACK may conceal a complete atomic handoff: no write retry;
-- reconcile exact booking/applied-event/release by reads. Never promise physical
-- hold retention after an uncertain COMMIT. Never silently reset/reuse revisions.;
-- SPECIFICATION ONLY: NOT EXECUTED. Separate reviewed authorization required.
-- Prerequisites: trinity_test_booking_claim_confirmed_v2.sql and
-- trinity_test_booking_claim_origin_release_v1.sql (verify actual constraint definitions).
-- This modifies ONLY the existing reservation's occupancy shape. Canonical
-- confirmation schema stays 2; occupancy evidence domain becomes explicitly 3.
-- No legacy backfill, privilege/grant, new session, default or automatic release.
-- All writers require the common clinic/professional lock BEFORE row locks and
-- READ COMMITTED projection. Do not mix a v2 writer with a v3 deployment.

ALTER TABLE trinity_test_booking_claim
 DROP CONSTRAINT create_origin_release_v1_shape,
 ADD CONSTRAINT create_origin_release_v1_shape CHECK (
  (occupancy_version IS NULL AND occupancy_revision IS NULL AND occupancy_state IS NULL
   AND buffer_policy_revision IS NULL AND buffer_policy_digest IS NULL
   AND occupancy_digest IS NULL AND occupancy_release_json IS NULL)
  OR
  (occupancy_version IS NOT NULL AND occupancy_version IN (2,3)
   AND schema_version IS NOT DISTINCT FROM 2
   AND occupancy_revision IS NOT NULL AND occupancy_revision>0
   AND occupancy_state IS NOT NULL AND occupancy_state IN ('held','superseded','cancelled')
   AND buffer_policy_revision IS NOT NULL AND octet_length(buffer_policy_revision) BETWEEN 1 AND 250
   AND buffer_policy_digest IS NOT NULL AND buffer_policy_digest ~ '^[0-9a-f]{64}$'
   AND occupancy_digest IS NOT NULL AND occupancy_digest ~ '^[0-9a-f]{64}$'
   AND ((occupancy_state='held' AND occupancy_release_json IS NULL)
     OR (occupancy_version=2 AND occupancy_state IN ('superseded','cancelled')
         AND occupancy_revision>=2 AND state='applied' AND occupancy_release_json IS NOT NULL
         AND octet_length(occupancy_release_json) BETWEEN 1 AND 8192))
   AND (occupancy_version=2 OR occupancy_revision=1)));

-- v2 rows remain untouched but are REJECTED by the v3 projection. v3 supports
-- only held CREATE with occupancy_revision=1. Terminal applied/conflict/rejected
-- still retain their interval. Remarcação/cancelamento/release are NOT enabled.;

CREATE SCHEMA morpheus_changes_v1;
CREATE TABLE morpheus_changes_v1.bookings (
 clinic TEXT NOT NULL, booking TEXT NOT NULL, calendar TEXT NOT NULL,
 professional TEXT NOT NULL, unit TEXT NOT NULL, event TEXT NOT NULL,
 starts TIMESTAMPTZ NOT NULL, ends TIMESTAMPTZ NOT NULL, etag TEXT NOT NULL,
 active BOOLEAN NOT NULL DEFAULT TRUE, pending TEXT,
 revision BIGINT NOT NULL DEFAULT 0 CHECK(revision>=0),
 PRIMARY KEY(clinic,booking), CHECK(ends>starts));
CREATE TABLE morpheus_changes_v1.operations (
 clinic TEXT NOT NULL, operation_id TEXT NOT NULL, booking TEXT NOT NULL,
 calendar TEXT NOT NULL, professional TEXT NOT NULL, unit TEXT NOT NULL,
 operation TEXT NOT NULL CHECK(operation IN ('reschedule','cancel')),
 fingerprint TEXT NOT NULL, starts TIMESTAMPTZ NOT NULL, ends TIMESTAMPTZ NOT NULL,
 state TEXT NOT NULL CHECK(state IN ('claimed','unknown','applied','conflict','rejected')),
 PRIMARY KEY(clinic,operation_id),
 FOREIGN KEY(clinic,booking) REFERENCES morpheus_changes_v1.bookings(clinic,booking));
CREATE TABLE morpheus_changes_v1.applied_events (
 clinic TEXT NOT NULL, operation_id TEXT NOT NULL, booking TEXT NOT NULL,
 revision BIGINT NOT NULL CHECK(revision>0), event TEXT NOT NULL,
 resulting_etag TEXT,
 PRIMARY KEY(clinic,operation_id), UNIQUE(clinic,booking,revision),
 FOREIGN KEY(clinic,operation_id) REFERENCES morpheus_changes_v1.operations(clinic,operation_id),
 FOREIGN KEY(clinic,booking) REFERENCES morpheus_changes_v1.bookings(clinic,booking));
-- REVIEW-ONLY migration specification. NOT executed or wired by this change.
-- Requires existing morpheus_changes_v1 tables; same authority as CREATE.
-- Run only with writers quiesced and reviewed v2 producers/ACL/projection ready.
-- No backfill/default: legacy evidence is unknown, never inferred as zero.

ALTER TABLE morpheus_changes_v1.bookings
 ADD COLUMN occupancy_version INTEGER,
 ADD COLUMN service_id TEXT,
 ADD COLUMN buffer_before_seconds INTEGER,
 ADD COLUMN buffer_after_seconds INTEGER,
 ADD COLUMN buffer_policy_revision TEXT,
 ADD COLUMN buffer_policy_digest TEXT,
 ADD COLUMN occupancy_digest TEXT,
 ADD COLUMN origin_claim_reference TEXT;

ALTER TABLE morpheus_changes_v1.operations
 ADD COLUMN occupancy_version INTEGER,
 ADD COLUMN source_booking_revision BIGINT,
 ADD COLUMN source_occupancy_digest TEXT,
 ADD COLUMN source_starts TIMESTAMPTZ,
 ADD COLUMN source_ends TIMESTAMPTZ,
 ADD COLUMN source_service_id TEXT,
 ADD COLUMN source_buffer_before_seconds INTEGER,
 ADD COLUMN source_buffer_after_seconds INTEGER,
 ADD COLUMN source_buffer_policy_revision TEXT,
 ADD COLUMN source_buffer_policy_digest TEXT,
 ADD COLUMN target_service_id TEXT,
 ADD COLUMN target_buffer_before_seconds INTEGER,
 ADD COLUMN target_buffer_after_seconds INTEGER,
 ADD COLUMN target_buffer_policy_revision TEXT,
 ADD COLUMN target_buffer_policy_digest TEXT,
 ADD COLUMN target_occupancy_digest TEXT,
 ADD COLUMN confirmation_reference TEXT,
 ADD COLUMN confirmation_digest TEXT,
 ADD COLUMN occupancy_fingerprint TEXT;

ALTER TABLE morpheus_changes_v1.applied_events
 ADD COLUMN source_booking_revision BIGINT,
 ADD COLUMN source_occupancy_digest TEXT,
 ADD COLUMN result_occupancy_digest TEXT,
 ADD COLUMN occupancy_fingerprint TEXT;

-- COALESCE(...,FALSE) is essential: SQL CHECK alone accepts UNKNOWN/NULL.
ALTER TABLE morpheus_changes_v1.bookings
 ADD CONSTRAINT bookings_occupancy_v2_shape CHECK (COALESCE(
   (occupancy_version IS NULL AND service_id IS NULL
    AND buffer_before_seconds IS NULL AND buffer_after_seconds IS NULL
    AND buffer_policy_revision IS NULL AND buffer_policy_digest IS NULL
    AND occupancy_digest IS NULL AND origin_claim_reference IS NULL)
   OR
   (occupancy_version=2 AND isfinite(starts) AND isfinite(ends)
    AND ends-starts<=INTERVAL '24 hours' AND length(service_id) BETWEEN 1 AND 250
    AND buffer_before_seconds BETWEEN 0 AND 86400
    AND buffer_after_seconds BETWEEN 0 AND 86400
    AND length(buffer_policy_revision) BETWEEN 1 AND 250
    AND buffer_policy_digest ~ '^[0-9a-f]{64}$'
    AND occupancy_digest ~ '^[0-9a-f]{64}$'
    AND octet_length(origin_claim_reference) BETWEEN 1 AND 16384), FALSE));

ALTER TABLE morpheus_changes_v1.operations
 ADD CONSTRAINT operations_occupancy_v2_shape CHECK (COALESCE(
   (occupancy_version IS NULL AND source_booking_revision IS NULL
    AND source_occupancy_digest IS NULL AND source_starts IS NULL AND source_ends IS NULL
    AND source_service_id IS NULL AND source_buffer_before_seconds IS NULL
    AND source_buffer_after_seconds IS NULL AND source_buffer_policy_revision IS NULL
    AND source_buffer_policy_digest IS NULL AND target_service_id IS NULL
    AND target_buffer_before_seconds IS NULL AND target_buffer_after_seconds IS NULL
    AND target_buffer_policy_revision IS NULL AND target_buffer_policy_digest IS NULL
    AND target_occupancy_digest IS NULL AND confirmation_reference IS NULL
    AND confirmation_digest IS NULL AND occupancy_fingerprint IS NULL)
   OR
   (occupancy_version=2 AND source_booking_revision>=0
    AND source_booking_revision<9223372036854775807
    AND source_occupancy_digest ~ '^[0-9a-f]{64}$'
    AND isfinite(source_starts) AND isfinite(source_ends)
    AND source_ends>source_starts AND source_ends-source_starts<=INTERVAL '24 hours'
    AND length(source_service_id) BETWEEN 1 AND 250
    AND source_buffer_before_seconds BETWEEN 0 AND 86400
    AND source_buffer_after_seconds BETWEEN 0 AND 86400
    AND length(source_buffer_policy_revision) BETWEEN 1 AND 250
    AND source_buffer_policy_digest ~ '^[0-9a-f]{64}$'
    AND length(confirmation_reference) BETWEEN 1 AND 250
    AND confirmation_digest ~ '^[0-9a-f]{64}$'
    AND occupancy_fingerprint ~ '^[0-9a-f]{64}$'
    AND (
      (operation='cancel' AND starts=source_starts AND ends=source_ends
       AND target_service_id IS NULL AND target_buffer_before_seconds IS NULL
       AND target_buffer_after_seconds IS NULL AND target_buffer_policy_revision IS NULL
       AND target_buffer_policy_digest IS NULL AND target_occupancy_digest IS NULL)
      OR
      (operation='reschedule' AND length(target_service_id) BETWEEN 1 AND 250
       AND target_buffer_before_seconds BETWEEN 0 AND 86400
       AND target_buffer_after_seconds BETWEEN 0 AND 86400
       AND length(target_buffer_policy_revision) BETWEEN 1 AND 250
       AND target_buffer_policy_digest ~ '^[0-9a-f]{64}$'
       AND target_occupancy_digest ~ '^[0-9a-f]{64}$'
       AND isfinite(starts) AND isfinite(ends) AND ends>starts
       AND ends-starts<=INTERVAL '24 hours')
    )), FALSE));

ALTER TABLE morpheus_changes_v1.applied_events
 ADD CONSTRAINT applied_events_occupancy_v2_shape CHECK (COALESCE(
   (source_booking_revision IS NULL AND source_occupancy_digest IS NULL
    AND result_occupancy_digest IS NULL AND occupancy_fingerprint IS NULL)
   OR
   (source_booking_revision>=0 AND source_booking_revision<9223372036854775807
    AND revision-1=source_booking_revision
    AND source_occupancy_digest ~ '^[0-9a-f]{64}$'
    AND occupancy_fingerprint ~ '^[0-9a-f]{64}$'
    AND ((result_occupancy_digest IS NULL AND resulting_etag IS NULL)
      OR (result_occupancy_digest ~ '^[0-9a-f]{64}$' AND resulting_etag IS NOT NULL))), FALSE));

-- No tables, triggers, grants, extensions, occupancy rows or policy approvals
-- are created. Shape constraints do not verify cross-table provenance/digests.;
-- SPECIFICATION ONLY: separately authorized migration; never request-time DDL.
-- Fictional family confirmation evidence, NOT Google/write consent or a job.
-- Legacy NULL rows remain unproven; no backfill. No expiry/cleanup/release rules.
-- A missing/incompatible source schema aborts this entire transaction.

ALTER TABLE nexus_family_pilot_bookings
  ADD COLUMN confirmation_event_digest TEXT,
  ADD COLUMN confirmation_offer_snapshot TEXT,
  ADD CONSTRAINT family_confirmation_shape CHECK (
    (confirmation_event_digest IS NULL AND confirmation_offer_snapshot IS NULL)
    OR (confirmation_event_digest IS NOT NULL AND confirmation_offer_snapshot IS NOT NULL
      AND confirmation_event_digest ~ '^[0-9a-f]{64}$'
      AND jsonb_typeof(confirmation_offer_snapshot::jsonb) = 'object'
      AND (confirmation_offer_snapshot::jsonb->>'clinic') IS NOT DISTINCT FROM clinic_id
      AND (confirmation_offer_snapshot::jsonb->>'contact') IS NOT DISTINCT FROM contact_digest
      AND (confirmation_offer_snapshot::jsonb->>'v') IS NOT DISTINCT FROM '1'
      AND (confirmation_offer_snapshot::jsonb->>'id') IS NOT NULL
      AND (confirmation_offer_snapshot::jsonb->>'id') ~ '^[A-F0-9]{32}$'));
-- Bind to both tenant AND sender; a digest alone is not source authentication.
ALTER TABLE nexus_family_pilot_events
  ADD CONSTRAINT family_event_sender_identity UNIQUE(clinic_id,event_digest,sender_digest);
ALTER TABLE nexus_family_pilot_bookings
  ADD CONSTRAINT family_confirmation_event_fk
    FOREIGN KEY(clinic_id,confirmation_event_digest,contact_digest)
    REFERENCES nexus_family_pilot_events(clinic_id,event_digest,sender_digest)
    DEFERRABLE INITIALLY DEFERRED;
-- Event/outbox is inserted after booking in the same existing outer transaction.
-- A missing event fails COMMIT: no acknowledged booking without its source.
CREATE FUNCTION nexus_family_confirmation_immutable_v1() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.confirmation_event_digest IS DISTINCT FROM OLD.confirmation_event_digest
     OR NEW.confirmation_offer_snapshot IS DISTINCT FROM OLD.confirmation_offer_snapshot
     OR (OLD.confirmation_event_digest IS NOT NULL AND
         (NEW.clinic_id,NEW.contact_digest,NEW.slot_id) IS DISTINCT FROM
         (OLD.clinic_id,OLD.contact_digest,OLD.slot_id)) THEN
    RAISE EXCEPTION 'Fictional confirmation provenance is immutable';
  END IF;
  RETURN NEW;
END;
$$;
CREATE TRIGGER family_confirmation_immutable_v1
  BEFORE UPDATE ON nexus_family_pilot_bookings
  FOR EACH ROW EXECUTE FUNCTION nexus_family_confirmation_immutable_v1();
-- No Morpheus booking/change tables are modified; mutable lifecycle belongs to
-- its owner. Trusted DB administration/ACLs remain deployment prerequisites.;
-- SPEC ONLY: apply in a separately authorized migration. No runtime DDL.
-- Prerequisite: family_confirmation_provenance_v1.sql. No legacy backfill.
-- This is an operation journal, NOT a second occupancy authority or WhatsApp queue.

CREATE TABLE nexus_family_calendar_writes (
  clinic_id TEXT NOT NULL,
  operation_id TEXT NOT NULL,
  booking_id TEXT NOT NULL,
  slot_id TEXT NOT NULL,
  contact_digest TEXT NOT NULL CHECK (contact_digest ~ '^[0-9a-f]{64}$'),
  source_event_digest TEXT NOT NULL CHECK (source_event_digest ~ '^[0-9a-f]{64}$'),
  binding_json TEXT NOT NULL CHECK (jsonb_typeof(binding_json::jsonb) = 'object'),
  fingerprint TEXT NOT NULL CHECK (fingerprint ~ '^[0-9a-f]{64}$'),
  state TEXT NOT NULL CHECK (state IN ('staged','attempted','unknown','applied','conflict','rejected')),
  revision BIGINT NOT NULL DEFAULT 0 CHECK (revision >= 0),
  attempted_at TIMESTAMPTZ,
  updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
  event_id TEXT,
  etag TEXT,
  PRIMARY KEY (clinic_id,operation_id),
  UNIQUE (clinic_id,booking_id),
  UNIQUE (clinic_id,source_event_digest),
  UNIQUE (clinic_id,slot_id),
  FOREIGN KEY (clinic_id,slot_id) REFERENCES nexus_family_pilot_bookings(clinic_id,slot_id),
  FOREIGN KEY (clinic_id,source_event_digest,contact_digest)
    REFERENCES nexus_family_pilot_events(clinic_id,event_digest,sender_digest),
  CHECK ((state='staged' AND attempted_at IS NULL AND revision=0)
      OR (state<>'staged' AND attempted_at IS NOT NULL AND revision>0)),
  CHECK (state<>'applied' OR (event_id IS NOT NULL AND etag IS NOT NULL))
);
CREATE FUNCTION nexus_family_calendar_immutable_v1() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  IF (NEW.clinic_id,NEW.operation_id,NEW.booking_id,NEW.slot_id,NEW.contact_digest,
      NEW.source_event_digest,NEW.binding_json,NEW.fingerprint)
     IS DISTINCT FROM
     (OLD.clinic_id,OLD.operation_id,OLD.booking_id,OLD.slot_id,OLD.contact_digest,
      OLD.source_event_digest,OLD.binding_json,OLD.fingerprint)
     OR (OLD.attempted_at IS NOT NULL AND NEW.attempted_at IS DISTINCT FROM OLD.attempted_at)
     OR NEW.revision < OLD.revision
     OR (OLD.state<>'staged' AND NEW.state='staged')
     OR (NEW.state='attempted' AND OLD.state<>'staged')
     OR (OLD.state IN ('applied','conflict','rejected') AND NEW IS DISTINCT FROM OLD) THEN
    RAISE EXCEPTION 'Immutable Calendar intent or terminal state';
  END IF;
  RETURN NEW;
END;
$$;
CREATE TRIGGER family_calendar_immutable_v1 BEFORE UPDATE ON nexus_family_calendar_writes
  FOR EACH ROW EXECUTE FUNCTION nexus_family_calendar_immutable_v1();
-- Existing reservations remain blocking in every uncertain/review state.
-- Shared interval/buffer exclusion must be supplied by the host's existing
-- authority across CREATE/change lanes (PR87). Slot uniqueness is NOT that proof.
-- Existing ingest MUST hold real-mode confirmation before sender sees queued.
-- No integration flag, privileges, grants, cleanup or sender is installed here.;
-- SPEC ONLY. No automatic migration or grants. Prerequisite: pilot provenance.
-- Immutable evidence, not another occupancy owner, booking queue or sender.

CREATE TABLE nexus_family_calendar_configurations (
  clinic_id TEXT NOT NULL, revision TEXT NOT NULL, configuration_sha TEXT NOT NULL,
  configuration_json TEXT NOT NULL,
  PRIMARY KEY(clinic_id,revision), UNIQUE(clinic_id,configuration_sha),
  CHECK(configuration_sha ~ '^[0-9a-f]{64}$'),
  CHECK(jsonb_typeof(configuration_json::jsonb)='object')
);
CREATE TABLE nexus_family_calendar_evidence (
  clinic_id TEXT NOT NULL, evidence_id TEXT NOT NULL, configuration_sha TEXT NOT NULL,
  query_started_at TIMESTAMPTZ NOT NULL, observed_at TIMESTAMPTZ NOT NULL,
  snapshot_json TEXT NOT NULL,
  PRIMARY KEY(clinic_id,evidence_id),
  UNIQUE(clinic_id,configuration_sha,query_started_at),
  FOREIGN KEY(clinic_id,configuration_sha)
    REFERENCES nexus_family_calendar_configurations(clinic_id,configuration_sha),
  CHECK(evidence_id ~ '^[0-9a-f]{64}$'), CHECK(observed_at>=query_started_at),
  CHECK(jsonb_typeof(snapshot_json::jsonb)='object')
);
CREATE TABLE nexus_family_calendar_selections (
  clinic_id TEXT NOT NULL, contact_digest TEXT NOT NULL, offer_id TEXT NOT NULL,
  slot_id TEXT NOT NULL, selection_event_digest TEXT NOT NULL, selected_at TIMESTAMPTZ NOT NULL,
  PRIMARY KEY(clinic_id,contact_digest,offer_id),
  UNIQUE(clinic_id,contact_digest,offer_id,selected_at),
  FOREIGN KEY(clinic_id,selection_event_digest,contact_digest)
    REFERENCES nexus_family_pilot_events(clinic_id,event_digest,sender_digest)
    DEFERRABLE INITIALLY DEFERRED
);
CREATE TABLE nexus_family_calendar_revalidations (
  clinic_id TEXT NOT NULL, source_event_digest TEXT NOT NULL, contact_digest TEXT NOT NULL,
  offer_id TEXT NOT NULL, evidence_id TEXT NOT NULL, selected_at TIMESTAMPTZ NOT NULL,
  binding_fingerprint TEXT NOT NULL,
  PRIMARY KEY(clinic_id,source_event_digest),
  FOREIGN KEY(clinic_id,contact_digest,offer_id,selected_at)
    REFERENCES nexus_family_calendar_selections(clinic_id,contact_digest,offer_id,selected_at),
  FOREIGN KEY(clinic_id,evidence_id) REFERENCES nexus_family_calendar_evidence(clinic_id,evidence_id),
  FOREIGN KEY(clinic_id,source_event_digest,contact_digest)
    REFERENCES nexus_family_pilot_events(clinic_id,event_digest,sender_digest)
    DEFERRABLE INITIALLY DEFERRED,
  CHECK(binding_fingerprint ~ '^[0-9a-f]{64}$')
);
CREATE FUNCTION nexus_family_calendar_evidence_immutable_v1() RETURNS trigger
LANGUAGE plpgsql AS $$ BEGIN
  RAISE EXCEPTION 'Immutable Calendar evidence';
END; $$;
CREATE TRIGGER calendar_configuration_immutable BEFORE UPDATE OR DELETE ON nexus_family_calendar_configurations
 FOR EACH ROW EXECUTE FUNCTION nexus_family_calendar_evidence_immutable_v1();
CREATE TRIGGER calendar_evidence_immutable BEFORE UPDATE OR DELETE ON nexus_family_calendar_evidence
 FOR EACH ROW EXECUTE FUNCTION nexus_family_calendar_evidence_immutable_v1();
CREATE TRIGGER calendar_selection_immutable BEFORE UPDATE OR DELETE ON nexus_family_calendar_selections
 FOR EACH ROW EXECUTE FUNCTION nexus_family_calendar_evidence_immutable_v1();
CREATE TRIGGER calendar_revalidation_immutable BEFORE UPDATE OR DELETE ON nexus_family_calendar_revalidations
 FOR EACH ROW EXECUTE FUNCTION nexus_family_calendar_evidence_immutable_v1();
-- Host-owned ACLs and authenticated configuration/producer must be reviewed.
-- No token storage, scheduler, grants, cleanup, backfill or shared owner here.;
-- Explicit PostgreSQL migration; never execute from request handling.
-- Prerequisite: family_pilot_migration bootstrap, including its original audit CHECK.
-- Apply before enabling Calendar ingest. Missing/renamed constraint aborts;
-- no IF EXISTS and no runtime fallback that silently weakens audit validation.

LOCK TABLE nexus_family_pilot_audit IN ACCESS EXCLUSIVE MODE;
ALTER TABLE nexus_family_pilot_audit
  DROP CONSTRAINT nexus_family_pilot_audit_outcome_check;
ALTER TABLE nexus_family_pilot_audit
  ADD CONSTRAINT nexus_family_pilot_audit_outcome_check CHECK (outcome IN (
    'before_open','after_close','waiting_consent',
    'consented','opted_out','prompt','confirmed',
    'slot_conflict','doctor_view','delivery_status',
    'calendar_unavailable','calendar_pending','calendar_prompt'
  ));
-- REVIEW ONLY. No execution is authorized by this artifact.
-- Source runtime: 2d9c983b7db11b8b3b546bef1964d0343cb2b510.
-- Explicit operator must approve schema/target before producing an applied migration.
-- Default ROLLBACK is deliberate. No window is extended/reopened, no grant changed.

SET LOCAL lock_timeout = '2s';
SET LOCAL statement_timeout = '10s';
ALTER TABLE nexus_family_pilot_window
    ADD COLUMN duration_seconds INTEGER NOT NULL DEFAULT 300;
ALTER TABLE nexus_family_pilot_window
    ADD CONSTRAINT finite_duration_only CHECK (
        duration_seconds IN (300,7200)
        AND closes_at=opens_at + duration_seconds * INTERVAL '1 second');
-- Add/validate new constraint BEFORE removing old protection.
ALTER TABLE nexus_family_pilot_window DROP CONSTRAINT five_minutes_only;
-- Historical rows retain exact opens_at/closes_at and duration_seconds=300.
-- No INSERT/UPDATE/DELETE, no existing clinic reset and no policy/grant changes.
-- History and revision support in the SAME review transaction.
ALTER TABLE nexus_family_pilot_window ADD COLUMN active_run_id TEXT;
CREATE TABLE nexus_family_pilot_window_history (
    run_id TEXT PRIMARY KEY,
    clinic_id TEXT NOT NULL,
    opens_at TIMESTAMPTZ NOT NULL,
    closes_at TIMESTAMPTZ NOT NULL,
    duration_seconds INTEGER NOT NULL CHECK (duration_seconds IN (300,7200)),
    source_created_at TIMESTAMPTZ NOT NULL,
    previous_run_id TEXT REFERENCES nexus_family_pilot_window_history(run_id),
    actor_id TEXT NOT NULL,
    approval_id TEXT NOT NULL,
    reason TEXT NOT NULL,
    recorded_at TIMESTAMPTZ NOT NULL,
    CHECK (closes_at=opens_at+duration_seconds*INTERVAL '1 second'),
    UNIQUE(clinic_id,run_id)
);
CREATE FUNCTION nexus_reject_window_history_mutation() RETURNS trigger
LANGUAGE plpgsql AS $$ BEGIN
    RAISE EXCEPTION 'Window history is immutable';
END $$;
CREATE TRIGGER immutable_window_history BEFORE UPDATE OR DELETE
ON nexus_family_pilot_window_history FOR EACH ROW
EXECUTE FUNCTION nexus_reject_window_history_mutation();
CREATE TRIGGER immutable_window_history_truncate BEFORE TRUNCATE
ON nexus_family_pilot_window_history FOR EACH STATEMENT
EXECUTE FUNCTION nexus_reject_window_history_mutation();
ALTER TABLE nexus_family_pilot_window ADD CONSTRAINT active_run_evidence
    FOREIGN KEY (clinic_id,active_run_id)
    REFERENCES nexus_family_pilot_window_history(clinic_id,run_id);
-- No changes to existing opens/closes, no row deletion, no grants.;
-- Review only, no provisioning/permissions/deployment authorized. Default rollback.

SET LOCAL lock_timeout='2s';
SET LOCAL statement_timeout='10s';
CREATE SCHEMA nexus_pilot_refresh_v1;
CREATE TABLE nexus_pilot_refresh_v1.fences (
 lock_anchor BOOLEAN NOT NULL DEFAULT TRUE CHECK(lock_anchor IS TRUE),
 group_id BYTEA PRIMARY KEY CHECK(octet_length(group_id)=32),
 clinic_id TEXT NOT NULL, run_id TEXT NOT NULL,
 generation BIGINT NOT NULL CHECK(generation>0),
 state TEXT NOT NULL CHECK(state IN ('RUNNING','DRAINING','DRAINED','REFRESHING','UNKNOWN','CLOSED')),
 owner_nonce TEXT, maintenance_until TIMESTAMPTZ,
 authority_until TIMESTAMPTZ NOT NULL,
 read_refresh_authorized BOOLEAN NOT NULL DEFAULT FALSE,
 write_refresh_authorized BOOLEAN NOT NULL DEFAULT FALSE,
 refresh_ready_until TIMESTAMPTZ, custodian_nonce TEXT,
 FOREIGN KEY(clinic_id,run_id) REFERENCES nexus_family_pilot_window_history(clinic_id,run_id),
 CHECK ((state='RUNNING' AND owner_nonce IS NULL AND maintenance_until IS NULL)
     OR (state<>'RUNNING' AND owner_nonce IS NOT NULL AND maintenance_until IS NOT NULL)),
 CHECK (owner_nonce IS NULL OR owner_nonce ~ '^[0-9a-f]{64}$')
);
CREATE TABLE nexus_pilot_refresh_v1.operations (
 group_id BYTEA NOT NULL REFERENCES nexus_pilot_refresh_v1.fences(group_id),
 operation_id TEXT NOT NULL CHECK(operation_id ~ '^[0-9a-f]{64}$'),
 generation BIGINT NOT NULL CHECK(generation>0),
 kind TEXT NOT NULL CHECK(kind IN ('request','worker')),
 started_at TIMESTAMPTZ NOT NULL,
 PRIMARY KEY(group_id,operation_id)
);
-- No automatic stale-operation deletion or state reset; crash/unknown requires reconciliation.
-- No INSERT approval, GRANT, credential/policy mutation, or active-run replacement here.
-- Runtime row locking needs SELECT plus UPDATE(lock_anchor) ONLY; never table-wide
-- UPDATE and never UPDATE state/authority/owner/readiness. This file issues NO grants.
-- Runtime operations INSERT/DELETE must be group constrained; verify real PG ACL/RLS.
-- Private maintenance owns all fence transitions, not the web runtime.
-- Private maintenance role remains separately owned and never injected into Gunicorn.;
-- REVIEW ONLY: no approval records, grants, or production execution.

CREATE TABLE nexus_pilot_refresh_v1.private_approvals (
 group_id BYTEA NOT NULL CHECK(octet_length(group_id)=32),
 run_id TEXT NOT NULL,
 custodian_nonce TEXT NOT NULL CHECK(custodian_nonce ~ '^[0-9a-f]{64}$'),
 reference TEXT NOT NULL,
 policy_binding_hash BYTEA NOT NULL CHECK(octet_length(policy_binding_hash)=32),
 read_binding_hash BYTEA NOT NULL CHECK(octet_length(read_binding_hash)=32),
 write_binding_hash BYTEA NOT NULL CHECK(octet_length(write_binding_hash)=32),
 valid_from TIMESTAMPTZ NOT NULL,
 approved_until TIMESTAMPTZ NOT NULL,
 run_opens_at TIMESTAMPTZ NOT NULL,
 run_closes_at TIMESTAMPTZ NOT NULL,
 read_authorized BOOLEAN NOT NULL DEFAULT FALSE,
 write_authorized BOOLEAN NOT NULL DEFAULT FALSE,
 revoked BOOLEAN NOT NULL DEFAULT FALSE,
 source_ref TEXT NOT NULL, config_revision BIGINT NOT NULL, config_digest TEXT NOT NULL,
 approved_by TEXT NOT NULL,
 code_hash TEXT NOT NULL CHECK(code_hash ~ '^[0-9a-f]{64}$'),
 deployment_ref TEXT NOT NULL,
 minimum_policy_revision BIGINT NOT NULL CHECK(minimum_policy_revision>0),
 scope_revision BIGINT NOT NULL CHECK(scope_revision>0),
 policy_ref TEXT NOT NULL, consent_ref TEXT NOT NULL,
 authority_valid_until TIMESTAMPTZ NOT NULL,
 PRIMARY KEY(group_id,run_id,custodian_nonce),
 CHECK(group_id=read_binding_hash),
 CHECK(authority_valid_until>run_closes_at+INTERVAL '60 seconds' AND authority_valid_until<=run_closes_at+INTERVAL '120 seconds'),
 CHECK(run_closes_at=run_opens_at+INTERVAL '2 hours'),
 CHECK(valid_from>=run_opens_at-INTERVAL '15 minutes' AND valid_from<approved_until AND approved_until=run_closes_at)
);
-- Owner/private custody is checked at runtime. No INSERT or GRANT here.;
-- REVIEW ONLY; separately reviewed code requires this schema. Not applied.
-- Existing protected private approval owner; no GRANT/approval/claim issued here.

ALTER TABLE nexus_pilot_refresh_v1.private_approvals
 ADD COLUMN execution_claim_nonce TEXT,
 ADD COLUMN execution_claimed_at TIMESTAMPTZ,
 ADD CONSTRAINT private_execution_claim_shape CHECK (
   (execution_claim_nonce IS NULL AND execution_claimed_at IS NULL) OR
   (execution_claim_nonce IS NOT NULL AND execution_claim_nonce ~ '^[0-9a-f]{64}$' AND execution_claimed_at IS NOT NULL));
CREATE FUNCTION nexus_pilot_refresh_v1.keep_execution_claim() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
 IF OLD.execution_claim_nonce IS NOT NULL THEN
   IF TG_OP='DELETE' THEN RAISE EXCEPTION 'Consumed private execution retained'; END IF;
   IF (NEW.group_id,NEW.run_id,NEW.custodian_nonce,NEW.execution_claim_nonce,NEW.execution_claimed_at)
       IS DISTINCT FROM (OLD.group_id,OLD.run_id,OLD.custodian_nonce,OLD.execution_claim_nonce,OLD.execution_claimed_at) THEN
     RAISE EXCEPTION 'Private execution claim is write-once';
   END IF;
 END IF;
 IF TG_OP='DELETE' THEN RETURN OLD; END IF;
 RETURN NEW;
END;
$$;
CREATE TRIGGER private_execution_claim_write_once
 BEFORE UPDATE OR DELETE ON nexus_pilot_refresh_v1.private_approvals
 FOR EACH ROW EXECUTE FUNCTION nexus_pilot_refresh_v1.keep_execution_claim();
-- Runtime has no private approval privileges; owner/principal/ACL checks remain.
-- No TTL, reset, reap, unclaim or automatic retry. Runtime code never applies this DDL.
CREATE FUNCTION nexus_pilot_refresh_v1.deny_execution_claim_truncate() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
 RAISE EXCEPTION 'Private execution approval history cannot be truncated';
END;
$$;
CREATE TRIGGER private_execution_claim_no_truncate
 BEFORE TRUNCATE ON nexus_pilot_refresh_v1.private_approvals
 FOR EACH STATEMENT EXECUTE FUNCTION nexus_pilot_refresh_v1.deny_execution_claim_truncate();
-- REVIEW ONLY. Never executed by runtime. No grants, approvals, backfill or credentials.
-- Requires morpheus_changes_base_extracted.sql, morpheus_changes_occupancy_v2.sql,
-- pilot_shared_create_occupancy_v3.sql and family_calendar_write_v1.sql.
-- Also requires google_write_policy_pg.SCHEMA_SQL and the existing family base
-- tables, followed by family_confirmation_provenance_v1.sql (sender UNIQUE/FKs).
-- CREATE origin chain starts at /sql/trinity_test_booking_claim.sql, then
-- trinity_test_booking_claim_confirmed_v2.sql, origin_release_v1, shared v3.
-- Full static dependency map and pending real-PG scenarios: ../CANCEL_PG_VALIDATION_PLAN.txt.
-- All writers must use v3/common lock; pause writers during separately approved migration.

ALTER TABLE nexus_google_write_policy_v1.policies
 ADD COLUMN cancel_authorized BOOLEAN NOT NULL DEFAULT FALSE;
CREATE TABLE nexus_family_cancel_confirmations (
 clinic_id TEXT NOT NULL,
 contact_digest TEXT NOT NULL CHECK(contact_digest ~ '^[0-9a-f]{64}$'),
 challenge TEXT NOT NULL CHECK(challenge ~ '^[0-9a-f]{32}$'),
 snapshot_json TEXT NOT NULL CHECK(jsonb_typeof(snapshot_json::jsonb)='object'),
 requested_event TEXT NOT NULL,
 expires_at TIMESTAMPTZ NOT NULL,
 confirmation_event TEXT,
 confirmation_digest TEXT,
 operation_id TEXT,
 PRIMARY KEY(clinic_id,contact_digest),
 UNIQUE(clinic_id,operation_id),
 UNIQUE(clinic_id,confirmation_event),
 FOREIGN KEY(clinic_id,requested_event,contact_digest)
   REFERENCES nexus_family_pilot_events(clinic_id,event_digest,sender_digest) DEFERRABLE INITIALLY DEFERRED,
 FOREIGN KEY(clinic_id,confirmation_event,contact_digest)
   REFERENCES nexus_family_pilot_events(clinic_id,event_digest,sender_digest) DEFERRABLE INITIALLY DEFERRED,
 CHECK((confirmation_event IS NULL AND confirmation_digest IS NULL AND operation_id IS NULL)
   OR COALESCE(confirmation_event ~ '^[0-9a-f]{64}$'
     AND confirmation_digest ~ '^[0-9a-f]{64}$' AND operation_id ~ '^[0-9a-f]{64}$',FALSE))
);
CREATE FUNCTION nexus_family_cancel_immutable_v3() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF OLD.confirmation_event IS NOT NULL THEN
   IF TG_OP='DELETE' THEN RAISE EXCEPTION 'Confirmed cancellation is immutable'; END IF;
   IF NEW IS DISTINCT FROM OLD THEN RAISE EXCEPTION 'Confirmed cancellation is immutable'; END IF;
 END IF;
 IF TG_OP='DELETE' THEN RETURN OLD; END IF;
 IF (NEW.clinic_id,NEW.contact_digest) IS DISTINCT FROM (OLD.clinic_id,OLD.contact_digest) THEN
   RAISE EXCEPTION 'Cancellation owner is immutable';
 END IF;
 RETURN NEW;
END;
$$;
CREATE TRIGGER family_cancel_immutable_v3 BEFORE UPDATE OR DELETE ON nexus_family_cancel_confirmations
 FOR EACH ROW EXECUTE FUNCTION nexus_family_cancel_immutable_v3();

ALTER TABLE morpheus_changes_v1.bookings
 DROP CONSTRAINT bookings_occupancy_v2_shape,
 ADD CONSTRAINT bookings_occupancy_v2_shape CHECK (COALESCE(
   (occupancy_version IS NULL AND service_id IS NULL
    AND buffer_before_seconds IS NULL AND buffer_after_seconds IS NULL
    AND buffer_policy_revision IS NULL AND buffer_policy_digest IS NULL
    AND occupancy_digest IS NULL AND origin_claim_reference IS NULL)
   OR
   (occupancy_version IN (2,3) AND isfinite(starts) AND isfinite(ends)
    AND ends-starts<=INTERVAL '24 hours' AND length(service_id) BETWEEN 1 AND 250
    AND buffer_before_seconds BETWEEN 0 AND 86400
    AND buffer_after_seconds BETWEEN 0 AND 86400
    AND length(buffer_policy_revision) BETWEEN 1 AND 250
    AND buffer_policy_digest ~ '^[0-9a-f]{64}$'
    AND occupancy_digest ~ '^[0-9a-f]{64}$'
    AND octet_length(origin_claim_reference) BETWEEN 1 AND 16384), FALSE));

ALTER TABLE morpheus_changes_v1.operations
 DROP CONSTRAINT operations_occupancy_v2_shape,
 ADD CONSTRAINT operations_occupancy_v2_shape CHECK (COALESCE(
   (occupancy_version IS NULL AND source_booking_revision IS NULL
    AND source_occupancy_digest IS NULL AND source_starts IS NULL AND source_ends IS NULL
    AND source_service_id IS NULL AND source_buffer_before_seconds IS NULL
    AND source_buffer_after_seconds IS NULL AND source_buffer_policy_revision IS NULL
    AND source_buffer_policy_digest IS NULL AND target_service_id IS NULL
    AND target_buffer_before_seconds IS NULL AND target_buffer_after_seconds IS NULL
    AND target_buffer_policy_revision IS NULL AND target_buffer_policy_digest IS NULL
    AND target_occupancy_digest IS NULL AND confirmation_reference IS NULL
    AND confirmation_digest IS NULL AND occupancy_fingerprint IS NULL)
   OR
   (occupancy_version IN (2,3) AND source_booking_revision>=0
    AND source_booking_revision<9223372036854775807
    AND source_occupancy_digest ~ '^[0-9a-f]{64}$'
    AND isfinite(source_starts) AND isfinite(source_ends)
    AND source_ends>source_starts AND source_ends-source_starts<=INTERVAL '24 hours'
    AND length(source_service_id) BETWEEN 1 AND 250
    AND source_buffer_before_seconds BETWEEN 0 AND 86400
    AND source_buffer_after_seconds BETWEEN 0 AND 86400
    AND length(source_buffer_policy_revision) BETWEEN 1 AND 250
    AND source_buffer_policy_digest ~ '^[0-9a-f]{64}$'
    AND length(confirmation_reference) BETWEEN 1 AND 250
    AND confirmation_digest ~ '^[0-9a-f]{64}$'
    AND occupancy_fingerprint ~ '^[0-9a-f]{64}$'
    AND (
      (operation='cancel' AND starts=source_starts AND ends=source_ends
       AND target_service_id IS NULL AND target_buffer_before_seconds IS NULL
       AND target_buffer_after_seconds IS NULL AND target_buffer_policy_revision IS NULL
       AND target_buffer_policy_digest IS NULL AND target_occupancy_digest IS NULL)
      OR
      (operation='reschedule' AND length(target_service_id) BETWEEN 1 AND 250
       AND target_buffer_before_seconds BETWEEN 0 AND 86400
       AND target_buffer_after_seconds BETWEEN 0 AND 86400
       AND length(target_buffer_policy_revision) BETWEEN 1 AND 250
       AND target_buffer_policy_digest ~ '^[0-9a-f]{64}$'
       AND target_occupancy_digest ~ '^[0-9a-f]{64}$'
       AND isfinite(starts) AND isfinite(ends) AND ends>starts
       AND ends-starts<=INTERVAL '24 hours')
    )), FALSE));

ALTER TABLE trinity_test_booking_claim
 DROP CONSTRAINT create_origin_release_v1_shape,
 ADD CONSTRAINT create_origin_release_v1_shape CHECK (
  (occupancy_version IS NULL AND occupancy_revision IS NULL AND occupancy_state IS NULL
   AND buffer_policy_revision IS NULL AND buffer_policy_digest IS NULL
   AND occupancy_digest IS NULL AND occupancy_release_json IS NULL)
  OR
  (occupancy_version IS NOT NULL AND occupancy_version IN (2,3)
   AND schema_version IS NOT DISTINCT FROM 2
   AND occupancy_revision IS NOT NULL AND occupancy_revision>0
   AND occupancy_state IS NOT NULL AND occupancy_state IN ('held','superseded','cancelled')
   AND buffer_policy_revision IS NOT NULL AND octet_length(buffer_policy_revision) BETWEEN 1 AND 250
   AND buffer_policy_digest IS NOT NULL AND buffer_policy_digest ~ '^[0-9a-f]{64}$'
   AND occupancy_digest IS NOT NULL AND occupancy_digest ~ '^[0-9a-f]{64}$'
   AND ((occupancy_state='held' AND occupancy_release_json IS NULL)
     OR ((occupancy_version=2 AND occupancy_state IN ('superseded','cancelled')
         OR occupancy_version=3 AND occupancy_state='cancelled' AND occupancy_revision=2)
         AND occupancy_revision>=2 AND state='applied' AND occupancy_release_json IS NOT NULL
         AND octet_length(occupancy_release_json) BETWEEN 1 AND 8192))
   AND (occupancy_version=2 OR occupancy_state='held' AND occupancy_revision=1
        OR occupancy_state='cancelled' AND occupancy_revision=2)));

-- REVIEW DEFAULT: separate explicit migration approval required to commit.;
-- REVIEW ONLY. Not executed. Requires the full family_cancel_integration_v3 chain.
-- Reuses existing confirmation table, ChangeStore, outbox and common lock.
-- No data migration/backfill, grants, runtime bootstrap or policy activation.

ALTER TABLE nexus_google_write_policy_v1.policies
 ADD COLUMN reschedule_authorized BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE trinity_test_booking_claim
 DROP CONSTRAINT create_origin_release_v1_shape,
 ADD CONSTRAINT create_origin_release_v1_shape CHECK (
  (occupancy_version IS NULL AND occupancy_revision IS NULL AND occupancy_state IS NULL
   AND buffer_policy_revision IS NULL AND buffer_policy_digest IS NULL
   AND occupancy_digest IS NULL AND occupancy_release_json IS NULL)
  OR
  (occupancy_version IS NOT NULL AND occupancy_version IN (2,3)
   AND schema_version IS NOT DISTINCT FROM 2
   AND occupancy_revision IS NOT NULL AND occupancy_revision>0
   AND occupancy_state IS NOT NULL AND occupancy_state IN ('held','superseded','cancelled')
   AND buffer_policy_revision IS NOT NULL AND octet_length(buffer_policy_revision) BETWEEN 1 AND 250
   AND buffer_policy_digest IS NOT NULL AND buffer_policy_digest ~ '^[0-9a-f]{64}$'
   AND occupancy_digest IS NOT NULL AND occupancy_digest ~ '^[0-9a-f]{64}$'
   AND ((occupancy_state='held' AND occupancy_release_json IS NULL)
     OR ((occupancy_version=2 AND occupancy_state IN ('superseded','cancelled')
         OR occupancy_version=3 AND occupancy_state IN ('cancelled','superseded') AND occupancy_revision=2)
         AND occupancy_revision>=2 AND state='applied' AND occupancy_release_json IS NOT NULL
         AND octet_length(occupancy_release_json) BETWEEN 1 AND 8192))
   AND (occupancy_version=2 OR occupancy_state='held' AND occupancy_revision=1
        OR occupancy_state IN ('cancelled','superseded') AND occupancy_revision=2)));

-- REVIEW DEFAULT: separate explicit migration approval required to commit.;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
DO $$ BEGIN IF to_regclass('morpheus_changes_v1.applied_events') IS NOT NULL THEN GRANT SELECT ON morpheus_changes_v1.applied_events TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF to_regclass('morpheus_changes_v1.bookings') IS NOT NULL THEN GRANT SELECT ON morpheus_changes_v1.bookings TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF to_regclass('morpheus_changes_v1.operations') IS NOT NULL THEN GRANT SELECT ON morpheus_changes_v1.operations TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF to_regclass('public.nexus_family_button_confirmations') IS NOT NULL THEN GRANT SELECT ON public.nexus_family_button_confirmations TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF to_regclass('public.nexus_family_button_receipts') IS NOT NULL THEN GRANT SELECT ON public.nexus_family_button_receipts TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF to_regclass('public.nexus_family_calendar_configurations') IS NOT NULL THEN GRANT SELECT ON public.nexus_family_calendar_configurations TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF to_regclass('public.nexus_family_calendar_evidence') IS NOT NULL THEN GRANT SELECT ON public.nexus_family_calendar_evidence TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF to_regclass('public.nexus_family_calendar_revalidations') IS NOT NULL THEN GRANT SELECT ON public.nexus_family_calendar_revalidations TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF to_regclass('public.nexus_family_calendar_selections') IS NOT NULL THEN GRANT SELECT ON public.nexus_family_calendar_selections TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF to_regclass('public.nexus_family_calendar_writes') IS NOT NULL THEN GRANT SELECT ON public.nexus_family_calendar_writes TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF to_regclass('public.nexus_family_pilot_audit') IS NOT NULL THEN GRANT SELECT ON public.nexus_family_pilot_audit TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF to_regclass('public.nexus_family_pilot_bookings') IS NOT NULL THEN GRANT SELECT ON public.nexus_family_pilot_bookings TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF to_regclass('public.nexus_family_pilot_contacts') IS NOT NULL THEN GRANT SELECT ON public.nexus_family_pilot_contacts TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF to_regclass('public.nexus_family_pilot_events') IS NOT NULL THEN GRANT SELECT ON public.nexus_family_pilot_events TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF to_regclass('public.nexus_family_pilot_meta_statuses') IS NOT NULL THEN GRANT SELECT ON public.nexus_family_pilot_meta_statuses TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF to_regclass('public.nexus_family_pilot_sessions') IS NOT NULL THEN GRANT SELECT ON public.nexus_family_pilot_sessions TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF to_regclass('public.nexus_family_pilot_window') IS NOT NULL THEN GRANT SELECT ON public.nexus_family_pilot_window TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF to_regclass('public.nexus_family_reply_receipts') IS NOT NULL THEN GRANT SELECT ON public.nexus_family_reply_receipts TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF to_regclass('public.nexus_family_reply_refs') IS NOT NULL THEN GRANT SELECT ON public.nexus_family_reply_refs TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF to_regclass('public.nexus_test_create_roster') IS NOT NULL THEN GRANT SELECT ON public.nexus_test_create_roster TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF to_regclass('public.trinity_test_booking_claim') IS NOT NULL THEN GRANT SELECT ON public.trinity_test_booking_claim TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_button_confirmations' AND column_name='binding_json') THEN GRANT INSERT(binding_json) ON public.nexus_family_button_confirmations TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_button_confirmations' AND column_name='booking_id') THEN GRANT INSERT(booking_id) ON public.nexus_family_button_confirmations TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_button_confirmations' AND column_name='clinic_id') THEN GRANT INSERT(clinic_id) ON public.nexus_family_button_confirmations TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_button_confirmations' AND column_name='confirmation_ref') THEN GRANT INSERT(confirmation_ref) ON public.nexus_family_button_confirmations TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_button_confirmations' AND column_name='confirmed_at') THEN GRANT INSERT(confirmed_at) ON public.nexus_family_button_confirmations TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_button_confirmations' AND column_name='contact_digest') THEN GRANT INSERT(contact_digest) ON public.nexus_family_button_confirmations TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_button_confirmations' AND column_name='execution_fence') THEN GRANT INSERT(execution_fence) ON public.nexus_family_button_confirmations TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_button_confirmations' AND column_name='intent_fingerprint') THEN GRANT INSERT(intent_fingerprint) ON public.nexus_family_button_confirmations TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_button_confirmations' AND column_name='offer_json') THEN GRANT INSERT(offer_json) ON public.nexus_family_button_confirmations TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_button_confirmations' AND column_name='operation_id') THEN GRANT INSERT(operation_id) ON public.nexus_family_button_confirmations TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_button_confirmations' AND column_name='roster_id') THEN GRANT INSERT(roster_id) ON public.nexus_family_button_confirmations TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_button_confirmations' AND column_name='roster_revision') THEN GRANT INSERT(roster_revision) ON public.nexus_family_button_confirmations TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_button_confirmations' AND column_name='source_event_digest') THEN GRANT INSERT(source_event_digest) ON public.nexus_family_button_confirmations TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_button_receipts' AND column_name='ciphertext') THEN GRANT INSERT(ciphertext) ON public.nexus_family_button_receipts TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_button_receipts' AND column_name='clinic_id') THEN GRANT INSERT(clinic_id) ON public.nexus_family_button_receipts TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_button_receipts' AND column_name='family_contact_digest') THEN GRANT INSERT(family_contact_digest) ON public.nexus_family_button_receipts TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_button_receipts' AND column_name='family_event_digest') THEN GRANT INSERT(family_event_digest) ON public.nexus_family_button_receipts TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_button_receipts' AND column_name='key_id') THEN GRANT INSERT(key_id) ON public.nexus_family_button_receipts TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_button_receipts' AND column_name='meta_locator') THEN GRANT INSERT(meta_locator) ON public.nexus_family_button_receipts TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_button_receipts' AND column_name='nonce') THEN GRANT INSERT(nonce) ON public.nexus_family_button_receipts TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_button_receipts' AND column_name='received_at') THEN GRANT INSERT(received_at) ON public.nexus_family_button_receipts TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_calendar_configurations' AND column_name='clinic_id') THEN GRANT INSERT(clinic_id) ON public.nexus_family_calendar_configurations TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_calendar_configurations' AND column_name='configuration_json') THEN GRANT INSERT(configuration_json) ON public.nexus_family_calendar_configurations TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_calendar_configurations' AND column_name='configuration_sha') THEN GRANT INSERT(configuration_sha) ON public.nexus_family_calendar_configurations TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_calendar_configurations' AND column_name='revision') THEN GRANT INSERT(revision) ON public.nexus_family_calendar_configurations TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_calendar_evidence' AND column_name='clinic_id') THEN GRANT INSERT(clinic_id) ON public.nexus_family_calendar_evidence TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_calendar_evidence' AND column_name='configuration_sha') THEN GRANT INSERT(configuration_sha) ON public.nexus_family_calendar_evidence TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_calendar_evidence' AND column_name='evidence_id') THEN GRANT INSERT(evidence_id) ON public.nexus_family_calendar_evidence TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_calendar_evidence' AND column_name='observed_at') THEN GRANT INSERT(observed_at) ON public.nexus_family_calendar_evidence TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_calendar_evidence' AND column_name='query_started_at') THEN GRANT INSERT(query_started_at) ON public.nexus_family_calendar_evidence TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_calendar_evidence' AND column_name='snapshot_json') THEN GRANT INSERT(snapshot_json) ON public.nexus_family_calendar_evidence TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_calendar_revalidations' AND column_name='binding_fingerprint') THEN GRANT INSERT(binding_fingerprint) ON public.nexus_family_calendar_revalidations TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_calendar_revalidations' AND column_name='clinic_id') THEN GRANT INSERT(clinic_id) ON public.nexus_family_calendar_revalidations TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_calendar_revalidations' AND column_name='contact_digest') THEN GRANT INSERT(contact_digest) ON public.nexus_family_calendar_revalidations TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_calendar_revalidations' AND column_name='evidence_id') THEN GRANT INSERT(evidence_id) ON public.nexus_family_calendar_revalidations TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_calendar_revalidations' AND column_name='offer_id') THEN GRANT INSERT(offer_id) ON public.nexus_family_calendar_revalidations TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_calendar_revalidations' AND column_name='selected_at') THEN GRANT INSERT(selected_at) ON public.nexus_family_calendar_revalidations TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_calendar_revalidations' AND column_name='source_event_digest') THEN GRANT INSERT(source_event_digest) ON public.nexus_family_calendar_revalidations TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_calendar_selections' AND column_name='clinic_id') THEN GRANT INSERT(clinic_id) ON public.nexus_family_calendar_selections TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_calendar_selections' AND column_name='contact_digest') THEN GRANT INSERT(contact_digest) ON public.nexus_family_calendar_selections TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_calendar_selections' AND column_name='offer_id') THEN GRANT INSERT(offer_id) ON public.nexus_family_calendar_selections TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_calendar_selections' AND column_name='selected_at') THEN GRANT INSERT(selected_at) ON public.nexus_family_calendar_selections TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_calendar_selections' AND column_name='selection_event_digest') THEN GRANT INSERT(selection_event_digest) ON public.nexus_family_calendar_selections TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_calendar_selections' AND column_name='slot_id') THEN GRANT INSERT(slot_id) ON public.nexus_family_calendar_selections TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_calendar_writes' AND column_name='attempted_at') THEN GRANT UPDATE(attempted_at) ON public.nexus_family_calendar_writes TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_calendar_writes' AND column_name='binding_json') THEN GRANT INSERT(binding_json) ON public.nexus_family_calendar_writes TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_calendar_writes' AND column_name='booking_id') THEN GRANT INSERT(booking_id) ON public.nexus_family_calendar_writes TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_calendar_writes' AND column_name='clinic_id') THEN GRANT INSERT(clinic_id) ON public.nexus_family_calendar_writes TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_calendar_writes' AND column_name='contact_digest') THEN GRANT INSERT(contact_digest) ON public.nexus_family_calendar_writes TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_calendar_writes' AND column_name='etag') THEN GRANT UPDATE(etag) ON public.nexus_family_calendar_writes TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_calendar_writes' AND column_name='event_id') THEN GRANT UPDATE(event_id) ON public.nexus_family_calendar_writes TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_calendar_writes' AND column_name='fingerprint') THEN GRANT INSERT(fingerprint) ON public.nexus_family_calendar_writes TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_calendar_writes' AND column_name='operation_id') THEN GRANT INSERT(operation_id) ON public.nexus_family_calendar_writes TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_calendar_writes' AND column_name='revision') THEN GRANT INSERT(revision) ON public.nexus_family_calendar_writes TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_calendar_writes' AND column_name='revision') THEN GRANT UPDATE(revision) ON public.nexus_family_calendar_writes TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_calendar_writes' AND column_name='slot_id') THEN GRANT INSERT(slot_id) ON public.nexus_family_calendar_writes TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_calendar_writes' AND column_name='source_event_digest') THEN GRANT INSERT(source_event_digest) ON public.nexus_family_calendar_writes TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_calendar_writes' AND column_name='state') THEN GRANT INSERT(state) ON public.nexus_family_calendar_writes TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_calendar_writes' AND column_name='state') THEN GRANT UPDATE(state) ON public.nexus_family_calendar_writes TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_calendar_writes' AND column_name='updated_at') THEN GRANT UPDATE(updated_at) ON public.nexus_family_calendar_writes TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_pilot_audit' AND column_name='clinic_id') THEN GRANT INSERT(clinic_id) ON public.nexus_family_pilot_audit TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_pilot_audit' AND column_name='event_digest') THEN GRANT INSERT(event_digest) ON public.nexus_family_pilot_audit TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_pilot_audit' AND column_name='event_kind') THEN GRANT INSERT(event_kind) ON public.nexus_family_pilot_audit TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_pilot_audit' AND column_name='outcome') THEN GRANT INSERT(outcome) ON public.nexus_family_pilot_audit TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_pilot_audit' AND column_name='role') THEN GRANT INSERT(role) ON public.nexus_family_pilot_audit TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_pilot_bookings' AND column_name='clinic_id') THEN GRANT INSERT(clinic_id) ON public.nexus_family_pilot_bookings TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_pilot_bookings' AND column_name='confirmation_event_digest') THEN GRANT INSERT(confirmation_event_digest) ON public.nexus_family_pilot_bookings TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_pilot_bookings' AND column_name='confirmation_event_digest') THEN GRANT UPDATE(confirmation_event_digest) ON public.nexus_family_pilot_bookings TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_pilot_bookings' AND column_name='confirmation_offer_snapshot') THEN GRANT INSERT(confirmation_offer_snapshot) ON public.nexus_family_pilot_bookings TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_pilot_bookings' AND column_name='contact_digest') THEN GRANT INSERT(contact_digest) ON public.nexus_family_pilot_bookings TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_pilot_bookings' AND column_name='exam_kind') THEN GRANT INSERT(exam_kind) ON public.nexus_family_pilot_bookings TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_pilot_bookings' AND column_name='exams') THEN GRANT INSERT(exams) ON public.nexus_family_pilot_bookings TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_pilot_bookings' AND column_name='motive') THEN GRANT INSERT(motive) ON public.nexus_family_pilot_bookings TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_pilot_bookings' AND column_name='role') THEN GRANT INSERT(role) ON public.nexus_family_pilot_bookings TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_pilot_bookings' AND column_name='slot_id') THEN GRANT INSERT(slot_id) ON public.nexus_family_pilot_bookings TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_pilot_bookings' AND column_name='visit_kind') THEN GRANT INSERT(visit_kind) ON public.nexus_family_pilot_bookings TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_pilot_contacts' AND column_name='consent_confirmed') THEN GRANT UPDATE(consent_confirmed) ON public.nexus_family_pilot_contacts TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_pilot_events' AND column_name='clinic_id') THEN GRANT INSERT(clinic_id) ON public.nexus_family_pilot_events TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_pilot_events' AND column_name='delivery_state') THEN GRANT INSERT(delivery_state) ON public.nexus_family_pilot_events TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_pilot_events' AND column_name='delivery_state') THEN GRANT UPDATE(delivery_state) ON public.nexus_family_pilot_events TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_pilot_events' AND column_name='event_digest') THEN GRANT INSERT(event_digest) ON public.nexus_family_pilot_events TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_pilot_events' AND column_name='reply_payload') THEN GRANT INSERT(reply_payload) ON public.nexus_family_pilot_events TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_pilot_events' AND column_name='reply_text') THEN GRANT INSERT(reply_text) ON public.nexus_family_pilot_events TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_pilot_events' AND column_name='reply_text') THEN GRANT UPDATE(reply_text) ON public.nexus_family_pilot_events TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_pilot_events' AND column_name='sender_digest') THEN GRANT INSERT(sender_digest) ON public.nexus_family_pilot_events TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_pilot_meta_statuses' AND column_name='clinic_id') THEN GRANT INSERT(clinic_id) ON public.nexus_family_pilot_meta_statuses TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_pilot_meta_statuses' AND column_name='event_digest') THEN GRANT INSERT(event_digest) ON public.nexus_family_pilot_meta_statuses TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_pilot_meta_statuses' AND column_name='provider_state') THEN GRANT INSERT(provider_state) ON public.nexus_family_pilot_meta_statuses TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_pilot_sessions' AND column_name='clinic_id') THEN GRANT INSERT(clinic_id) ON public.nexus_family_pilot_sessions TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_pilot_sessions' AND column_name='contact_digest') THEN GRANT INSERT(contact_digest) ON public.nexus_family_pilot_sessions TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_pilot_sessions' AND column_name='exam_kind') THEN GRANT UPDATE(exam_kind) ON public.nexus_family_pilot_sessions TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_pilot_sessions' AND column_name='exams') THEN GRANT UPDATE(exams) ON public.nexus_family_pilot_sessions TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_pilot_sessions' AND column_name='motive') THEN GRANT UPDATE(motive) ON public.nexus_family_pilot_sessions TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_pilot_sessions' AND column_name='offer_snapshot') THEN GRANT UPDATE(offer_snapshot) ON public.nexus_family_pilot_sessions TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_pilot_sessions' AND column_name='selected_slot') THEN GRANT UPDATE(selected_slot) ON public.nexus_family_pilot_sessions TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_pilot_sessions' AND column_name='stage') THEN GRANT INSERT(stage) ON public.nexus_family_pilot_sessions TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_pilot_sessions' AND column_name='stage') THEN GRANT UPDATE(stage) ON public.nexus_family_pilot_sessions TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_pilot_sessions' AND column_name='visit_kind') THEN GRANT UPDATE(visit_kind) ON public.nexus_family_pilot_sessions TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_pilot_window' AND column_name='created_at') THEN GRANT UPDATE(created_at) ON public.nexus_family_pilot_window TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_reply_receipts' AND column_name='clinic_id') THEN GRANT INSERT(clinic_id) ON public.nexus_family_reply_receipts TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_reply_receipts' AND column_name='provider_ref') THEN GRANT INSERT(provider_ref) ON public.nexus_family_reply_receipts TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='nexus_family_reply_receipts' AND column_name='provider_state') THEN GRANT INSERT(provider_state) ON public.nexus_family_reply_receipts TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='trinity_test_booking_claim' AND column_name='booking_id') THEN GRANT INSERT(booking_id) ON public.trinity_test_booking_claim TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='trinity_test_booking_claim' AND column_name='buffer_after_seconds') THEN GRANT INSERT(buffer_after_seconds) ON public.trinity_test_booking_claim TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='trinity_test_booking_claim' AND column_name='buffer_before_seconds') THEN GRANT INSERT(buffer_before_seconds) ON public.trinity_test_booking_claim TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='trinity_test_booking_claim' AND column_name='buffer_policy_digest') THEN GRANT INSERT(buffer_policy_digest) ON public.trinity_test_booking_claim TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='trinity_test_booking_claim' AND column_name='buffer_policy_revision') THEN GRANT INSERT(buffer_policy_revision) ON public.trinity_test_booking_claim TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='trinity_test_booking_claim' AND column_name='clinic_id') THEN GRANT INSERT(clinic_id) ON public.trinity_test_booking_claim TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='trinity_test_booking_claim' AND column_name='confirmation_json') THEN GRANT INSERT(confirmation_json) ON public.trinity_test_booking_claim TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='trinity_test_booking_claim' AND column_name='confirmation_ref') THEN GRANT INSERT(confirmation_ref) ON public.trinity_test_booking_claim TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='trinity_test_booking_claim' AND column_name='ends_at') THEN GRANT INSERT(ends_at) ON public.trinity_test_booking_claim TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='trinity_test_booking_claim' AND column_name='event_id') THEN GRANT UPDATE(event_id) ON public.trinity_test_booking_claim TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='trinity_test_booking_claim' AND column_name='execution_expires_at') THEN GRANT INSERT(execution_expires_at) ON public.trinity_test_booking_claim TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='trinity_test_booking_claim' AND column_name='execution_fence') THEN GRANT INSERT(execution_fence) ON public.trinity_test_booking_claim TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='trinity_test_booking_claim' AND column_name='execution_id') THEN GRANT INSERT(execution_id) ON public.trinity_test_booking_claim TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='trinity_test_booking_claim' AND column_name='occupancy_digest') THEN GRANT INSERT(occupancy_digest) ON public.trinity_test_booking_claim TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='trinity_test_booking_claim' AND column_name='occupancy_revision') THEN GRANT INSERT(occupancy_revision) ON public.trinity_test_booking_claim TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='trinity_test_booking_claim' AND column_name='occupancy_state') THEN GRANT INSERT(occupancy_state) ON public.trinity_test_booking_claim TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='trinity_test_booking_claim' AND column_name='occupancy_version') THEN GRANT INSERT(occupancy_version) ON public.trinity_test_booking_claim TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='trinity_test_booking_claim' AND column_name='policy_version') THEN GRANT INSERT(policy_version) ON public.trinity_test_booking_claim TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='trinity_test_booking_claim' AND column_name='professional_id') THEN GRANT INSERT(professional_id) ON public.trinity_test_booking_claim TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='trinity_test_booking_claim' AND column_name='schema_version') THEN GRANT INSERT(schema_version) ON public.trinity_test_booking_claim TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='trinity_test_booking_claim' AND column_name='slot_key') THEN GRANT INSERT(slot_key) ON public.trinity_test_booking_claim TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='trinity_test_booking_claim' AND column_name='starts_at') THEN GRANT INSERT(starts_at) ON public.trinity_test_booking_claim TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='trinity_test_booking_claim' AND column_name='state') THEN GRANT INSERT(state) ON public.trinity_test_booking_claim TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='trinity_test_booking_claim' AND column_name='state') THEN GRANT UPDATE(state) ON public.trinity_test_booking_claim TO nexus_pilot_runtime_v1; END IF; END $$;
DO $$ BEGIN IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='trinity_test_booking_claim' AND column_name='updated_at') THEN GRANT UPDATE(updated_at) ON public.trinity_test_booking_claim TO nexus_pilot_runtime_v1; END IF; END $$;

GRANT INSERT (clinic,booking,calendar,professional,unit,event,starts,ends,etag,active,pending,revision,occupancy_version,service_id,buffer_before_seconds,buffer_after_seconds,buffer_policy_revision,buffer_policy_digest,occupancy_digest,origin_claim_reference) ON morpheus_changes_v1.bookings TO nexus_pilot_runtime_v1;
GRANT UPDATE (pending,active,revision,starts,ends,service_id,buffer_before_seconds,buffer_after_seconds,buffer_policy_revision,buffer_policy_digest,etag,occupancy_digest) ON morpheus_changes_v1.bookings TO nexus_pilot_runtime_v1;
GRANT INSERT (clinic,operation_id,booking,calendar,professional,unit,operation,fingerprint,starts,ends,state,occupancy_version,source_booking_revision,source_occupancy_digest,source_starts,source_ends,source_service_id,source_buffer_before_seconds,source_buffer_after_seconds,source_buffer_policy_revision,source_buffer_policy_digest,target_service_id,target_buffer_before_seconds,target_buffer_after_seconds,target_buffer_policy_revision,target_buffer_policy_digest,target_occupancy_digest,confirmation_reference,confirmation_digest,occupancy_fingerprint) ON morpheus_changes_v1.operations TO nexus_pilot_runtime_v1;
GRANT UPDATE (state) ON morpheus_changes_v1.operations TO nexus_pilot_runtime_v1;
GRANT INSERT (clinic,operation_id,booking,revision,event,resulting_etag,source_booking_revision,source_occupancy_digest,result_occupancy_digest,occupancy_fingerprint) ON morpheus_changes_v1.applied_events TO nexus_pilot_runtime_v1;
GRANT UPDATE (occupancy_state,occupancy_revision,occupancy_release_json) ON public.trinity_test_booking_claim TO nexus_pilot_runtime_v1;
GRANT INSERT (clinic_id,contact_digest,challenge,snapshot_json,requested_event,expires_at) ON public.nexus_family_cancel_confirmations TO nexus_pilot_runtime_v1;
GRANT UPDATE (challenge,snapshot_json,requested_event,expires_at,confirmation_event,confirmation_digest,operation_id) ON public.nexus_family_cancel_confirmations TO nexus_pilot_runtime_v1;
GRANT SELECT,DELETE ON public.nexus_family_cancel_confirmations TO nexus_pilot_runtime_v1;
GRANT SELECT ON public.nexus_family_pilot_window_history TO nexus_pilot_runtime_v1;
GRANT USAGE ON SCHEMA nexus_pilot_refresh_v1 TO nexus_pilot_runtime_v1;
GRANT SELECT ON nexus_pilot_refresh_v1.fences TO nexus_pilot_runtime_v1;
GRANT UPDATE (lock_anchor) ON nexus_pilot_refresh_v1.fences TO nexus_pilot_runtime_v1;
GRANT SELECT,DELETE ON nexus_pilot_refresh_v1.operations TO nexus_pilot_runtime_v1;
GRANT INSERT (group_id,operation_id,generation,kind,started_at)
 ON nexus_pilot_refresh_v1.operations TO nexus_pilot_runtime_v1;

GRANT INSERT(clinic_id,provider_ref,event_digest) ON public.nexus_family_reply_refs TO nexus_pilot_runtime_v1;

DO $$ DECLARE t record; k text; predicate text; BEGIN
FOR t IN SELECT schemaname,tablename FROM pg_tables WHERE schemaname IN ('public','morpheus_changes_v1','nexus_pilot_refresh_v1','nexus_google_write_policy_v1') LOOP
 SELECT column_name INTO k FROM information_schema.columns WHERE table_schema=t.schemaname AND table_name=t.tablename AND column_name IN ('clinic_id','clinic') LIMIT 1;
 EXECUTE format('REVOKE ALL ON %I.%I FROM PUBLIC',t.schemaname,t.tablename);
 EXECUTE format('ALTER TABLE %I.%I ENABLE ROW LEVEL SECURITY',t.schemaname,t.tablename);
 EXECUTE format('ALTER TABLE %I.%I FORCE ROW LEVEL SECURITY',t.schemaname,t.tablename);
 IF k IS NOT NULL THEN
 predicate=format('%I = %L',k,'nexus-piloto');
 EXECUTE format('CREATE POLICY local_clinic ON %I.%I TO nexus_pilot_runtime_v1 USING (%s) WITH CHECK (%s)',t.schemaname,t.tablename,predicate,predicate);
 END IF;
END LOOP;
END $$;
GRANT USAGE ON SCHEMA public,morpheus_changes_v1,nexus_pilot_refresh_v1,nexus_google_write_policy_v1 TO nexus_pilot_runtime_v1;

CREATE POLICY local_clinic_lease ON nexus_pilot_refresh_v1.operations TO nexus_pilot_runtime_v1
 USING (EXISTS (SELECT 1 FROM nexus_pilot_refresh_v1.fences f WHERE f.group_id=operations.group_id AND f.clinic_id='nexus-piloto'))
 WITH CHECK (EXISTS (SELECT 1 FROM nexus_pilot_refresh_v1.fences f WHERE f.group_id=operations.group_id AND f.clinic_id='nexus-piloto'));
DO $$ BEGIN
IF EXISTS(SELECT 1 FROM pg_auth_members WHERE member=(SELECT oid FROM pg_roles WHERE rolname='nexus_pilot_runtime_v1')) OR EXISTS(SELECT 1 FROM pg_class WHERE relowner=(SELECT oid FROM pg_roles WHERE rolname='nexus_pilot_runtime_v1')) THEN RAISE EXCEPTION 'runtime membership or ownership'; END IF;
END $$;

DO $$ BEGIN
IF has_database_privilege('nexus_pilot_runtime_v1',current_database(),'CREATE') OR has_schema_privilege('nexus_pilot_runtime_v1','public','CREATE') THEN RAISE EXCEPTION 'runtime DDL privilege'; END IF;
END $$;

INSERT INTO nexus_family_pilot_bookings(clinic_id,slot_id,contact_digest,role,motive,visit_kind,exams) VALUES ('foreign-clinic','foreign-slot','foreign-contact','PAI','test','test','test');
SET LOCAL ROLE nexus_pilot_runtime_v1;
INSERT INTO nexus_family_pilot_bookings(clinic_id,slot_id,contact_digest,role,motive,visit_kind,exams) VALUES ('nexus-piloto','synthetic-slot','synthetic-contact','PAI','test','test','test');
DO $$ BEGIN
IF (SELECT count(*) FROM nexus_family_pilot_bookings)<>1 THEN RAISE EXCEPTION 'tenant read leaked'; END IF;
BEGIN
INSERT INTO nexus_family_pilot_bookings(clinic_id,slot_id,contact_digest,role,motive,visit_kind,exams) VALUES ('foreign-clinic','other','other','PAI','test','test','test');
RAISE EXCEPTION 'foreign insert accepted';
EXCEPTION WHEN insufficient_privilege THEN NULL; END;
BEGIN
INSERT INTO nexus_family_pilot_bookings(clinic_id,slot_id,contact_digest,role,motive,visit_kind,exams) VALUES ('nexus-piloto','synthetic-slot','retry','PAI','test','test','test');
RAISE EXCEPTION 'duplicate accepted';
EXCEPTION WHEN unique_violation THEN NULL; END;
BEGIN
UPDATE nexus_family_pilot_bookings SET clinic_id='foreign-clinic' WHERE slot_id='synthetic-slot';
IF FOUND THEN RAISE EXCEPTION 'foreign update accepted'; END IF;
EXCEPTION WHEN insufficient_privilege THEN NULL; END;
IF (SELECT count(*) FROM nexus_family_pilot_bookings)<>1 THEN RAISE EXCEPTION 'retry duplicated'; END IF;
END $$;
RESET ROLE;
DO $$ BEGIN
IF (SELECT count(*) FROM nexus_family_pilot_bookings WHERE clinic_id='foreign-clinic')<>1 THEN RAISE EXCEPTION 'foreign row changed'; END IF;
END $$;

INSERT INTO nexus_family_pilot_events(clinic_id,event_digest,sender_digest,reply_text) VALUES ('foreign-clinic','foreign','s','original'),('nexus-piloto','own','s','original');
SET LOCAL ROLE nexus_pilot_runtime_v1;
DO $$ BEGIN
UPDATE nexus_family_pilot_events SET delivery_state='none' WHERE event_digest='foreign';
IF FOUND THEN RAISE EXCEPTION 'foreign UPDATE RLS failed'; END IF;
UPDATE nexus_family_pilot_events SET delivery_state='none' WHERE event_digest='own';
IF NOT FOUND THEN RAISE EXCEPTION 'own UPDATE blocked'; END IF;
END $$;
RESET ROLE;

ROLLBACK;
