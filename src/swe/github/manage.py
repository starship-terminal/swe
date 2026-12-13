"""Pinning, repo search and the catalog sync, for any home.

``swe gh repo add``, ``swe gh repo search``, ``swe gh sync`` and
``swe gh pr worktree`` and ``swe gh issue worktree`` print what these
return (the hub's ``POST /v1/issues/resolve`` calls ``issue_worktree``
too); the web app's Repositories and Settings pages call
them in process for the hub's own home. Nothing here prints. Every
function takes ``home`` (``None`` is the real one) and reads its pins,
catalog and owner cache from that home's ``~/.swe``.

The caller probes ``gh`` (``gh.probe_env``) and passes the result in, so
the CLI's one probe per command and the web app's cached probe both
work. ``search_repos`` takes the probe as a callable instead: a catalog
hit answers without ever running ``gh``.
"""

import json
import os
import re
import subprocess
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from swe import paths
from swe.github import catalog, gh, repos

# `gh repo list` rows per owner; past this an org's tail is dropped, which
# beats a second paginated call for catalogs this size.
SYNC_REPO_LIMIT = 1000
_SYNC_FIELDS = ("nameWithOwner,description,stargazerCount,"
                "updatedAt,isPrivate")
_SEARCH_FIELDS = "fullName,description,stargazersCount,updatedAt"

# Org membership barely moves, and the sheet re-searches on every typing
# pause — each `swe` run would otherwise re-fetch `user/orgs`. Cached per
# login under ~/.swe/cache so an `gh auth switch` can't leak scopes.
OWNERS_TTL = 600


# The module-level paths when ``home`` is None, read at call time, so a
# test that patches ``paths.GITHUB_*`` moves every caller at once.

def pins_file(home: Path | None) -> Path:
    return paths.github_file_for(home) if home else paths.GITHUB_FILE


def catalog_file(home: Path | None) -> Path:
    return paths.github_catalog_for(home) if home else paths.GITHUB_CATALOG


def mirrors_dir(home: Path | None) -> Path:
    return paths.github_mirrors_for(home) if home else paths.GITHUB_MIRRORS


def worktrees_dir(home: Path | None) -> Path:
    return paths.worktrees_dir_for(home) if home else paths.WORKTREES_DIR


def owners_cache_file(home: Path | None) -> Path:
    return (paths.github_owners_cache_for(home) if home
            else paths.GITHUB_OWNERS_CACHE)


# ------------------------------------------------------------------ pin

def add_repo(name: str, home: Path | None = None) -> gh.GhResult:
    """Pin ``name`` (already ``owner/name``) once GitHub says it exists.

    ``gh repo view`` both proves the repo is reachable with this login
    and gives its canonical spelling, which is what gets pinned. ``data``
    is ``{"repo", "pinned"}``: the pinned name and every pin after it.
    Pinning a repo that is already pinned changes nothing and succeeds.
    """
    check = gh.run_json(["repo", "view", name, "--json", "nameWithOwner"])
    if check.status != "ok" or not isinstance(check.data, dict):
        status = check.status if check.status != "ok" else "upstream-error"
        return gh.GhResult(status, error=f"Cannot reach {name}: "
                                         f"{check.error or status}")
    name = check.data.get("nameWithOwner") or name
    pinned = repos.add_pinned(name, pins_file(home))
    return gh.GhResult("ok", data={"repo": name,
                                   "pinned": [r["name"] for r in pinned]})


# ------------------------------------------------------------------ search

