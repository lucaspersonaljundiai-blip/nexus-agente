import unittest
from queue_adapter import scoped_task_id, select_offers
from task_queue import Task

class QueueAdapterTests(unittest.TestCase):
    def test_scoped_id(self):
        self.assertEqual(scoped_task_id("owner/repo", 46), "github:owner/repo:46")

    def test_invalid_repository_and_issue(self):
        for repo, issue in [("bad", 1), ("owner/repo", 0), ("owner/repo", True)]:
            with self.assertRaises(ValueError):
                scoped_task_id(repo, issue)

    def test_identifier_boundary_160_accepted_161_rejected_without_truncation(self):
        repository = "o" * 39 + "/" + "r" * 100
        expected = f"github:{repository}:100000000000"
        self.assertEqual(len(expected), 160)
        self.assertEqual(scoped_task_id(repository, 100000000000), expected)
        self.assertEqual(len(f"github:{repository}:1000000000000"), 161)
        with self.assertRaisesRegex(ValueError, "^task_id_too_long$"):
            scoped_task_id(repository, 1000000000000)

    def test_current_repository_identifier_unchanged(self):
        self.assertEqual(scoped_task_id("lucaspersonaljundiai-blip/nexus-agente", 113),
                         "github:lucaspersonaljundiai-blip/nexus-agente:113")

    def test_select_offers_rejects_oversized_identity(self):
        with self.assertRaisesRegex(ValueError, "^task_id_too_long$"):
            select_offers("owner/" + "r" * 160,
                          [Task(1, "proposal", "P0")], set(), set())

    def test_priority_and_blocked(self):
        tasks = [Task(9, "P1", "P1"), Task(46, "pilot", "P0"),
                 Task(10, "blocked", "P0", state="blocked")]
        offers = select_offers("owner/repo", tasks, set(), set())
        self.assertEqual([x.issue_number for x in offers], [46, 9])
        self.assertEqual(offers[0].task_id, "github:owner/repo:46")

    def test_dependency_and_capability(self):
        tasks = [Task(1, "calendar", "P0", dependencies=(2,), capabilities=("calendar",))]
        self.assertEqual(select_offers("owner/repo", tasks, set(), {"calendar"}), [])
        self.assertEqual(len(select_offers("owner/repo", tasks, {2}, {"calendar"})), 1)

if __name__ == "__main__":
    unittest.main()
