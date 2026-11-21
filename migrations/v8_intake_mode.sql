-- Owner-applied, versioned format choice for NEW solo intakes only.
-- Existing state_json, binding hashes, inbox, outbox and sessions are unchanged.
-- No runtime DDL, SECURITY DEFINER, new role grant or provider effect.
BEGIN;

ALTER TABLE nexus_v7_test.v8_intake_states
    ADD COLUMN IF NOT EXISTS protocol_version SMALLINT NOT NULL DEFAULT 1;

-- Replace only the stage enumeration introduced by v8_fresh_intake.sql.
-- PostgreSQL assigns its name automatically; resolve that name from the exact
-- table and stage expression instead of assuming its numeric suffix.
DO $$
DECLARE
    stage_constraint NAME;
BEGIN
    FOR stage_constraint IN
        SELECT conname FROM pg_constraint
        WHERE conrelid='nexus_v7_test.v8_intake_states'::regclass
            AND contype='c'
            AND (conname='v8_intake_versioned_stage'
                 OR (pg_get_constraintdef(oid) LIKE '%state_json%stage%'
                     AND pg_get_constraintdef(oid) LIKE '%WAIT_USER%'
                     AND pg_get_constraintdef(oid) LIKE '%FINAL_REVIEW%'))
    LOOP
        EXECUTE format('ALTER TABLE nexus_v7_test.v8_intake_states DROP CONSTRAINT %I',
                       stage_constraint);
    END LOOP;
END;
$$;

ALTER TABLE nexus_v7_test.v8_intake_states
    ADD CONSTRAINT v8_intake_versioned_stage CHECK ((
        (protocol_version=1
            AND NOT state_json ? 'protocol_version' AND NOT state_json ? 'mode'
            AND state_json ? 'stage'
            AND state_json->>'stage' IN ('WAIT_USER','MOTIVE','REVIEW_MOTIVE','VISIT',
                'REVIEW_VISIT','EXAMS','REVIEW_EXAMS','EXAM_KIND','REVIEW_EXAM_KIND',
                'FINAL_REVIEW','COMPLETE'))
        OR (protocol_version=2
            AND state_json->'protocol_version' IS NOT DISTINCT FROM '2'::jsonb
            AND state_json ? 'mode' AND state_json ? 'stage'
            AND ((state_json->>'stage' IN ('WAIT_USER','MODE')
                    AND state_json->'mode' IS NOT DISTINCT FROM 'null'::jsonb)
                OR (state_json->>'stage' IN ('MOTIVE','REVIEW_MOTIVE','VISIT',
                        'REVIEW_VISIT','EXAMS','REVIEW_EXAMS','EXAM_KIND','REVIEW_EXAM_KIND',
                        'FINAL_REVIEW','COMPLETE')
                    AND state_json->>'mode' IN ('text','audio'))))) IS TRUE);

CREATE OR REPLACE FUNCTION nexus_v7_test.v8_intake_format_identity_guard()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP='INSERT' THEN
        IF NEW.protocol_version=2 AND (NEW.revision<>0
            OR NEW.state_json IS DISTINCT FROM jsonb_build_object(
                'stage','WAIT_USER','answers','{}'::jsonb,'pending_choice',NULL,
                'last_user_at',NULL,'completion_event_digest',NULL,'confirmed_at',NULL,
                'protocol_version',2,'mode',NULL)) THEN
            RAISE EXCEPTION 'v8_new_format_intake_must_be_empty' USING ERRCODE='23514';
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.protocol_version IS DISTINCT FROM OLD.protocol_version THEN
        RAISE EXCEPTION 'v8_intake_protocol_is_immutable' USING ERRCODE='23514';
    END IF;
    IF NEW.protocol_version=2 THEN
        IF OLD.state_json->'mode' IS DISTINCT FROM NEW.state_json->'mode'
            AND NOT (OLD.state_json->>'stage'='MODE'
                AND OLD.state_json->'mode' IS NOT DISTINCT FROM 'null'::jsonb
                AND NEW.state_json->>'stage'='MOTIVE'
                AND NEW.state_json->>'mode' IN ('text','audio')
                AND NEW.revision=OLD.revision+1) THEN
            RAISE EXCEPTION 'v8_chosen_format_is_immutable' USING ERRCODE='23514';
        END IF;
        IF OLD.state_json->>'stage'='WAIT_USER'
            AND NEW.state_json IS DISTINCT FROM OLD.state_json
            AND NEW.state_json->>'stage' IS DISTINCT FROM 'MODE' THEN
            RAISE EXCEPTION 'v8_initial_format_choice_required' USING ERRCODE='23514';
        END IF;
    END IF;
    RETURN NEW;
