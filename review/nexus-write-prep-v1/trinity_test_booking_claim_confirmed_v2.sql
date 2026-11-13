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
-- separate. No automatic worker, schema bootstrap or production grants supplied.

