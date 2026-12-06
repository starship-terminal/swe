"""G19: the second review's proofs (PR 2021), kept as tests, and a test
for each guard no other test caught. docs/specs/G19-checkpoints.md.

The rule they hold the store to: a restore removes a path only when the
target checkpoint positively saw it absent (its folder listed in full,
the path not in it); anything it did not see is kept, and said so."""

import errno
import os
import shutil
import subprocess
import time
import unittest
from unittest import mock

from swe.remote import checkpoints as cp_mod
from swe.remote.checkpoints import Checkpoints, Refused

from tests._tempdir import temp_dir
from tests.test_remote_checkpoints import (KEY, CpCase, crash_restore, git,
                                           leftovers, walk)


class Kill(BaseException):
    """Stands for SIGKILL: nothing after it runs."""


class TestEveryStepFails(CpCase):
    """A failure at any step of apply leaves the folder exactly as before,
    no journal, no temp files, a true 'Nothing was restored' message, and
    no later flip."""

    def setup_turn(self):
        self.put("a.txt", "a\n")
        self.put("b.txt", "b\n")
        cp = self.points()
        cid, _ = self.turn(cp, "t1", lambda: (
            self.put("a.txt", "agent a\n"), self.put("b.txt", "agent b\n"),
            self.put("new/c.txt", "agent c\n")))
        return cp, cid

    def check_nothing(self, cp, cid, patcher):
        before = walk(self.root)
        prep = cp.prepare(cid)
        with patcher(cp):
            with self.assertRaises(Refused) as ctx:
                cp.apply(prep)
        self.assertTrue(ctx.exception.message.startswith(
            "Nothing was restored"), ctx.exception.message)
        self.assertEqual(walk(self.root), before)
        self.assertFalse(cp.store.journal_file.exists())
        self.assertEqual(leftovers(self.root), [])
        # Nothing flips later.
        self.turn(cp, "t2", lambda: self.put("b.txt", "t2 b\n"))
        self.assertIsNone(cp.recover())
        return ctx.exception.message

    def test_journal_write_fails(self):
        cp, cid = self.setup_turn()
        real = cp.store._write

        def boom(path, data, **kw):
            if path == cp.store.journal_file:
                raise OSError(errno.ENOSPC, "No space left on device")
            return real(path, data, **kw)
        self.check_nothing(cp, cid, lambda c: mock.patch.object(
            c.store, "_write", side_effect=boom))

    def test_stage_fails_on_second_file(self):
        cp, cid = self.setup_turn()
        real = cp._stage
        calls = []

        def boom(op, made):
            calls.append(op.path)
            if len(calls) == 2:
                raise OSError(errno.ENOSPC, "No space left on device")
            return real(op, made)
        self.check_nothing(cp, cid, lambda c: mock.patch.object(
            c, "_stage", side_effect=boom))

    def test_put_fails_on_second_file(self):
        cp, cid = self.setup_turn()
        real = cp._put
        calls = []

        def boom(op):
            calls.append(op.path)
            real(op)
            if len(calls) == 2:  # the rename went through, its fsync failed
                raise OSError(errno.EIO, "Input/output error")
        self.check_nothing(cp, cid, lambda c: mock.patch.object(
            c, "_put", side_effect=boom))

    def test_commit_fails(self):
        cp, cid = self.setup_turn()
        real = cp.store.save_state

        def boom(snap, kind, **kw):
            if kind == cp_mod.RESTORED:
                raise OSError(errno.ENOSPC, "No space left on device")
            return real(snap, kind, **kw)
        self.check_nothing(cp, cid, lambda c: mock.patch.object(
            c.store, "save_state", side_effect=boom))

    def test_a_commit_whose_index_save_fails_leaves_no_row(self):
        # The state file is written and the row joins the index in memory,
        # then saving the index fails: the index is read again, so the
        # store never counts a result that is not on disk.
        cp, cid = self.setup_turn()
        real = cp.store.save_index

        def boom():
            states = cp.store.index()["states"]
            if states and states[-1]["kind"] == cp_mod.RESTORED:
                raise OSError(errno.ENOSPC, "No space left on device")
            return real()
        self.check_nothing(cp, cid, lambda c: mock.patch.object(
            c.store, "save_index", side_effect=boom))
        self.assertNotIn(cp_mod.RESTORED,
                         [r["kind"] for r in cp.store.rows()])


