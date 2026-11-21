-- Additive native V8 briefing queue. No backfill, dispatcher, credential,
-- Calendar write, or notification is started by this migration.
BEGIN;

CREATE TABLE IF NOT EXISTS nexus_v7_test.v8_session_briefings (
    job_key TEXT PRIMARY KEY CHECK (job_key ~ '^[0-9a-f]{64}$'),
    session_id TEXT NOT NULL REFERENCES nexus_v7_test.v8_session_booking_claims(session_id),
    clinic_id TEXT NOT NULL,
    phone_id TEXT NOT NULL CHECK (phone_id ~ '^[0-9]{5,40}$'),
    recipient_digest TEXT NOT NULL CHECK (recipient_digest ~ '^[0-9a-f]{64}$'),
    booking_id TEXT NOT NULL,
    origin_sha256 TEXT NOT NULL CHECK (origin_sha256 ~ '^[0-9a-f]{64}$'),
    booking_revision BIGINT NOT NULL CHECK (booking_revision>=0),
    position_sha256 TEXT NOT NULL CHECK (position_sha256 ~ '^[0-9a-f]{64}$'),
    position_json JSONB NOT NULL CHECK (jsonb_typeof(position_json)='object'),
    kind TEXT NOT NULL CHECK (kind IN ('PREVIEW','SCHEDULED')),
    not_before TIMESTAMPTZ NOT NULL,
    deadline TIMESTAMPTZ NOT NULL,
    payload_digest TEXT NOT NULL CHECK (payload_digest ~ '^[0-9a-f]{64}$'),
    state TEXT NOT NULL CHECK (state IN ('NOT_SCHEDULED','PENDING','ATTEMPTED',
        'ACCEPTED','DELIVERED','FAILED','UNKNOWN','CANCELLED','EXPIRED')),
    presentation_json JSONB,
    presentation_hmac TEXT CHECK (presentation_hmac ~ '^[0-9a-f]{64}$'),
    provider_digest TEXT CHECK (provider_digest ~ '^[0-9a-f]{64}$'),
    created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    attempted_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    delivery_observed_at TIMESTAMPTZ,
    UNIQUE(session_id,booking_revision,kind),
    UNIQUE(provider_digest),
    CHECK (not_before<deadline),
    CHECK (kind<>'SCHEDULED' OR not_before=deadline-interval '10 minutes'),
    CHECK ((presentation_json IS NULL)=(presentation_hmac IS NULL)),
    CHECK (presentation_json IS NULL OR jsonb_typeof(presentation_json)='object'),
    CHECK (state NOT IN ('ATTEMPTED','ACCEPTED','DELIVERED','FAILED','UNKNOWN') OR attempted_at IS NOT NULL),
    CHECK (state NOT IN ('ACCEPTED','DELIVERED') OR provider_digest IS NOT NULL),
    CHECK (state<>'DELIVERED' OR delivery_observed_at IS NOT NULL),
    CHECK (completed_at IS NULL OR completed_at>=attempted_at)
);

-- A callback can arrive after POST but before its accepted provider id is
-- persisted. Keep immutable verified status facts and reconcile while holding
-- the same provider advisory lock in both paths.
CREATE TABLE IF NOT EXISTS nexus_v7_test.v8_session_briefing_deliveries (
    source_session_id TEXT NOT NULL,
    clinic_id TEXT NOT NULL,
    phone_id TEXT NOT NULL CHECK (phone_id ~ '^[0-9]{5,40}$'),
    recipient_digest TEXT NOT NULL CHECK (recipient_digest ~ '^[0-9a-f]{64}$'),
    provider_digest TEXT NOT NULL CHECK (provider_digest ~ '^[0-9a-f]{64}$'),
    event_digest TEXT NOT NULL CHECK (event_digest ~ '^[0-9a-f]{64}$'),
    state TEXT NOT NULL CHECK (state IN ('DELIVERED','FAILED')),
    occurred_at TIMESTAMPTZ NOT NULL,
    observed_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY(clinic_id,phone_id,recipient_digest,provider_digest,event_digest),
    FOREIGN KEY(source_session_id,event_digest)
        REFERENCES nexus_v7_test.v8_session_inbox(session_id,event_digest)
);

CREATE OR REPLACE FUNCTION nexus_v7_test.v8_briefing_delivery_immutable()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'native_briefing_delivery_immutable';
END;
$$;

CREATE OR REPLACE FUNCTION nexus_v7_test.v8_briefing_once()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
DECLARE
    base_valid BOOLEAN;
