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
