"""G19: the fourth review's proofs (PR 2021), kept as tests.

Every message a refusal or a recovery gives must be true: what changed is
said as it is, names compare by each of the volume's own rules (case and
Unicode normalisation apart), a volume mounted inside the folder is never
entered, and a recovery that has nothing to tell says nothing.
docs/specs/G19-checkpoints.md."""

import os
import shutil
import sys
import tempfile
import unicodedata
import unittest
from pathlib import Path
from unittest import mock

from swe.remote import checkpoints as cp_mod
from swe.remote.checkpoints import Checkpoints, NameRules, Refused

from tests.test_remote_checkpoints import KEY, CpCase, git, walk


def rewrite(path, text):
    tmp = path.with_name("." + path.name + ".tmp")
    tmp.write_text(text)
    os.replace(tmp, path)


class TestSymlinkedFolder(CpCase):
    def test_symlinked_folder_swapped_for_the_real_one(self):
        """d is a link to a folder outside at the checkpoint (never read
        through). The agent replaces it with that folder and edits a file
        in it: the restore keeps d/x.txt and says what changed."""
        elsewhere = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, elsewhere, True)
        (elsewhere / "x.txt").write_text("the person's x\n")
        self.put("keep.txt", "k\n")
        os.symlink(elsewhere, self.root / "d")
        cp = self.points()

        def edit():
            os.unlink(self.root / "d")
            shutil.move(str(elsewhere), str(self.root / "d"))
            rewrite(self.root / "d" / "x.txt", "the person's x, edited\n")
        cid, changes = self.turn(cp, "t1", edit)
        self.assertIn(("d/x.txt", "add", True),
                      [(f["path"], f["kind"], f.get("unsure"))
                       for f in changes["files"]])
        err = self.refused(cp, cid)
        self.assertEqual(err.message, (
            "Nothing was restored: d was a link at that checkpoint and is "
            "now a folder."))
        self.assertTrue((self.root / "d" / "x.txt").exists())

    def test_a_parent_that_became_a_link_is_said_as_it_is(self):
        self.put("sub/a.txt", "a\n")
        cp = self.points()
        cid, _ = self.turn(cp, "t1", lambda: self.put("sub/a.txt", "b\n"))
        elsewhere = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, elsewhere, True)
        shutil.move(str(self.root / "sub"), str(elsewhere / "sub"))
        os.symlink(elsewhere / "sub", self.root / "sub")
        with mock.patch.object(cp, "scan", wraps=cp.scan) as scan:
            # The pre scan still saw the file as the turn left it.
            real = cp.scan(budget=False)
            real.entries["sub/a.txt"] = cp._last_entries()["sub/a.txt"]
            scan.return_value = real
            scan.side_effect = None
            err = self.refused(cp, cid)
        self.assertIn("a folder on the way to sub/a.txt is now a link or a "
                      "file", err.message)
        self.assertNotIn("outside the agent's turns", err.message)


class TestKillAfterResult(CpCase):
    def test_note_after_a_kill_between_result_and_journal_delete(self):
        self.put("a.txt", "a\n")
        cp = self.points()
        cid, _ = self.turn(cp, "t1", lambda: self.put("a.txt", "agent\n"))
        cp.apply(cp.prepare(cid), close=False, command_id="r1")
        fresh = Checkpoints(KEY, str(self.root), home=self.home)
        note = fresh.recover()
        self.assertNotIn("before it could say so", note or "")
        self.assertNotIn("as the session's keeper stopped", note or "")


class TestNameRules(CpCase):
    def test_each_rule_on_its_own(self):
        nfc = unicodedata.normalize("NFC", "Café")
        nfd = unicodedata.normalize("NFD", "Café")
        norm_only = NameRules(case=False, norm=True)
        case_only = NameRules(case=True, norm=False)
        self.assertEqual(cp_mod.ident(nfd, norm_only), nfc)
        self.assertNotEqual(cp_mod.ident("Logs", norm_only),
                            cp_mod.ident("logs", norm_only))
        self.assertEqual(cp_mod.ident("Logs", case_only), "logs")
        self.assertNotEqual(cp_mod.ident(nfd, case_only),
                            cp_mod.ident(nfc, case_only))
        self.assertFalse(NameRules())
        self.assertTrue(cp_mod.under([nfc], nfd + "/x", norm_only))

    def test_case_and_normalisation_are_probed_apart(self):
        cp = self.points()
        self.assertEqual(cp.fold.case, cp_mod._case_blind(str(self.root)))
        self.assertEqual(cp.fold.norm, cp_mod._norm_blind(str(self.root)))

    def test_a_case_sensitive_volume_keeps_its_normalisation_rule(self):
        # Case-sensitive APFS: the case probe says no, the normalisation
        # probe still decides on its own.
        with mock.patch.object(cp_mod, "_case_blind", return_value=False), \
                mock.patch.object(cp_mod, "_norm_blind", return_value=True):
            cp = self.points()
        self.assertEqual(cp.fold, NameRules(case=False, norm=True))

    def test_nfd_recreate_on_a_case_sensitive_volume_that_ignores_accents(self):
        """Case-sensitive APFS still holds NFC and NFD as one name."""
        if not cp_mod._norm_blind(str(self.root)):
            self.skipTest("this volume tells NFC and NFD apart")
        nfc = unicodedata.normalize("NFC", "café.txt")
        nfd = unicodedata.normalize("NFD", "café.txt")
        self.put(nfc, "c\n")
        cp = self.points()
        cp.fold = NameRules(case=False, norm=True)

        def edit():
            os.unlink(self.root / nfc)
            (self.root / nfd).write_text("agent\n")
        cid, _ = self.turn(cp, "t1", edit)
        err = self.refused(cp, cid)
        self.assertEqual(err.code, "renamed")
        self.assertIn("their accents are written differently", err.message)
        self.assertNotIn("changed while the restore ran", err.message)