END;
$$;
DROP TRIGGER IF EXISTS v8_intake_format_identity_guard ON nexus_v7_test.v8_intake_states;
CREATE TRIGGER v8_intake_format_identity_guard BEFORE INSERT OR UPDATE
    ON nexus_v7_test.v8_intake_states FOR EACH ROW
    EXECUTE FUNCTION nexus_v7_test.v8_intake_format_identity_guard();

CREATE TABLE IF NOT EXISTS nexus_v7_test.v8_intake_voice (
    intake_id TEXT NOT NULL REFERENCES nexus_v7_test.v8_intake_states(intake_id),
    event_digest TEXT NOT NULL CHECK (event_digest ~ '^[0-9a-f]{64}$'),
    proof_json JSONB NOT NULL CHECK (jsonb_typeof(proof_json)='object'),
    proof_hmac TEXT NOT NULL CHECK (proof_hmac ~ '^[0-9a-f]{64}$'),
    created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (intake_id,event_digest),
    FOREIGN KEY (intake_id,event_digest)
        REFERENCES nexus_v7_test.v8_intake_inbox(intake_id,event_digest)
);
DROP TRIGGER IF EXISTS v8_intake_voice_immutable ON nexus_v7_test.v8_intake_voice;
CREATE TRIGGER v8_intake_voice_immutable BEFORE UPDATE OR DELETE
    ON nexus_v7_test.v8_intake_voice FOR EACH ROW
    EXECUTE FUNCTION nexus_v7_test.v8_intake_immutable_history();

CREATE TABLE IF NOT EXISTS nexus_v7_test.v8_intake_audio_outbox (
    intake_id TEXT NOT NULL REFERENCES nexus_v7_test.v8_intake_states(intake_id),
    scope TEXT NOT NULL DEFAULT 'INTAKE' CHECK (scope IN ('INTAKE','SESSION')),
    message_key TEXT NOT NULL,
    intake_revision BIGINT NOT NULL CHECK (intake_revision>=0),
    stage TEXT NOT NULL,
    purpose TEXT NOT NULL CHECK (purpose IN ('OPENING','PROMPT','RETRY')),
    context_sha256 TEXT NOT NULL CHECK (context_sha256 ~ '^[0-9a-f]{64}$'),
    descriptor_json JSONB NOT NULL CHECK (jsonb_typeof(descriptor_json)='object'),
    payload_json JSONB NOT NULL CHECK (jsonb_typeof(payload_json)='object'),
    payload_sha256 TEXT NOT NULL CHECK (payload_sha256 ~ '^[0-9a-f]{64}$'),
    expires_at TIMESTAMPTZ NOT NULL,
    state TEXT NOT NULL DEFAULT 'PLANNED'
        CHECK (state IN ('PLANNED','ATTEMPTED','ACCEPTED','REJECTED','UNKNOWN')),
    provider_id TEXT UNIQUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    attempted_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    PRIMARY KEY (intake_id,scope,message_key),
    UNIQUE (intake_id,scope,intake_revision,purpose,context_sha256),
    CHECK ((state='ACCEPTED' AND provider_id IS NOT NULL)
        OR (state<>'ACCEPTED' AND provider_id IS NULL)),
    CHECK ((state='PLANNED' AND attempted_at IS NULL AND completed_at IS NULL)
        OR (state='ATTEMPTED' AND attempted_at IS NOT NULL AND completed_at IS NULL)
        OR (state IN ('ACCEPTED','REJECTED','UNKNOWN')
            AND attempted_at IS NOT NULL AND completed_at IS NOT NULL))
);

