"""G19: the third review's proofs (PR 2021), kept as tests, and tests of
the rule they come from. docs/specs/G19-checkpoints.md, "The removal
rule".

"The checkpoint saw this path absent" is decided from what the
filesystem showed it: a folder counts as seen in full only when the
checkpoint read it itself, and paths compare by the volume's own
identity (case and Unicode normalisation on APFS and HFS+)."""

import errno
import os
import subprocess
import sys
import unicodedata
import unittest
from unittest import mock

from swe.remote import checkpoints as cp_mod
from swe.remote.checkpoints import Refused

from tests.test_remote_checkpoints import CpCase, git, walk


def rewrite(path, text):
    """The way sed -i and atomic-save editors write: a new inode."""
    tmp = path.with_name("." + path.name + ".tmp")
    tmp.write_text(text)
    os.replace(tmp, path)


class TestInvariant(CpCase):
    def test_unreadable_folder_in_git_mode_is_not_seen(self):
        """git ls-files skips a folder it cannot read (exit 0). The
        checkpoint never saw priv/keys.txt; a restore keeps it."""
        git(self.root, "init", "-q")
        self.put("app.py", "x\n")
        git(self.root, "add", "app.py")
        git(self.root, "commit", "-qm", "init")
        self.put("priv/keys.txt", "the person's keys\n")
        os.chmod(self.root / "priv", 0o000)
        self.addCleanup(os.chmod, self.root / "priv", 0o755)
        cp = self.points()

        def edit():
            os.chmod(self.root / "priv", 0o755)
            rewrite(self.root / "priv" / "keys.txt",
                    "the person's keys, edited\n")
        cid, changes = self.turn(cp, "t1", edit)
        self.assertEqual([(f["path"], f["kind"], f.get("unsure"))
                          for f in changes["files"]],
                         [("priv/keys.txt", "add", True)])
        err = self.refused(cp, cid)
        self.assertIn("Kept priv/keys.txt: the checkpoint did not look there",
                      err.message)
        self.assertTrue((self.root / "priv" / "keys.txt").exists())

    def test_ignored_folder_renamed_by_case_then_unignored(self):
        """Logs/ is ignored at the checkpoint (unseen). The agent
        un-ignores it, renames Logs to logs (the same folder on APFS) and
        rewrites a file: still under the unseen folder."""
        if not cp_mod._case_blind(str(self.root)):
            self.skipTest("case-sensitive volume")
        git(self.root, "init", "-q")
        self.put(".gitignore", "Logs/\n")
        self.put("Logs/app.log", "the person's log\n")
        self.put("app.py", "x\n")
        git(self.root, "add", ".gitignore", "app.py")
        git(self.root, "commit", "-qm", "init")
        cp = self.points()

        def edit():
            self.put(".gitignore", "# none\n")
            os.rename(self.root / "Logs", self.root / "logs")
            rewrite(self.root / "logs" / "app.log",
                    "the person's log, edited\n")
        cid, changes = self.turn(cp, "t1", edit)
        # The panel calls it "Appeared": the restore keeps it.
        self.assertIn(("logs/app.log", "add", True),
                      [(f["path"], f["kind"], f.get("unsure"))
                       for f in changes["files"]])
        done = self.restore(cp, cid)
        self.assertEqual(done.kept, [("logs/app.log", cp_mod.KEPT_UNSEEN)])
        self.assertTrue((self.root / "logs" / "app.log").exists())

    def test_case_only_rename_refusal_names_the_truth(self):
        if not cp_mod._case_blind(str(self.root)):
            self.skipTest("case-sensitive volume")
        self.put("Readme.md", "r\n")
        cp = self.points()
        cid, _ = self.turn(cp, "t1", lambda: os.rename(
            self.root / "Readme.md", self.root / "README.md"))
        err = self.refused(cp, cid)
        self.assertNotIn("changed outside the agent's turns", err.message)
        self.assertEqual(err.code, "renamed")
        self.assertIn("their names differ only in case", err.message)
        self.assertEqual(sorted(walk(self.root)), ["README.md"])

    def test_nfd_recreate_refusal_names_the_truth(self):
        nfc = unicodedata.normalize("NFC", "café.txt")
        nfd = unicodedata.normalize("NFD", "café.txt")
        self.put(nfc, "c\n")
        cp = self.points()

        def edit():
            os.unlink(self.root / nfc)
            (self.root / nfd).write_text("agent\n")
        cid, _changes = self.turn(cp, "t1", edit)
        try:
            self.restore(cp, cid)
            msg = "(restored)"
        except Refused as exc:
            msg = exc.message
        files = sorted((n.encode(), (self.root / n).read_bytes())
                       for n in os.listdir(self.root))
        self.assertNotIn("changed outside the agent's turns", msg)
        self.assertNotIn("changed while the restore ran", msg)
        if cp_mod._case_blind(str(self.root)):
            self.assertIn("their accents are written differently", msg)
            self.assertEqual([c for _n, c in files], [b"agent\n"])

    def test_stuck_rollback_does_not_open_with_nothing_was_restored(self):
        self.put("a.txt", "a\n")
        self.put("b.txt", "b\n")
        cp = self.points()
        cid, _ = self.turn(cp, "t1", lambda: (
            self.put("a.txt", "agent a\n"), self.put("b.txt", "agent b\n")))
        prep = cp.prepare(cid)
        real_put = cp._put
        calls = []

        def put(op):
            calls.append(op.path)
            if len(calls) == 2:
                raise OSError(errno.EIO, "Input/output error")
            return real_put(op)
        with mock.patch.object(cp, "_put", side_effect=put), \
                mock.patch.object(cp, "_write_entry",
                                  side_effect=OSError(errno.EACCES, "denied")):
            with self.assertRaises(Refused) as ctx:
                cp.apply(prep)
        self.assertEqual((self.root / "a.txt").read_bytes(), b"a\n")
        self.assertTrue(ctx.exception.message.startswith(
            "The restore failed part way: Input/output error."),
            ctx.exception.message)
        self.assertEqual(ctx.exception.code, "partial")


