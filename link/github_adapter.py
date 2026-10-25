"""Read-only GitHub issue discovery for LINK. No task claiming or side effects."""
import json
import os
import urllib.parse
import urllib.request
from task_queue import Task, dry_run

API = "https://api.github.com"

def fetch_open_issues(repo: str, token: str) -> list[dict]:
    """Fetch open issues with pagination, excluding pull requests."""
    if not repo or "/" not in repo or not token:
        raise ValueError("repository owner/name and token required")
    issues = []
    for page in range(1, 11):
        url = f"{API}/repos/{repo}/issues?state=open&per_page=100&page={page}"
        req = urllib.request.Request(url, headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "User-Agent": "nexus-link-dry-run",
        })
        with urllib.request.urlopen(req, timeout=15) as response:
            batch = json.load(response)
        issues.extend(i for i in batch if "pull_request" not in i)
        if len(batch) < 100:
            break
    return issues

def convert_issue(issue: dict) -> Task:
    labels = {x["name"].lower() for x in issue.get("labels", [])}
    priority = next((p for p in ("P0", "P1", "P2", "P3")
                     if f"priority:{p.lower()}" in labels), "P3")
    state = "blocked" if "link:blocked" in labels else (
        "ready" if "link:ready" in labels else "unclassified")
    return Task(issue=issue["number"], title=issue["title"], priority=priority, state=state)

def main():
    repo = os.environ["GITHUB_REPOSITORY"]
    token = os.environ["GITHUB_TOKEN"]
    tasks = [convert_issue(i) for i in fetch_open_issues(repo, token)]
    print(json.dumps(dry_run(tasks, set(), set()), ensure_ascii=False, indent=2))

if __name__ == "__main__":
    main()
