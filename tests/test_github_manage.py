"""swe.github.manage: pin, repo search and the catalog sync, against a
throwaway home and a fake ``gh`` on PATH. Every store they touch lives
under that home's ~/.swe, never the real one."""

import json
import tempfile
import time
import unittest
from pathlib import Path

from swe import paths
from swe.github import catalog, gh, manage, repos

from tests.test_webapp_repositories import FakeGh

OK_ENV = gh.GhEnv(installed=True, authenticated=True, login="octo")


class _Base(unittest.TestCase):
    def setUp(self):
        super().setUp()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)

    def pins(self) -> list[str]:
        return [r["name"] for r in repos.load_pinned(paths.github_file_for(self.home))]


class TestAddRepo(_Base):
    def test_pins_the_name_github_spells(self):
        fake = FakeGh(self, repos={"o/quiver": "O/SWE"})
        added = manage.add_repo("o/quiver", self.home)
        self.assertEqual(added.status, "ok")
        self.assertEqual(added.data, {"repo": "O/SWE", "pinned": ["O/SWE"]})
        self.assertEqual(self.pins(), ["O/SWE"])
        self.assertEqual(fake.calls(), [["repo", "view", "o/quiver", "--json", "nameWithOwner"]])

    def test_pinning_twice_keeps_one_pin(self):
        FakeGh(self, repos={"o/a": "o/a", "o/b": "o/b"})
        manage.add_repo("o/a", self.home)
        manage.add_repo("o/b", self.home)
        again = manage.add_repo("o/a", self.home)
        self.assertEqual(again.data["pinned"], ["o/a", "o/b"])

    def test_an_unreachable_repo_is_not_pinned(self):
        FakeGh(self)
        added = manage.add_repo("o/gone", self.home)
        self.assertEqual(added.status, "not-found")
        self.assertIn("Cannot reach o/gone", added.error)
        self.assertEqual(self.pins(), [])


class TestSearch(_Base):
    def probe(self):
        self.probed += 1
        return OK_ENV

    def setUp(self):
        super().setUp()
        self.probed = 0

    def test_a_catalog_hit_never_runs_gh(self):
        fake = FakeGh(self)
        catalog.write([{"full_name": "o/quiver", "owner": "o", "description": "arrows",
                        "stars": 5, "updated_at": None}], ["o"],
                      path=paths.github_catalog_for(self.home))
        found = manage.search_repos("quiv", 15, self.probe, self.home)
        self.assertEqual(found["source"], "catalog")
        self.assertEqual([r["name"] for r in found["results"]], ["o/quiver"])
        self.assertEqual((self.probed, fake.calls()), (0, []))

    def test_a_catalog_miss_searches_github_scoped_to_the_account(self):
        fake = FakeGh(self, orgs=["acme"], found=["acme/new"])
        catalog.write([], ["o"], path=paths.github_catalog_for(self.home))
        found = manage.search_repos("new", 10, self.probe, self.home)
        self.assertEqual((found["status"], found["source"], found["scoped"]), ("ok", "github", True))
        self.assertEqual(found["results"][0]["name"], "acme/new")
        search = [c for c in fake.calls() if c[:2] == ["search", "repos"]][0]
        self.assertEqual(search[search.index("--limit") + 1], "10")
        owners = [search[i + 1] for i, a in enumerate(search) if a == "--owner"]
        self.assertEqual(owners, ["octo", "acme"])
        # The owners are cached in this home, so the next search skips the org call.
        cache = json.loads(paths.github_owners_cache_for(self.home).read_text())
        self.assertEqual(cache["logins"]["octo"]["owners"], ["octo", "acme"])
        manage.search_repos("new", 10, self.probe, self.home)
        self.assertEqual(sum(c[:2] == ["api", "user/orgs"] for c in fake.calls()), 1)

    def test_everywhere_skips_the_catalog_and_the_scope(self):
        fake = FakeGh(self, found=["x/y"])
        catalog.write([{"full_name": "o/y", "owner": "o"}], ["o"],
                      path=paths.github_catalog_for(self.home))
        found = manage.search_repos("y", 15, self.probe, self.home, everywhere=True)
        self.assertEqual((found["source"], found["scoped"]), ("github", False))
        self.assertNotIn("--owner", fake.calls()[0])

    def test_a_query_that_looks_like_a_flag_stays_the_query(self):
        fake = FakeGh(self, found=["x/y"])
        manage.search_repos("--owner=evil", 15, self.probe, self.home,
                            everywhere=True)
        search = [c for c in fake.calls() if c[:2] == ["search", "repos"]][0]
        self.assertEqual(search[-2:], ["--", "--owner=evil"])
        self.assertNotIn("--owner", search[:-1])

    def test_a_blocked_gh_and_a_refused_search(self):
        FakeGh(self, search_error="HTTP 422: Validation Failed")
        signed_out = manage.search_repos(
            "q", 5, lambda: gh.GhEnv(installed=True, authenticated=False), self.home)
        self.assertEqual((signed_out["status"], signed_out["env_blocked"]), ("auth-required", True))
        self.assertIn("gh auth login", signed_out["error"])
        refused = manage.search_repos("q", 5, self.probe, self.home)
        self.assertEqual((refused["status"], refused["env_blocked"]), ("upstream-error", False))
        self.assertIn("Validation Failed", refused["error"])


