-- REVIEWED OWNER MIGRATION ONLY. No policy update, grant, review or OAuth I/O.
-- Runtime/receiver roles have no capability to issue administrative consent.
-- The separately authenticated administrator must record the actual new human
-- request, then an exact technical plan review. The technical review may be an
-- agent review recorded by the owner; it must not be labeled human approval.
-- A digest/reference alone proves nothing.
BEGIN;
CREATE SCHEMA nexus_v8_policy_renewal;
REVOKE ALL ON SCHEMA nexus_v8_policy_renewal FROM PUBLIC,nexus_v6_runtime;

CREATE TABLE nexus_v8_policy_renewal.admin_grants (
    request_ref TEXT PRIMARY KEY CHECK (request_ref ~ '^[A-Za-z0-9][A-Za-z0-9_.:-]{7,127}$'),
    requested_at TIMESTAMPTZ NOT NULL,
    purpose TEXT NOT NULL CHECK (purpose='new-solo-functional-test'),
    binding_hash BYTEA NOT NULL CHECK (octet_length(binding_hash)=32),
    config_sha256 TEXT NOT NULL CHECK (config_sha256 ~ '^[0-9a-f]{64}$'),
    valid_from TIMESTAMPTZ NOT NULL,
    valid_until TIMESTAMPTZ NOT NULL,
    request_evidence_sha256 TEXT NOT NULL CHECK (request_evidence_sha256 ~ '^[0-9a-f]{64}$'),
    recorded_by NAME NOT NULL DEFAULT session_user,
    recorded_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CHECK (requested_at=valid_from AND valid_from<valid_until
           AND valid_until<=requested_at+interval '24 hours'),
    CHECK (requested_at<=recorded_at AND recorded_at<valid_until)
);
CREATE TABLE nexus_v8_policy_renewal.plan_reviews (
    review_ref TEXT PRIMARY KEY CHECK (review_ref ~ '^[A-Za-z0-9][A-Za-z0-9_.:-]{7,127}$'),
    request_ref TEXT NOT NULL UNIQUE REFERENCES nexus_v8_policy_renewal.admin_grants(request_ref),
    plan_sha256 TEXT NOT NULL UNIQUE CHECK (plan_sha256 ~ '^[0-9a-f]{64}$'),
    review_evidence_sha256 TEXT NOT NULL CHECK (review_evidence_sha256 ~ '^[0-9a-f]{64}$'),
    recorded_by NAME NOT NULL DEFAULT session_user,
    recorded_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
CREATE TABLE nexus_v8_policy_renewal.renewals (
    request_ref TEXT PRIMARY KEY REFERENCES nexus_v8_policy_renewal.admin_grants(request_ref),
    review_ref TEXT NOT NULL UNIQUE REFERENCES nexus_v8_policy_renewal.plan_reviews(review_ref),
    plan_sha256 TEXT NOT NULL UNIQUE CHECK (plan_sha256 ~ '^[0-9a-f]{64}$'),
    binding_hash BYTEA NOT NULL CHECK (octet_length(binding_hash)=32),
    config_sha256 TEXT NOT NULL CHECK (config_sha256 ~ '^[0-9a-f]{64}$'),
    old_revision BIGINT NOT NULL CHECK (old_revision>0),
    new_revision BIGINT NOT NULL CHECK (new_revision>old_revision),
    old_valid_until TIMESTAMPTZ NOT NULL,
    new_valid_until TIMESTAMPTZ NOT NULL,
    envelope_sha256 TEXT NOT NULL CHECK (envelope_sha256 ~ '^[0-9a-f]{64}$'),
    recorded_by NAME NOT NULL DEFAULT session_user,
    recorded_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CHECK (old_valid_until<new_valid_until AND recorded_at<new_valid_until
           AND new_valid_until<=recorded_at+interval '24 hours')
);

CREATE FUNCTION nexus_v8_policy_renewal.stamp_administrator()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $$
BEGIN
    IF current_user<>session_user OR current_user<>'nexus_inbox_teste' THEN
        RAISE EXCEPTION 'renewal_owner_required' USING ERRCODE='42501';
    END IF;
    NEW.recorded_by := session_user;
    NEW.recorded_at := clock_timestamp();
    RETURN NEW;
END;
$$;
CREATE FUNCTION nexus_v8_policy_renewal.immutable_history()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $$
BEGIN
    RAISE EXCEPTION 'renewal_history_is_immutable' USING ERRCODE='23514';
END;
$$;
CREATE TRIGGER grant_administrator BEFORE INSERT ON nexus_v8_policy_renewal.admin_grants
    FOR EACH ROW EXECUTE FUNCTION nexus_v8_policy_renewal.stamp_administrator();
CREATE TRIGGER review_administrator BEFORE INSERT ON nexus_v8_policy_renewal.plan_reviews
    FOR EACH ROW EXECUTE FUNCTION nexus_v8_policy_renewal.stamp_administrator();
CREATE TRIGGER renewal_administrator BEFORE INSERT ON nexus_v8_policy_renewal.renewals
    FOR EACH ROW EXECUTE FUNCTION nexus_v8_policy_renewal.stamp_administrator();
CREATE TRIGGER grants_immutable BEFORE UPDATE OR DELETE OR TRUNCATE
    ON nexus_v8_policy_renewal.admin_grants FOR EACH STATEMENT
    EXECUTE FUNCTION nexus_v8_policy_renewal.immutable_history();
CREATE TRIGGER reviews_immutable BEFORE UPDATE OR DELETE OR TRUNCATE
    ON nexus_v8_policy_renewal.plan_reviews FOR EACH STATEMENT
    EXECUTE FUNCTION nexus_v8_policy_renewal.immutable_history();
CREATE TRIGGER renewals_immutable BEFORE UPDATE OR DELETE OR TRUNCATE
    ON nexus_v8_policy_renewal.renewals FOR EACH STATEMENT
    EXECUTE FUNCTION nexus_v8_policy_renewal.immutable_history();
REVOKE ALL ON ALL TABLES IN SCHEMA nexus_v8_policy_renewal FROM PUBLIC,nexus_v6_runtime;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA nexus_v8_policy_renewal FROM PUBLIC,nexus_v6_runtime;
COMMIT;
