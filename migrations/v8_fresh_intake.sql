-- Owner-applied fresh solo intake. This migration sends nothing, starts no
-- Google run and never rewrites an existing V8 or legacy business record.
-- The receiver may read the route/receipts and append exact signed raw bytes.
BEGIN;

CREATE TABLE IF NOT EXISTS nexus_v7_test.v8_intake_states (
    intake_id TEXT PRIMARY KEY,
    clinic_id TEXT NOT NULL,
    sender_digest TEXT NOT NULL CHECK (sender_digest ~ '^[0-9a-f]{64}$'),
    calendar_id TEXT NOT NULL,
    binding_json JSONB NOT NULL CHECK (jsonb_typeof(binding_json)='object'),
    binding_hash TEXT NOT NULL CHECK (binding_hash ~ '^[0-9a-f]{64}$'),
    request_ref TEXT NOT NULL UNIQUE,
    self_review_approved BOOLEAN NOT NULL CHECK (self_review_approved),
    created_at TIMESTAMPTZ NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL,
    revision BIGINT NOT NULL DEFAULT 0 CHECK (revision>=0),
    state_json JSONB NOT NULL CHECK (jsonb_typeof(state_json)='object'),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CHECK (expires_at>created_at AND expires_at<=created_at+interval '24 hours'),
    CHECK (state_json->>'stage' IN ('WAIT_USER','MOTIVE','REVIEW_MOTIVE','VISIT',
        'REVIEW_VISIT','EXAMS','REVIEW_EXAMS','EXAM_KIND','REVIEW_EXAM_KIND',
        'FINAL_REVIEW','COMPLETE')),
    CHECK (jsonb_typeof(state_json->'answers')='object')
);

CREATE TABLE IF NOT EXISTS nexus_v7_test.v8_intake_inbox (
    intake_id TEXT NOT NULL REFERENCES nexus_v7_test.v8_intake_states(intake_id),
    event_digest TEXT NOT NULL CHECK (event_digest ~ '^[0-9a-f]{64}$'),
    raw BYTEA NOT NULL CHECK (octet_length(raw) BETWEEN 1 AND 32768),
    signature TEXT NOT NULL CHECK (signature ~ '^sha256=[0-9a-f]{64}$'),
    raw_sha256 TEXT NOT NULL CHECK (raw_sha256 ~ '^[0-9a-f]{64}$'),
    created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (intake_id,event_digest)
);

CREATE TABLE IF NOT EXISTS nexus_v7_test.v8_intake_events (
    intake_id TEXT NOT NULL REFERENCES nexus_v7_test.v8_intake_states(intake_id),
    event_ref TEXT NOT NULL,
    event_kind TEXT NOT NULL,
    from_revision BIGINT NOT NULL,
    to_revision BIGINT NOT NULL,
    inbox_event_digest TEXT,
    data_json JSONB NOT NULL CHECK (jsonb_typeof(data_json)='object'),
    created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (intake_id,event_ref),
    UNIQUE (intake_id,inbox_event_digest),
    FOREIGN KEY (intake_id,inbox_event_digest)
        REFERENCES nexus_v7_test.v8_intake_inbox(intake_id,event_digest),
    CHECK (from_revision>=0 AND to_revision BETWEEN from_revision AND from_revision+1)
);

CREATE TABLE IF NOT EXISTS nexus_v7_test.v8_intake_outbox (
    intake_id TEXT NOT NULL REFERENCES nexus_v7_test.v8_intake_states(intake_id),
    message_key TEXT NOT NULL,
    intake_revision BIGINT NOT NULL CHECK (intake_revision>=0),
    stage TEXT NOT NULL,
    context_sha256 TEXT NOT NULL CHECK (context_sha256 ~ '^[0-9a-f]{64}$'),
    payload_json JSONB NOT NULL CHECK (jsonb_typeof(payload_json)='object'),
    actions_json JSONB NOT NULL CHECK (jsonb_typeof(actions_json)='array'),
    payload_sha256 TEXT NOT NULL CHECK (payload_sha256 ~ '^[0-9a-f]{64}$'),
    expires_at TIMESTAMPTZ,
    state TEXT NOT NULL DEFAULT 'PLANNED'
        CHECK (state IN ('PLANNED','ATTEMPTED','ACCEPTED','REJECTED','UNKNOWN')),
    provider_id TEXT UNIQUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    attempted_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    PRIMARY KEY (intake_id,message_key),
    UNIQUE (intake_id,intake_revision,stage),
    CHECK ((state='ACCEPTED' AND provider_id IS NOT NULL)
        OR (state<>'ACCEPTED' AND provider_id IS NULL)),
    CHECK ((state='PLANNED' AND attempted_at IS NULL AND completed_at IS NULL)
        OR (state='ATTEMPTED' AND attempted_at IS NOT NULL AND completed_at IS NULL)
        OR (state IN ('ACCEPTED','REJECTED','UNKNOWN')
            AND attempted_at IS NOT NULL AND completed_at IS NOT NULL))
);

