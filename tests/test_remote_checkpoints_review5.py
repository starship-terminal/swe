"""G19: the fifth review's proofs (PR 2021), kept as tests.

The removal decision never depends on the volume probes: every check
that can let a path be removed compares under case folding and NFC on
every volume, so a probe that answers wrong can only make a restore keep
more. The probes themselves compare directory entries without following
a link and treat anything but a missing alias as inconclusive.
docs/specs/G19-checkpoints.md."""

import os
import sys
import unicodedata
import unittest
from unittest import mock

from swe.remote import checkpoints as cp_mod
from swe.remote.checkpoints import NameRules

from tests.test_remote_checkpoints import CpCase, git

NFC = lambda s: unicodedata.normalize("NFC", s)  # noqa: E731
NFD = lambda s: unicodedata.normalize("NFD", s)  # noqa: E731


def rewrite(path, text):
    tmp = path.with_name("." + path.name + ".t")
    tmp.write_text(text)
    os.replace(tmp, path)


class TestProbesNeverDecideARemoval(CpCase):
    def wrong(self):
        """Both probes answer "tells names apart", whatever is true."""
        a = mock.patch.object(cp_mod, "_case_blind", return_value=False)
        b = mock.patch.object(cp_mod, "_norm_blind", return_value=False)
        a.start()
        b.start()
        self.addCleanup(a.stop)
        self.addCleanup(b.stop)

    def test_an_unseen_nfd_folder_named_in_nfc_is_kept(self):
        """The reviewer's loss on default APFS: a folder stored as NFD
        Café/ is unreadable at the checkpoint (unseen, in NFD); the agent
        makes it readable and rewrites x.txt; git names it in NFC."""
        if not cp_mod._norm_blind(str(self.root)):
            self.skipTest("this volume tells NFC and NFD apart")
        git(self.root, "init", "-q")
        git(self.root, "config", "core.precomposeunicode", "true")
        self.put("app.py", "x\n")
        git(self.root, "add", "app.py")
        git(self.root, "commit", "-qm", "init")
        folder = self.root / NFD("Café")
        folder.mkdir()
        (folder / "x.txt").write_text("the person's file\n")
        os.chmod(folder, 0o000)
        self.addCleanup(os.chmod, folder, 0o755)
        self.wrong()
        cp = self.points()
        self.assertEqual(cp.fold, NameRules(False, False))

        def edit():
            os.chmod(folder, 0o755)
            rewrite(folder / "x.txt", "the person's file, edited\n")
        cid, _changes = self.turn(cp, "t1", edit)
        try:
            done = self.restore(cp, cid)
            kept = [p for p, _why in done.kept]
        except cp_mod.Refused:
            kept = None
        self.assertTrue((folder / "x.txt").exists())
        if kept is not None:
            self.assertEqual([NFC(p) for p in kept], [NFC("Café/x.txt")])

    def test_an_ignored_folder_renamed_by_case_is_kept_with_wrong_probes(self):
        if not cp_mod._case_blind(str(self.root)):
            self.skipTest("case-sensitive volume")
        git(self.root, "init", "-q")
        self.put(".gitignore", "Logs/\n")
        self.put("Logs/app.log", "the person's log\n")
        self.put("app.py", "x\n")
        git(self.root, "add", ".gitignore", "app.py")
        git(self.root, "commit", "-qm", "init")
        self.wrong()
        cp = self.points()

        def edit():
            self.put(".gitignore", "# none\n")
            os.rename(self.root / "Logs", self.root / "logs")
            rewrite(self.root / "logs" / "app.log", "edited\n")
        cid, _ = self.turn(cp, "t1", edit)
        done = self.restore(cp, cid)
        self.assertEqual(done.kept, [("logs/app.log", cp_mod.KEPT_UNSEEN)])
        self.assertTrue((self.root / "logs" / "app.log").exists())

    def test_a_skipped_folder_matches_by_case_and_nfc_whatever_the_probes(self):
        self.put("build/out.bin", "o\n")
        self.put(NFD("Café") + "/x.txt", "x\n")
        opened = []
        real = cp_mod._open_dir

        def spy(root, rel):
            opened.append(rel)
            return real(root, rel)
        with mock.patch.object(cp_mod, "_open_dir", side_effect=spy):
            listing, _why = cp_mod._walk(
                str(self.root), float("inf"), 100, lambda: 0.0,
                fold=NameRules(False, False), skip_names=(),
                skip_paths=["BUILD", NFC("café")], files=False)
        self.assertFalse([r for r in opened if r.casefold() == "build"])
        self.assertFalse([r for r in opened if NFC(r).casefold() == NFC("café")])
        self.assertTrue(cp_mod.under(listing.hidden, "build/new.bin"))

    def test_under_folds_by_default(self):
        self.assertTrue(cp_mod.under([NFD("Café")], NFC("café") + "/x"))
        self.assertTrue(cp_mod.under(["Logs"], "logs/app.log"))


class TestProbes(CpCase):
    def test_a_dangling_accented_link_is_not_read_as_sensitive(self):
        os.symlink("/nonexistent/target", self.root / NFC("café-link"))
        if sys.platform == "darwin":
            self.assertTrue(cp_mod._norm_blind(str(self.root)))
        else:
            self.assertFalse(cp_mod._norm_blind(str(self.root)))

    def test_no_name_to_judge_by_falls_back_to_the_platform(self):
        root = self.root / "123"
        root.mkdir()
        self.assertEqual(cp_mod._norm_blind(str(root)),
                         sys.platform == "darwin")

    def test_a_caseless_root_with_a_dangling_link(self):
        root = self.root / "123"
        root.mkdir()
        os.symlink("/nonexistent", root / "Foo")
        expected = cp_mod._same_entry(str(root / "Foo"), str(root / "fOO"))
        self.assertIsNotNone(expected)
        self.assertEqual(cp_mod._case_blind(str(root)), expected)

    def test_a_caseless_root_with_nothing_to_judge_by(self):
        root = self.root / "123"
        root.mkdir()
        self.assertEqual(cp_mod._case_blind(str(root)),
                         sys.platform == "darwin")

    def test_an_inconclusive_case_name_does_not_decide(self):
        root = self.root / "123"
        root.mkdir()
        (root / "Abc").write_text("a\n")
        (root / "Def").write_text("d\n")
        with mock.patch.object(cp_mod, "_same_entry",
                               side_effect=[None, True]) as same:
            self.assertTrue(cp_mod._case_blind(str(root)))
        self.assertEqual(same.call_count, 2)


class TestTwinWording(unittest.TestCase):
    def test_the_rule_that_matched_names_the_wording(self):
        case_only = NameRules(case=True, norm=False)
        norm_only = NameRules(case=False, norm=True)
        self.assertIsNone(cp_mod._twins(["A.py", "a.py"], norm_only))
        self.assertEqual(cp_mod._twins(["A.py", "a.py"], case_only),
                         ("A.py", "a.py"))
        self.assertIsNone(cp_mod._twins([NFC("é"), NFD("é")], case_only))


if __name__ == "__main__":
    unittest.main()