def search_repos(query: str, limit: int, probe: Callable[[], gh.GhEnv],
                 home: Path | None = None,
                 everywhere: bool = False) -> dict:
    """Repos to pin for ``query``: ``{"status", "error", "env_blocked",
    "query", "results", "source", "scoped"}``.

    The synced catalog answers first. A query it misses, or a home with
    no catalog yet, falls through to a live ``gh search repos`` scoped to
    the login and its orgs, so a repo created since the last sync is
    still findable. ``everywhere`` skips the catalog and the scope: all
    of GitHub. ``source`` is ``"catalog"`` or ``"github"``; ``scoped``
    says whether a live search was narrowed to the account's owners.
    ``status`` is ``"ok"`` or why the live search could not run;
    ``env_blocked`` marks a ``gh`` that is missing or signed out, as
    opposed to a search GitHub refused.
    """
    body = {"status": "ok", "error": None, "env_blocked": False,
            "query": query, "results": [], "source": "github",
            "scoped": False}
    db = catalog_file(home)
    if not everywhere and catalog.status(db) is not None:
        found = catalog.search(query, limit, db)
        if found:
            return {**body, "results": found, "source": "catalog"}
    env = probe()
    if env.status != "ok":
        return {**body, "status": env.status, "error": gh.env_error(env),
                "env_blocked": True}
    args = ["search", "repos", "--limit", str(limit),
            "--json", _SEARCH_FIELDS]
    owners = [] if everywhere else search_owners(env, home)[0]
    for owner in owners:
        args += ["--owner", owner]
    # The query is what the user typed: after "--" so "--owner=x" or
    # "--web" stays search text, never a gh flag.
    result = gh.run_json(args + ["--", query])
    if result.status != "ok":
        return {**body, "status": result.status,
                "error": result.error or result.status}
    found = [
        {"name": r.get("fullName"), "description": r.get("description"),
         "stars": r.get("stargazersCount"),
         "updated_at": r.get("updatedAt"),
         "url": f"https://github.com/{r.get('fullName')}"}
        for r in (result.data or []) if isinstance(r, dict)]
    return {**body, "results": found, "scoped": bool(owners)}


def search_owners(env: gh.GhEnv,
                  home: Path | None = None) -> tuple[list[str], str | None]:
    """Who a repo search may hit: the login itself plus every org the
    account belongs to, so results are repos the user can actually pin
    rather than all of public GitHub. Returns ``(owners, error)`` — the
    error is why the org list is missing; the search path ignores it
    (scoping to the login is still useful) but sync reports it so a
    partial sync doesn't look clean.
    """
    cache = owners_cache_file(home)
    cached = _cached_owners(env.login, cache)
    if cached is not None:
        return cached, None
    owners = [env.login] if env.login else []
    orgs = gh.run_gh(["api", "user/orgs", "--paginate",
                      "--jq", ".[].login"])
    if orgs.status == "ok" and isinstance(orgs.data, str):
        for line in orgs.data.splitlines():
            name = line.strip()
            if name and name not in owners:
                owners.append(name)
        # Only a successful orgs read may cache — a transient failure
        # would otherwise hide org repos until the TTL ran out.
        _cache_owners(env.login, owners, cache)
        return owners, None
    return owners, orgs.error or "gh could not list organizations"


def _cached_owners(login: str, path: Path) -> list[str] | None:
    """The owner list under the TTL, keyed by login — ``None`` on a
    miss, a stale entry or an unreadable file."""
    if not login:
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        entry = data.get("logins", {}).get(login, {})
        if time.time() - float(entry.get("fetched_at", 0)) < OWNERS_TTL:
            owners = entry.get("owners")
            if isinstance(owners, list):
                return [str(o) for o in owners]
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    return None


def _cache_owners(login: str, owners: list[str], path: Path) -> None:
    """Best-effort write; a cache that can't persist just means the
    next search re-fetches."""
    if not login:
        return
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            data = {}
    except (OSError, ValueError):
        data = {}
    if not isinstance(data.get("logins"), dict):
        data["logins"] = {}
    data["logins"][login] = {"owners": owners, "fetched_at": time.time()}
    try:
        paths.atomic_write_text(path, json.dumps(data))
    except OSError:
        pass


# ------------------------------------------------------------------ sync

