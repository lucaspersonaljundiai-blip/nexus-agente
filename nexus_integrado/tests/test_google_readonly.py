"""Testes offline do adaptador Google, sem credenciais nem rede."""
import unittest
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit

from nexus_adaptacao.google_readonly import (
    CalendarReadOnlyError, fetch_google_busy_snapshot,
)


START = datetime(2026, 10, 20, 8, tzinfo=timezone(timedelta(hours=-3)))
END = START + timedelta(days=7)
NORMAL = {"id": "a01", "status": "confirmed", "transparency": "opaque",
          "start": {"dateTime": "2026-10-22T09:00:00-03:00"},
          "end": {"dateTime": "2026-10-22T10:00:00-03:00"},
          "summary": "Paciente confidencial", "description": "Dados sensíveis"}


class FakeTransport:
    def __init__(self, *pages):
        self.pages = list(pages)
        self.calls = []

    def __call__(self, url, headers):
        self.calls.append((url, headers))
        if not self.pages:
            raise RuntimeError("Sem resposta")
        page = self.pages.pop(0)
        if isinstance(page, BaseException):
            raise page
        return page


def make(loader, **kw):
    args = dict(calendar_id="nexus-test@group.calendar.google.com", professional_id="medica-a",
                unit_id="clinica-a", period_start=START, period_end=END,
                bearer_token="TOKEN-NÃO-REAL", fetched_at=START,
                page_loader=loader)
    args.update(kw)
    return fetch_google_busy_snapshot(**args)


