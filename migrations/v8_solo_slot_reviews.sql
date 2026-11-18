BEGIN;
ALTER TABLE nexus_v6_test.offers
    ADD COLUMN IF NOT EXISTS v8_previous_selections text[] NOT NULL DEFAULT '{}';
COMMIT;