def sync_catalog(env: gh.GhEnv, home: Path | None = None) -> dict:
    """``swe gh sync``: list every repo the login and its orgs own into
    the catalog. ``env`` must be a probe whose status is ``"ok"``.

    Answers ``{"error", "repos", "synced_at", "owners", "failed",
    "listed"}``: the catalog's summary after the write, the owners that
    did not list (``[{"owner", "error"}]``, with ``"<orgs>"`` first when
    the org list itself failed), and one ``{"owner", "status", "error",
    "repos"}`` per owner that was asked. ``error`` is set only when
    neither the login nor an org is known; nothing is written then.
    """
    owners, owners_error = search_owners(env, home)
    failed = ([{"owner": "<orgs>", "error": owners_error}]
              if owners_error else [])
    if not owners:
        return {"error": "Could not resolve the account or its orgs.",
                "repos": None, "synced_at": None, "owners": [],
                "failed": failed, "listed": []}

    def fetch(owner: str) -> dict:
        result = gh.run_json(
            ["repo", "list", owner, "--limit", str(SYNC_REPO_LIMIT),
             "--json", _SYNC_FIELDS], timeout=60)
        # A non-list reply on a clean exit is a failure too — counting it
        # as a synced owner would prune that owner's rows on write.
        if result.status != "ok" or not isinstance(result.data, list):
            return {"owner": owner,
                    "status": (result.status if result.status != "ok"
                               else "upstream-error"),
                    "error": result.error
                             or "gh returned an invalid repository list",
                    "rows": []}
        return {"owner": owner, "status": "ok", "error": None, "rows": [
            {"full_name": r["nameWithOwner"], "owner": owner,
             "description": r.get("description"),
             "stars": r.get("stargazerCount"),
             "updated_at": r.get("updatedAt"),
             "is_private": bool(r.get("isPrivate"))}
            for r in result.data
            if isinstance(r, dict) and r.get("nameWithOwner")]}

    if len(owners) == 1:
        entries = [fetch(owners[0])]
    else:
        with ThreadPoolExecutor(max_workers=min(8, len(owners))) as pool:
            entries = list(pool.map(fetch, owners))
    ok = [e for e in entries if e["status"] == "ok"]
    failed += [{"owner": e["owner"], "error": e["error"]}
               for e in entries if e["status"] != "ok"]
    summary = catalog.write(
        [r for e in ok for r in e["rows"]], [e["owner"] for e in ok],
        path=catalog_file(home), login=env.login)
    return {"error": None, "repos": summary.get("repos", 0),
            "synced_at": summary.get("synced_at"),
            "owners": summary.get("owners", []),
            "failed": failed,
            "listed": [{"owner": e["owner"], "status": e["status"],
                        "error": e["error"], "repos": len(e["rows"])}
                       for e in entries]}


# ------------------------------------------------------------------ PR worktree

def run_git(args: list[str], timeout: int = 120) -> gh.GhResult:
    """``git <args>`` with ``gh.run_gh``'s never-raise contract."""
    try:
        done = subprocess.run(
            ["git", *args], capture_output=True, text=True,
            timeout=timeout)
    except FileNotFoundError:
        return gh.GhResult("unavailable", error="git is not installed")
    except subprocess.TimeoutExpired:
        return gh.GhResult("upstream-error",
                           error=f"git timed out after {timeout}s")
    except OSError as exc:
        return gh.GhResult("unavailable", error=str(exc))
    if done.returncode != 0:
        return gh.GhResult("upstream-error",
                           error=(done.stderr or done.stdout or "").strip())
    return gh.GhResult("ok", data=done.stdout)


def _registered_worktrees(mirror: str) -> list[str]:
    result = run_git(["-C", mirror, "worktree", "list", "--porcelain"])
    if result.status != "ok":
        return []
    return [line.split(" ", 1)[1]
            for line in (result.data or "").splitlines()
            if line.startswith("worktree ")]


def _fail(step: str, result: gh.GhResult) -> gh.GhResult:
    """A failed step, named first ("Clone failed: …")."""
    return gh.GhResult(result.status if result.status != "ok" else "upstream-error",
                       error=f"{step}: {result.error or result.status}")


def mirror_path(repo: str, home: Path | None = None) -> Path:
    """Where ``repo``'s bare mirror lives (it may not exist yet)."""
    return mirrors_dir(home) / (repo.replace("/", "__") + ".git")


# One lock per mirror path, the only table for it: two first-time
# resolves of one repo (the hub runs each on its own thread) must not
# clone into the same folder, nor use it while the other is still
# cloning, and two PR checkouts must not interleave on its FETCH_HEAD.
# Keyed lowercased: GitHub names are case-insensitive, and so is the
# mirror folder on a default macOS volume.
_MIRROR_LOCKS: dict[str, threading.RLock] = {}
_MIRROR_LOCKS_GUARD = threading.Lock()


def _mirror_lock(mirror: Path) -> threading.RLock:
    with _MIRROR_LOCKS_GUARD:
        return _MIRROR_LOCKS.setdefault(str(mirror).lower(),
                                        threading.RLock())


def _ensure_mirror(repo: str,
                   home: Path | None) -> tuple[str, gh.GhResult | None]:
    """``(mirror, failure)``: clone the bare, blob-filtered mirror when
    it is missing. ``failure`` is None once the mirror is there. The
    check and the clone run under the mirror's lock, so a second caller
    waits for the first clone instead of racing it."""
    mirror = mirror_path(repo, home)
    with _mirror_lock(mirror):
        if not mirror.is_dir():
            mirrors_dir(home).mkdir(parents=True, exist_ok=True)
            result = gh.run_gh(
                ["repo", "clone", repo, str(mirror), "--",
                 "--bare", "--filter=blob:none"], timeout=300)
            if result.status != "ok":
                return str(mirror), _fail("Clone failed", result)
    return str(mirror), None


