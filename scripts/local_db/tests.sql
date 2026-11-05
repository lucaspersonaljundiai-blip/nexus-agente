
INSERT INTO nexus_family_pilot_bookings(clinic_id,slot_id,contact_digest,role,motive,visit_kind,exams) VALUES ('foreign-clinic','foreign-slot','foreign-contact','PAI','test','test','test');
SET LOCAL ROLE nexus_pilot_runtime_v1;
INSERT INTO nexus_family_pilot_bookings(clinic_id,slot_id,contact_digest,role,motive,visit_kind,exams) VALUES ('nexus-piloto','synthetic-slot','synthetic-contact','PAI','test','test','test');
DO $$ BEGIN
IF (SELECT count(*) FROM nexus_family_pilot_bookings)<>1 THEN RAISE EXCEPTION 'tenant read leaked'; END IF;
BEGIN
INSERT INTO nexus_family_pilot_bookings(clinic_id,slot_id,contact_digest,role,motive,visit_kind,exams) VALUES ('foreign-clinic','other','other','PAI','test','test','test');
RAISE EXCEPTION 'foreign insert accepted';
EXCEPTION WHEN insufficient_privilege THEN NULL; END;
BEGIN
INSERT INTO nexus_family_pilot_bookings(clinic_id,slot_id,contact_digest,role,motive,visit_kind,exams) VALUES ('nexus-piloto','synthetic-slot','retry','PAI','test','test','test');
RAISE EXCEPTION 'duplicate accepted';
EXCEPTION WHEN unique_violation THEN NULL; END;
BEGIN
UPDATE nexus_family_pilot_bookings SET clinic_id='foreign-clinic' WHERE slot_id='synthetic-slot';
IF FOUND THEN RAISE EXCEPTION 'foreign update accepted'; END IF;
EXCEPTION WHEN insufficient_privilege THEN NULL; END;
IF (SELECT count(*) FROM nexus_family_pilot_bookings)<>1 THEN RAISE EXCEPTION 'retry duplicated'; END IF;
END $$;
RESET ROLE;
DO $$ BEGIN
IF (SELECT count(*) FROM nexus_family_pilot_bookings WHERE clinic_id='foreign-clinic')<>1 THEN RAISE EXCEPTION 'foreign row changed'; END IF;
END $$;

INSERT INTO nexus_family_pilot_events(clinic_id,event_digest,sender_digest,reply_text) VALUES ('foreign-clinic','foreign','s','original'),('nexus-piloto','own','s','original');
SET LOCAL ROLE nexus_pilot_runtime_v1;
DO $$ BEGIN
UPDATE nexus_family_pilot_events SET delivery_state='none' WHERE event_digest='foreign';
IF FOUND THEN RAISE EXCEPTION 'foreign UPDATE RLS failed'; END IF;
UPDATE nexus_family_pilot_events SET delivery_state='none' WHERE event_digest='own';
IF NOT FOUND THEN RAISE EXCEPTION 'own UPDATE blocked'; END IF;
END $$;
RESET ROLE;
