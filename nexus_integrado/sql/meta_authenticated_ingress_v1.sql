-- REVIEW SPEC ONLY. Never executed by the adapter. No grants, roles or routes.
-- Host must approve retention/erasure and least privileges before any use with
-- real messages. Ciphertext contains sender/action; encryption is not anonymity.
-- Runtime requires SELECT/INSERT only, bounded transactions, independent key
-- custody, parameter-redacted logs, exclusive nonautocommit connections and TLS.
-- No booking, patient mapping, confirmation or outbox table is introduced.
CREATE SCHEMA nexus_meta_ingress_v1;
CREATE TABLE nexus_meta_ingress_v1.receipts (
 event_hash BYTEA PRIMARY KEY CHECK(octet_length(event_hash)=32),
 ingress_ref TEXT UNIQUE NOT NULL,
 received_at TIMESTAMPTZ NOT NULL,
 key_id TEXT NOT NULL,
 nonce BYTEA NOT NULL CHECK(octet_length(nonce)=12),
 ciphertext BYTEA NOT NULL
);
CREATE FUNCTION nexus_meta_ingress_v1.reject_receipt_update() RETURNS trigger
LANGUAGE plpgsql AS $$ BEGIN
 RAISE EXCEPTION 'Immutable ingress receipt';
END $$;
CREATE TRIGGER immutable_receipt BEFORE UPDATE ON nexus_meta_ingress_v1.receipts
 FOR EACH ROW EXECUTE FUNCTION nexus_meta_ingress_v1.reject_receipt_update();
-- Runtime has no DELETE/TRUNCATE/schema ownership. Separately privileged cleanup
-- needs retention and replay-tombstone design before deployment; deleting the
-- sole identity record must not make an old message a fresh business action.