def _is_registered(mirror: str, path: str) -> bool:
    # git lists checkouts by their real path: a home under a symlink
    # (macOS's /var is /private/var) must still match its own checkout.
    registered = {os.path.realpath(p) for p in _registered_worktrees(mirror)}
    return os.path.realpath(path) in registered


def pr_worktree_path(repo: str, number, home: Path | None = None) -> str:
    """Where ``pr_worktree`` puts PR ``number``'s checkout. The hub names
    the folder before it exists (a pending launch's cwd, the phone's
    detail page), so this is the one place the name is built."""
    return str(worktrees_dir(home) / f"{repo.replace('/', '__')}-pr{number}")


# ``pr_worktree_path``'s folder name read back: a GitHub owner has no
# "_", so the first "__" splits it from the repo name, and the greedy
# name leaves the last "-pr<n>" for the number. Matched without regard
# to case: on a case-insensitive disk (macOS's default) "O__R-PR5"
# opens the same folder as "o__r-pr5".
_PR_FOLDER_RE = re.compile(r"([A-Za-z0-9-]+)__(.+)-pr([0-9]{1,9})",
                           re.IGNORECASE)


def _pr_folder(name: str) -> tuple[str, int] | None:
    match = _PR_FOLDER_RE.fullmatch(name)
    if match is None:
        return None
    return f"{match.group(1)}/{match.group(2)}", int(match.group(3))


def pr_checkout_of(cwd: str, home: Path | None = None
                   ) -> tuple[str, int] | None:
    """``(owner/repo, number)`` when ``cwd`` is a ``pr_worktree``
    checkout under the home's ``~/.swe/worktrees``, or a folder inside
    one; else None.

    Two checks, either enough: the real paths compared as text (a
    symlinked spelling, or a folder not made yet), and the folder
    found by walking ``cwd``'s parents to the one that IS the
    worktrees folder on disk (same device and inode), which also
    catches a spelling in another case on a case-insensitive disk."""
    root_text = os.path.realpath(str(worktrees_dir(home)))
    here = os.path.realpath(cwd)
    try:
        rel = os.path.relpath(here, root_text)
    except ValueError:
        rel = ".."
    if not (rel in (".", "..") or rel.startswith(".." + os.sep)
            or os.path.isabs(rel)):
        found = _pr_folder(rel.split(os.sep, 1)[0])
        if found is not None:
            return found
    try:
        root = os.stat(root_text)
    except OSError:
        return None
    child = here
    while True:
        parent = os.path.dirname(child)
        if parent == child:
            return None
        try:
            st = os.stat(parent)
        except OSError:
            child = parent
            continue
        if (st.st_dev, st.st_ino) == (root.st_dev, root.st_ino):
            return _pr_folder(os.path.basename(child))
        child = parent


def looks_like_pr_checkout(cwd: str) -> bool:
    """Whether ``cwd``, a path on ANOTHER machine's disk, reads as a
    ``pr_worktree`` checkout there (or a folder inside one): a
    ``.swe/worktrees/<owner>__<repo>-pr<n>`` run of components, matched
    as text after ``..`` is folded, ignoring case. The hub can't stat a
    satellite's disk, so this is only a string check: a symlink there
    that leads into a checkout is not seen."""
    parts = [p for p in os.path.normpath(str(cwd)).split("/") if p]
    for i in range(len(parts) - 2):
        if parts[i].lower() == ".swe" and parts[i + 1].lower() == "worktrees" \
                and _pr_folder(parts[i + 2]) is not None:
            return True
    return False


def pr_worktree(repo: str, number: str, home: Path | None = None) -> gh.GhResult:
    """``swe gh pr worktree``: a detached checkout of PR ``number``'s
    head under the home's ``~/.swe/worktrees``.

    The repo's bare mirror lives under ``data/github/mirrors``; the PR
    head is fetched via ``refs/pull/N/head``, GitHub's own ref, so fork
    PRs need no fork remote. Asking again fetches the head and returns
    the existing checkout, left where it is. ``data`` is ``{"path",
    "head", "pr_head", "created"}``, ``head`` the checkout's own;
    a failure's ``error`` names the step ("Clone failed: …").

    The whole call holds the mirror's lock: two PRs of one repo share
    its FETCH_HEAD, so a second fetch landing between this one's fetch
    and checkout would hand it the wrong head. A second caller waits,
    then reuses the mirror (and the checkout, for the same PR).
    """
    with _mirror_lock(mirror_path(repo, home)):
        return _pr_worktree_locked(repo, number, home)


