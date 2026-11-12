-- Initial DDL for the dedicated free Google login pilot.
-- Use a private administrative session. Existing schemas cause a full rollback.
BEGIN;
SET LOCAL search_path = pg_catalog;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '30s';
DO $$
BEGIN
    IF current_database() <> 'nexus_whatsapp_inbox_teste' THEN
        RAISE EXCEPTION 'Wrong database for the free Google login pilot';
    END IF;
END;
$$;

-- From nexus_integrado/nexus_adaptacao/google_operator_login_pg.py (SCHEMA_SQL).
CREATE SCHEMA nexus_operator_v1;
CREATE TABLE nexus_operator_v1.login_intents (
 state_hash BYTEA PRIMARY KEY CHECK(octet_length(state_hash)=32),
 browser_hash BYTEA UNIQUE NOT NULL CHECK(octet_length(browser_hash)=32),
 csrf_hash BYTEA NOT NULL CHECK(octet_length(csrf_hash)=32),
 expires_at TIMESTAMPTZ NOT NULL, key_id TEXT NOT NULL,
 nonce BYTEA NOT NULL CHECK(octet_length(nonce)=12), ciphertext BYTEA NOT NULL,
 claimed_at TIMESTAMPTZ, completed_at TIMESTAMPTZ
);
CREATE TABLE nexus_operator_v1.bootstrap (
 approval_hash BYTEA PRIMARY KEY CHECK(octet_length(approval_hash)=32),
 expires_at TIMESTAMPTZ NOT NULL, consumed_at TIMESTAMPTZ,
 key_id TEXT NOT NULL, nonce BYTEA NOT NULL CHECK(octet_length(nonce)=12), ciphertext BYTEA NOT NULL
);
CREATE TABLE nexus_operator_v1.principals (
 subject_hash BYTEA PRIMARY KEY CHECK(octet_length(subject_hash)=32),
 clinic_hash BYTEA UNIQUE NOT NULL CHECK(octet_length(clinic_hash)=32),
 active BOOLEAN NOT NULL, key_id TEXT NOT NULL,
 nonce BYTEA NOT NULL CHECK(octet_length(nonce)=12), ciphertext BYTEA NOT NULL
);
CREATE TABLE nexus_operator_v1.sessions (
 session_hash BYTEA PRIMARY KEY CHECK(octet_length(session_hash)=32),
 subject_hash BYTEA NOT NULL REFERENCES nexus_operator_v1.principals(subject_hash),
 expires_at TIMESTAMPTZ NOT NULL, revoked BOOLEAN NOT NULL DEFAULT FALSE,
 key_id TEXT NOT NULL, nonce BYTEA NOT NULL CHECK(octet_length(nonce)=12), ciphertext BYTEA NOT NULL
);
CREATE TABLE nexus_operator_v1.browser_starts (
 cookie_hash BYTEA PRIMARY KEY CHECK(octet_length(cookie_hash)=32),
 csrf_hash BYTEA NOT NULL CHECK(octet_length(csrf_hash)=32), expires_at TIMESTAMPTZ NOT NULL
);
CREATE TABLE nexus_operator_v1.browser_callbacks (
 browser_hash BYTEA PRIMARY KEY CHECK(octet_length(browser_hash)=32),
 expires_at TIMESTAMPTZ NOT NULL, key_id TEXT NOT NULL,
 nonce BYTEA NOT NULL CHECK(octet_length(nonce)=12), ciphertext BYTEA NOT NULL
);
CREATE INDEX operator_sessions_expiry ON nexus_operator_v1.sessions(expires_at);
CREATE INDEX operator_intents_expiry ON nexus_operator_v1.login_intents(expires_at);
CREATE INDEX operator_callbacks_expiry ON nexus_operator_v1.browser_callbacks(expires_at);
CREATE INDEX operator_starts_expiry ON nexus_operator_v1.browser_starts(expires_at);

