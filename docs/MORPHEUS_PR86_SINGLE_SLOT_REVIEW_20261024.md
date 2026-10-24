# Independent PR86 single-slot reproduction

Target: 6ccf0eb181dc890c071812f290de49db49a7dca8, 24 October 2026.

Materialized 76 original Python blobs via GitHub, checked Git SHA-1 before execution. The synthetic scenario fixture is original blob 248f750e88da3486a817da973ffec5398a7daca2. No application file changed. Source pins and complete synthetic logs accompany this report in docs/evidence/morpheus-pr86-single-slot-20261024.json.

Baseline: 17 tests, 14 passing and three errors. Three direct calls to the private `_single_slot_required` helper queried a closed SQLite connection outside the agenda transaction. Application call sites use the helper inside the queue transaction. The proposed test-only correction wraps those assertions in `with agenda.lock`; no policy is loosened and the assertions remain intact.

After correction: all 17 focused tests pass, zero skips (eight integrated cascade cases plus nine storage cases). Seven related suites run 117 tests: 116 pass, one fails, zero skips. Counts overlap and must not be added. Python 3.12.14; no dependencies installed.

Unresolved: `test_advance_bridge.AdvanceBridgeTests.test_52_legacy_unprotected_mode_stays_local_only` expects `local_confirmed` but gets `rejected`; reproduced alone as well. This is outside the three transaction assertion fixes. It needs the author's decision about compatibility of legacy automatic multi-option menus with the default single-slot guard. Do not claim the full suite is green or weaken the guard just to satisfy this test. No claim about when this incompatibility was introduced.

The original `python pilot_flow_scenario.py` succeeds using disposable SQLite files and the mock Calendar: cancellation, two automatic advances, one waitlist booking, replay unchanged, zero integrity issues, one recovered vacancy. Two advances are not two additional appointments. Zero real revenue, attendance or E2E evidence is asserted.

HEAD laboratory c2d1646 and Render live dep-dbdvrjss728c738mttm0 at that same SHA were rechecked. Candidate PR86 is separate and not deployed. No real PostgreSQL, Google, Meta, sends, environment changes, merge or workflow dispatch. Scope closes with a test correction and actionable failed-test evidence for the existing PR; no duplicate PR or competing business implementation.
