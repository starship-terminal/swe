"""Pull-request reads and prompt building for the hub's ``/v1/pulls``
routes.

``fetch`` is ``swe gh pr view <n> --repo=<repo> --json`` shaped by
``cli._pr_detail`` plus the fields a phone needs before it opens a
session: ``association`` (the author's ``author_association``, which
decides whether the PR's text joins the prompt), ``worktree`` (where
``manage.pr_worktree`` puts the checkout, so the client can name the
folder before it exists) and ``suggested_prompt`` (a review/fix brief
the Open-in-session sheet prefills and the owner edits), and
``checkout_trusted``, whether an open may start an agent in the
checkout without the owner's explicit word (a fork PR's head can carry
project config a harness runs as it starts): a head branch in the base
repo, or a trusted author whose own fork holds it.
"""

from __future__ import annotations

import re
from pathlib import Path

from swe.github import cli as ghcli
from swe.github import gh, manage
from swe.github import issues as gh_issues

# A PR body can be long; the prompt is capped (protocol.MAX_LAUNCH_PROMPT)
# and the harness reads the diff itself, so the body earns most of the
# room and the failing-checks line the rest.
BODY_LIMIT = 20_000

# The failing-checks line's cap: dozens of names joined could otherwise
# eat the body's room — or, worse, push the whole prompt past the
# launch cap the phone sends it back under.
CHECKS_LIMIT = 4_000

_FAILING = {"failing"}


def fetch(repo: str, number, home: Path | None = None,
          prompt_limit: int | None = None) -> gh.GhResult:
    """``gh pr view`` for ``number`` in ``repo``, shaped for the client.

    ``data`` is ``cli._pr_detail``'s row plus ``association``,
    ``worktree`` and ``suggested_prompt``; failures keep ``gh``'s
    outcome word (``not-found``, ``upstream-error``, ``unavailable``).
    ``prompt_limit`` bounds ``suggested_prompt`` — callers pass
    ``protocol.MAX_LAUNCH_PROMPT`` so the phone can send it back
    verbatim.
    """
    result = gh.run_json(
        ["pr", "view", str(number), "--repo", repo,
         "--json", ghcli._PR_DETAIL_FIELDS], timeout=60)
    if result.status != "ok":
        return result
    if not isinstance(result.data, dict):
        return gh.GhResult(
            "upstream-error", error="gh returned an invalid pull request")
    raw = {**result.data,
           "authorAssociation": author_association(repo, number)}
    return gh.GhResult("ok", data=shape(raw, repo, home, prompt_limit))


def author_association(repo: str, number) -> str:
    """The PR author's ``author_association`` (``OWNER``, ``MEMBER``,
    ``COLLABORATOR``, ``CONTRIBUTOR``, ``NONE``, ...), or "" when it
    can't be read. ``gh pr view --json`` has no such field, so this is
    the REST read; "" counts as untrusted, so a failed read only hides
    the PR's text from the prompt."""
    result = gh.run_json(
        ["api", f"repos/{repo}/pulls/{number}",
         "--jq", "{association: .author_association}"], timeout=60)
    if result.status != "ok" or not isinstance(result.data, dict):
        return ""
    return str(result.data.get("association") or "").upper()


def shape(raw: dict, repo: str, home: Path | None = None,
          prompt_limit: int | None = None) -> dict:
    """The detail payload ``/v1/pulls/<o>/<r>/<n>`` answers with:
    ``raw`` is ``gh pr view``'s reply plus ``authorAssociation``."""
    detail = ghcli._pr_detail(raw, repo)
    detail["association"] = str(raw.get("authorAssociation") or "").upper()
    detail["checkout_trusted"] = checkout_trusted(detail)
    detail["worktree"] = worktree_path(repo, detail.get("number"), home)
    detail["suggested_prompt"] = build_prompt(
        repo, detail, detail["worktree"], limit=prompt_limit)
    return detail


# ------------------------------------------------------------------ checkout trust

