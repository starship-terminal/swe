"""The demo's stand-in for the GitHub CLI: ``gh.py <args>`` answers the reads
the hub makes with the invented repositories in ``content.py``. It has no
network code at all, and any command it does not know fails."""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import content as C  # noqa: E402

NOW = datetime.fromtimestamp(float(os.environ.get("DEMO_NOW") or 0) or datetime.now().timestamp(), timezone.utc)


def ago(hours: float) -> str:
    return (NOW - timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")


def who(index: int) -> dict:
    return {"login": C.LOGIN if index < 0 else C.MATES[index]}


def checks(state: str, repo: str) -> list[dict]:
    rows = []
    for i, name in enumerate(("test", "lint", "build")):
        done = state != "PENDING" or i > 0
        rows.append({"__typename": "CheckRun", "name": name, "workflowName": "CI",
                     "status": "COMPLETED" if done else "IN_PROGRESS",
                     "conclusion": ("FAILURE" if state == "FAILURE" and i == 0 else "SUCCESS") if done else "",
                     "startedAt": ago(3), "completedAt": ago(2.9) if done else None,
                     "detailsUrl": f"https://github.com/{C.OWNER}/{repo}/actions"})
    return rows


def pull(repo: str, row: tuple, i: int) -> dict:
    number, title, branch, author, state, review, draft, body = row
    return {"number": number, "title": title, "state": "OPEN", "isDraft": draft, "author": who(author),
            "headRefName": branch, "headRepositoryOwner": {"login": C.OWNER}, "baseRefName": "main", "labels": [],
            "mergeable": "MERGEABLE", "mergeStateStatus": "CLEAN" if review == "APPROVED" else "BLOCKED",
            "reviewDecision": review, "statusCheckRollup": checks(state, repo), "body": body,
            "latestReviews": [{"author": who(1 if author == 0 else 0), "state": review, "submittedAt": ago(4 + i)}]
            if review in ("APPROVED", "CHANGES_REQUESTED") else [],
            "reviewRequests": [who(0)] if review == "REVIEW_REQUIRED" and author < 0 else [],
            "additions": 34 + 41 * i, "deletions": 9 + 12 * i, "changedFiles": 2 + i,
            "createdAt": ago(30 + 26 * i), "updatedAt": ago(2 + 9 * i), "mergedAt": None, "autoMergeRequest": None,
            "isCrossRepository": False, "url": f"https://github.com/{C.OWNER}/{repo}/pull/{number}"}


def issue(repo: str, row: tuple, i: int) -> dict:
    number, title, labels, author, body = row
    return {"number": number, "title": title, "state": "OPEN", "author": who(author),
            "labels": [{"name": n} for n in labels], "assignees": [who(-1)] if i == 0 else [], "body": body,
            "comments": [{"author": who(0), "authorAssociation": "MEMBER", "body": "I can reproduce this.",
                          "createdAt": ago(20 + i), "url": f"https://github.com/{C.OWNER}/{repo}/issues/{number}"}] if i == 0 else [],
            "createdAt": ago(70 + 30 * i), "updatedAt": ago(6 + 20 * i),
            "url": f"https://github.com/{C.OWNER}/{repo}/issues/{number}"}


def pulls(repo: str) -> list[dict]:
    return [pull(repo, row, i) for i, row in enumerate(C.PULLS[repo])]


def issues(repo: str) -> list[dict]:
    return [issue(repo, row, i) for i, row in enumerate(C.ISSUES[repo])]


def runs(repo: str) -> list[dict]:
    out = []
    for i, p in enumerate(pulls(repo) + pulls(repo)):
        state = p["statusCheckRollup"][0]
        out.append({"databaseId": 9000 + p["number"] * 10 + i, "displayTitle": p["title"], "workflowName": "CI",
                    "headBranch": p["headRefName"], "event": "pull_request", "status": state["status"].lower(),
                    "conclusion": state["conclusion"].lower(), "createdAt": ago(2.2 + 7 * i), "updatedAt": ago(2 + 7 * i),
                    "url": f"https://github.com/{C.OWNER}/{repo}/actions"})
    return out


def releases(repo: str) -> list[dict]:
    return [{"tagName": f"v0.{8 - i}.0", "name": f"0.{8 - i}.0", "isLatest": i == 0, "isDraft": False,
             "isPrerelease": False, "publishedAt": ago(24 * (9 + 31 * i))} for i in range(3)]


def notifications() -> list[dict]:
    rows = [("review_requested", "PullRequest", "field-notes", "pulls", C.PULLS["field-notes"][1]),
            ("ci_activity", "PullRequest", "tidepool-api", "pulls", C.PULLS["tidepool-api"][2]),
            ("mention", "Issue", "tidepool-api", "issues", C.ISSUES["tidepool-api"][0]),
            ("comment", "Issue", "paper-lantern", "issues", C.ISSUES["paper-lantern"][1])]
    return [{"id": str(7100 + i), "unread": i < 3, "reason": reason, "updated_at": ago(1.5 + 5 * i),
             "subject": {"title": row[1], "type": kind,
                         "url": f"https://api.github.com/repos/{C.OWNER}/{repo}/{leaf}/{row[0]}"},
             "repository": {"full_name": f"{C.OWNER}/{repo}", "html_url": f"https://github.com/{C.OWNER}/{repo}"}}
            for i, (reason, kind, repo, leaf, row) in enumerate(rows)]


def api(path: str):
    path, _, _query = path.partition("?")
    parts = path.strip("/").split("/")
    if path == "notifications":
        return notifications()
    if path == "user/orgs":
        return ""
    if path == "user":
        return {"login": C.LOGIN}
    if len(parts) >= 3 and parts[0] == "repos" and parts[2] in C.REPOS:
        repo, rest = parts[2], parts[3:]
        if not rest:
            return "main"
        if rest == ["tags"]:
            return [{"name": r["tagName"], "commit": {"sha": f"{i + 3}a9c1e{i}" * 5}} for i, r in enumerate(releases(repo))]
        if rest == ["branches"]:
            names = ["main"] + [p["headRefName"] for p in pulls(repo)]
            return [{"name": n, "protected": n == "main", "commit": {"sha": f"{i + 1}b7d2f{i}" * 5}} for i, n in enumerate(names)]
        if rest[0] == "pulls" and len(rest) == 2:
            return {"association": "MEMBER"}
    return None


def answer(args: list[str]):
    def flag(name: str) -> str:
        return args[args.index(name) + 1] if name in args else ""

    repo = flag("--repo").split("/")[-1]
    head = tuple(args[:2])
    if head == ("auth", "status"):
        return f"github.com\n  Logged in to github.com account {C.LOGIN} (demo)\n"
    if args[:1] == ["api"]:
        path = next((a for a in args[1:] if not a.startswith("-")), "")
        return api(path) if "--method" not in args else None
    if head == ("repo", "view"):
        name = args[2].split("/")[-1]
        return {"nameWithOwner": f"{C.OWNER}/{name}"} if name in C.REPOS else None
    if head == ("search", "repos"):
        query = args[-1].lower()
        return [{"fullName": f"{C.OWNER}/{n}", "description": d, "stargazersCount": 12, "updatedAt": ago(5)}
                for n, d in C.REPOS.items() if query in n or query in d.lower()]
    if repo not in C.REPOS:
        return None
    if head == ("pr", "list"):
        branch = flag("--head")
        return [p for p in pulls(repo) if not branch or p["headRefName"] == branch]
    if head == ("issue", "list"):
        return issues(repo)
    if head == ("run", "list"):
        return runs(repo)
    if head == ("release", "list"):
        return releases(repo)
    if head in (("pr", "view"), ("issue", "view")):
        rows = pulls(repo) if args[0] == "pr" else issues(repo)
        return next((r for r in rows if str(r["number"]) == args[2]), None)
    return None


if __name__ == "__main__":
    found = answer(sys.argv[1:])
    if found is None:
        sys.exit("gh: Not Found (HTTP 404)")
    print(found if isinstance(found, str) else json.dumps(found))