CREATE OR REPLACE FUNCTION nexus_v7_test.v8_intake_immutable_history()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'v8_intake_history_is_immutable' USING ERRCODE='23514';
END;
$$;
DROP TRIGGER IF EXISTS v8_intake_inbox_immutable ON nexus_v7_test.v8_intake_inbox;
CREATE TRIGGER v8_intake_inbox_immutable BEFORE UPDATE OR DELETE
    ON nexus_v7_test.v8_intake_inbox FOR EACH ROW
    EXECUTE FUNCTION nexus_v7_test.v8_intake_immutable_history();
DROP TRIGGER IF EXISTS v8_intake_events_immutable ON nexus_v7_test.v8_intake_events;
CREATE TRIGGER v8_intake_events_immutable BEFORE UPDATE OR DELETE
    ON nexus_v7_test.v8_intake_events FOR EACH ROW
    EXECUTE FUNCTION nexus_v7_test.v8_intake_immutable_history();

CREATE OR REPLACE FUNCTION nexus_v7_test.v8_intake_immutable_identity()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP='DELETE' THEN
        RAISE EXCEPTION 'v8_intake_identity_is_immutable' USING ERRCODE='23514';
    END IF;
    IF (NEW.intake_id,NEW.clinic_id,NEW.sender_digest,NEW.calendar_id,NEW.binding_json,
        NEW.binding_hash,NEW.request_ref,NEW.self_review_approved,NEW.created_at,NEW.expires_at)
       IS DISTINCT FROM
       (OLD.intake_id,OLD.clinic_id,OLD.sender_digest,OLD.calendar_id,OLD.binding_json,
        OLD.binding_hash,OLD.request_ref,OLD.self_review_approved,OLD.created_at,OLD.expires_at)
       OR (NEW.state_json IS DISTINCT FROM OLD.state_json
           AND (NEW.revision<>OLD.revision+1 OR OLD.state_json->>'stage'='COMPLETE'))
       OR (NEW.state_json IS NOT DISTINCT FROM OLD.state_json AND NEW.revision<>OLD.revision) THEN
        RAISE EXCEPTION 'v8_intake_identity_is_immutable' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END;
$$;
DROP TRIGGER IF EXISTS v8_intake_identity_immutable ON nexus_v7_test.v8_intake_states;
CREATE TRIGGER v8_intake_identity_immutable BEFORE UPDATE OR DELETE
    ON nexus_v7_test.v8_intake_states FOR EACH ROW
    EXECUTE FUNCTION nexus_v7_test.v8_intake_immutable_identity();

CREATE OR REPLACE FUNCTION nexus_v7_test.v8_intake_outbox_once()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP='DELETE' THEN
        RAISE EXCEPTION 'v8_intake_receipt_is_immutable' USING ERRCODE='23514';
    END IF;
    IF (NEW.intake_id,NEW.message_key,NEW.intake_revision,NEW.stage,NEW.context_sha256,
        NEW.payload_json,NEW.actions_json,NEW.payload_sha256,NEW.expires_at,NEW.created_at)
       IS DISTINCT FROM
       (OLD.intake_id,OLD.message_key,OLD.intake_revision,OLD.stage,OLD.context_sha256,
        OLD.payload_json,OLD.actions_json,OLD.payload_sha256,OLD.expires_at,OLD.created_at)
       OR NOT ((OLD.state='PLANNED' AND NEW.state='ATTEMPTED'
                    AND NEW.attempted_at IS NOT NULL
                    AND NEW.completed_at IS NULL AND NEW.provider_id IS NULL)
           OR (OLD.state='ATTEMPTED' AND NEW.state IN ('ACCEPTED','REJECTED','UNKNOWN')
                    AND NEW.attempted_at IS NOT DISTINCT FROM OLD.attempted_at
                    AND NEW.completed_at IS NOT NULL)) THEN
        RAISE EXCEPTION 'v8_intake_receipt_is_immutable' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END;