class TestKills(CpCase):
    def setup_turn(self):
        self.put("a.txt", "a\n")
        self.put("b.txt", "b\n")
        cp = self.points()
        cid, _ = self.turn(cp, "t1", lambda: (
            self.put("a.txt", "agent a\n"), self.put("b.txt", "agent b\n")))
        return cp, cid

    def test_kill_between_two_renames_then_keeper_start(self):
        cp, cid = self.setup_turn()
        before = walk(self.root)
        prep = cp.prepare(cid)
        saved = {}
        n = []

        def hook(path):
            n.append(path)
            if len(n) == 2:
                saved["j"] = cp.store.journal_file.read_bytes()
                raise Kill()
        cp._before_apply = hook
        with mock.patch.object(cp, "_rollback", return_value=([], [])):
            with self.assertRaises(Kill):
                cp.apply(prep)
        cp.store.journal_file.write_bytes(saved["j"])  # the kill kept it
        fresh = Checkpoints(KEY, str(self.root), home=self.home)
        note = fresh.recover()
        self.assertEqual(walk(self.root), before)
        self.assertIn("put back as they were before it", note)

    def test_kill_after_the_commit_before_the_journal_goes(self):
        """The restore finished (its result state is saved); the keeper
        dies before it deletes the journal and logs anything. The next
        keeper finishes it and says so, truly."""
        cp, cid = self.setup_turn()
        prep = cp.prepare(cid)
        real = cp.store.save_state
        saved = {}

        def keep(snap, kind, **kw):
            row = real(snap, kind, **kw)
            if kind == cp_mod.RESTORED:
                saved["j"] = cp.store.journal_file.read_bytes()
            return row
        with mock.patch.object(cp.store, "save_state", side_effect=keep):
            done = cp.apply(prep)
        restored = walk(self.root)
        cp.store.journal_file.write_bytes(saved["j"])  # the kill kept it
        fresh = Checkpoints(KEY, str(self.root), home=self.home)
        note = fresh.recover()
        self.assertEqual(walk(self.root), restored)
        self.assertNotIn("worked on since", note or "")
        self.assertIn("A restore finished", note)
        # The journal stays until the keeper has logged the events.
        self.assertTrue(fresh.store.journal_file.exists())
        # What the keeper logs for it, Undo included.
        self.assertEqual((fresh.finished["target"], fresh.finished["pre"],
                          fresh.finished["files"]), (cid, done.pre_id, 2))
        self.assertEqual(sorted(f["path"] for f in
                                fresh.finished["changes"]["files"]),
                         ["a.txt", "b.txt"])
        fresh.close_restore()
        self.assertFalse(fresh.store.journal_file.exists())
        self.assertIsNone(fresh.recover())

    def test_a_keeper_s_apply_keeps_the_journal_until_it_is_closed(self):
        cp, cid = self.setup_turn()
        cp.apply(cp.prepare(cid), close=False)
        self.assertTrue(cp.store.journal_file.exists())
        self.assertEqual(leftovers(self.root), [])
        fresh = Checkpoints(KEY, str(self.root), home=self.home)
        self.assertIn("A restore finished", fresh.recover())
        # A store-level prepare (no keeper to log) closes it itself,
        # and is not refused as stuck.
        again = Checkpoints(KEY, str(self.root), home=self.home)
        with self.assertRaises(Refused) as ctx:
            again.prepare(cid)
        self.assertEqual(ctx.exception.code, "nothing")
        self.assertFalse(again.store.journal_file.exists())

    def test_a_process_killed_after_the_commit(self):
        cp, cid = self.setup_turn()
        crash_restore(self, self.home, self.root, KEY, cid, "commit")
        restored = walk(self.root)
        self.assertEqual((self.root / "a.txt").read_bytes(), b"a\n")
        fresh = Checkpoints(KEY, str(self.root), home=self.home)
        self.assertIn("A restore finished", fresh.recover())
        self.assertEqual(walk(self.root), restored)
        self.assertIsNotNone(fresh.finished)


