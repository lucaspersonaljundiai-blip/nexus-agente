"""Offline tests for GitHub issue adapter; no network requests."""
import unittest
from unittest.mock import patch, MagicMock
from github_adapter import convert_issue, fetch_open_issues

class GitHubAdapterTests(unittest.TestCase):
    def test_unlabelled_issue_is_not_scheduled(self):
        task = convert_issue({"number": 10, "title": "Unclassified", "labels": []})
        self.assertEqual(task.state, "unclassified")

    def test_ready_priority_and_blocked(self):
        ready = convert_issue({"number": 46, "title": "Pilot", "labels": [
            {"name": "link:ready"}, {"name": "priority:p0"}]})
        blocked = convert_issue({"number": 47, "title": "Wait", "labels": [
            {"name": "link:blocked"}, {"name": "priority:p0"}]})
        self.assertEqual((ready.state, ready.priority), ("ready", "P0"))
        self.assertEqual(blocked.state, "blocked")

    @patch("github_adapter.urllib.request.urlopen")
    def test_read_only_and_excludes_pull_requests(self, open_mock):
        response = MagicMock()
        response.__enter__.return_value = response
        response.read.return_value = b'[{"number":1,"title":"Task"},{"number":2,"pull_request":{}}]'
        open_mock.return_value = response
        issues = fetch_open_issues("owner/repo", "dummy-token")
        self.assertEqual([i["number"] for i in issues], [1])
        req = open_mock.call_args.args[0]
        self.assertEqual(req.get_method(), "GET")

if __name__ == "__main__":
    unittest.main()
