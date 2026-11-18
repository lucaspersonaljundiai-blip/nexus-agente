"""Finite orchestration: no offer before intake, and no retry after uncertainty."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import unittest

from scripts.v7_private_driver import drive, main
from scripts.v6_private_pilot_host import V6StepResult, Tick
from scripts.v7_meta_host_wsgi import V7HostApplication


class DriverTests(unittest.TestCase):
    def flow(self, results, *, stage='motive', started='V7_STARTED'):
        self.now=datetime.now(timezone.utc)
        self.calls=[]
        results=iter(results)
        def tick():
            self.calls.append('tick')
            return next(results)
        return SimpleNamespace(
            runtime=SimpleNamespace(clock=lambda:self.now,
                config=SimpleNamespace(closes_at=self.now+timedelta(minutes=20))),
            start_once=lambda:started,tick_once=tick,
            conversation=SimpleNamespace(snapshot=lambda:SimpleNamespace(stage=stage)))

    def test_questions_wait_without_issuing_offer_then_complete(self):
        flow=self.flow(['ACCEPTED_BY_META','WAITING_OR_HELD','ACCEPTED_BY_META',
            'V7_WAITING_SELECTION',V6StepResult(Tick.CONFIRM_PROMPT_ATTEMPTED,'ACCEPTED_BY_META'),
            'V7_WAITING_CONFIRMATION','V7_COMPLETE'])
        waits=[]
        self.assertEqual(drive(flow,sleep=waits.append,emit=lambda *a,**kw:None),'V7_COMPLETE_META_ACCEPTED')
        self.assertEqual(waits,[2,2,2])
        self.assertEqual(len(self.calls),7)

    def test_unknown_send_stops_after_one_tick(self):
        flow=self.flow(['UNKNOWN_NO_RETRY','ACCEPTED_BY_META'])
        self.assertEqual(drive(flow,emit=lambda *a,**kw:None),'V7_PHASE_HELD_NO_RETRY')
        self.assertEqual(len(self.calls),1)

    def test_booking_pending_does_not_run_again(self):
        flow=self.flow([V6StepResult(Tick.BOOKING_PENDING_NO_RETRY,'PENDING_RECONCILIATION')])
        self.assertEqual(drive(flow,emit=lambda *a,**kw:None),'V7_BOOKING_PHASE_HELD_NO_RETRY')
        self.assertEqual(len(self.calls),1)

    def test_denied_start_has_no_tick(self):
        flow=self.flow([],started='DENIED')
        self.assertEqual(drive(flow),'V7_START_DENIED_NO_RETRY')
        self.assertEqual(self.calls,[])

    def test_unknown_intake_state_is_not_polled(self):
        flow=self.flow(['WAITING_OR_HELD'],stage='held')
        self.assertEqual(drive(flow,emit=lambda *a,**kw:None),'V7_INTAKE_HELD_NO_RETRY')

    def test_v8_waits_for_medical_review_and_briefing_delivery(self):
        flow=self.flow(['V8_WAITING_MEDICAL_REVIEW','V8_WAITING_BRIEFING','V7_COMPLETE'])
        waits=[]
        self.assertEqual(drive(flow,sleep=waits.append,emit=lambda *a,**kw:None),'V7_COMPLETE_META_ACCEPTED')
        self.assertEqual(waits,[2,2])

    def test_default_cli_never_bootstraps(self):
        self.assertEqual(main({},['run']),2)

    def test_existing_callback_routes_to_v7_without_mutating_request(self):
        app=V7HostApplication({'NEXUS_V7_META_INGRESS_ENABLED':'YES'})
        calls=[]
        app.v7=lambda e,s:calls.append(e['PATH_INFO']) or [b'BOUND']
        request={'PATH_INFO':'/webhooks/whatsapp/v6'}
        self.assertEqual(app(request,lambda *a:None),[b'BOUND'])
        self.assertEqual(calls,['/webhooks/whatsapp/v7'])
        self.assertEqual(request['PATH_INFO'],'/webhooks/whatsapp/v6')

    def test_privacy_stays_static_and_health_is_not_e2e(self):
        app=V7HostApplication({})
        def forbidden(*a): raise AssertionError('No ingress construction')
        app.v7=app.v6=forbidden
        statuses=[]
        body=b''.join(app({'PATH_INFO':'/healthz','REQUEST_METHOD':'GET'},lambda s,h:statuses.append(s)))
        self.assertEqual(statuses,['200 OK'])
        self.assertIn(b'NOT_OPERATIONAL_PROOF',body)
        statuses=[]
        app({'PATH_INFO':'/privacidade','REQUEST_METHOD':'GET'},lambda s,h:statuses.append(s))
        self.assertEqual(statuses,['404 Not Found'])


if __name__=='__main__': unittest.main()