-- From nexus_integrado/nexus_adaptacao/google_operator_identification_pg.py (SCHEMA_SQL).
CREATE SCHEMA nexus_identification_v1;
CREATE TABLE nexus_identification_v1.supervisors (
 supervisor_hash BYTEA PRIMARY KEY CHECK(octet_length(supervisor_hash)=32),
 active BOOLEAN NOT NULL,
 lock_marker BOOLEAN NOT NULL DEFAULT FALSE CHECK(lock_marker=FALSE)
);
CREATE TABLE nexus_identification_v1.challenges (
 challenge_hash BYTEA PRIMARY KEY CHECK(octet_length(challenge_hash)=32),
 supervisor_hash BYTEA NOT NULL REFERENCES nexus_identification_v1.supervisors(supervisor_hash),
 browser_hash BYTEA NOT NULL CHECK(octet_length(browser_hash)=32),
 expires_at TIMESTAMPTZ NOT NULL, revoked BOOLEAN NOT NULL DEFAULT FALSE,
 claimed_at TIMESTAMPTZ, key_id TEXT NOT NULL,
 nonce BYTEA NOT NULL CHECK(octet_length(nonce)=12), ciphertext BYTEA NOT NULL
);
CREATE TABLE nexus_identification_v1.intents (
 state_hash BYTEA PRIMARY KEY CHECK(octet_length(state_hash)=32),
 challenge_hash BYTEA UNIQUE NOT NULL REFERENCES nexus_identification_v1.challenges(challenge_hash),
 preauth_hash BYTEA NOT NULL CHECK(octet_length(preauth_hash)=32),
 csrf_hash BYTEA NOT NULL CHECK(octet_length(csrf_hash)=32),
 expires_at TIMESTAMPTZ NOT NULL, claimed_at TIMESTAMPTZ,
 key_id TEXT NOT NULL, nonce BYTEA NOT NULL CHECK(octet_length(nonce)=12), ciphertext BYTEA NOT NULL
);
CREATE INDEX identification_challenges_expiry ON nexus_identification_v1.challenges(expires_at);
CREATE INDEX identification_intents_expiry ON nexus_identification_v1.intents(expires_at);

-- From nexus_integrado/nexus_adaptacao/google_operator_candidate_pg.py (SCHEMA_SQL).
CREATE TABLE nexus_identification_v1.candidates (
 challenge_hash BYTEA PRIMARY KEY REFERENCES nexus_identification_v1.challenges(challenge_hash),
 supervisor_hash BYTEA NOT NULL REFERENCES nexus_identification_v1.supervisors(supervisor_hash),
 verified_at TIMESTAMPTZ NOT NULL, expires_at TIMESTAMPTZ NOT NULL,
 key_id TEXT NOT NULL, nonce BYTEA NOT NULL CHECK(octet_length(nonce)=12),
 ciphertext BYTEA NOT NULL,
 CHECK(expires_at > verified_at),
 CHECK(expires_at <= verified_at + INTERVAL '300 seconds')
);
CREATE INDEX identification_candidates_expiry ON nexus_identification_v1.candidates(expires_at);

