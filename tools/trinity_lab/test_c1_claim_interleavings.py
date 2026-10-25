"""Independent, offline counterexample for a naive GitHub-comments claim algorithm.

This is a STATE-MACHINE MODEL, not an HTTP test, GitHub API assertion,
PostgreSQL test, or test of the real NEXUS bridge implementation.
No network, secrets, patient data, or application imports are used.
"""
from itertools import combinations
import unittest


ACTIONS = ("read", "post", "execute")
ACTORS = ("analyst", "skynet")


def interleavings():
    """All 20 schedules preserving each contender's read->post->execute order."""
    for a_positions in combinations(range(6), 3):
        seq = []
        a_step = b_step = 0
        for pos in range(6):
            if pos in a_positions:
                seq.append((ACTORS[0], ACTIONS[a_step]))
                a_step += 1
            else:
                seq.append((ACTORS[1], ACTIONS[b_step]))
                b_step += 1
        yield seq


def naive_comment_claim(schedule):
    """GET empty -> unconditional POST claim -> execute own posted claim.

    POST operations do not have a compare-and-swap precondition in this model.
    The simulation deliberately lacks extra arbitration; it does not assert
    that every possible GitHub-backed design is unsafe.
    """
    claims = []
    saw_empty = {}
    effects = []
    for actor, action in schedule:
        if action == "read":
            saw_empty[actor] = not claims
        elif action == "post":
            if saw_empty[actor]:
                claims.append(actor)
        elif action == "execute":
            if actor in claims:
                effects.append(actor)
        else:
            raise ValueError("unsupported action")
    return {"claims": claims, "effects": effects}


def atomic_claim(contenders):
    """Compare-and-set reference MODEL; not a PostgreSQL transaction test."""
    owner = None
    effects = []
    for actor in contenders:
        if owner is None:
            owner = actor
            effects.append(actor)
    return {"owner": owner, "effects": effects}


class ClaimSafetyModelTests(unittest.TestCase):
    def test_enumerate_twenty_interleavings(self):
        schedules = list(interleavings())
        self.assertEqual(len(schedules), 20)
        self.assertEqual(len({tuple(s) for s in schedules}), 20)

    def test_explicit_race_causes_two_effects(self):
        schedule = [
            ("analyst", "read"), ("skynet", "read"),
            ("analyst", "post"), ("skynet", "post"),
            ("analyst", "execute"), ("skynet", "execute"),
        ]
        outcome = naive_comment_claim(schedule)
        self.assertEqual(outcome["claims"], ["analyst", "skynet"])
        self.assertEqual(outcome["effects"], ["analyst", "skynet"])

    def test_exhaustive_schedules_contain_counterexample(self):
        results = [(s, naive_comment_claim(s)) for s in interleavings()]
        failures = [x for x in results if len(x[1]["effects"]) == 2]
        self.assertTrue(failures)
        self.assertTrue(any(len(x[1]["effects"]) == 1 for x in results))
        self.assertTrue(all(len(x[1]["effects"]) <= 2 for x in results))

    def test_atomic_compare_and_set_reference_model(self):
        for contenders in (ACTORS, tuple(reversed(ACTORS))):
            outcome = atomic_claim(contenders)
            self.assertEqual(len(outcome["effects"]), 1)
            self.assertEqual(outcome["owner"], contenders[0])

    def test_ack_timeout_is_not_negative_execution_proof(self):
        """A lost acknowledgment leaves an already performed effect uncertain."""
        committed_effect = {"command": "synthetic-001", "effect_count": 1}
        observed_ack = None  # Transport timeout / missing response.
        self.assertIsNone(observed_ack)
        self.assertEqual(committed_effect["effect_count"], 1)
        # The correct response is reconciliation/readback, not blind retry.


if __name__ == "__main__":
    unittest.main()