class TestSync(_Base):
    def test_lists_every_owner_into_this_homes_catalog(self):
        FakeGh(self, orgs=["acme"], lists={"octo": ["dots"], "acme": ["sdk", "api"]})
        summary = manage.sync_catalog(OK_ENV, self.home)
        self.assertIsNone(summary["error"])
        self.assertEqual(summary["repos"], 3)
        self.assertEqual(summary["failed"], [])
        self.assertEqual({e["owner"]: e["repos"] for e in summary["listed"]}, {"octo": 1, "acme": 2})
        status = catalog.status(paths.github_catalog_for(self.home))
        self.assertEqual((status["repos"], status["owners"]), (3, ["acme", "octo"]))
        self.assertGreater(summary["synced_at"], time.time() - 60)

    def test_a_failed_owner_and_a_failed_org_list_are_reported(self):
        FakeGh(self, orgs=None, lists={})
        summary = manage.sync_catalog(OK_ENV, self.home)
        self.assertEqual([f["owner"] for f in summary["failed"]], ["<orgs>", "octo"])
        self.assertIn("502", summary["failed"][1]["error"])

    def test_no_login_and_no_orgs_writes_nothing(self):
        fake = FakeGh(self, orgs=None)
        summary = manage.sync_catalog(gh.GhEnv(installed=True, authenticated=True), self.home)
        self.assertEqual(summary["error"], "Could not resolve the account or its orgs.")
        self.assertIsNone(catalog.status(paths.github_catalog_for(self.home)))
        self.assertEqual([c[:2] for c in fake.calls()], [["api", "user/orgs"]])


class TestPrCheckoutOf(_Base):
    """``pr_checkout_of`` reads ``pr_worktree_path``'s folder name back:
    the hub's launch gate uses it to tell a PR checkout from any other
    folder."""

    def test_round_trips_the_names_pr_worktree_path_builds(self):
        for repo, number in (("o/r", 5), ("acme-co/my__repo", 12),
                             ("o/foo-pr1", 7), ("O/Repo.js", 123456789)):
            with self.subTest(repo=repo):
                path = manage.pr_worktree_path(repo, number, self.home)
                self.assertEqual(manage.pr_checkout_of(path, self.home),
                                 (repo, number))

    def test_a_folder_inside_the_checkout_counts(self):
        path = Path(manage.pr_worktree_path("o/r", 5, self.home))
        (path / "pkg" / "sub").mkdir(parents=True)
        self.assertEqual(manage.pr_checkout_of(str(path / "pkg" / "sub"),
                                               self.home), ("o/r", 5))

    def test_a_symlinked_spelling_counts(self):
        path = Path(manage.pr_worktree_path("o/r", 5, self.home))
        path.mkdir(parents=True)
        link = self.home / "elsewhere"
        link.symlink_to(path)
        self.assertEqual(manage.pr_checkout_of(str(link), self.home),
                         ("o/r", 5))

    def test_other_folders_are_not_pr_checkouts(self):
        trees = manage.worktrees_dir(self.home)
        for cwd in (str(trees), str(trees.parent), str(self.home),
                    manage.issue_worktree_path("o/r", 5, self.home),
                    str(trees / "o__r-prx"), str(trees / "o__r-pr"),
                    str(trees / "no-separator-pr5"),
                    str(trees / "o_x__r-pr5"),
                    "/tmp/o__r-pr5", "/"):
            with self.subTest(cwd=cwd):
                self.assertIsNone(manage.pr_checkout_of(cwd, self.home))

    def test_another_case_on_a_case_insensitive_disk_counts(self):
        """macOS's default disk opens ``.SWE/Worktrees/O__R-PR5`` as the
        same folder, and realpath keeps the case it was given: the
        inode walk still finds the checkout."""
        path = Path(manage.pr_worktree_path("o/r", 5, self.home))
        (path / "pkg").mkdir(parents=True)
        rel = path.relative_to(self.home)
        upper = self.home / str(rel).upper() / "PKG"
        if not upper.is_dir():
            self.skipTest("this disk is case-sensitive")
        self.assertEqual(manage.pr_checkout_of(str(upper), self.home),
                         ("O/R", 5))


class TestLooksLikePrCheckout(unittest.TestCase):
    """The hub's string check on a satellite's ``cwd``: it can't stat
    that disk, so it reads the path as text."""

    def test_pr_checkout_paths(self):
        for cwd in ("/Users/u/.swe/worktrees/o__r-pr5",
                    "/Users/u/.swe/worktrees/o__r-pr5/",
                    "/home/u/.swe/worktrees/acme-co__my__repo-pr12/src",
                    "/home/u/.SWE/WORKTREES/O__R-PR5",
                    "/home/u/x/../.swe/worktrees/o__r-pr5",
                    "//home//u/.swe/worktrees/o__r-pr5"):
            with self.subTest(cwd=cwd):
                self.assertTrue(manage.looks_like_pr_checkout(cwd))

    def test_other_paths(self):
        for cwd in ("/", "/Users/u/src/app", "/Users/u/.swe/worktrees",
                    "/Users/u/.swe/worktrees/o__r-issue5",
                    "/Users/u/.swe/worktrees/o__r-pr5/../o__r-issue5",
                    "/Users/u/worktrees/o__r-pr5",
                    "/Users/u/.swe/data/o__r-pr5",
                    "/Users/u/.swe/worktrees/o_x__r-pr5"):
            with self.subTest(cwd=cwd):
                self.assertFalse(manage.looks_like_pr_checkout(cwd))


if __name__ == "__main__":
    unittest.main()