$$;
DROP TRIGGER IF EXISTS v8_intake_outbox_once ON nexus_v7_test.v8_intake_outbox;
CREATE TRIGGER v8_intake_outbox_once BEFORE UPDATE OR DELETE
    ON nexus_v7_test.v8_intake_outbox FOR EACH ROW
    EXECUTE FUNCTION nexus_v7_test.v8_intake_outbox_once();

-- Every pre-existing session receives only the legacy discriminator default.
-- Neither legacy lineage nor an old booking is copied into a fresh session.
ALTER TABLE nexus_v7_test.v8_session_sessions
    ADD COLUMN IF NOT EXISTS origin_kind TEXT NOT NULL DEFAULT 'LEGACY_ADOPTION',
    ADD COLUMN IF NOT EXISTS fresh_intake_id TEXT;
ALTER TABLE nexus_v7_test.v8_session_sessions
    ALTER COLUMN source_run_id DROP NOT NULL,
    ALTER COLUMN carried_run_id DROP NOT NULL,
    ALTER COLUMN source_revision DROP NOT NULL,
    ALTER COLUMN source_state_sha256 DROP NOT NULL,
    ALTER COLUMN carried_state_sha256 DROP NOT NULL;
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint
        WHERE conrelid='nexus_v7_test.v8_session_sessions'::regclass
        AND conname='v8_session_exact_origin') THEN
        ALTER TABLE nexus_v7_test.v8_session_sessions ADD CONSTRAINT v8_session_exact_origin CHECK (
            (origin_kind='LEGACY_ADOPTION' AND fresh_intake_id IS NULL
                AND source_run_id IS NOT NULL AND carried_run_id IS NOT NULL
                AND source_revision IS NOT NULL AND source_state_sha256 IS NOT NULL
                AND carried_state_sha256 IS NOT NULL)
            OR (origin_kind='FRESH_INTAKE' AND fresh_intake_id IS NOT NULL
                AND source_run_id IS NULL AND carried_run_id IS NULL
                AND source_revision IS NULL AND source_state_sha256 IS NULL
                AND carried_state_sha256 IS NULL));
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint
        WHERE conrelid='nexus_v7_test.v8_session_sessions'::regclass
        AND conname='v8_session_fresh_intake_unique') THEN
        ALTER TABLE nexus_v7_test.v8_session_sessions ADD CONSTRAINT v8_session_fresh_intake_unique
            UNIQUE (fresh_intake_id);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint
        WHERE conrelid='nexus_v7_test.v8_session_sessions'::regclass
        AND conname='v8_session_fresh_intake_fk') THEN
        ALTER TABLE nexus_v7_test.v8_session_sessions ADD CONSTRAINT v8_session_fresh_intake_fk
            FOREIGN KEY (fresh_intake_id) REFERENCES nexus_v7_test.v8_intake_states(intake_id);
    END IF;
END;
$$;

-- A separate trigger extends immutable identity, so reapplying the older
-- versioned migration cannot silently remove protection for the new fields.
CREATE OR REPLACE FUNCTION nexus_v7_test.v8_session_fresh_origin_guard()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    intake nexus_v7_test.v8_intake_states%ROWTYPE;
    complete_digest TEXT;