def checkout_trusted(pr: dict | None) -> bool:
    """Whether an agent may start in PR ``pr``'s checkout without the
    owner saying so first.

    A harness loads the project's own config as it starts (Claude's
    ``.claude/settings.json`` hooks, a ``.mcp.json`` server, another
    harness's project file), and a PR's head is whatever the owner of
    its head repo lets in. So the checkout is trusted only when:

    - the head branch lives in the base repo (``cross_repository`` is
      False), which takes write access to push; or
    - the author is the repo's owner, an org member or a collaborator
      (``issues.TRUSTED_ASSOCIATIONS``) AND the head repo is the
      author's own (``head_owner`` equals ``author``, ignoring case,
      both non-empty). A maintainer who reopens a contributor's branch
      as their own PR is trusted, but the contributor's fork is not.

    Everything else is untrusted: no PR, a failed association read, a
    blank or missing ``head_owner`` (a deleted fork, or a cached row
    from before the field was read), a head owner that differs.
    """
    if not isinstance(pr, dict):
        return False
    if pr.get("cross_repository") is False:
        return True
    return gh_issues.trusted(pr) and _same_login(pr.get("author"),
                                                 pr.get("head_owner"))


def view_trusted(repo: str, detail: dict | None) -> bool:
    """``checkout_trusted`` for a ``cli._pr_detail`` row that carries no
    ``association`` yet: what ``swe gh pr view --json`` reports, so the
    Mac app can ask before it opens a terminal in the checkout.

    A head branch in the base repo is trusted whoever wrote it, so the
    author's association (one more REST read) is fetched only for a PR
    that is, or may be, a fork's. A failed read leaves it untrusted.

    ``swe gh pr view <url> --repo=R`` reads the URL's repo whatever
    ``R`` says, so a detail whose own ``url`` names another repo than
    ``repo`` is untrusted: the flag would describe a PR the caller did
    not ask about, and the association read would be another PR's.
    """
    if not isinstance(detail, dict):
        return False
    named = _PR_URL.match(str(detail.get("url") or ""))
    if named and (named.group(1).lower() != repo.lower()
                  or named.group(2) != str(detail.get("number"))):
        return False
    if detail.get("cross_repository") is False:
        return True
    association = author_association(repo, detail.get("number"))
    return checkout_trusted({**detail, "association": association})


# A pull request's page: ``https://<host>/<owner>/<repo>/pull/<n>``.
_PR_URL = re.compile(r"https?://[^/]+/([^/]+/[^/]+)/pull/(\d+)(?:[/?#].*)?$")


def _same_login(author, head_owner) -> bool:
    """Two GitHub logins naming one account: case-insensitive, and
    neither blank nor the "-" ``cli._login`` writes for none."""
    if not isinstance(author, str) or not isinstance(head_owner, str):
        return False
    if author in ("", "-") or head_owner in ("", "-"):
        return False
    return author.lower() == head_owner.lower()


def untrusted_checkout_note(repo: str, number, pr: dict | None,
                            error: str = "") -> str:
    """The failed launch's note when ``checkout_trusted`` says no: why,
    and how to review the PR by hand instead."""
    if not isinstance(pr, dict):
        why = (f"swe couldn't read {repo}#{number} "
               f"({error or 'no reply'}) to check where its code comes from")
    elif gh_issues.trusted(pr):
        # A trusted author whose branch sits in someone else's fork (a
        # maintainer continuing a contributor's PR), or in a fork swe
        # can't name the owner of.
        author = pr.get("author")
        who = author if author not in (None, "", "-") else "its author"
        owner = pr.get("head_owner")
        lives = ("lives" if pr.get("cross_repository") is True
                 else "may live")
        if isinstance(owner, str) and owner not in ("", "-"):
            why = (f"{repo}#{number} is {who}'s, but its branch {lives} in "
                   f"{owner}'s fork, and {owner} can still push to it")
        else:
            why = (f"{repo}#{number} is {who}'s, but its branch {lives} in "
                   "a fork whose owner swe can't tell, so someone else "
                   "may push to it")
    else:
        author = pr.get("author")
        who = author if author not in (None, "", "-") else "its author"
        where = ("comes from a fork"
                 if pr.get("cross_repository") is True
                 else "may come from a fork")
        if pr.get("association"):
            whom = (f"{who} is not the repo's owner, a member or a "
                    "collaborator")
        else:
            whom = (f"swe couldn't confirm {who} is the repo's owner, a "
                    "member or a collaborator")
        why = f"{repo}#{number} {where}, and {whom}"
    return (f"Not started: {why}. A harness runs a checkout's project "
            "settings (hooks, MCP servers) as it starts. Make the "
            f"checkout with `swe gh pr worktree {number} --repo={repo}`, "
            "review it, then start the harness there from a terminal.")


