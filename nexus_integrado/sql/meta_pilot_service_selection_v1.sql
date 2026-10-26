-- REVIEW SPEC ONLY. Provisional TEST grammar, fictional pilot/default off.
-- No migration or activation here; Trinity protocol review/participant authority,
-- actual PG/ACL/concurrency, retention/replay tombstones remain prerequisites.
-- ALL writers lock the existing request row FOR UPDATE before head/history writes.
-- Runtime needs bounded READ COMMITTED transactions and row-lock privileges on
-- requests; do NOT grant uncontrolled UPDATE on request ciphertext as a shortcut.
CREATE SCHEMA nexus_meta_pilot_selections_v1;
CREATE SEQUENCE nexus_meta_pilot_selections_v1.revision_seq AS BIGINT NO CYCLE;
CREATE TABLE nexus_meta_pilot_selections_v1.selections (
 origin_event_hash BYTEA PRIMARY KEY REFERENCES nexus_meta_ingress_v1.receipts(event_hash),
 selection_ref TEXT UNIQUE NOT NULL,
 request_ref TEXT NOT NULL REFERENCES nexus_meta_pilot_requests_v1.requests(request_ref),
 revision BIGINT UNIQUE NOT NULL CHECK(revision > 0),
 created_at TIMESTAMPTZ NOT NULL,
 key_id TEXT NOT NULL,
 nonce BYTEA NOT NULL CHECK(octet_length(nonce)=12), ciphertext BYTEA NOT NULL,
 UNIQUE(request_ref,revision,selection_ref)
);
CREATE TABLE nexus_meta_pilot_selections_v1.heads (
 request_ref TEXT PRIMARY KEY REFERENCES nexus_meta_pilot_requests_v1.requests(request_ref),
 revision BIGINT NOT NULL,
 selection_ref TEXT NOT NULL,
 FOREIGN KEY(request_ref,revision,selection_ref)
   REFERENCES nexus_meta_pilot_selections_v1.selections(request_ref,revision,selection_ref)
);
CREATE FUNCTION nexus_meta_pilot_selections_v1.reject_selection_update() RETURNS trigger
LANGUAGE plpgsql AS $$ BEGIN
 RAISE EXCEPTION 'Immutable service selection';
END $$;
CREATE TRIGGER immutable_selection BEFORE UPDATE ON nexus_meta_pilot_selections_v1.selections
 FOR EACH ROW EXECUTE FUNCTION nexus_meta_pilot_selections_v1.reject_selection_update();
CREATE FUNCTION nexus_meta_pilot_selections_v1.monotonic_head() RETURNS trigger
LANGUAGE plpgsql AS $$ BEGIN
 IF NEW.request_ref IS DISTINCT FROM OLD.request_ref OR NEW.revision <= OLD.revision THEN
   RAISE EXCEPTION 'Selection head must advance';
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER monotonic_selection_head BEFORE UPDATE ON nexus_meta_pilot_selections_v1.heads
 FOR EACH ROW EXECUTE FUNCTION nexus_meta_pilot_selections_v1.monotonic_head();
-- No runtime DELETE/TRUNCATE/schema ownership/sequence reset. Retention needs a
-- separate authorized design preserving origin replay identity. No offers exist
-- here; future offer consumers must pin and revalidate the current head revision.
