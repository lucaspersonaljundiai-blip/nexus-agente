
CREATE SCHEMA morpheus_changes_v1;
CREATE TABLE morpheus_changes_v1.bookings (
 clinic TEXT NOT NULL, booking TEXT NOT NULL, calendar TEXT NOT NULL,
 professional TEXT NOT NULL, unit TEXT NOT NULL, event TEXT NOT NULL,
 starts TIMESTAMPTZ NOT NULL, ends TIMESTAMPTZ NOT NULL, etag TEXT NOT NULL,
 active BOOLEAN NOT NULL DEFAULT TRUE, pending TEXT,
 revision BIGINT NOT NULL DEFAULT 0 CHECK(revision>=0),
 PRIMARY KEY(clinic,booking), CHECK(ends>starts));
CREATE TABLE morpheus_changes_v1.operations (
 clinic TEXT NOT NULL, operation_id TEXT NOT NULL, booking TEXT NOT NULL,
 calendar TEXT NOT NULL, professional TEXT NOT NULL, unit TEXT NOT NULL,
 operation TEXT NOT NULL CHECK(operation IN ('reschedule','cancel')),
 fingerprint TEXT NOT NULL, starts TIMESTAMPTZ NOT NULL, ends TIMESTAMPTZ NOT NULL,
 state TEXT NOT NULL CHECK(state IN ('claimed','unknown','applied','conflict','rejected')),
 PRIMARY KEY(clinic,operation_id),
 FOREIGN KEY(clinic,booking) REFERENCES morpheus_changes_v1.bookings(clinic,booking));
CREATE TABLE morpheus_changes_v1.applied_events (
 clinic TEXT NOT NULL, operation_id TEXT NOT NULL, booking TEXT NOT NULL,
 revision BIGINT NOT NULL CHECK(revision>0), event TEXT NOT NULL,
 resulting_etag TEXT,
 PRIMARY KEY(clinic,operation_id), UNIQUE(clinic,booking,revision),
 FOREIGN KEY(clinic,operation_id) REFERENCES morpheus_changes_v1.operations(clinic,operation_id),
 FOREIGN KEY(clinic,booking) REFERENCES morpheus_changes_v1.bookings(clinic,booking));