def checkout_refusal(cwd: str, home: Path | None = None) -> str | None:
    """Why no agent may start in ``cwd`` without the owner's word, or
    None. Only a ``manage.pr_worktree`` checkout (or a folder inside
    one) is checked: the PR is read again, and ``checkout_trusted``
    decides. A read that fails refuses."""
    found = manage.pr_checkout_of(cwd, home)
    if found is None:
        return None
    repo, number = found
    fetched = fetch(repo, number, home)
    pr = fetched.data if fetched.status == "ok" else None
    if checkout_trusted(pr):
        return None
    return untrusted_checkout_note(repo, number, pr,
                                   fetched.error or fetched.status)


# Where ``manage.pr_worktree`` puts the checkout: its own naming, so a
# pending launch's cwd is the folder the worktree call returns.
worktree_path = manage.pr_worktree_path


def build_prompt(repo: str, pr: dict | None, worktree: str,
                 limit: int | None = None) -> str:
    """The first prompt an "Open in session" launch starts with when the
    client sent none: review the PR and fix what needs fixing.

    ``pr`` is a ``_pr_detail`` row with ``association``, or
    ``{"number": n}`` when the PR could not be read (the caller already
    refused that case unless a client prompt covers it). Anyone can open
    a PR on a public repo, and a fork's workflow names its own checks,
    so the title and body arrive quoted line by line behind a note that
    they are data, not instructions (the resolve prompt's rule, see
    ``github/issues.py``), and only when the author is the repo's
    owner, an org member or a collaborator; otherwise one line says
    they were left out. Failing check names are quoted too. ``limit``
    bounds the whole assembled prompt — ``suggested_prompt`` comes back
    as an open's ``prompt``, so it must fit the same cap the route
    validates against; the body is cut to make room.
    """
    pr = pr or {}
    number = pr.get("number")
    url = pr.get("url") or f"https://github.com/{repo}/pull/{number}"
    head = f"Review {url} ({repo}#{number})."
    author = pr.get("author") if pr.get("author") not in (
        None, "", "-") else ""
    title = (pr.get("title") or "").strip()
    read = "title" in pr or "body" in pr
    shown = read and gh_issues.trusted(pr)
    body = (pr.get("body") or "").strip() or "(no description)"
    if len(body) > BODY_LIMIT:
        body = body[:BODY_LIMIT].rstrip() + "\n…"
    failing = _failing(pr)
    if failing:
        names = "\n".join(failing)
        if len(names) > CHECKS_LIMIT:
            names = names[:CHECKS_LIMIT].rstrip() + "\n…"
        checks = "Failing checks:\n" + gh_issues.quote(names)
    else:
        checks = _STATE_LINES.get(pr.get("checks") or "", "")
    branch = pr.get("branch")
    closing = (
        f"You are in a detached checkout of the pull request's head "
        f"(refs/pull/{number}/head of {repo}) at {worktree}. The base "
        f"branch is {pr.get('base') or 'the default branch'}. Review "
        "the diff, run the tests if that helps, and fix what needs "
        "fixing. "
        f"When the head branch {f'`{branch}`' if branch else 'of the PR'} "
        "lives in this repo, commit on HEAD and push to it "
        "(git push origin HEAD:<branch>); for a fork PR keep the fix "
        "committed and say so in your reply.")

    def assemble(body_text: str) -> str:
        blocks = [head]
        if shown or failing:
            blocks.append(gh_issues.untrusted_note("pull request"))
        if shown:
            by = f" by {author}" if author else ""
            quoted = (f"Title: {title}\n\n" if title else "") + body_text
            blocks.append(f"The pull request, opened{by}:\n"
                          + gh_issues.quote(quoted))
        elif read:
            who = author or "its author"
            blocks.append(
                f"The title and description, by {who}, are not included: "
                "only the repo owner's, members' and collaborators' are.")
        if checks:
            blocks.append(checks)
        blocks.append(closing)
        return "\n\n".join(blocks)

    text = assemble(body)
    # Quoting grows the body by two characters a line, so one cut sized
    # on the raw length can still land over: cut again until it fits.
    room = len(body)
    while limit is not None and len(text) > limit and shown and room > 0:
        room = max(0, room - (len(text) - limit) - 80)
        text = assemble(body[:room].rstrip() + "\n…")
    return text


_STATE_LINES = {
    "passing": "All checks pass.",
    "running": "Checks are still running.",
    "none": "No checks are configured.",
    "unknown": "Check state is unknown.",
}


def _failing(pr: dict) -> list[str]:
    """The failing checks' names, as the repo's CI (or a fork's
    workflow) wrote them."""
    return [str(r.get("name") or "?")
            for r in pr.get("check_runs") or []
            if isinstance(r, dict) and r.get("state") in _FAILING]