class TestNinthReview(CpCase):
    """Greptile's ninth review of PR 2021."""

    def test_twins_follow_each_rule_on_its_own(self):
        nfc = unicodedata.normalize("NFC", "café.py")
        nfd = unicodedata.normalize("NFD", "café.py")
        norm_only = NameRules(case=False, norm=True)
        # Case-sensitive APFS holds A.py and a.py apart.
        self.assertIsNone(cp_mod._twins(["A.py", "a.py"], norm_only))
        self.assertEqual(cp_mod._twins([nfc, nfd], norm_only), (nfc, nfd))
        self.assertEqual(cp_mod._twins(["A.py", "a.py"],
                                       NameRules(case=True, norm=False)),
                         ("A.py", "a.py"))
        self.assertIsNone(cp_mod._twins(["A.py", "a.py"], NameRules()))

    def test_a_dangling_link_never_decides_the_name_rules(self):
        nfc = unicodedata.normalize("NFC", "café")
        os.symlink(self.root / "nowhere", self.root / nfc)
        expected = cp_mod._same_entry(
            str(self.root / nfc),
            str(self.root / unicodedata.normalize("NFD", "café")))
        self.assertIsNotNone(expected)  # looked at the link, not through it
        self.assertEqual(cp_mod._norm_blind(str(self.root)), expected)
        if sys.platform == "darwin":
            self.assertTrue(cp_mod._norm_blind(str(self.root)))

    def test_a_name_it_cannot_look_at_does_not_decide(self):
        self.put(unicodedata.normalize("NFC", "à.txt"), "a\n")
        self.put(unicodedata.normalize("NFC", "è.txt"), "e\n")
        with mock.patch.object(cp_mod, "_same_entry",
                               side_effect=[None, True]) as same:
            self.assertTrue(cp_mod._norm_blind(str(self.root)))
        self.assertEqual(same.call_count, 2)

    def test_same_entry_never_follows_a_link(self):
        os.symlink(self.root / "nowhere", self.root / "Link")
        self.assertTrue(cp_mod._same_entry(str(self.root / "Link"),
                                           str(self.root / "Link")))
        self.assertIsNone(cp_mod._same_entry(str(self.root / "missing"),
                                             str(self.root / "Missing")))
        self.put("x.txt", "x\n")
        self.assertFalse(cp_mod._same_entry(str(self.root / "x.txt"),
                                            str(self.root / "y.txt")))


class TestMounts(CpCase):
    """A volume mounted inside the folder: simulated by giving its inodes
    another device number, as a real mount would."""

    def mount(self, rel: str):
        inodes = {os.lstat(Path(base) / n).st_ino
                  for base, dirs, files in os.walk(self.root / rel)
                  for n in dirs + files} | {os.lstat(self.root / rel).st_ino}
        real_stat, real_fstat = os.stat, os.fstat

        def moved(st):
            if st.st_ino not in inodes:
                return st
            fields = list(st)
            fields[2] = st.st_dev + 1  # st_dev
            return os.stat_result(fields)

        a = mock.patch.object(cp_mod.os, "stat", side_effect=lambda *a, **k:
                              moved(real_stat(*a, **k)))
        b = mock.patch.object(cp_mod.os, "fstat", side_effect=lambda fd:
                              moved(real_fstat(fd)))
        a.start()
        b.start()
        self.addCleanup(a.stop)
        self.addCleanup(b.stop)
        return inodes

    def test_a_mounted_volume_is_never_entered_or_restored(self):
        self.put("app.py", "x\n")
        self.put("ci/Logs/app.log", "the person's log\n")
        cp = self.points()
        self.mount("ci")
        got = cp.scan(budget=False)
        self.assertEqual(sorted(got.entries), ["app.py"])
        self.assertIn("ci", got.hidden)

    def test_git_lists_across_the_mount_but_the_state_does_not_take_it(self):
        git(self.root, "init", "-q")
        self.put("app.py", "x\n")
        self.put("ci/Logs/app.log", "the person's log\n")
        git(self.root, "add", "app.py", "ci/Logs/app.log")
        git(self.root, "commit", "-qm", "init")
        cp = self.points()
        self.mount("ci")
        got = cp.scan(budget=False)
        self.assertEqual(sorted(got.entries), ["app.py"])
        self.assertTrue(cp_mod.under(got.hidden, "ci/logs/new.log",
                                     cp.fold))

    def test_a_rename_inside_a_mount_is_left_alone(self):
        self.put("app.py", "x\n")
        self.put("ci/Logs/app.log", "the person's log\n")
        cp = self.points()
        self.mount("ci")

        def edit():
            self.put("app.py", "y\n")
            os.rename(self.root / "ci" / "Logs", self.root / "ci" / "logs2")
            rewrite(self.root / "ci" / "logs2" / "app.log", "edited\n")
        cid, changes = self.turn(cp, "t1", edit)
        self.assertEqual([f["path"] for f in changes["files"]], ["app.py"])
        done = self.restore(cp, cid)
        self.assertEqual(done.files, 1)
        self.assertEqual((self.root / "ci" / "logs2" / "app.log").read_text(),
                         "edited\n")


if __name__ == "__main__":
    unittest.main()