CREATE OR REPLACE FUNCTION nexus_v7_test.v8_intake_audio_once()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP='DELETE' THEN
        RAISE EXCEPTION 'v8_intake_audio_receipt_is_immutable' USING ERRCODE='23514';
    END IF;
    IF (NEW.intake_id,NEW.scope,NEW.message_key,NEW.intake_revision,NEW.stage,NEW.purpose,
        NEW.context_sha256,NEW.descriptor_json,NEW.payload_json,NEW.payload_sha256,
        NEW.expires_at,NEW.created_at)
       IS DISTINCT FROM
       (OLD.intake_id,OLD.scope,OLD.message_key,OLD.intake_revision,OLD.stage,OLD.purpose,
        OLD.context_sha256,OLD.descriptor_json,OLD.payload_json,OLD.payload_sha256,
        OLD.expires_at,OLD.created_at)
       OR NOT ((OLD.state='PLANNED' AND NEW.state='ATTEMPTED'
                    AND NEW.attempted_at IS NOT NULL
                    AND NEW.completed_at IS NULL AND NEW.provider_id IS NULL)
           OR (OLD.state='ATTEMPTED' AND NEW.state IN ('ACCEPTED','REJECTED','UNKNOWN')
                    AND NEW.attempted_at IS NOT DISTINCT FROM OLD.attempted_at
                    AND NEW.completed_at IS NOT NULL)) THEN
        RAISE EXCEPTION 'v8_intake_audio_receipt_is_immutable' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END;
$$;
DROP TRIGGER IF EXISTS v8_intake_audio_once ON nexus_v7_test.v8_intake_audio_outbox;
CREATE TRIGGER v8_intake_audio_once BEFORE UPDATE OR DELETE
    ON nexus_v7_test.v8_intake_audio_outbox FOR EACH ROW
    EXECUTE FUNCTION nexus_v7_test.v8_intake_audio_once();

-- Preserve every original promotion check. V2 derives audio_enabled from the
-- completed immutable format choice and additionally requires its own prompt,
-- inbox row and transition. The owner verifier authenticates and replays those
-- exact raw bytes before INSERT; SQL does not fabricate that verification.
CREATE OR REPLACE FUNCTION nexus_v7_test.v8_session_fresh_origin_guard()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    intake nexus_v7_test.v8_intake_states%ROWTYPE;
    complete_digest TEXT;
    chosen_audio BOOLEAN;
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
    chosen_audio := (intake.protocol_version=2 AND intake.state_json->>'mode'='audio');
    IF NOT FOUND OR intake.state_json->>'stage' IS DISTINCT FROM 'COMPLETE'
        OR NEW.session_id IS DISTINCT FROM intake.intake_id
        OR (NEW.clinic_id,NEW.sender_digest,NEW.calendar_id,NEW.binding_json,NEW.self_review_approved)
           IS DISTINCT FROM
           (intake.clinic_id,intake.sender_digest,intake.calendar_id,intake.binding_json,TRUE)
        OR NEW.audio_enabled IS DISTINCT FROM chosen_audio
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
    IF intake.protocol_version=2 AND NOT EXISTS (
        SELECT 1 FROM nexus_v7_test.v8_intake_events e
        JOIN nexus_v7_test.v8_intake_inbox i
            ON i.intake_id=e.intake_id AND i.event_digest=e.inbox_event_digest
        JOIN nexus_v7_test.v8_intake_outbox o
            ON o.intake_id=e.intake_id AND o.intake_revision=e.from_revision
        WHERE e.intake_id=intake.intake_id
            AND e.from_revision=1 AND e.to_revision=2
            AND e.event_kind=CASE WHEN chosen_audio THEN 'ACTION_AUDIO' ELSE 'ACTION_TEXT' END
            AND e.data_json->>'from_stage'='MODE' AND e.data_json->>'stage'='MOTIVE'
            AND e.data_json->'state'->'protocol_version'='2'::jsonb
            AND e.data_json->'state'->'mode'=intake.state_json->'mode'
            AND o.stage='MODE' AND o.state='ACCEPTED'
            AND o.provider_id IS NOT NULL AND o.completed_at IS NOT NULL) THEN
        RAISE EXCEPTION 'v8_fresh_format_choice_evidence_required' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END;
$$;

REVOKE ALL ON FUNCTION nexus_v7_test.v8_intake_format_identity_guard()
    FROM PUBLIC,nexus_v6_runtime;
REVOKE ALL ON FUNCTION nexus_v7_test.v8_session_fresh_origin_guard()
    FROM PUBLIC,nexus_v6_runtime;
REVOKE ALL ON FUNCTION nexus_v7_test.v8_intake_audio_once()
    FROM PUBLIC,nexus_v6_runtime;
REVOKE ALL ON nexus_v7_test.v8_intake_voice,nexus_v7_test.v8_intake_audio_outbox
    FROM PUBLIC,nexus_v6_runtime;
GRANT SELECT ON nexus_v7_test.v8_intake_audio_outbox TO nexus_v6_runtime;
COMMIT;