def _pr_worktree_locked(repo: str, number: str,
                        home: Path | None) -> gh.GhResult:
    mirror, failed = _ensure_mirror(repo, home)
    if failed is not None:
        return failed

    result = run_git(["-C", mirror, "fetch", "origin",
                      f"refs/pull/{number}/head"], timeout=120)
    if result.status != "ok":
        return _fail("Fetch failed", result)
    sha = run_git(["-C", mirror, "rev-parse", "--short=12", "FETCH_HEAD"])
    head = (sha.data or "").strip() if sha.status == "ok" else None

    trees = worktrees_dir(home)
    path = pr_worktree_path(repo, number, home)
    created = False
    if not _is_registered(mirror, path):
        trees.mkdir(parents=True, exist_ok=True)
        result = run_git(["-C", mirror, "worktree", "add", "--detach",
                          path, "FETCH_HEAD"], timeout=300)
        if result.status != "ok":
            return _fail("Worktree failed", result)
        created = True
    pr_head = head
    if not created:
        # A reused checkout stays where it was (it may hold work), so
        # ``head`` is what it has checked out, and ``pr_head`` the PR's
        # head just fetched: they differ when the PR moved on.
        here = run_git(["-C", path, "rev-parse", "--short=12", "HEAD"])
        head = (here.data or "").strip() if here.status == "ok" else None
    return gh.GhResult("ok", data={"path": path, "head": head,
                                   "pr_head": pr_head, "created": created})


# ------------------------------------------------------------------ issue worktree

# Resolves before the quiver -> swe rename cut ``quiver/issue-<n>``.
# Their branches (and checkouts, and PRs) keep that name, so anything
# that finds an issue's branch tries both, the new name first.
ISSUE_BRANCH_PREFIX = "swe/issue-"
LEGACY_ISSUE_BRANCH_PREFIX = "quiver/issue-"


def issue_branch(number) -> str:
    """The branch a new resolve of issue ``number`` works on."""
    return f"{ISSUE_BRANCH_PREFIX}{int(number)}"


def issue_branches(number) -> tuple[str, str]:
    """Every name issue ``number``'s branch can have, newest first: a
    resolve started before the rename is still on the old one."""
    return issue_branch(number), f"{LEGACY_ISSUE_BRANCH_PREFIX}{int(number)}"


def resolve_branch(repo: str, number, home: Path | None = None) -> str:
    """The branch a resolve of issue ``number`` would work on: the old
    name when only a pre-rename resolve's branch is in the mirror (its
    commits are there to resume), else ``issue_branch``. No mirror yet
    means no old branch either, so nothing is spawned for it."""
    new, old = issue_branches(number)
    mirror = mirror_path(repo, home)
    if not mirror.is_dir():
        return new
    if not _branch_exists(str(mirror), new) and _branch_exists(str(mirror), old):
        return old
    return new


def issue_worktree_path(repo: str, number, home: Path | None = None) -> str:
    """Where ``issue_worktree`` puts issue ``number``'s checkout."""
    return str(worktrees_dir(home)
               / f"{repo.replace('/', '__')}-issue{int(number)}")


def _default_branch(mirror: str) -> str | None:
    """The remote's default branch, asked of the remote so a rename on
    GitHub is followed. A bare clone keeps no ``refs/remotes/origin/HEAD``;
    its own ``HEAD`` (the default when it was cloned) is the fallback."""
    remote = run_git(["-C", mirror, "ls-remote", "--symref", "origin",
                      "HEAD"], timeout=60)
    if remote.status == "ok":
        for line in (remote.data or "").splitlines():
            if line.startswith("ref: refs/heads/"):
                name = line[len("ref: refs/heads/"):].split()[0]
                if name:
                    return name
    local = run_git(["-C", mirror, "symbolic-ref", "--short", "HEAD"])
    name = (local.data or "").strip() if local.status == "ok" else ""
    return name or None


def _branch_exists(mirror: str, branch: str) -> bool:
    found = run_git(["-C", mirror, "rev-parse", "--verify", "--quiet",
                     f"refs/heads/{branch}"])
    return found.status == "ok"