BEGIN
    IF TG_OP='UPDATE' THEN
        IF (NEW.origin_kind,NEW.fresh_intake_id) IS DISTINCT FROM
           (OLD.origin_kind,OLD.fresh_intake_id) THEN
            RAISE EXCEPTION 'v8_session_origin_is_immutable' USING ERRCODE='23514';
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.origin_kind<>'FRESH_INTAKE' THEN
        RETURN NEW;
    END IF;
    SELECT * INTO intake FROM nexus_v7_test.v8_intake_states
        WHERE intake_id=NEW.fresh_intake_id FOR SHARE;
    complete_digest := intake.state_json->>'completion_event_digest';
    IF NOT FOUND OR intake.state_json->>'stage' IS DISTINCT FROM 'COMPLETE'
        OR NEW.session_id IS DISTINCT FROM intake.intake_id
        OR (NEW.clinic_id,NEW.sender_digest,NEW.calendar_id,NEW.binding_json,NEW.self_review_approved)
           IS DISTINCT FROM
           (intake.clinic_id,intake.sender_digest,intake.calendar_id,intake.binding_json,TRUE)
        OR NEW.audio_enabled IS DISTINCT FROM FALSE
        OR NEW.answers_json IS DISTINCT FROM intake.state_json->'answers'
        OR NEW.confirmed_at IS DISTINCT FROM (intake.state_json->>'confirmed_at')::timestamptz
        OR NEW.confirmed_at IS DISTINCT FROM (intake.state_json->>'last_user_at')::timestamptz
        OR NEW.expires_at IS DISTINCT FROM NEW.confirmed_at+interval '24 hours'
        OR NEW.phase IS DISTINCT FROM 'NEEDS_OFFER' OR NEW.generation<>0 OR NEW.revision<>0
        OR complete_digest IS NULL OR complete_digest !~ '^[0-9a-f]{64}$'
        OR NEW.state_json IS DISTINCT FROM jsonb_build_object(
            'options','[]'::jsonb,'offer_expires_at',NULL,'selected_slot',NULL,
            'selection_event_digest',NULL,'confirmation_event_digest',NULL,
            'professional_event_digest',NULL,'professional_expires_at',NULL,
            'booking',NULL,'last_user_at',intake.state_json->'confirmed_at') THEN
        RAISE EXCEPTION 'v8_complete_fresh_intake_required' USING ERRCODE='23514';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM nexus_v7_test.v8_intake_events e
        JOIN nexus_v7_test.v8_intake_inbox i
            ON i.intake_id=e.intake_id AND i.event_digest=e.inbox_event_digest
        WHERE e.intake_id=intake.intake_id AND e.inbox_event_digest=complete_digest
            AND e.from_revision=intake.revision-1 AND e.to_revision=intake.revision
            AND e.data_json->>'from_stage'='FINAL_REVIEW'
            AND e.data_json->>'stage'='COMPLETE'
            AND e.data_json->'state'=intake.state_json)
        OR NOT EXISTS (SELECT 1 FROM nexus_v7_test.v8_intake_outbox o
            WHERE o.intake_id=intake.intake_id AND o.intake_revision=intake.revision-1
                AND o.stage='FINAL_REVIEW' AND o.state='ACCEPTED'
                AND o.provider_id IS NOT NULL AND o.completed_at IS NOT NULL) THEN
        RAISE EXCEPTION 'v8_fresh_completion_evidence_required' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END;
$$;
DROP TRIGGER IF EXISTS v8_session_fresh_origin_guard ON nexus_v7_test.v8_session_sessions;
CREATE TRIGGER v8_session_fresh_origin_guard BEFORE INSERT OR UPDATE
    ON nexus_v7_test.v8_session_sessions FOR EACH ROW
    EXECUTE FUNCTION nexus_v7_test.v8_session_fresh_origin_guard();

REVOKE ALL ON FUNCTION nexus_v7_test.v8_intake_immutable_history() FROM PUBLIC,nexus_v6_runtime;
REVOKE ALL ON FUNCTION nexus_v7_test.v8_intake_immutable_identity() FROM PUBLIC,nexus_v6_runtime;
REVOKE ALL ON FUNCTION nexus_v7_test.v8_intake_outbox_once() FROM PUBLIC,nexus_v6_runtime;
REVOKE ALL ON FUNCTION nexus_v7_test.v8_session_fresh_origin_guard() FROM PUBLIC,nexus_v6_runtime;
REVOKE ALL ON nexus_v7_test.v8_intake_states,nexus_v7_test.v8_intake_inbox,
    nexus_v7_test.v8_intake_events,nexus_v7_test.v8_intake_outbox FROM PUBLIC,nexus_v6_runtime;
GRANT SELECT ON nexus_v7_test.v8_intake_states,nexus_v7_test.v8_intake_inbox,
    nexus_v7_test.v8_intake_outbox TO nexus_v6_runtime;
GRANT INSERT ON nexus_v7_test.v8_intake_inbox TO nexus_v6_runtime;
COMMIT;
