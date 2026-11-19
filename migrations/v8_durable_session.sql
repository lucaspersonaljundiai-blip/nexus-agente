-- Explicit owner migration. No runtime DDL and no SECURITY DEFINER functions.
-- Receiver reads session/outbox/inbox and inserts only raw signed inbox data.
BEGIN;
CREATE TABLE IF NOT EXISTS nexus_v7_test.v8_session_sessions (
    session_id TEXT PRIMARY KEY,
    clinic_id TEXT NOT NULL,
    sender_digest TEXT NOT NULL CHECK (sender_digest ~ '^[0-9a-f]{64}$'),
    calendar_id TEXT NOT NULL,
    binding_json JSONB NOT NULL CHECK (jsonb_typeof(binding_json)='object'),
    answers_json JSONB NOT NULL CHECK (jsonb_typeof(answers_json)='object'),
    audio_enabled BOOLEAN NOT NULL,
    confirmed_at TIMESTAMPTZ NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL,
    self_review_approved BOOLEAN NOT NULL CHECK (self_review_approved),
    binding_hash TEXT NOT NULL CHECK (binding_hash ~ '^[0-9a-f]{64}$'),
    source_run_id TEXT NOT NULL,
    carried_run_id TEXT NOT NULL REFERENCES nexus_v7_test.intake_resumptions(target_run_id),
    source_revision INTEGER NOT NULL CHECK (source_revision>0),
    source_state_sha256 TEXT NOT NULL CHECK (source_state_sha256 ~ '^[0-9a-f]{64}$'),
    carried_state_sha256 TEXT NOT NULL CHECK (carried_state_sha256 ~ '^[0-9a-f]{64}$'),
    phase TEXT NOT NULL CHECK (phase IN ('NEEDS_OFFER','OFFERED','SELECTED','AWAITING_PROFESSIONAL',
        'APPROVED','NEEDS_REOFFER','BOOKING','BOOKED','HOLD','EXPIRED')),
    generation INTEGER NOT NULL DEFAULT 0 CHECK (generation>=0),
    revision BIGINT NOT NULL DEFAULT 0 CHECK (revision>=0),
    state_json JSONB NOT NULL CHECK (jsonb_typeof(state_json)='object'),
    created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CHECK (expires_at=confirmed_at+interval '24 hours'),
    CHECK (source_run_id<>carried_run_id),
    UNIQUE (source_run_id,clinic_id,sender_digest),
    UNIQUE (carried_run_id,clinic_id,sender_digest),
    FOREIGN KEY (source_run_id,clinic_id,sender_digest)
        REFERENCES nexus_v7_test.conversations(run_id,clinic_id,sender_digest),
    FOREIGN KEY (carried_run_id,clinic_id,sender_digest)
        REFERENCES nexus_v7_test.conversations(run_id,clinic_id,sender_digest)
);

CREATE TABLE IF NOT EXISTS nexus_v7_test.v8_session_inbox (
    session_id TEXT NOT NULL REFERENCES nexus_v7_test.v8_session_sessions(session_id),
    event_digest TEXT NOT NULL CHECK (event_digest ~ '^[0-9a-f]{64}$'),
    raw BYTEA NOT NULL CHECK (octet_length(raw) BETWEEN 1 AND 32768),
    signature TEXT NOT NULL CHECK (signature ~ '^sha256=[0-9a-f]{64}$'),
    raw_sha256 TEXT NOT NULL CHECK (raw_sha256 ~ '^[0-9a-f]{64}$'),
    created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (session_id,event_digest)
);
CREATE TABLE IF NOT EXISTS nexus_v7_test.v8_session_events (
    session_id TEXT NOT NULL REFERENCES nexus_v7_test.v8_session_sessions(session_id),
    event_ref TEXT NOT NULL,
    event_kind TEXT NOT NULL,
    from_revision BIGINT NOT NULL,
    to_revision BIGINT NOT NULL,
    inbox_event_digest TEXT,
    data_json JSONB NOT NULL CHECK (jsonb_typeof(data_json)='object'),
    created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (session_id,event_ref),
    UNIQUE (session_id,inbox_event_digest),
    FOREIGN KEY (session_id,inbox_event_digest)
        REFERENCES nexus_v7_test.v8_session_inbox(session_id,event_digest),
    CHECK (from_revision>=0 AND to_revision>=from_revision)
);
CREATE TABLE IF NOT EXISTS nexus_v7_test.v8_session_outbox (
    session_id TEXT NOT NULL REFERENCES nexus_v7_test.v8_session_sessions(session_id),
    message_key TEXT NOT NULL,
    session_revision BIGINT NOT NULL CHECK (session_revision>=0),
    generation INTEGER NOT NULL CHECK (generation>=0),
    phase TEXT NOT NULL,
    context_sha256 TEXT NOT NULL CHECK (context_sha256 ~ '^[0-9a-f]{64}$'),
    payload_json JSONB NOT NULL CHECK (jsonb_typeof(payload_json)='object'),
    actions_json JSONB NOT NULL CHECK (jsonb_typeof(actions_json)='array'),
    payload_sha256 TEXT NOT NULL CHECK (payload_sha256 ~ '^[0-9a-f]{64}$'),
    expires_at TIMESTAMPTZ,
    state TEXT NOT NULL DEFAULT 'PLANNED' CHECK (state IN ('PLANNED','ATTEMPTED','ACCEPTED','REJECTED','UNKNOWN')),
    provider_id TEXT UNIQUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    attempted_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    PRIMARY KEY (session_id,message_key),
    CHECK ((state='ACCEPTED' AND provider_id IS NOT NULL) OR (state<>'ACCEPTED' AND provider_id IS NULL)),
    CHECK (state='PLANNED' OR attempted_at IS NOT NULL)
);
CREATE TABLE IF NOT EXISTS nexus_v7_test.v8_session_booking_claims (
    session_id TEXT PRIMARY KEY REFERENCES nexus_v7_test.v8_session_sessions(session_id),
    run_id TEXT NOT NULL,
    operation_ref TEXT NOT NULL,
    generation INTEGER NOT NULL CHECK (generation>0),
    approval_sha256 TEXT NOT NULL CHECK (approval_sha256 ~ '^[0-9a-f]{64}$'),
    status TEXT NOT NULL CHECK (status IN ('CLAIMED','CONFIRMED','REJECTED','UNKNOWN')),
    event_id TEXT,
    claimed_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    verified_at TIMESTAMPTZ,
    CHECK ((status='CONFIRMED' AND event_id IS NOT NULL AND verified_at IS NOT NULL)
        OR (status<>'CONFIRMED' AND event_id IS NULL AND verified_at IS NULL)),
    UNIQUE (run_id,operation_ref)
);
CREATE TABLE IF NOT EXISTS nexus_v7_test.v8_session_epochs (
    session_id TEXT NOT NULL REFERENCES nexus_v7_test.v8_session_sessions(session_id),
    epoch_id TEXT NOT NULL,
    purpose TEXT NOT NULL CHECK (purpose IN ('AVAILABILITY','BOOKING','REFRESH')),
    phase TEXT NOT NULL CHECK (phase IN ('CLAIMED','PROVISION_ATTEMPTED','PREPARED','START_ATTEMPTED',
        'RUNNING','EXECUTE_ATTEMPTED','REFRESH_ATTEMPTED','STOP_ATTEMPTED','CLOSED','HOLD')),
    config_json JSONB NOT NULL CHECK (jsonb_typeof(config_json)='object'),
    policy_revision BIGINT CHECK (policy_revision>0),
    outcome_json JSONB,
    created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (session_id,epoch_id),
    UNIQUE (epoch_id)
);

