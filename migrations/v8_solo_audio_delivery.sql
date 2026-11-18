BEGIN;
ALTER TABLE nexus_v7_test.outbox
    ADD COLUMN IF NOT EXISTS delivery_state text
    CHECK (delivery_state IN ('DELIVERED', 'READ', 'FAILED'));
COMMIT;