-- From nexus_integrado/nexus_adaptacao/google_oauth_pg_storage.py (SCHEMA_SQL).
CREATE SCHEMA nexus_oauth_v1;
CREATE TABLE nexus_oauth_v1.intents (
 state_hash BYTEA PRIMARY KEY CHECK (octet_length(state_hash)=32),
 context_hash BYTEA NOT NULL CHECK (octet_length(context_hash)=32),
 expires_at TIMESTAMPTZ NOT NULL, key_id TEXT NOT NULL,
 nonce BYTEA NOT NULL CHECK (octet_length(nonce)=12), ciphertext BYTEA NOT NULL
);
CREATE TABLE nexus_oauth_v1.preflight (
 state_hash BYTEA PRIMARY KEY CHECK (octet_length(state_hash)=32),
 claims_hash BYTEA NOT NULL CHECK (octet_length(claims_hash)=32),
 expires_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX intents_expiry ON nexus_oauth_v1.intents(expires_at);
CREATE TABLE nexus_oauth_v1.enrollment_locks (
 binding_hash BYTEA PRIMARY KEY CHECK (octet_length(binding_hash)=32),
 owner_hash BYTEA NOT NULL CHECK (octet_length(owner_hash)=32),
 created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE nexus_oauth_v1.tokens (
 binding_hash BYTEA PRIMARY KEY CHECK (octet_length(binding_hash)=32),
 key_id TEXT NOT NULL, nonce BYTEA NOT NULL CHECK (octet_length(nonce)=12),
 ciphertext BYTEA NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

REVOKE ALL ON SCHEMA nexus_operator_v1, nexus_identification_v1, nexus_oauth_v1 FROM PUBLIC;
REVOKE ALL ON ALL TABLES IN SCHEMA nexus_operator_v1, nexus_identification_v1, nexus_oauth_v1 FROM PUBLIC;

-- Dedicated runtime identity. A conflicting role aborts the entire transaction.
-- A private administrator sets its SCRAM credential before enabling LOGIN.
CREATE ROLE nexus_pilot_runtime_v1 NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE
    NOINHERIT NOREPLICATION NOBYPASSRLS;
GRANT CONNECT ON DATABASE nexus_whatsapp_inbox_teste TO nexus_pilot_runtime_v1;
GRANT USAGE ON SCHEMA nexus_identification_v1, nexus_operator_v1 TO nexus_pilot_runtime_v1;

-- PostgreSQL requires an UPDATE privilege to lock a row FOR UPDATE.
-- The marker cannot be used to change the identity or approval state.
ALTER TABLE nexus_operator_v1.principals
    ADD COLUMN lock_marker boolean NOT NULL DEFAULT false CHECK (lock_marker IS FALSE);

GRANT SELECT, UPDATE (lock_marker) ON nexus_identification_v1.supervisors TO nexus_pilot_runtime_v1;
GRANT SELECT, UPDATE (claimed_at) ON nexus_identification_v1.challenges TO nexus_pilot_runtime_v1;
GRANT SELECT, INSERT, UPDATE (claimed_at) ON nexus_identification_v1.intents TO nexus_pilot_runtime_v1;
GRANT INSERT ON nexus_identification_v1.candidates TO nexus_pilot_runtime_v1;

GRANT SELECT, INSERT, UPDATE (claimed_at, completed_at) ON nexus_operator_v1.login_intents TO nexus_pilot_runtime_v1;
GRANT SELECT, UPDATE (consumed_at) ON nexus_operator_v1.bootstrap TO nexus_pilot_runtime_v1;
GRANT SELECT, INSERT, UPDATE (lock_marker) ON nexus_operator_v1.principals TO nexus_pilot_runtime_v1;
GRANT SELECT, INSERT, UPDATE (revoked) ON nexus_operator_v1.sessions TO nexus_pilot_runtime_v1;
GRANT SELECT, INSERT, DELETE ON nexus_operator_v1.browser_starts TO nexus_pilot_runtime_v1;
GRANT SELECT, INSERT ON nexus_operator_v1.browser_callbacks TO nexus_pilot_runtime_v1;

-- Abort if inherited PUBLIC grants expose unrelated application tables or
-- allow the runtime to create permanent objects.
DO $$
DECLARE
    runtime_name constant text := 'nexus_pilot_runtime_v1';
BEGIN
    IF has_database_privilege(runtime_name, current_database(), 'CREATE')
       OR EXISTS (SELECT 1 FROM pg_namespace n
                  WHERE has_schema_privilege(runtime_name, n.oid, 'CREATE'))
       OR EXISTS (SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                  WHERE c.relkind IN ('r','p','v','m','f','S')
                    AND n.nspname NOT LIKE 'pg\_%' ESCAPE '\'
                    AND n.nspname NOT IN ('information_schema','nexus_operator_v1','nexus_identification_v1')
                    AND CASE WHEN c.relkind = 'S'
                             THEN has_sequence_privilege(runtime_name, c.oid, 'SELECT,USAGE,UPDATE')
                             ELSE has_any_column_privilege(runtime_name, c.oid, 'SELECT,INSERT,UPDATE,REFERENCES')
                               OR has_table_privilege(runtime_name, c.oid, 'DELETE,TRUNCATE,TRIGGER')
                        END)
    THEN
        RAISE EXCEPTION 'Runtime privileges exceed pilot login scope';
    END IF;
END;
$$;

COMMIT;