BEGIN
    IF TG_OP='DELETE' THEN
        RAISE EXCEPTION 'native_briefing_immutable';
    END IF;
    IF TG_OP='INSERT' THEN
        SELECT EXISTS (
            SELECT 1 FROM nexus_v7_test.v8_session_booking_claims b
            JOIN nexus_v7_test.v8_session_sessions s USING(session_id)
            WHERE b.session_id=NEW.session_id AND b.status='CONFIRMED'
              AND s.phase='BOOKED' AND s.clinic_id=NEW.clinic_id
              AND NEW.booking_id=b.run_id||':'||b.operation_ref
        ) INTO base_valid;
        IF base_valid IS NOT TRUE OR NEW.state NOT IN ('NOT_SCHEDULED','PENDING','EXPIRED')
            OR NEW.attempted_at IS NOT NULL OR NEW.completed_at IS NOT NULL
            OR NEW.provider_digest IS NOT NULL OR NEW.delivery_observed_at IS NOT NULL
            OR NEW.presentation_json IS NOT NULL OR NEW.presentation_hmac IS NOT NULL THEN
            RAISE EXCEPTION 'native_briefing_verified_origin_required';
        END IF;
        RETURN NEW;
    END IF;
    IF (NEW.job_key,NEW.session_id,NEW.clinic_id,NEW.phone_id,NEW.recipient_digest,
        NEW.booking_id,NEW.origin_sha256,NEW.booking_revision,NEW.position_sha256,
        NEW.position_json,NEW.kind,NEW.not_before,NEW.deadline,NEW.payload_digest,NEW.created_at)
        IS DISTINCT FROM
       (OLD.job_key,OLD.session_id,OLD.clinic_id,OLD.phone_id,OLD.recipient_digest,
        OLD.booking_id,OLD.origin_sha256,OLD.booking_revision,OLD.position_sha256,
        OLD.position_json,OLD.kind,OLD.not_before,OLD.deadline,OLD.payload_digest,OLD.created_at) THEN
        RAISE EXCEPTION 'native_briefing_identity_immutable';
    END IF;
    IF OLD.presentation_json IS NULL AND NEW.presentation_json IS NOT NULL THEN
        IF OLD.state<>'PENDING' OR NEW.state<>'PENDING' OR NEW.presentation_hmac IS NULL
            OR (NEW.attempted_at,NEW.completed_at,NEW.provider_digest,NEW.delivery_observed_at)
               IS DISTINCT FROM (OLD.attempted_at,OLD.completed_at,OLD.provider_digest,OLD.delivery_observed_at) THEN
            RAISE EXCEPTION 'native_briefing_presentation_once';
        END IF;
        RETURN NEW;
    END IF;
    IF (NEW.presentation_json,NEW.presentation_hmac) IS DISTINCT FROM
       (OLD.presentation_json,OLD.presentation_hmac) THEN
        RAISE EXCEPTION 'native_briefing_presentation_immutable';
    END IF;
    IF NEW IS NOT DISTINCT FROM OLD THEN RETURN NEW; END IF;
    IF OLD.state IN ('NOT_SCHEDULED','PENDING') AND
       ((OLD.state='NOT_SCHEDULED' AND NEW.state='PENDING') OR NEW.state IN ('CANCELLED','EXPIRED')) AND
       (NEW.attempted_at,NEW.completed_at,NEW.provider_digest,NEW.delivery_observed_at)
          IS NOT DISTINCT FROM (NULL::timestamptz,NULL::timestamptz,NULL::text,NULL::timestamptz) THEN
        RETURN NEW;
    END IF;
    IF OLD.state='PENDING' AND NEW.state='ATTEMPTED' AND NEW.presentation_json IS NOT NULL
        AND NEW.attempted_at>=OLD.created_at AND NEW.attempted_at<=clock_timestamp()
        AND NEW.completed_at IS NULL AND NEW.provider_digest IS NULL
        AND NEW.delivery_observed_at IS NULL THEN
        RETURN NEW;
    END IF;
    IF OLD.state='ATTEMPTED' AND NEW.state IN ('ACCEPTED','FAILED','UNKNOWN','CANCELLED')
        AND NEW.attempted_at=OLD.attempted_at AND NEW.completed_at>=OLD.attempted_at
        AND NEW.delivery_observed_at IS NULL
        AND ((NEW.state='ACCEPTED' AND NEW.provider_digest IS NOT NULL)
             OR (NEW.state<>'ACCEPTED' AND NEW.provider_digest IS NULL)) THEN
        RETURN NEW;
    END IF;
    IF OLD.state IN ('ACCEPTED','FAILED') AND OLD.provider_digest IS NOT NULL
        AND NEW.state IN ('DELIVERED','FAILED') AND NEW.provider_digest=OLD.provider_digest
        AND NEW.attempted_at=OLD.attempted_at AND NEW.completed_at=OLD.completed_at
        AND NEW.delivery_observed_at IS NOT NULL
        AND EXISTS (SELECT 1 FROM nexus_v7_test.v8_session_briefing_deliveries d
            WHERE (d.source_session_id,d.clinic_id,d.phone_id,d.recipient_digest,d.provider_digest,d.state)=
                  (NEW.session_id,NEW.clinic_id,NEW.phone_id,NEW.recipient_digest,NEW.provider_digest,NEW.state)) THEN
        RETURN NEW;
    END IF;
    RAISE EXCEPTION 'native_briefing_attempt_or_receipt_immutable';
END;
$$;

DROP TRIGGER IF EXISTS v8_briefing_once ON nexus_v7_test.v8_session_briefings;
CREATE TRIGGER v8_briefing_once BEFORE INSERT OR UPDATE OR DELETE
    ON nexus_v7_test.v8_session_briefings FOR EACH ROW
    EXECUTE FUNCTION nexus_v7_test.v8_briefing_once();
DROP TRIGGER IF EXISTS v8_briefing_delivery_immutable ON nexus_v7_test.v8_session_briefing_deliveries;
CREATE TRIGGER v8_briefing_delivery_immutable BEFORE UPDATE OR DELETE
    ON nexus_v7_test.v8_session_briefing_deliveries FOR EACH ROW
    EXECUTE FUNCTION nexus_v7_test.v8_briefing_delivery_immutable();

REVOKE ALL ON nexus_v7_test.v8_session_briefings,nexus_v7_test.v8_session_briefing_deliveries
    FROM PUBLIC,nexus_v6_runtime;
-- The existing ingress can route accepted provider receipts to the original
-- V8 session inbox. It cannot enqueue jobs, alter attempts, or assert delivery.
GRANT SELECT ON nexus_v7_test.v8_session_briefings TO nexus_v6_runtime;
REVOKE ALL ON FUNCTION nexus_v7_test.v8_briefing_once() FROM PUBLIC,nexus_v6_runtime;
REVOKE ALL ON FUNCTION nexus_v7_test.v8_briefing_delivery_immutable() FROM PUBLIC,nexus_v6_runtime;
COMMIT;
