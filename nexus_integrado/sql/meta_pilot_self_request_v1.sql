-- REVIEW SPEC ONLY: no execution, route, grants, patient registry or booking.
-- Fictional pilot and provisional protocol nexus-fictional-self-create-start-v1
-- require review before activation. Exact text: NEXUS TESTE AGENDAR PARA MIM.
-- No reply context. This is NOT consent, clinical identity or confirmation.
-- Runtime needs SELECT/INSERT only; immutable source ingress is mandatory.
-- Real PG concurrency/ACK, retention/replay tombstones and least privilege remain
-- prerequisites. No runtime DELETE/TRUNCATE/schema ownership. Cleanup must keep
-- replay barriers; removing rows must not reauthorize an old message.
CREATE SCHEMA nexus_meta_pilot_requests_v1;
CREATE TABLE nexus_meta_pilot_requests_v1.requests (
 origin_event_hash BYTEA PRIMARY KEY
   REFERENCES nexus_meta_ingress_v1.receipts(event_hash),
 request_ref TEXT UNIQUE NOT NULL,
 patient_ref TEXT UNIQUE NOT NULL,
 created_at TIMESTAMPTZ NOT NULL,
 key_id TEXT NOT NULL,
 nonce BYTEA NOT NULL CHECK(octet_length(nonce)=12),
 ciphertext BYTEA NOT NULL,
 CHECK(request_ref <> patient_ref)
);
CREATE FUNCTION nexus_meta_pilot_requests_v1.reject_request_update() RETURNS trigger
LANGUAGE plpgsql AS $$ BEGIN
 RAISE EXCEPTION 'Immutable fictional request';
END $$;
CREATE TRIGGER immutable_request BEFORE UPDATE ON nexus_meta_pilot_requests_v1.requests
 FOR EACH ROW EXECUTE FUNCTION nexus_meta_pilot_requests_v1.reject_request_update();
