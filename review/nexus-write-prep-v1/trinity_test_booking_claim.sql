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
-- No lease, reconciliation or cleanup job is installed by this migration.