class TestStuckRollback(CpCase):
    def test_a_path_the_rollback_cannot_write_is_not_called_as_it_was(self):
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
        msg = ctx.exception.message
        # a.txt holds what the restore wrote ("a\n"): calling it "left as
        # it was" would be untrue.
        self.assertEqual((self.root / "a.txt").read_bytes(), b"a\n")
        self.assertNotIn("Left as they were: a.txt", msg)
        self.assertEqual(msg, (
            "The restore failed part way: Input/output error. a.txt has the "
            "checkpoint's version; the rest is as it was. The rollback could "
            "not write it back; it is tried again before the next turn or "
            "restore."))
        self.assertNotIn("someone else", msg)


class TestRemovals(CpCase):
    def test_a_file_unpacked_with_old_dates_is_not_said_to_have_existed(self):
        """The agent copies a file in with cp -p (or untars one): macOS
        moves its birth time back to its old mtime."""
        self.put("keep.txt", "k\n")
        src = self.outside / "dir" / "other.txt"
        cp = self.points()

        def edit():
            subprocess.run(["cp", "-p", str(src), str(self.root / "vend.txt")],
                           check=True)
            os.utime(self.root / "vend.txt", (946684800, 946684800))
        cid, _changes = self.turn(cp, "t1", edit)
        try:
            done = self.restore(cp, cid)
            note = cp_mod._kept_note(done.kept)
        except Refused as exc:
            note = exc.message
        self.assertNotIn("existed before", note)
        self.assertNotIn("already match", note)

    def test_untracked_nested_repo_file_rewritten_in_place(self):
        """An untracked nested clone is not listed by git. The agent
        vendors it (removes its .git) and edits a file the way sed -i
        does (new inode). The checkpoint never saw lib/: the restore
        keeps the file."""
        git(self.root, "init", "-q")
        self.put("app.py", "x = 1\n")
        git(self.root, "add", "app.py")
        git(self.root, "commit", "-qm", "init")
        (self.root / "lib").mkdir()
        git(self.root / "lib", "init", "-q")
        self.put("lib/conf.txt", "the person's original\n")
        time.sleep(0.01)
        cp = self.points()

        def edit():
            shutil.rmtree(self.root / "lib" / ".git")
            tmp = self.root / "lib" / ".conf.tmp"
            tmp.write_text("the person's original, edited\n")
            os.replace(tmp, self.root / "lib" / "conf.txt")
        cid, changes = self.turn(cp, "t1", edit)
        self.assertEqual([(f["path"], f["kind"], f.get("unsure"))
                          for f in changes["files"]],
                         [("lib/conf.txt", "add", True)])
        err = self.refused(cp, cid)
        self.assertIn("Kept lib/conf.txt: the checkpoint did not look there",
                      err.message)
        self.assertTrue((self.root / "lib" / "conf.txt").exists())

    def test_a_submodule_s_files_are_not_seen(self):
        git(self.root, "init", "-q")
        self.put("app.py", "x = 1\n")
        sub = temp_dir(self)
        git(sub, "init", "-q")
        (sub / "s.txt").write_text("s\n")
        git(sub, "add", "s.txt")
        git(sub, "-c", "user.email=t@example.com", "-c", "user.name=t",
            "commit", "-qm", "s")
        subprocess.run(["git", "-c", "protocol.file.allow=always",
                        "submodule", "add", "-q", str(sub), "vendor"],
                       cwd=self.root, check=True, capture_output=True)
        cp = self.points()
        got = cp.scan(budget=False)
        self.assertIn("vendor", got.hidden)
        self.assertFalse(any(p.startswith("vendor/") for p in got.entries))

    def test_a_name_that_is_not_utf8_hides_its_folder(self):
        self.assertEqual(cp_mod._unseen_area(b"lib/"), "lib")
        self.assertEqual(cp_mod._unseen_area(b"a/.git/x"), "a/.git")
        self.assertEqual(cp_mod._unseen_area(b"d/bad\xff.txt"), "d")
        self.assertIsNone(cp_mod._unseen_area(b"bad\xff.txt"))

    def test_a_file_the_checkpoint_could_not_read_is_kept(self):
        self.put("locked.txt", "the person's\n")
        os.chmod(self.root / "locked.txt", 0o000)
        self.addCleanup(lambda: os.path.exists(self.root / "locked.txt")
                        and os.chmod(self.root / "locked.txt", 0o644))
        self.put("a.txt", "a\n")
        cp = self.points()

        def edit():
            os.unlink(self.root / "locked.txt")
            self.put("locked.txt", "a readable copy\n")
            self.put("a.txt", "b\n")
        cid, changes = self.turn(cp, "t1", edit)
        self.assertIn(("locked.txt", "add", True),
                      [(f["path"], f["kind"], f.get("unsure"))
                       for f in changes["files"]])
        done = self.restore(cp, cid)
        self.assertEqual(done.kept, [("locked.txt", cp_mod.KEPT_UNSEEN)])
        self.assertTrue((self.root / "locked.txt").exists())

    def test_no_birth_time_keeps_and_says_so(self):
        self.put("keep.txt", "k\n")
        cp = self.points()
        cp.birth = lambda root, rel: None
        cid, _ = self.turn(cp, "t1", lambda: (
            self.put("new.txt", "n\n"), self.put("keep.txt", "agent\n")))
        done = self.restore(cp, cid)
        self.assertTrue((self.root / "new.txt").exists())
        self.assertIn("new.txt: could not tell when it was made",
                      cp_mod._kept_note(done.kept))


