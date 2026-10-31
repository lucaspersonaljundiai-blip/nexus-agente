-- REVIEW ONLY: no approval records, grants, or production execution.
BEGIN;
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
-- Owner/private custody is checked at runtime. No INSERT or GRANT here.
ROLLBACK;