CREATE OR REPLACE FUNCTION nexus_v7_test.v8_session_immutable_history()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'v8_session_history_is_immutable' USING ERRCODE='23514';
END;
$$;
DROP TRIGGER IF EXISTS v8_session_inbox_immutable ON nexus_v7_test.v8_session_inbox;
CREATE TRIGGER v8_session_inbox_immutable BEFORE UPDATE OR DELETE ON nexus_v7_test.v8_session_inbox
    FOR EACH ROW EXECUTE FUNCTION nexus_v7_test.v8_session_immutable_history();
DROP TRIGGER IF EXISTS v8_session_events_immutable ON nexus_v7_test.v8_session_events;
CREATE TRIGGER v8_session_events_immutable BEFORE UPDATE OR DELETE ON nexus_v7_test.v8_session_events
    FOR EACH ROW EXECUTE FUNCTION nexus_v7_test.v8_session_immutable_history();
CREATE OR REPLACE FUNCTION nexus_v7_test.v8_session_immutable_identity()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF (NEW.session_id,NEW.clinic_id,NEW.sender_digest,NEW.calendar_id,NEW.binding_json,
        NEW.answers_json,NEW.audio_enabled,NEW.confirmed_at,NEW.expires_at,NEW.self_review_approved,
        NEW.binding_hash,NEW.source_run_id,NEW.carried_run_id,NEW.source_revision,
        NEW.source_state_sha256,NEW.carried_state_sha256,NEW.created_at)
       IS DISTINCT FROM
       (OLD.session_id,OLD.clinic_id,OLD.sender_digest,OLD.calendar_id,OLD.binding_json,
        OLD.answers_json,OLD.audio_enabled,OLD.confirmed_at,OLD.expires_at,OLD.self_review_approved,
        OLD.binding_hash,OLD.source_run_id,OLD.carried_run_id,OLD.source_revision,
        OLD.source_state_sha256,OLD.carried_state_sha256,OLD.created_at)
       OR NEW.revision<OLD.revision OR NEW.generation<OLD.generation THEN
        RAISE EXCEPTION 'v8_session_identity_is_immutable' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END;
$$;
DROP TRIGGER IF EXISTS v8_session_identity_immutable ON nexus_v7_test.v8_session_sessions;
CREATE TRIGGER v8_session_identity_immutable BEFORE UPDATE ON nexus_v7_test.v8_session_sessions
    FOR EACH ROW EXECUTE FUNCTION nexus_v7_test.v8_session_immutable_identity();
REVOKE ALL ON FUNCTION nexus_v7_test.v8_session_immutable_history() FROM PUBLIC;
REVOKE ALL ON FUNCTION nexus_v7_test.v8_session_immutable_identity() FROM PUBLIC;
REVOKE ALL ON nexus_v7_test.v8_session_sessions,nexus_v7_test.v8_session_inbox,
    nexus_v7_test.v8_session_events,nexus_v7_test.v8_session_outbox,
    nexus_v7_test.v8_session_booking_claims,nexus_v7_test.v8_session_epochs FROM PUBLIC,nexus_v6_runtime;
GRANT SELECT ON nexus_v7_test.v8_session_sessions,nexus_v7_test.v8_session_inbox,
    nexus_v7_test.v8_session_outbox TO nexus_v6_runtime;
GRANT INSERT ON nexus_v7_test.v8_session_inbox TO nexus_v6_runtime;
COMMIT;