class TestSecrets(CpCase):
    def test_envrc_aws_secret_diff_leaves_the_machine(self):
        self.put(".envrc", "export REGION=eu\n")
        cp = self.points()
        _cid, changes = self.turn(cp, "t1", lambda: self.put(
            ".envrc", "export REGION=eu\n"
            "export AWS_SECRET_ACCESS_KEY=sk-test\n"
            "export DATABASE_URL=postgres://app:hunter2pass@db/prod\n"))
        item = changes["files"][0]
        self.assertNotIn("diff", item)
        self.assertEqual(item["no_diff"], "secret")

    def test_an_envrc_keeps_its_diff_home_whatever_it_holds(self):
        self.put(".envrc", "export REGION=eu\n")
        cp = self.points()
        _cid, changes = self.turn(cp, "t1", lambda: self.put(
            ".envrc", "export REGION=us\n"))
        self.assertEqual(changes["files"][0].get("no_diff"), "secret")

    def test_a_secret_line_in_any_file_keeps_its_diff_home(self):
        self.put("deploy.sh", "set -e\n")
        cp = self.points()
        _cid, changes = self.turn(cp, "t1", lambda: self.put(
            "deploy.sh", "set -e\nDATABASE_URL=postgres://app:pw@db/prod\n"))
        self.assertEqual(changes["files"][0].get("no_diff"), "secret")

    def test_a_secret_name_alone_keeps_its_diff_home(self):
        # Nothing in it the redaction or the secret lines would catch.
        self.put("credentials.json", '{"region": "eu"}\n')
        cp = self.points()
        _cid, changes = self.turn(cp, "t1", lambda: self.put(
            "credentials.json", '{"region": "us"}\n'))
        item = changes["files"][0]
        self.assertEqual(item.get("no_diff"), "secret")
        self.assertNotIn("diff", item)
        self.assertEqual((item["added"], item["removed"]), (1, 1))


class TestShortWrites(CpCase):
    def test_a_write_that_writes_nothing_is_a_full_disk(self):
        fd = os.open(self.root / "f", os.O_WRONLY | os.O_CREAT, 0o600)
        try:
            with mock.patch.object(cp_mod.os, "write", return_value=0):
                with self.assertRaises(OSError) as ctx:
                    cp_mod._write_all(fd, b"data")
        finally:
            os.close(fd)
        self.assertEqual(ctx.exception.errno, errno.ENOSPC)


class TestSweep(CpCase):
    def test_a_running_keepers_store_is_never_swept(self):
        from swe.remote.keeper import discovery
        other = "claude:other-running"
        o = Checkpoints(other, str(self.root), home=self.home)
        self.put("a.txt", "a\n")
        self.turn(o, "t1", lambda: self.put("a.txt", "b\n"))
        kdir = discovery.keeper_dir_for(other, self.home)
        kdir.mkdir(parents=True, exist_ok=True)
        fd = discovery.take_lock(kdir)
        self.assertIsNotNone(fd)
        try:
            removed = cp_mod.sweep(self.home, KEY, time.time() + 10**9)
        finally:
            os.close(fd)
        self.assertEqual(removed, [])
        self.assertTrue(o.store.dir.exists())


if __name__ == "__main__":
    unittest.main()