class GoogleReadOnlyTest(unittest.TestCase):
    def test_01_empty_calendar_is_valid_but_yields_no_slots(self):
        snap = make(FakeTransport({"items": []}))
        self.assertEqual(snap.blockers, ())
        self.assertIsNotNone(snap.fingerprint)

    def test_02_busy_event(self):
        snap = make(FakeTransport({"items": [NORMAL]}))
        self.assertEqual(len(snap.blockers), 1)
        self.assertEqual(snap.blockers[0].start.hour, 9)

    def test_03_names_are_not_saved(self):
        snap = make(FakeTransport({"items": [NORMAL]}))
        self.assertNotIn("confidencial", str(snap).lower())
        self.assertNotIn("sensíveis", str(snap).lower())

    def test_04_no_write_http_only_get(self):
        transport = FakeTransport({"items": []})
        make(transport)
        url, headers = transport.calls[0]
        self.assertTrue(url.startswith("https://www.googleapis.com/calendar/v3/calendars/"))
        self.assertIn("Bearer ", headers["Authorization"])
        self.assertIn("singleEvents=true", url)
        self.assertIn("showDeleted=false", url)

    def test_05_only_minimal_fields(self):
        transport = FakeTransport({"items": []})
        make(transport)
        params = parse_qs(urlsplit(transport.calls[0][0]).query)
        self.assertNotIn("summary", params["fields"][0])
        self.assertNotIn("description", params["fields"][0])

    def test_06_cancelled_skipped(self):
        ev = {**NORMAL, "status": "cancelled"}
        self.assertEqual(make(FakeTransport({"items": [ev]})).blockers, ())

    def test_07_transparent_skipped(self):
        ev = {**NORMAL, "transparency": "transparent"}
        self.assertEqual(make(FakeTransport({"items": [ev]})).blockers, ())

    def test_08_tentative_still_busy(self):
        ev = {**NORMAL, "status": "tentative"}
        self.assertEqual(len(make(FakeTransport({"items": [ev]})).blockers), 1)

    def test_09_unknown_transparency_still_busy(self):
        ev = {**NORMAL, "transparency": "mystery"}
        self.assertEqual(len(make(FakeTransport({"items": [ev]})).blockers), 1)

    def test_10_all_day_interval_exclusive(self):
        ev = {"id": "d", "start": {"date": "2026-10-22"}, "end": {"date": "2026-10-24"}}
        a = make(FakeTransport({"items": [ev]})).blockers[0]
        self.assertEqual(a.start.hour, 0)
        self.assertEqual((a.end - a.start).total_seconds(), 2*86400)

    def test_11_recurrence_expanded_events(self):
        a = {**NORMAL, "id": "instance-a"}
        b = {**NORMAL, "id": "instance-b",
             "start": {"dateTime": "2026-10-23T09:00:00-03:00"},
             "end": {"dateTime": "2026-10-23T10:00:00-03:00"}}
        snap = make(FakeTransport({"items": [a, b]}))
        self.assertEqual(len(snap.blockers), 2)

    def test_12_page_tokens_consumed(self):
        transport = FakeTransport({"items": [NORMAL], "nextPageToken": "second"},
                                  {"items": []})
        make(transport)
        self.assertEqual(len(transport.calls), 2)
        self.assertEqual(parse_qs(urlsplit(transport.calls[1][0]).query)["pageToken"], ["second"])

    def test_13_incomplete_first_page_fails(self):
        with self.assertRaises(CalendarReadOnlyError):
            make(FakeTransport({}))

    def test_14_repeated_page_token_fails(self):
        with self.assertRaises(CalendarReadOnlyError):
            make(FakeTransport({"items": [], "nextPageToken": "x"},
                               {"items": [], "nextPageToken": "x"}))

    def test_15_missing_last_page_fails(self):
        with self.assertRaises(CalendarReadOnlyError):
            make(FakeTransport({"items": [], "nextPageToken": "x"}))

    def test_16_page_limit_fails(self):
        with self.assertRaises(CalendarReadOnlyError):
            make(FakeTransport({"items": [], "nextPageToken": "x"}), max_pages=1)

    def test_17_invalid_event_fails_whole_read(self):
        with self.assertRaises(CalendarReadOnlyError):
            make(FakeTransport({"items": [NORMAL, {"id":"broken"}]}))

    def test_18_naive_event_datetime_rejected(self):
        ev = {**NORMAL, "start": {"dateTime": "2026-10-22T09:00:00"}}
        with self.assertRaises(CalendarReadOnlyError):
            make(FakeTransport({"items": [ev]}))

    def test_19_invalid_event_interval(self):
        ev = {**NORMAL, "end": {"dateTime": "2026-10-22T09:00:00-03:00"}}
        with self.assertRaises(CalendarReadOnlyError):
            make(FakeTransport({"items": [ev]}))

    def test_20_mixed_date_and_datetime(self):
        ev = {**NORMAL, "end": {"date": "2026-10-23"}}
        with self.assertRaises(CalendarReadOnlyError):
            make(FakeTransport({"items": [ev]}))

    def test_21_invalid_request_without_token(self):
        with self.assertRaises(CalendarReadOnlyError):
            make(FakeTransport({"items": []}), bearer_token="")

    def test_22_invalid_window(self):
        with self.assertRaises(CalendarReadOnlyError):
            make(FakeTransport({"items": []}), period_end=START)

    def test_23_max_window(self):
        with self.assertRaises(CalendarReadOnlyError):
            make(FakeTransport({"items": []}), period_end=START+timedelta(days=400))

    def test_24_invalid_zone(self):
        with self.assertRaises(CalendarReadOnlyError):
            make(FakeTransport({"items": []}), calendar_timezone="not-a-zone")

    def test_25_unexpected_transport_exception_does_not_leak_details(self):
        with self.assertRaises(CalendarReadOnlyError) as ctx:
            make(FakeTransport(RuntimeError("SECRET-DO-TOKEN")))
        self.assertNotIn("SECRET-DO-TOKEN", str(ctx.exception))

    def test_26_fingerprint_order_independent(self):
        a = NORMAL
        b = {**NORMAL, "id": "b", "start": {"dateTime": "2026-10-23T09:00:00-03:00"},
             "end": {"dateTime": "2026-10-23T10:00:00-03:00"}}
        self.assertEqual(make(FakeTransport({"items": [a, b]})).fingerprint,
                         make(FakeTransport({"items": [b, a]})).fingerprint)

    def test_27_duplicate_event_idempotent(self):
        self.assertEqual(len(make(FakeTransport({"items": [NORMAL, NORMAL]})).blockers), 1)

    def test_28_snapshot_freshness(self):
        snap = make(FakeTransport({"items": []}))
        snap.require_fresh(now=START+timedelta(minutes=4))
        with self.assertRaises(CalendarReadOnlyError):
            snap.require_fresh(now=START+timedelta(minutes=6))

    def test_29_snapshot_coverage(self):
        snap = make(FakeTransport({"items": []}))
        self.assertTrue(snap.covers(START, END))
        self.assertFalse(snap.covers(START-timedelta(minutes=1), END))

    def test_30_independent_professionals(self):
        s = make(FakeTransport({"items": [NORMAL]}), professional_id="fisioterapeuta-b")
        self.assertEqual(s.blockers[0].professional_id, "fisioterapeuta-b")

    def test_31_no_event_id_error(self):
        ev = {x:y for x,y in NORMAL.items() if x!="id"}
        with self.assertRaises(CalendarReadOnlyError):
            make(FakeTransport({"items": [ev]}))

    def test_32_invalid_fetched_at(self):
        with self.assertRaises(ValueError):
            make(FakeTransport({"items": []}), fetched_at=datetime(2026,10,20))

    def test_33_no_token_in_public_snapshot(self):
        snap = make(FakeTransport({"items": []}))
        self.assertNotIn("TOKEN-NÃO-REAL", repr(snap))

    def test_34_page_is_list_fails_closed(self):
        with self.assertRaises(CalendarReadOnlyError):
            make(FakeTransport([NORMAL]))

    def test_35_bad_event_item_fails_closed(self):
        with self.assertRaises(CalendarReadOnlyError):
            make(FakeTransport({"items": [None]}))

    def test_36_empty_page_token_fails(self):
        with self.assertRaises(CalendarReadOnlyError):
            make(FakeTransport({"items": [], "nextPageToken": ""}))

    def test_37_all_day_summer_time_dst(self):
        ev = {"id":"dst", "start":{"date":"2026-10-31"}, "end":{"date":"2026-11-02"}}
        snap = make(FakeTransport({"items":[ev]}), calendar_timezone="America/New_York")
        self.assertEqual((snap.blockers[0].end.astimezone(timezone.utc) - snap.blockers[0].start.astimezone(timezone.utc)).total_seconds(), 49*3600)

    def test_38_google_calendar_id_encoded(self):
        transport = FakeTransport({"items": []})
        make(transport, calendar_id="example+calendar@group.calendar.google.com")
        self.assertIn("%40group.calendar.google.com", transport.calls[0][0])


if __name__ == "__main__":
    unittest.main()