class TestRollbackCopies(CpCase):
    def test_a_rollback_write_that_fails_leaves_no_copy(self):
        self.put("a.txt", "a\n")
        self.put("b.txt", "b\n")
        cp = self.points()
        cid, _ = self.turn(cp, "t1", lambda: (
            self.put("a.txt", "agent a\n"), self.put("b.txt", "agent b\n")))
        prep = cp.prepare(cid)
        real_put = cp._put
        calls = []

        def put(op):
            calls.append(op.path)
            # The restore's second rename fails, and so does every
            # rollback rename after it (a full disk).
            if len(calls) >= 2:
                raise OSError(errno.ENOSPC, "No space left on device")
            return real_put(op)
        with mock.patch.object(cp, "_put", side_effect=put):
            with self.assertRaises(Refused):
                cp.apply(prep)
            # Tried again, as before each turn: still no copies left.
            cp.recover()
            cp.recover()
        self.assertEqual([p for p in walk(self.root)
                          if cp_mod.TMP_PREFIX in p], [])
        self.assertTrue(cp.store.journal_file.exists())
        # Once it can write, the rollback finishes.
        self.assertIn("put back as they were before it", cp.recover())
        self.assertEqual((self.root / "a.txt").read_bytes(), b"agent a\n")


class TestFolderReads(CpCase):
    """A folder is seen in full only when the checkpoint read it."""

    def lock(self, rel: str) -> None:
        os.chmod(self.root / rel, 0o000)
        self.addCleanup(os.chmod, self.root / rel, 0o755)

    def test_walk_mode_records_an_unreadable_folder(self):
        self.put("priv/k.txt", "k\n")
        self.put("a.txt", "a\n")
        self.lock("priv")
        listing, _why = cp_mod.list_paths(str(self.root), float("inf"), 100)
        self.assertEqual(listing.paths, ["a.txt"])
        self.assertIn("priv", listing.hidden)

    def test_git_mode_records_an_unreadable_folder(self):
        git(self.root, "init", "-q")
        self.put("priv/k.txt", "k\n")
        self.put("a.txt", "a\n")
        self.lock("priv")
        listing, _why = cp_mod.list_paths(str(self.root), float("inf"), 100)
        self.assertEqual(listing.paths, ["a.txt"])
        self.assertIn("priv", listing.hidden)

    def test_git_mode_reads_folders_but_not_ignored_ones(self):
        git(self.root, "init", "-q")
        self.put(".gitignore", "build/\n")
        self.put("build/out.bin", "o\n")
        self.put("src/a.py", "a\n")
        seen = []
        real = cp_mod._open_dir

        def opened(root, rel):
            seen.append(rel)
            return real(root, rel)
        with mock.patch.object(cp_mod, "_open_dir", side_effect=opened):
            listing, _why = cp_mod.list_paths(str(self.root), float("inf"),
                                              100)
        self.assertIn("src", seen)
        self.assertNotIn("build", seen)
        self.assertIn("build", listing.hidden)

    def test_git_mode_does_not_enter_a_submodule(self):
        # Greptile: a tracked submodule (listed as "vendor", no slash)
        # with dependencies its own rules ignore must not be walked.
        git(self.root, "init", "-q")
        self.put("app.py", "x\n")
        self.put("vendor/.git", "gitdir: ../.git/modules/vendor\n")
        self.put("vendor/node_modules/big/index.js", "x\n")
        seen = []
        real = cp_mod._open_dir

        def opened(root, rel):
            seen.append(rel)
            return real(root, rel)
        with mock.patch.object(cp_mod, "_open_dir", side_effect=opened):
            listing, _why = cp_mod.list_paths(str(self.root), float("inf"),
                                              100)
        self.assertIn("vendor", listing.hidden)
        self.assertNotIn("vendor/node_modules", seen)

    def test_the_folder_reads_are_bounded(self):
        git(self.root, "init", "-q")
        for i in range(30):
            self.put(f"d/f{i}.txt", "x\n")
        listing, _why = cp_mod.list_paths(str(self.root), float("inf"), 5)
        # Too many files to list at all, so no state either way; the
        # folder reads alone are bounded too.
        self.assertIsNone(listing)
        dirs, _why = cp_mod._walk(str(self.root), float("inf"), 5,
                                  lambda: 0.0, files=False, skip_names=())
        self.assertIsNone(dirs.hidden)

    def test_git_mode_cannot_say_when_it_cannot_name_a_root_entry(self):
        git(self.root, "init", "-q")
        self.put("a.txt", "a\n")
        done = subprocess.CompletedProcess([], 0, b"a.txt\x00bad\xff.txt\x00",
                                           b"")
        none = subprocess.CompletedProcess([], 0, b"", b"")
        with mock.patch.object(cp_mod, "_git", side_effect=[done, none]):
            listing, _why = cp_mod.list_paths(str(self.root), float("inf"),
                                              100)
        self.assertEqual(listing.paths, ["a.txt"])
        self.assertIsNone(listing.hidden)

    def test_a_folder_whose_name_is_not_utf8_is_unseen(self):
        if sys.platform == "darwin":
            self.skipTest("APFS refuses file names that are not UTF-8")
        self.put("sub/ok.txt", "ok\n")
        bad = os.fsencode(str(self.root)) + b"/sub/d\xff"
        os.mkdir(bad)
        os.close(os.open(bad + b"/x.txt", os.O_CREAT | os.O_WRONLY, 0o644))
        listing, _why = cp_mod.list_paths(str(self.root), float("inf"), 100)
        self.assertEqual(listing.paths, ["sub/ok.txt"])
        self.assertEqual(listing.hidden, ["sub"])


class TestIdentity(unittest.TestCase):
    def test_under_compares_by_the_volume_s_identity(self):
        nfd = unicodedata.normalize("NFD", "Café")
        self.assertTrue(cp_mod.under(["Logs"], "logs/app.log", fold=True))
        self.assertTrue(cp_mod.under(["logs"], "LOGS/app.log", fold=True))
        self.assertTrue(cp_mod.under([nfd], "café/x", fold=True))
        self.assertFalse(cp_mod.under(["Logs"], "logs/app.log", fold=False))
        self.assertFalse(cp_mod.under(["Logs"], "Logsx/app.log", fold=True))


if __name__ == "__main__":
    unittest.main()