def issue_worktree(repo: str, number, home: Path | None = None,
                   progress: Callable[[str], None] | None = None,
                   ) -> gh.GhResult:
    """``swe gh issue worktree``: a checkout of a new branch
    ``swe/issue-<n>`` off the default branch's tip, for an agent to
    resolve the issue on.

    Unlike a PR checkout this is a named branch, since the agent's job
    ends in a push and a PR. The mirror's default branch is fetched
    first (into ``origin/<default>``, with ``origin/HEAD`` pointed at
    it), so the branch starts from today's tip. Asking again resumes: a
    registered checkout comes back as is (``created`` false), and a
    branch whose checkout folder was deleted is checked out again
    rather than recreated, so the commits on it survive. A resolve
    started before the rename is on ``quiver/issue-<n>``: its checkout
    is resumed on that branch, and so is the branch itself when it has
    no ``swe/issue-<n>`` twin, so no in-flight work is orphaned.

    ``progress`` hears each slow step ("Cloning mirror…", "Creating
    worktree swe/issue-<n>…"); the hub shows them as the launch note.
    ``data`` is ``{"path", "branch", "base", "created"}``, ``branch``
    the one checked out, ``base`` the
    ``origin/<default>`` ref the branch was cut from. A failure's
    ``error`` names the step, as ``pr_worktree``'s does.

    Everything runs under the mirror's lock: two resolves of one repo
    at once would otherwise race the clone, or both update
    ``refs/remotes/origin/<default>`` and one fail on git's ref lock.
    """
    def say(text: str) -> None:
        if progress is not None:
            progress(text)

    if not mirror_path(repo, home).is_dir():
        say("Cloning mirror…")
    with _mirror_lock(mirror_path(repo, home)):
        return _issue_worktree_locked(repo, int(number), home, say)


def _issue_worktree_locked(repo: str, number: int, home: Path | None,
                           say: Callable[[str], None]) -> gh.GhResult:
    branch = issue_branch(number)
    names = issue_branches(number)
    mirror, failed = _ensure_mirror(repo, home)
    if failed is not None:
        return failed

    default = _default_branch(mirror)
    if not default:
        return gh.GhResult("upstream-error",
                           error="Fetch failed: could not tell the "
                                 "repository's default branch")
    base = f"origin/{default}"
    # --no-write-fetch-head: pr_worktree checks out FETCH_HEAD in this
    # same mirror, and this fetch must never swap that under it.
    result = run_git(["-C", mirror, "fetch", "--no-write-fetch-head",
                      "origin",
                      f"+refs/heads/{default}:refs/remotes/{base}"],
                     timeout=300)
    if result.status != "ok":
        return _fail("Fetch failed", result)
    # Best effort: lets the agent say origin/HEAD inside the checkout.
    run_git(["-C", mirror, "symbolic-ref", "refs/remotes/origin/HEAD",
             f"refs/remotes/{base}"])

    path = issue_worktree_path(repo, number, home)
    data = {"path": path, "branch": branch, "base": base, "created": False}
    # A checkout folder deleted by hand stays listed (and its branch
    # "checked out" there) until pruned, so the folder must exist too.
    if os.path.isdir(path) and _is_registered(mirror, path):
        # Someone may have switched branches in there; an agent told it
        # is on swe/issue-<n> must not commit to something else. A
        # checkout a pre-rename resolve made is on quiver/issue-<n>,
        # and resumes there.
        head = run_git(["-C", path, "symbolic-ref", "--quiet", "--short",
                        "HEAD"])
        current = (head.data or "").strip() if head.status == "ok" else ""
        if current not in names:
            return gh.GhResult(
                "upstream-error",
                error=f"Worktree is on {current or 'a detached HEAD'}, not "
                      f"{branch}: switch {path} back to {branch} or "
                      "remove that folder")
        return gh.GhResult("ok", data={**data, "branch": current})

    existing = next((b for b in names if _branch_exists(mirror, b)), None)
    if existing:
        branch = existing
    say(f"Creating worktree {branch}…")
    run_git(["-C", mirror, "worktree", "prune"])
    worktrees_dir(home).mkdir(parents=True, exist_ok=True)
    if existing:
        args = ["-C", mirror, "worktree", "add", path, branch]
    else:
        # --no-track: the agent's first push sets the upstream; tracking
        # the default branch would make a bare `git push` refuse.
        args = ["-C", mirror, "worktree", "add", "--no-track", "-b",
                branch, path, f"refs/remotes/{base}"]
    result = run_git(args, timeout=300)
    if result.status != "ok":
        return _fail("Worktree failed", result)
    return gh.GhResult("ok", data={**data, "branch": branch,
                                   "created": True})
