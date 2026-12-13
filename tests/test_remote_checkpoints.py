"""G19 checkpoints, the store level (remote/checkpoints.py).

docs/specs/G19-checkpoints.md. A restore rewrites a person's files, so
these tests hold it to two promises: it does exactly what its plan says,
or it does nothing and says why; and it never reads or writes outside
the working folder or inside a ``.git``.

Every working folder is a fresh temp folder outside any git repo (some
tests ``git init`` one), beside a second temp folder that plays
"outside": its files and folders are fingerprinted (bytes, modes,
mtimes) and must never change. The "agent" is the test editing the
folder between ``commit_before`` and ``after_turn``.
"""

import errno
import hashlib
import json
import os
import random
import shutil
import stat
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

from swe.remote import checkpoints as cp_mod
from swe.remote.checkpoints import Checkpoints, Entry, Refused, path_ok

from tests._tempdir import temp_dir

SRC = Path(__file__).resolve().parent.parent / "src"
KEY = "claude:g19-store"
MODES = (0o644, 0o600, 0o755, 0o700, 0o444, 0o640, 0o750)
GIT_ENV = {"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
           "GIT_TERMINAL_PROMPT": "0"}


def git(root: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.email=t@example.invalid", "-c", "user.name=t",
         "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null",
         "-c", "init.defaultBranch=main", "-C", str(root), *args],
        check=True, capture_output=True, env={**os.environ, **GIT_ENV})


def walk(root: Path, *, vcs: bool = False) -> dict:
    """Every file and symlink under ``root`` (never followed): what a
    restore must put back exactly. Folders are left out (a restore
    never removes an empty one); ``.git`` is left out unless ``vcs``."""
    out = {}
    for base, dirs, files in os.walk(root):
        rel_base = os.path.relpath(base, root)
        if not vcs:
            dirs[:] = [d for d in dirs if d != ".git"]
        for name in dirs + files:
            if not vcs and name == ".git":
                continue
            path = os.path.join(base, name)
            rel = os.path.normpath(os.path.join(rel_base, name))
            st = os.lstat(path)
            if stat.S_ISLNK(st.st_mode):
                out[rel] = ("l", os.readlink(path))
            elif stat.S_ISREG(st.st_mode):
                with open(path, "rb") as fh:
                    out[rel] = ("f", st.st_mode & 0o777, fh.read())
    return out


def fingerprint(root: Path) -> dict:
    """Everything under ``root`` and ``root`` itself, folders included,
    with mtimes: a folder something was written into (even a file made
    and removed again) does not match."""
    out = {}
    for base, dirs, files in os.walk(root):
        for name in [""] + dirs + files:
            path = os.path.join(base, name) if name else base
            st = os.lstat(path)
            rel = os.path.relpath(path, root)
            if stat.S_ISLNK(st.st_mode):
                what = os.readlink(path)
            elif stat.S_ISREG(st.st_mode):
                what = Path(path).read_bytes()
            else:
                what = None
            out[rel] = (stat.S_IFMT(st.st_mode), st.st_mode & 0o7777,
                        st.st_mtime_ns, what)
    return out


def leftovers(root: Path) -> list[str]:
    return [p for p in walk(root, vcs=True)
            if os.path.basename(p).startswith(cp_mod.TMP_PREFIX)]


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class CpCase(unittest.TestCase):
    """A working folder (``self.root``), an outside folder with a
    sentinel file and folder, and a throwaway home for the store."""

    def setUp(self) -> None:
        self.home = temp_dir(self)
        self.root = Path(os.path.realpath(temp_dir(self)))
        self.outside = Path(os.path.realpath(temp_dir(self)))
        (self.outside / "sentinel.txt").write_bytes(b"never touch me\n")
        (self.outside / "dir").mkdir()
        (self.outside / "dir" / "other.txt").write_bytes(b"outside\n")
        self.outside_before = fingerprint(self.outside)

    def tearDown(self) -> None:
        # Nothing a test does may reach the outside folder.
        self.assertEqual(fingerprint(self.outside), self.outside_before)

    def points(self, **kw) -> Checkpoints:
        return Checkpoints(KEY, str(self.root), home=self.home, **kw)

    def put(self, rel: str, data: bytes | str, mode: int | None = None):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(data, str):
            data = data.encode("utf-8")
        if path.exists() and not os.access(path, os.W_OK):
            os.chmod(path, 0o644)
        path.write_bytes(data)
        if mode is not None:
            os.chmod(path, mode)

    def turn(self, cp: Checkpoints, turn_id: str, edit=None
             ) -> tuple[str, dict | None]:
        """One turn: its checkpoint id and its changes."""
        info = cp.before_turn()
        self.assertFalse(info.get("skipped"), info)
        self.assertTrue(cp.commit_before(turn_id))
        if edit is not None:
            edit()
        return info["checkpoint_id"], cp.after_turn(turn_id)

    def restore(self, cp: Checkpoints, checkpoint_id: str, **kw):
        return cp.apply(cp.prepare(checkpoint_id, **kw))

    def refused(self, cp: Checkpoints, checkpoint_id: str, **kw) -> Refused:
        """A restore refused before anything was written: the folder
        (and its ``.git``) is exactly as it was."""
        before = fingerprint(self.root)
        with self.assertRaises(Refused) as ctx:
            cp.prepare(checkpoint_id, **kw)
        self.assertEqual(fingerprint(self.root), before)
        self.assertFalse(cp.store.journal_file.exists())
        return ctx.exception


# ---------------------------------------------------------------------
# Random trees, random agent edits


class Agent:
    """Random edits of the kinds an agent makes. Only ever through real
    paths inside the root: a symlink is replaced or removed, never
    written through."""

    KINDS = ("modify", "modify", "append", "add", "add_dir", "delete",
             "rmtree", "chmod", "file_to_link", "link_to_file", "retarget",
             "empty")

    def __init__(self, rng: random.Random, root: Path, outside: Path,
                 tag: str) -> None:
        self.rng, self.root, self.outside, self.tag = rng, root, outside, tag
        self.n = 0

    def name(self, prefix: str) -> str:
        self.n += 1
        return f"{prefix}{self.tag}{self.n}"

    def content(self) -> bytes:
        rng = self.rng
        kind = rng.choice(("text", "text", "binary", "empty"))
        if kind == "empty":
            return b""
        if kind == "binary":
            return bytes(rng.randrange(256) for _ in range(rng.randint(1, 300))) \
                + b"\x00\xff"
        words = ("alpha", "beta", "gamma", "def", "return", "x = 1", "é")
        return "\n".join(" ".join(rng.choice(words)
                                  for _ in range(rng.randint(1, 6)))
                         for _ in range(rng.randint(1, 12))).encode() + b"\n"

    def target(self, here: str) -> str:
        rng = self.rng
        depth = here.count("/")
        return rng.choice((
            "f0",                                       # inside, maybe gone
            "../" * depth + "d0" if depth else "d0",    # a folder inside
            str(self.outside / "sentinel.txt"),         # outside, absolute
            str(self.outside / "dir"),
            "../" * (depth + 1) + "escape.txt",         # outside, relative
            "/etc/hosts",
            "dangling-" + self.tag,
        ))

    def listing(self):
        files, links, dirs = [], [], [""]
        for base, dnames, fnames in os.walk(self.root):
            dnames[:] = [d for d in dnames if d != ".git"]
            rel_base = os.path.relpath(base, self.root)
            for name in dnames + fnames:
                if name == ".git":
                    continue
                rel = os.path.normpath(os.path.join(rel_base, name))
                st = os.lstat(self.root / rel)
                if stat.S_ISLNK(st.st_mode):
                    links.append(rel)
                elif stat.S_ISDIR(st.st_mode):
                    dirs.append(rel)
                elif stat.S_ISREG(st.st_mode):
                    files.append(rel)
        return sorted(files), sorted(links), sorted(dirs)

    def write(self, rel: str, data: bytes, mode: int | None = None) -> None:
        path = self.root / rel
        if path.exists() and not os.access(path, os.W_OK):
            os.chmod(path, 0o644)
        path.write_bytes(data)
        if mode is not None:
            os.chmod(path, mode)

    def build(self) -> None:
        """A first tree: nested folders, text, binary and empty files
        with assorted modes, and symlinks in and out of the root."""
        rng = self.rng
        dirs = [""]
        (self.root / "d0").mkdir()
        dirs.append("d0")
        for _ in range(rng.randint(1, 4)):
            parent = rng.choice(dirs)
            rel = os.path.join(parent, self.name("d")) if parent \
                else self.name("d")
            (self.root / rel).mkdir()
            dirs.append(rel)
        self.write("f0", self.content(), rng.choice(MODES))
        for _ in range(rng.randint(3, 12)):
            parent = rng.choice(dirs)
            name = self.name("f") + rng.choice((".txt", ".bin", ""))
            rel = os.path.join(parent, name) if parent else name
            self.write(rel, self.content(), rng.choice(MODES))
        for _ in range(rng.randint(1, 4)):
            parent = rng.choice(dirs)
            rel = os.path.join(parent, self.name("l")) if parent \
                else self.name("l")
            os.symlink(self.target(rel), self.root / rel)

    def edit(self, count: int) -> list[str]:
        done = []
        for _ in range(count):
            files, links, dirs = self.listing()
            kind = self.rng.choice(self.KINDS)
            if self.apply(kind, files, links, dirs):
                done.append(kind)
        return done

    def apply(self, kind, files, links, dirs) -> bool:
        rng = self.rng
        if kind in ("modify", "append", "delete", "chmod", "file_to_link",
                    "empty") and not files:
            return False
        if kind in ("link_to_file", "retarget") and not links:
            return False
        if kind == "modify":
            self.write(rng.choice(files), self.content())
        elif kind == "empty":
            self.write(rng.choice(files), b"")
        elif kind == "append":
            rel = rng.choice(files)
            self.write(rel, (self.root / rel).read_bytes() + b"more\n")
        elif kind == "add":
            parent = rng.choice(dirs)
            rel = os.path.join(parent, self.name("n")) if parent \
                else self.name("n")
            self.write(rel, self.content(), rng.choice(MODES))
        elif kind == "add_dir":
            parent = rng.choice(dirs)
            sub = os.path.join(parent, self.name("nd")) if parent \
                else self.name("nd")
            (self.root / sub / "deep").mkdir(parents=True)
            self.write(f"{sub}/deep/{self.name('n')}", self.content())
        elif kind == "delete":
            os.unlink(self.root / rng.choice(files))
        elif kind == "rmtree":
            inner = [d for d in dirs if d]
            if not inner:
                return False
            shutil.rmtree(self.root / rng.choice(inner))
        elif kind == "chmod":
            rel = rng.choice(files)
            old = os.lstat(self.root / rel).st_mode & 0o777
            os.chmod(self.root / rel,
                     rng.choice([m for m in MODES if m != old]))
        elif kind == "file_to_link":
            rel = rng.choice(files)
            os.unlink(self.root / rel)
            os.symlink(self.target(rel), self.root / rel)
        elif kind == "link_to_file":
            rel = rng.choice(links)
            os.unlink(self.root / rel)
            self.write(rel, self.content(), rng.choice(MODES))
        elif kind == "retarget":
            rel = rng.choice(links)
            os.unlink(self.root / rel)
            os.symlink(self.target(rel) + "-moved", self.root / rel)
        return True


class TestRandomRoundTrip(CpCase):
    SEEDS = range(30)

    def test_random_trees_restore_exactly_and_undo_exactly(self):
        for seed in self.SEEDS:
            with self.subTest(seed=seed):
                self.one(seed)

    def one(self, seed: int) -> None:
        rng = random.Random(seed)
        home = temp_dir(self)
        root = Path(os.path.realpath(temp_dir(self)))
        agent = Agent(rng, root, self.outside, f"s{seed}x")
        agent.build()
        in_git = seed % 3 == 0
        if in_git:
            git(root, "init", "-q")
            git(root, "add", "-A")
            git(root, "commit", "-q", "-m", "first")
        original = walk(root)
        cp = Checkpoints(f"claude:seed{seed}", str(root), home=home)

        info = cp.before_turn()
        self.assertFalse(info.get("skipped"), info)
        cp.commit_before("t1")
        first = agent.edit(rng.randint(1, 8))
        if in_git and rng.random() < 0.5:
            git(root, "add", "-A")
            git(root, "commit", "-q", "-m", "agent")
        changes = cp.after_turn("t1")
        if walk(root) != original:
            self.assertIsNotNone(changes, first)
            self.assertEqual(changes["cause"], "turn")

        # A second turn, so the restore crosses two turn segments and
        # the time between them.
        info2 = cp.before_turn()
        cp.commit_before("t2")
        agent.edit(rng.randint(0, 6))
        cp.after_turn("t2")

        edited = walk(root)
        git_before = fingerprint(root / ".git") if in_git else None
        if edited == original:
            # The agent changed nothing for good: there is nothing to
            # restore, and the restore says so without writing.
            with self.assertRaises(Refused) as ctx:
                cp.prepare(info["checkpoint_id"])
            self.assertEqual(ctx.exception.code, "nothing")
            self.assertEqual(walk(root), original)
            return
        prep = cp.prepare(info["checkpoint_id"])
        done = cp.apply(prep)
        self.assertEqual(walk(root), original, (seed, first))
        self.assertEqual(leftovers(root), [])
        self.assertFalse(cp.store.journal_file.exists())
        if in_git:
            self.assertEqual(fingerprint(root / ".git"), git_before)
        # A fresh snapshot holds what the checkpoint holds, entry for
        # entry.
        target = cp.store.row_for(info["checkpoint_id"])
        want = {p: e.token()
                for p, e in cp.store.load_entries(target["n"]).items()}
        again = cp.scan(budget=False)
        self.assertEqual({p: e.token() for p, e in again.entries.items()},
                         want)

        # Undo puts back exactly what the restore changed.
        undo = cp.prepare(done.pre_id)
        self.assertEqual(len(undo.ops), done.files)
        cp.apply(undo)
        self.assertEqual(walk(root), edited)
        self.assertEqual(leftovers(root), [])
        # And the second turn's checkpoint still restores from here
        # (when its turn changed anything).
        try:
            cp.apply(cp.prepare(info2["checkpoint_id"]))
        except Refused as exc:
            self.assertEqual(exc.code, "nothing")
        self.assertEqual(leftovers(root), [])


class TestFileClock(CpCase):
    """A restore keeps a file born at or before its checkpoint's time
    (``time.time_ns()``). Linux stamps files from a clock that moves
    once a timer tick and reads up to a tick behind that, so a file
    made a moment after a checkpoint was born before it: an Undo right
    after a restore kept the files the restore had just brought back
    (seed 2 of the round trip above, once, in CI: 8 undo steps for 9
    restored files). A snapshot a restore may go back to now waits
    until that clock has passed its time."""

    LAG_NS = 30_000_000

    def behind(self, cp: Checkpoints) -> None:
        """A file clock that runs 30 ms behind ``time.time_ns()``, as
        Linux's runs up to a tick behind: files are born that much
        earlier than the real disk says."""
        cp.stamp = lambda: cp_mod.stamp_ns() - self.LAG_NS
        cp.birth = lambda root, rel: (
            None if (born := cp_mod.birth_ns(root, rel)) is None
            else born - self.LAG_NS)

    def test_a_snapshot_waits_for_the_file_clock_to_pass_its_time(self):
        self.put("a.txt", "a\n")
        cp = self.points()
        seen: list[int] = []

        def stamp() -> int:
            # Stands still for five looks, then jumps well ahead.
            seen.append(0 if len(seen) < 5 else time.time_ns() + 10**9)
            return seen[-1]
        cp.stamp = stamp
        # A bound no loaded machine reaches in five looks.
        with mock.patch.object(cp_mod, "SETTLE_S", 30.0):
            snap = cp.scan(budget=False)
        self.assertEqual(len(seen), 6)
        self.assertGreater(seen[-1], snap.t)

    def test_an_edit_made_while_a_snapshot_waits_is_in_the_snapshot(self):
        # The wait comes before any file is read. After, an edit made
        # in it would be missing from the before state and count as
        # the turn's: a restore would overwrite it.
        self.put("a.txt", "a\n")
        cp = self.points()
        seen: list[int] = []

        def stamp() -> int:
            if not seen:
                self.put("a.txt", "someone else, meanwhile\n")
            seen.append(0 if len(seen) < 3 else time.time_ns() + 10**9)
            return seen[-1]
        cp.stamp = stamp
        cid, changes = self.turn(cp, "t1", lambda: None)
        self.assertEqual(changes["files"], [])
        held = cp.store.load_entries(cp.store.row_for(cid)["n"])
        self.assertEqual(held["a.txt"].d, sha(b"someone else, meanwhile\n"))
        self.assertEqual(self.refused(cp, cid).code, "nothing")

    def test_the_snapshot_at_a_turns_end_does_not_wait(self):
        # No restore goes back to an after state, so it has no need of
        # the wait, and an edit made right after the turn ended must
        # not sit in a wait and be taken for the turn's.
        self.put("a.txt", "a\n")
        cp = self.points()
        info = cp.before_turn()
        cp.commit_before("t1")
        self.put("a.txt", "b\n")
        looks: list[int] = []
        cp.stamp = lambda: looks.append(1) or 0
        self.assertEqual([f["path"] for f in cp.after_turn("t1")["files"]],
                         ["a.txt"])
        self.assertEqual(looks, [])
        # The restore's own pre snapshot does wait.
        cp.stamp = lambda: looks.append(1) or time.time_ns() + 10**9
        cp.prepare(info["checkpoint_id"])
        self.assertEqual(looks, [1])

    def test_a_file_clock_that_never_passes_is_not_waited_for_forever(self):
        self.put("a.txt", "a\n")
        cp = self.points()
        cp.stamp = lambda: 0
        started = time.monotonic()
        with mock.patch.object(cp_mod, "SETTLE_S", 0.05):
            snap = cp.scan(budget=False)
        self.assertIn("a.txt", snap.entries)
        self.assertGreaterEqual(time.monotonic() - started, 0.05)

    def test_a_restore_and_its_undo_with_the_file_clock_behind(self):
        self.put("keep.txt", "same\n")
        if cp_mod.birth_ns(str(self.root), "keep.txt") is None:
            self.skipTest("this file system keeps no birth time")
        self.put("gone.txt", "bring me back\n")
        self.put("dir/gone.bin", b"\x00\x01")
        self.put("edit.txt", "one\n")
        original = walk(self.root)
        cp = self.points()
        self.behind(cp)

        def agent():
            os.unlink(self.root / "gone.txt")
            shutil.rmtree(self.root / "dir")
            self.put("edit.txt", "two\n")
            self.put("new.txt", "made by the agent\n")
        cid, changes = self.turn(cp, "t1", agent)
        edited = walk(self.root)
        # Made right after the checkpoint: surely the agent's.
        self.assertEqual([f["path"] for f in changes["files"]
                          if f.get("unsure")], [])

        done = self.restore(cp, cid)
        self.assertEqual((done.files, done.kept), (4, []))
        self.assertEqual(walk(self.root), original)

        # The undo removes the two files the restore brought back
        # right after its pre checkpoint.
        undo = cp.prepare(done.pre_id)
        self.assertEqual(undo.kept, [])
        self.assertEqual(len(undo.ops), done.files)
        cp.apply(undo)
        self.assertEqual(walk(self.root), edited)

    def test_a_file_made_right_after_a_snapshot_is_born_after_it(self):
        # The real clock and the real disk, no seam.
        self.put("a.txt", "a\n")
        cp = self.points()
        for i in range(50):
            snap = cp.scan(budget=False)
            name = f"born{i}"
            (self.root / name).write_bytes(b"")
            born = cp_mod.birth_ns(str(self.root), name)
            if born is None:
                self.skipTest("this file system keeps no birth time")
            self.assertGreater(born, snap.t, name)
            os.unlink(self.root / name)

    def test_a_file_born_at_the_checkpoints_own_time_is_kept(self):
        # "Not after the checkpoint" is kept: a file made a moment
        # before one, in a place it did not list, and moved into view
        # by the turn keeps its birth time.
        self.put("a.txt", "a\n")
        cp = self.points()
        cid, changes = self.turn(cp, "t1", lambda: self.put("new.txt", "n\n"))
        at, _hidden = cp.store.load_seen(cp.store.row_for(cid)["n"])
        cp.birth = lambda root, rel: at
        err = self.refused(cp, cid)
        self.assertEqual(err.code, "nothing")
        self.assertIn("Kept new.txt: its dates say it may be older than "
                      "the checkpoint", err.message)
        cp.birth = lambda root, rel: at + 1
        self.assertEqual(self.restore(cp, cid).kept, [])
        self.assertFalse((self.root / "new.txt").exists())

    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0,
                     "root looks through a folder it may not search")
    def test_a_file_the_checkpoint_could_not_look_at_is_kept(self):
        # The folder can be listed and not searched: the scan gets the
        # name and no stat. That is not "absent": the file is unseen,
        # so a restore keeps it whatever its birth time says (here, a
        # time long after the checkpoint).
        self.put("a.txt", "a\n")
        self.put("d/original.txt", "here all along\n")
        os.chmod(self.root / "d", 0o644)
        self.addCleanup(os.chmod, self.root / "d", 0o755)
        cp = self.points()
        cp.birth = lambda root, rel: time.time_ns() + 10**12

        def agent():
            os.chmod(self.root / "d", 0o755)
            self.put("a.txt", "b\n")
        cid, changes = self.turn(cp, "t1", agent)
        by = {f["path"]: f for f in changes["files"]}
        self.assertEqual(sorted(by), ["a.txt", "d/original.txt"])
        self.assertTrue(by["d/original.txt"]["unsure"])
        done = self.restore(cp, cid)
        self.assertEqual(done.kept, [("d/original.txt", cp_mod.KEPT_UNSEEN)])
        self.assertEqual((self.root / "d/original.txt").read_bytes(),
                         b"here all along\n")
        self.assertEqual((self.root / "a.txt").read_bytes(), b"a\n")


# ---------------------------------------------------------------------
# Single cases


class TestRestoreBasics(CpCase):
    def test_deleted_comes_back_new_is_removed_binary_and_modes_round_trip(self):
        blob = bytes(range(256)) * 4
        self.put("keep.txt", "same\n")
        self.put("gone.txt", "bring me back\n", 0o640)
        self.put("nested/deep/gone.bin", blob, 0o755)
        self.put("edit.txt", "one\ntwo\n")
        self.put("tool.sh", "#!/bin/sh\n", 0o755)
        original = walk(self.root)
        cp = self.points()

        def agent():
            os.unlink(self.root / "gone.txt")
            shutil.rmtree(self.root / "nested")
            self.put("new.txt", "made by the agent\n")
            self.put("made/here/new.bin", b"\x00\x01")
            self.put("edit.txt", "one\nTWO\nthree\n")
            os.chmod(self.root / "tool.sh", 0o644)

        cid, changes = self.turn(cp, "t1", agent)
        kinds = {f["path"]: f["kind"] for f in changes["files"]}
        self.assertEqual(kinds, {
            "gone.txt": "delete", "nested/deep/gone.bin": "delete",
            "new.txt": "add", "made/here/new.bin": "add",
            "edit.txt": "modify", "tool.sh": "modify"})
        self.assertEqual((changes["cause"], changes["checkpoint_id"]),
                         ("turn", cid))
        edit = next(f for f in changes["files"] if f["path"] == "edit.txt")
        self.assertEqual((edit["added"], edit["removed"]), (2, 1))
        self.assertIn("+TWO", edit["diff"])
        binary = next(f for f in changes["files"]
                      if f["path"] == "nested/deep/gone.bin")
        self.assertTrue(binary["binary"])

        done = self.restore(cp, cid)
        self.assertEqual(walk(self.root), original)
        self.assertEqual(done.files, 6)
        self.assertEqual(done.changes["cause"], "restore")
        self.assertEqual(leftovers(self.root), [])
        # Folders the agent made stay (a restore removes no folder).
        self.assertTrue((self.root / "made" / "here").is_dir())

    def test_symlinks_are_restored_as_links_never_followed(self):
        sentinel = str(self.outside / "sentinel.txt")
        os.symlink("/etc/hosts", self.root / "hosts")
        os.symlink(sentinel, self.root / "outside-abs")
        os.symlink("../../escape", self.root / "up")
        os.symlink(str(self.outside / "dir"), self.root / "outdir")
        os.symlink("a.txt", self.root / "inner")
        self.put("a.txt", "a\n")
        original = walk(self.root)
        cp = self.points()

        def agent():
            # Each link replaced by a file, retargeted or removed, and a
            # file replaced by a link; the targets are left alone.
            os.unlink(self.root / "hosts")
            self.put("hosts", "127.0.0.1 evil\n")
            os.unlink(self.root / "outside-abs")
            os.symlink("/somewhere/else", self.root / "outside-abs")
            os.unlink(self.root / "up")
            os.unlink(self.root / "outdir")
            os.unlink(self.root / "a.txt")
            os.symlink(sentinel, self.root / "a.txt")

        cid, changes = self.turn(cp, "t1", agent)
        self.assertEqual(len(changes["files"]), 5)
        done = self.restore(cp, cid)
        self.assertEqual(done.files, 5)
        self.assertEqual(walk(self.root), original)
        self.assertEqual(os.readlink(self.root / "hosts"), "/etc/hosts")
        self.assertEqual(os.readlink(self.root / "outdir"),
                         str(self.outside / "dir"))
        self.assertEqual((self.root / "a.txt").read_bytes(), b"a\n")
        self.assertFalse(os.path.islink(self.root / "a.txt"))

    def test_an_agent_folder_swapped_for_an_outside_symlink_is_refused(self):
        for in_git in (False, True):
            with self.subTest(git=in_git):
                root = Path(os.path.realpath(temp_dir(self)))
                (root / "sub").mkdir()
                (root / "sub" / "a.txt").write_bytes(b"a\n")
                (root / "sub" / "b.txt").write_bytes(b"b\n")
                (root / "top.txt").write_bytes(b"top\n")
                if in_git:
                    git(root, "init", "-q")
                    git(root, "add", "-A")
                    git(root, "commit", "-q", "-m", "x")
                cp = Checkpoints(f"claude:swap{in_git}", str(root),
                                 home=temp_dir(self))
                info = cp.before_turn()
                cp.commit_before("t1")
                shutil.rmtree(root / "sub")
                os.symlink(str(self.outside / "dir"), root / "sub")
                (root / "top.txt").write_bytes(b"changed\n")
                cp.after_turn("t1")
                before = fingerprint(root)
                with self.assertRaises(Refused) as ctx:
                    cp.prepare(info["checkpoint_id"])
                self.assertEqual(ctx.exception.code, "changed")
                self.assertIn("sub/a.txt", ctx.exception.message)
                self.assertEqual(fingerprint(root), before)
                self.assertEqual(fingerprint(self.outside),
                                 self.outside_before)

    def test_two_restores_in_a_row_and_an_empty_plan(self):
        self.put("a.txt", "a\n")
        cp = self.points()
        cid, _ = self.turn(cp, "t1", lambda: self.put("a.txt", "b\n"))
        self.restore(cp, cid)
        err = self.refused(cp, cid)
        self.assertEqual((err.code, err.message), (
            "nothing", "Nothing to restore: the files already match that "
                       "checkpoint."))
        self.assertEqual((self.root / "a.txt").read_bytes(), b"a\n")

    def test_files_count_from_the_client_must_match(self):
        self.put("a.txt", "a\n")
        cp = self.points()
        cid, _ = self.turn(cp, "t1", lambda: self.put("a.txt", "b\n"))
        err = self.refused(cp, cid, files=2)
        self.assertEqual(err.code, "stale")
        self.assertIn("changed since you looked", err.message)
        self.assertEqual(self.restore(cp, cid, files=1).files, 1)

    def test_undo_puts_back_what_the_restore_changed(self):
        self.put("a.txt", "a\n")
        self.put("b.txt", "b\n")
        cp = self.points()
        cid, _ = self.turn(cp, "t1", lambda: (
            self.put("a.txt", "agent a\n"), os.unlink(self.root / "b.txt"),
            self.put("c.txt", "agent c\n")))
        after_turn = walk(self.root)
        done = self.restore(cp, cid)
        self.assertNotEqual(walk(self.root), after_turn)
        self.restore(cp, done.pre_id)
        self.assertEqual(walk(self.root), after_turn)


class TestRefusals(CpCase):
    def test_a_file_changed_between_turns_is_refused(self):
        self.put("notes.md", "v1\n")
        self.put("other.txt", "o\n")
        cp = self.points()
        cid, _ = self.turn(cp, "t1", lambda: self.put("notes.md", "agent\n"))
        self.put("notes.md", "the person's edit\n")
        self.turn(cp, "t2", lambda: self.put("other.txt", "agent 2\n"))
        err = self.refused(cp, cid)
        self.assertEqual(err.code, "changed")
        self.assertEqual(err.message, (
            "Nothing was restored: 1 file changed outside the agent's "
            "turns: notes.md."))
        self.assertEqual((self.root / "notes.md").read_bytes(),
                         b"the person's edit\n")

    def test_a_file_changed_after_the_last_turn_is_refused(self):
        self.put("notes.md", "v1\n")
        cp = self.points()
        cid, _ = self.turn(cp, "t1", lambda: self.put("notes.md", "agent\n"))
        self.put("notes.md", "edited after the turn\n")
        err = self.refused(cp, cid)
        self.assertEqual(err.message, (
            "Nothing was restored: 1 file changed outside the agent's "
            "turns: notes.md."))

    def test_a_file_changed_only_outside_turns_is_left_alone(self):
        self.put("a.txt", "a\n")
        self.put("b.txt", "b\n")
        cp = self.points()
        cid, _ = self.turn(cp, "t1", lambda: self.put("a.txt", "agent\n"))
        self.put("b.txt", "the person's\n")
        done = self.restore(cp, cid)
        self.assertEqual(done.files, 1)
        self.assertEqual((self.root / "a.txt").read_bytes(), b"a\n")
        self.assertEqual((self.root / "b.txt").read_bytes(),
                         b"the person's\n")

    def test_a_turn_with_no_checkpoint_blocks_its_files(self):
        self.put("a.txt", "a\n")
        self.put("pad.txt", "p\n")
        cp = self.points()
        cid, _ = self.turn(cp, "t1", lambda: self.put("a.txt", "t1\n"))
        cp.max_files = 1
        skipped = cp.before_turn()
        cp.max_files = cp_mod.MAX_FILES
        self.assertTrue(skipped["skipped"])
        self.put("a.txt", "t2, unchecked\n")
        self.assertIsNone(cp.after_turn("t2"))
        err = self.refused(cp, cid)
        self.assertIn("a.txt", err.message)
        err = self.refused(cp, skipped["checkpoint_id"])
        self.assertEqual(err.message, (
            "Nothing was restored: no checkpoint was taken before that "
            "turn."))

    def test_a_path_that_is_now_a_folder_is_refused_before_writing(self):
        self.put("x", "a file\n")
        self.put("keep.txt", "k\n")
        cp = self.points()

        def agent():
            os.unlink(self.root / "x")
            self.put("x/y", "now a folder\n")
            self.put("keep.txt", "k2\n")

        cid, _ = self.turn(cp, "t1", agent)
        err = self.refused(cp, cid)
        self.assertEqual(err.code, "changed")
        self.assertIn("x", err.message)

    def test_a_file_too_large_to_keep_is_refused(self):
        with mock.patch.object(cp_mod, "MAX_FILE_BYTES", 64):
            self.put("big.bin", b"b" * 100)
            self.put("small.txt", "s\n")
            cp = self.points()
            cid, changes = self.turn(cp, "t1", lambda: (
                self.put("big.bin", b"c" * 120),
                self.put("small.txt", "t\n")))
            big = next(f for f in changes["files"] if f["path"] == "big.bin")
            self.assertTrue(big["big"])
            err = self.refused(cp, cid)
        self.assertEqual(err.code, "too_large")
        self.assertEqual(err.message, (
            "Nothing was restored: 1 file too large to keep a copy of: "
            "big.bin."))

    def test_unknown_pruned_and_skipped_ids(self):
        self.put("a.txt", "a\n")
        cp = self.points(max_states=3)
        c1, _ = self.turn(cp, "t1", lambda: self.put("a.txt", "1\n"))
        c2, _ = self.turn(cp, "t2", lambda: self.put("a.txt", "2\n"))
        self.assertIsNone(cp.store.row_for(c1))
        self.assertEqual(len(cp.store.rows()), 3)
        err = self.refused(cp, c1)
        self.assertEqual((err.code, err.message), (
            "unknown_checkpoint",
            "Nothing was restored: that checkpoint was removed to save "
            "space."))
        err = self.refused(cp, "cp-nosuchthing")
        self.assertEqual(err.message,
                         "Nothing was restored: there is no such checkpoint.")
        # The newest checkpoint is kept and still restores.
        self.restore(cp, c2)
        self.assertEqual((self.root / "a.txt").read_bytes(), b"1\n")
        # Old states' files are gone from disk, and so are objects only
        # they named.
        states = sorted(p.name for p in cp.store.states.iterdir())
        self.assertEqual(len(states), len(cp.store.rows()))


class TestBudget(CpCase):
    def test_too_many_files_is_skipped_with_a_note(self):
        for in_git in (False, True):
            with self.subTest(git=in_git):
                root = Path(os.path.realpath(temp_dir(self)))
                for i in range(5):
                    (root / f"f{i}.txt").write_bytes(b"x")
                if in_git:
                    git(root, "init", "-q")
                cp = Checkpoints(f"claude:many{in_git}", str(root),
                                 home=temp_dir(self), max_files=3)
                info = cp.before_turn()
                self.assertEqual((info["skipped"], info["note"]), (
                    True, "No checkpoint: this folder has more than 3 "
                          "files."))
                self.assertFalse(cp.commit_before("t1"))
                with self.assertRaises(Refused) as ctx:
                    cp.prepare(info["checkpoint_id"])
                self.assertIn("no checkpoint was taken",
                              ctx.exception.message)

    def test_time_budget_skips_and_the_next_scan_reuses_the_work(self):
        old = 1_600_000_000
        for i in range(100):
            self.put(f"d{i % 4}/f{i}.txt", f"file {i}\n")
            os.utime(self.root / f"d{i % 4}/f{i}.txt", (old, old))

        class Clock:
            t = 0.0

            def __call__(self):
                return self.t

        clock = Clock()
        cp = self.points(clock=clock, budget_s=2.0)
        real = cp._entry
        calls = [0]

        def slow(*args):
            calls[0] += 1
            if calls[0] == 40:
                clock.t += 100.0  # the disk got slow
            return real(*args)

        cp._entry = slow
        info = cp.before_turn()
        self.assertEqual((info["skipped"], info["note"]), (
            True, "No checkpoint: reading this folder took longer than "
                  "2 s. The next turn tries again."))
        cached = cp.store.load_cache()
        self.assertGreater(len(cached), 0)
        self.assertLess(len(cached), 100)

        cp2 = self.points(clock=clock, budget_s=2.0)
        with mock.patch.object(cp2, "_read_at", wraps=cp2._read_at) as reads:
            info = cp2.before_turn()
        self.assertFalse(info.get("skipped"), info)
        self.assertEqual(info["files"], 100)
        self.assertEqual(reads.call_count, 100 - len(cached))

    def test_too_many_new_bytes_is_skipped(self):
        for i in range(5):
            self.put(f"f{i}.bin", os.urandom(200))
        cp = self.points(max_new_bytes=300)
        info = cp.before_turn()
        self.assertTrue(info["skipped"])
        self.assertIn("too much new content", info["note"])


class TestNeverOutsideOrVcs(CpCase):
    def test_path_ok(self):
        for bad in ("", "/etc/passwd", "a/../b", "..", "../x", "a/..",
                    "./a", "a//b", "a/", ".git", ".git/config",
                    "sub/.git/HEAD", "x/.hg/store", ".svn/entries",
                    "a\x00b", "a\\b"):
            self.assertFalse(path_ok(bad), bad)
        for good in ("a", "a/b.txt", ".gitignore", "x.git", ".github/ci.yml",
                     "..hidden", "a/.env"):
            self.assertTrue(path_ok(good), good)

    def test_git_internals_are_never_touched(self):
        self.put("tracked.py", "print(1)\n")
        self.put("other.md", "doc\n")
        git(self.root, "init", "-q")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "x")
        original = walk(self.root)
        cp = self.points()

        def agent():
            self.put("tracked.py", "print(2)\n")
            os.unlink(self.root / "other.md")
            self.put("untracked.txt", "new\n")
            git(self.root, "add", "-A")
            git(self.root, "commit", "-q", "-m", "agent commit")

        cid, changes = self.turn(cp, "t1", agent)
        self.assertFalse(any(".git" in f["path"].split("/")
                             for f in changes["files"]))
        entries = cp.store.load_entries(cp.store.row_for(cid)["n"])
        self.assertFalse(any(".git" in p.split("/") for p in entries))
        git_before = fingerprint(self.root / ".git")
        self.restore(cp, cid)
        self.assertEqual(walk(self.root), original)
        self.assertEqual(fingerprint(self.root / ".git"), git_before)

    def test_a_dot_git_file_and_dot_hg_folder_outside_git_are_left_alone(self):
        # A ``.git`` file that is no repo: git fails and the walk runs.
        self.put(".git", "gitdir: /nonexistent/elsewhere\n")
        self.put(".hg/store", "hg\n")
        self.put("sub/.svn", "svn file\n")
        self.put("a.txt", "a\n")
        cp = self.points()

        def agent():
            self.put(".git", "gitdir: /changed\n")
            self.put(".hg/store", "hg changed\n")
            self.put("sub/.svn", "svn changed\n")
            self.put("a.txt", "b\n")

        cid, changes = self.turn(cp, "t1", agent)
        self.assertEqual([f["path"] for f in changes["files"]], ["a.txt"])
        self.restore(cp, cid)
        self.assertEqual((self.root / "a.txt").read_bytes(), b"a\n")
        self.assertEqual((self.root / ".git").read_bytes(),
                         b"gitdir: /changed\n")
        self.assertEqual((self.root / ".hg/store").read_bytes(),
                         b"hg changed\n")
        self.assertEqual((self.root / "sub/.svn").read_bytes(),
                         b"svn changed\n")

    def test_a_file_swapped_for_a_symlink_mid_read_is_not_read(self):
        secret = self.outside / "sentinel.txt"
        self.put("swap.txt", "plain\n")
        cp = self.points()
        target = str(self.root / "swap.txt")
        real_stat = os.stat
        swapped = []

        def look(path, *a, **kw):
            st = real_stat(path, *a, **kw)
            if os.fspath(path) == "swap.txt" and not swapped:
                # Between the look and the open, the file becomes a link
                # to a file outside.
                swapped.append(True)
                os.unlink(target)
                os.symlink(str(secret), target)
            return st

        with mock.patch.object(cp_mod.os, "stat", look):
            snap = cp.scan(budget=False)
        self.assertTrue(swapped)
        got = snap.entries.get("swap.txt")
        self.assertFalse(got is not None and got.k == "f"
                         and got.d == sha(secret.read_bytes()), got)
        self.assertFalse(cp.store.has_object(sha(secret.read_bytes())))

    def test_a_symlink_planted_at_the_staging_name_is_not_written_through(self):
        victim = self.outside / "victim.txt"
        self.put("a.txt", "a\n")
        cp = self.points()
        cid, _ = self.turn(cp, "t1", lambda: self.put("a.txt", "b\n"))
        prep = cp.prepare(cid)
        with mock.patch.object(cp_mod.secrets, "token_hex",
                               lambda n=4: "feedf00d"[:2 * n]):
            os.symlink(str(victim), self.root / f"{cp_mod.TMP_PREFIX}feedf00d-0")
            with self.assertRaises(Refused):
                cp.apply(prep)
        self.assertFalse(victim.exists())
        self.assertEqual((self.root / "a.txt").read_bytes(), b"b\n")

    def test_recover_ignores_a_journal_path_that_leaves_the_root(self):
        victim = self.outside / "victim.txt"
        victim.write_bytes(b"outside\n")
        self.outside_before = fingerprint(self.outside)
        self.put("a.txt", "a\n")
        cp = self.points()
        self.turn(cp, "t1", lambda: self.put("a.txt", "b\n"))
        st = os.lstat(victim)
        to = Entry("f", st.st_mode & 0o777, sha(victim.read_bytes()),
                   st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_ino, 0)
        rel = f"../{self.outside.name}/victim.txt"
        cp.store._write(cp.store.journal_file, json.dumps({
            "target": "cp-x", "pre": "cp-y",
            "ops": [{"path": rel, "from": None, "to": to.pack(),
                     "tmp": ""},
                    {"path": "/" + str(victim).lstrip("/"), "from": None,
                     "to": to.pack(), "tmp": ""}],
            "dirs": [rel]}).encode())
        self.points().recover()
        self.assertEqual(victim.read_bytes(), b"outside\n")


# ---------------------------------------------------------------------
# All or nothing


CRASH = r"""
import os, sys
from pathlib import Path
from swe.remote.checkpoints import Checkpoints
key, root, home, target, after = sys.argv[1:6]
command_id = sys.argv[6] if len(sys.argv) > 6 else ""
cp = Checkpoints(key, root, home=Path(home))
prep = cp.prepare(target)
print(len(prep.ops), flush=True)
if after == "commit":  # die once the result is saved, before anything else
    real = cp.store.save_state
    def save(snap, kind, **kw):
        row = real(snap, kind, **kw)
        if kind == "restored":
            os._exit(1)
        return row
    cp.store.save_state = save
else:
    seen = [0]
    def hook(path):
        if seen[0] >= int(after):
            os._exit(1)
        seen[0] += 1
    cp._before_apply = hook
cp.apply(prep, command_id=command_id)
os._exit(3)
"""


def crash_restore(case: unittest.TestCase, home: Path, root: Path,
                  key: str, checkpoint_id: str, after: int | str,
                  command_id: str = "") -> int:
    """Run a restore in a process that dies (``os._exit``) once
    ``after`` ops are applied (``"commit"``: once its result is saved);
    the number of ops planned."""
    proc = subprocess.run(
        [sys.executable, "-c", CRASH, key, str(root), str(home),
         checkpoint_id, str(after), command_id],
        capture_output=True, text=True, timeout=60,
        env={**os.environ, "PYTHONPATH": str(SRC), "HOME": str(home)})
    case.assertEqual(proc.returncode, 1, proc.stderr)
    return int(proc.stdout.split()[0])


class AllOrNothing(CpCase):
    def scene(self) -> tuple[Checkpoints, str, dict]:
        """A turn with every kind of op, and the folder after it."""
        self.put("a.txt", "a\n")
        self.put("b.txt", "b\n", 0o600)
        self.put("gone/e.txt", "e\n")
        self.put("tool.sh", "#!/bin/sh\n", 0o755)
        cp = self.points()

        def agent():
            self.put("a.txt", "agent a\n")
            os.unlink(self.root / "b.txt")
            shutil.rmtree(self.root / "gone")
            self.put("c.txt", "agent c\n")
            self.put("new/d.txt", "agent d\n")
            os.chmod(self.root / "tool.sh", 0o644)

        cid, _ = self.turn(cp, "t1", agent)
        return cp, cid, walk(self.root)


class TestCrashAndRollback(AllOrNothing):
    def test_crash_mid_apply_is_rolled_back_by_recover(self):
        for after in (0, 1, 3, 5):
            with self.subTest(after=after):
                self.root = Path(os.path.realpath(temp_dir(self)))
                self.home = temp_dir(self)
                cp, cid, pre = self.scene()
                planned = crash_restore(self, self.home, self.root, KEY,
                                        cid, after)
                self.assertEqual(planned, 6)
                self.assertTrue(cp.store.journal_file.exists())
                self.assertTrue(leftovers(self.root))
                if after:
                    self.assertNotEqual(walk(self.root), pre)
                again = self.points()
                note = again.recover()
                self.assertEqual(note, (
                    "A restore did not finish. The files were put back as they "
                    "were before it."))
                self.assertEqual(walk(self.root), pre)
                self.assertEqual(leftovers(self.root), [])
                self.assertFalse((self.root / "gone").exists())
                self.assertFalse(again.store.journal_file.exists())
                self.assertIsNone(again.recover())
                # The checkpoint still restores afterwards.
                again.apply(again.prepare(cid))
                self.assertEqual(sorted(walk(self.root)),
                                 ["a.txt", "b.txt", "gone/e.txt", "tool.sh"])

    def test_recover_leaves_a_file_changed_since_the_crash_and_names_it(self):
        cp, cid, pre = self.scene()
        crash_restore(self, self.home, self.root, KEY, cid, 6 - 1)
        # Ops run removals first (c.txt, new/d.txt), then a.txt, b.txt,
        # gone/e.txt, tool.sh; a.txt was put back before the crash, and
        # someone writes it before the next keeper starts.
        self.assertEqual((self.root / "a.txt").read_bytes(), b"a\n")
        self.put("a.txt", "written after the crash\n")
        note = self.points().recover()
        self.assertIn("1 file had changed since and were left as they "
                      "are: a.txt.", note)
        self.assertEqual((self.root / "a.txt").read_bytes(),
                         b"written after the crash\n")
        expect = dict(pre)
        expect["a.txt"] = walk(self.root)["a.txt"]
        self.assertEqual(walk(self.root), expect)

    def test_prepare_recovers_a_journal_left_behind_first(self):
        cp, cid, pre = self.scene()
        crash_restore(self, self.home, self.root, KEY, cid, 2)
        again = self.points()
        again.apply(again.prepare(cid))
        self.assertEqual(sorted(walk(self.root)),
                         ["a.txt", "b.txt", "gone/e.txt", "tool.sh"])
        self.assertEqual(leftovers(self.root), [])

    def test_an_unreadable_journal_is_dropped_with_a_note(self):
        cp, cid, pre = self.scene()
        cp.store.journal_file.write_bytes(b"{not json")
        note = self.points().recover()
        self.assertIn("could not be read", note)
        self.assertFalse(cp.store.journal_file.exists())
        self.assertEqual(walk(self.root), pre)

    def test_an_error_mid_apply_rolls_back_in_process(self):
        cp, cid, pre = self.scene()
        prep = cp.prepare(cid)
        seen = []

        def hook(path):
            seen.append(path)
            if len(seen) == 4:
                raise OSError(errno.ENOSPC, "No space left on device")

        cp._before_apply = hook
        with self.assertRaises(Refused) as ctx:
            cp.apply(prep)
        self.assertEqual((ctx.exception.code, ctx.exception.message), (
            "failed", "Nothing was restored: No space left on device."))
        self.assertEqual(walk(self.root), pre)
        self.assertEqual(leftovers(self.root), [])
        self.assertFalse((self.root / "gone").exists())
        self.assertFalse(cp.store.journal_file.exists())
        # Nothing was recorded as restored: the same restore runs now.
        cp._before_apply = None
        cp.apply(cp.prepare(cid))
        self.assertEqual(sorted(walk(self.root)),
                         ["a.txt", "b.txt", "gone/e.txt", "tool.sh"])

    def test_a_file_changed_while_the_restore_runs_stops_it(self):
        cp, cid, pre = self.scene()
        prep = cp.prepare(cid)

        def hook(path):
            if path == "b.txt":
                # A background process writes the file the restore is
                # about to bring back.
                self.put("b.txt", "background\n")

        cp._before_apply = hook
        with self.assertRaises(Refused) as ctx:
            cp.apply(prep)
        self.assertEqual((ctx.exception.code, ctx.exception.message), (
            "changed",
            "Nothing was restored: b.txt changed while the restore ran."))
        expect = dict(pre)
        expect["b.txt"] = ("f", 0o644, b"background\n")
        self.assertEqual(walk(self.root), expect)
        self.assertEqual(leftovers(self.root), [])

    def test_a_file_that_does_not_come_out_right_fails_the_restore(self):
        cp, cid, pre = self.scene()
        prep = cp.prepare(cid)

        def hook(path):
            if path == "b.txt":
                # a.txt was put back a moment ago; something writes it.
                self.put("a.txt", "background\n")

        cp._before_apply = hook
        with self.assertRaises(Refused) as ctx:
            cp.apply(prep)
        self.assertEqual(ctx.exception.code, "failed")
        self.assertIn("a.txt did not come out as the checkpoint has it",
                      ctx.exception.message)
        self.assertEqual(leftovers(self.root), [])
        self.assertFalse(cp.store.journal_file.exists())
        rest = {p: v for p, v in walk(self.root).items() if p != "a.txt"}
        self.assertEqual(rest, {p: v for p, v in pre.items()
                                if p != "a.txt"})

    def test_rollback_leaves_a_path_written_during_the_restore(self):
        cp, cid, pre = self.scene()
        prep = cp.prepare(cid)

        def hook(path):
            if path == "b.txt":
                self.put("a.txt", "background\n")

        cp._before_apply = hook
        with self.assertRaises(Refused) as ctx:
            cp.apply(prep)
        self.assertEqual((self.root / "a.txt").read_bytes(), b"background\n")
        self.assertIn("Left as someone else changed it during the restore: a.txt", ctx.exception.message)


class TestScanReads(CpCase):
    def test_a_scan_records_nothing_through_a_symlinked_folder(self):
        (self.root / "sub").mkdir()
        (self.root / "sub" / "a").write_bytes(b"a\n")
        git(self.root, "init", "-q")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "x")
        elsewhere = Path(os.path.realpath(temp_dir(self)))
        os.symlink("/private/outside-target", elsewhere / "a")
        shutil.rmtree(self.root / "sub")
        os.symlink(str(elsewhere), self.root / "sub")
        snap = self.points().scan(budget=False)
        self.assertNotIn("sub/a", snap.entries)


class TestReviewFixes(AllOrNothing):
    """One test per finding of the first review of G19's PR."""

    def test_no_diff_leaves_the_machine_for_a_secret(self):
        # A file whose name says it holds secrets: no diff, only counts.
        self.put("settings.env", "NAME=app\n")
        self.put("config.py", "NAME = 'app'\n")
        self.put("notes.md", "one\n")
        cp = self.points()
        _cid, changes = self.turn(cp, "t1", lambda: (
            self.put("settings.env",
                     "NAME=app\nOPENAI_API_KEY=sk-test-aaaaaaaaaaaaaaaaaaaaaaaa\n"),
            # A file with a secret in it, whatever its name: no diff.
            self.put("config.py",
                     "NAME = 'app'\nAPI_KEY = 'sk-test-aaaaaaaaaaaaaaaaaaaaaaaa'\n"),
            self.put("notes.md", "one\ntwo\n")))
        by = {f["path"]: f for f in changes["files"]}
        for path in ("settings.env", "config.py"):
            self.assertNotIn("diff", by[path], path)
            self.assertEqual(by[path]["no_diff"], "secret", path)
            self.assertEqual(by[path]["added"], 1, path)
        self.assertIn("+two", by["notes.md"]["diff"])
        self.assertNotIn("sk-test-aaaa", json.dumps(changes))

    def test_a_short_write_is_finished_not_left_truncated(self):
        real = os.write
        calls = []

        def short(fd, data):
            calls.append(len(data))
            return real(fd, bytes(data[:max(1, len(data) // 3)]))

        target = Path(temp_dir(self)) / "record.json"
        body = b"x" * 10_000
        with mock.patch.object(cp_mod.os, "write", short):
            cp_mod.Store._write(target, body)
        self.assertEqual(target.read_bytes(), body)
        self.assertGreater(len(calls), 1)

    def test_a_rename_whose_fsync_fails_is_still_rolled_back(self):
        cp, cid, pre = self.scene()
        prep = cp.prepare(cid)
        count = [0]

        def put(op):
            # The rename goes through; the fsync after it fails.
            pfd, name = cp_mod._open_parent(cp.root, op.path)
            try:
                if op.to is None:
                    os.unlink(name, dir_fd=pfd)
                else:
                    os.replace(op.tmp, name, src_dir_fd=pfd, dst_dir_fd=pfd)
            finally:
                os.close(pfd)
            count[0] += 1
            if count[0] == 3:
                raise OSError(errno.EIO, "Input/output error")

        cp._put = put
        with self.assertRaises(Refused) as ctx:
            cp.apply(prep)
        self.assertIn("Input/output error", ctx.exception.message)
        self.assertEqual(walk(self.root), pre)
        self.assertEqual(leftovers(self.root), [])

    def test_a_result_the_store_cannot_save_rolls_the_files_back(self):
        cp, cid, pre = self.scene()
        prep = cp.prepare(cid)
        real = cp.store.save_state

        def save(snap, kind, **kw):
            if kind == cp_mod.RESTORED:
                raise OSError(errno.ENOSPC, "No space left on device")
            return real(snap, kind, **kw)

        cp.store.save_state = save
        with self.assertRaises(Refused) as ctx:
            cp.apply(prep)
        self.assertEqual(ctx.exception.message,
                         "Nothing was restored: No space left on device.")
        self.assertEqual(walk(self.root), pre)
        self.assertFalse(cp.store.journal_file.exists())

    def test_a_rollback_that_cannot_write_keeps_its_journal(self):
        cp, cid, pre = self.scene()
        prep = cp.prepare(cid)
        seen = []

        def hook(path):
            seen.append(path)
            if len(seen) == 4:
                raise OSError(errno.ENOSPC, "No space left on device")

        cp._before_apply = hook
        real_write = cp._write_entry
        cp._write_entry = mock.Mock(side_effect=OSError(errno.EACCES,
                                                        "Permission denied"))
        with self.assertRaises(Refused):
            cp.apply(prep)
        # The record stays, so the rollback can be tried again.
        self.assertTrue(cp.store.journal_file.exists())
        err = self.refused_keeping_journal(cp, cid)
        self.assertEqual(err.code, "stuck")
        # Once the disk lets it, the next try puts everything back.
        cp._write_entry = real_write
        cp._before_apply = None
        note = cp.recover()
        self.assertIn("put back as they were", note)
        self.assertFalse(cp.store.journal_file.exists())
        self.assertEqual(walk(self.root), pre)

    def refused_keeping_journal(self, cp, cid):
        with self.assertRaises(Refused) as ctx:
            cp.prepare(cid)
        return ctx.exception

    def test_the_sweep_never_removes_a_live_keepers_store(self):
        from swe.remote.keeper import discovery
        cp = self.points()
        self.turn(cp, "t1", lambda: self.put("a.txt", "x\n"))
        other = "claude:another-live-session"
        other_cp = Checkpoints(other, str(self.root), home=self.home)
        self.turn(other_cp, "t1", lambda: self.put("a.txt", "y\n"))
        keeper_dir = discovery.keeper_dir_for(other, self.home)
        os.makedirs(keeper_dir, exist_ok=True)
        fd = discovery.take_lock(keeper_dir)
        discovery.write_json(keeper_dir / "keeper.json", {"pid": os.getpid()})
        # Its lock file untouched for long: only the live pid keeps it.
        os.utime(keeper_dir / "keeper.lock", (1, 1))
        import fcntl
        try:
            # The sweep never takes another keeper's lock: one starting
            # at that moment must not find it taken.
            with mock.patch.object(fcntl, "flock",
                                   side_effect=AssertionError("locked")):
                removed = cp_mod.sweep(self.home, KEY, 0, max_total=0)
        finally:
            os.close(fd)
        self.assertNotIn(cp_mod._slug(other), removed)
        self.assertTrue(other_cp.store.dir.exists())
        # With its keeper gone (a dead pid, a lock untouched for long),
        # the same sweep may remove it.
        dead = subprocess.run([sys.executable, "-c", "import os; print(os.getpid())"],
                              capture_output=True, text=True, check=True)
        discovery.write_json(keeper_dir / "keeper.json",
                             {"pid": int(dead.stdout)})
        os.utime(keeper_dir / "keeper.lock", (1, 1))
        removed = cp_mod.sweep(self.home, KEY, 0, max_total=0)
        self.assertIn(cp_mod._slug(other), removed)

    def test_a_keeper_starting_before_its_keeper_json_is_spared(self):
        from swe.remote.keeper import discovery
        other = "claude:starting-session"
        other_cp = Checkpoints(other, str(self.root), home=self.home)
        self.put("a.txt", "a\n")
        self.turn(other_cp, "t1", lambda: self.put("a.txt", "y\n"))
        keeper_dir = discovery.keeper_dir_for(other, self.home)
        os.makedirs(keeper_dir, exist_ok=True)
        fd = discovery.take_lock(keeper_dir)  # no keeper.json yet
        os.close(fd)
        removed = cp_mod.sweep(self.home, KEY, 0, max_total=0)
        self.assertNotIn(cp_mod._slug(other), removed)

    def test_the_diff_budget_stops_reading_once_spent(self):
        class Clock:
            t = 0.0

            def __call__(self):
                return self.t

        clock = Clock()
        for i in range(6):
            self.put(f"f{i}.txt", f"{i}\n")
        cp = self.points(clock=clock)
        reads = []
        real = cp.store.get_object

        def get(digest):
            reads.append(digest)
            clock.t += 10.0  # every read spends the whole budget
            return real(digest)

        cp.store.get_object = get
        _cid, changes = self.turn(cp, "t1", lambda: [
            self.put(f"f{i}.txt", f"{i} changed\n") for i in range(6)])
        self.assertEqual(len(changes["files"]), 6)
        self.assertLessEqual(len(reads), 2)
        self.assertNotIn("added", changes["files"][-1])


class TestFinalReview(AllOrNothing):
    """The final review of PR 2021: its proofs, kept as tests, and a test
    for each guard no other test caught."""

    def full_at_commit(self, cp):
        real = cp.store.save_state

        def full(snap, kind, **kw):
            if kind == cp_mod.RESTORED:
                raise OSError(errno.ENOSPC, "No space left on device")
            return real(snap, kind, **kw)

        return mock.patch.object(cp.store, "save_state", side_effect=full)

    def test_a_full_disk_at_commit_rolls_back_and_says_so(self):
        self.put("a.txt", "a\n")
        cp = self.points()
        cid, _ = self.turn(cp, "t1", lambda: self.put("a.txt", "agent\n"))
        prep = cp.prepare(cid)
        with self.full_at_commit(cp):
            with self.assertRaises(Refused) as ctx:
                cp.apply(prep)
        self.assertEqual(ctx.exception.message,
                         "Nothing was restored: No space left on device.")
        self.assertEqual((self.root / "a.txt").read_bytes(), b"agent\n")
        self.assertFalse(cp.store.journal_file.exists())

    def test_after_commit_failure_nothing_is_flipped_back_later(self):
        self.put("a.txt", "a\n")
        self.put("b.txt", "b\n")
        cp = self.points()
        cid, _ = self.turn(cp, "t1", lambda: (self.put("a.txt", "agent\n"),
                                              self.put("b.txt", "agent b\n")))
        prep = cp.prepare(cid)
        with self.full_at_commit(cp):
            with self.assertRaises(Refused):
                cp.apply(prep)
        # Told "Nothing was restored", and true: the turn's files stand.
        self.assertEqual((self.root / "a.txt").read_bytes(), b"agent\n")
        self.turn(cp, "t2", lambda: self.put("b.txt", "t2 b\n"))
        self.assertIsNone(cp.recover())
        self.assertEqual((self.root / "a.txt").read_bytes(), b"agent\n")
        self.assertEqual((self.root / "b.txt").read_bytes(), b"t2 b\n")

    def test_a_stuck_rollback_is_not_undone_after_a_later_turn(self):
        self.put("a.txt", "a\n")
        self.put("b.txt", "b\n")
        cp = self.points()
        cid, _ = self.turn(cp, "t1", lambda: (self.put("a.txt", "agent\n"),
                                              self.put("b.txt", "agent b\n")))
        prep = cp.prepare(cid)
        with self.full_at_commit(cp), mock.patch.object(
                cp, "_write_entry",
                side_effect=OSError(errno.EACCES, "Permission denied")):
            with self.assertRaises(Refused):
                cp.apply(prep)
        self.assertTrue(cp.store.journal_file.exists())
        self.assertEqual((self.root / "a.txt").read_bytes(), b"a\n")
        # A turn runs before the rollback could be retried: it changes b.
        info = cp.before_turn()
        # (the keeper retries the rollback before a turn; here it is
        # still stuck, so the turn runs on the restored files)
        cp.commit_before("t2")
        self.put("b.txt", "t2 b\n")
        cp.after_turn("t2")
        note = cp.recover()
        # No mix of the two: the files stay as they are, and are named.
        self.assertEqual((self.root / "a.txt").read_bytes(), b"a\n")
        self.assertEqual((self.root / "b.txt").read_bytes(), b"t2 b\n")
        self.assertIn("was not undone", note)
        self.assertIn("a.txt", note)
        self.assertFalse(cp.store.journal_file.exists())
        self.assertEqual(leftovers(self.root), [])
        self.assertFalse(info.get("skipped"))

    def test_unignoring_a_file_does_not_make_restore_delete_it(self):
        git(self.root, "init", "-q")
        self.put(".gitignore", ".env\n")
        self.put(".env", "API_KEY=sk-test\n")
        self.put("app.py", "print(1)\n")
        git(self.root, "add", ".gitignore", "app.py")
        git(self.root, "commit", "-qm", "init")
        cp = self.points()
        cid, changes = self.turn(cp, "t1",
                                 lambda: self.put(".gitignore", "# none\n"))
        by = {f["path"]: f for f in changes["files"]}
        self.assertEqual({p: f["kind"] for p, f in by.items()},
                         {".gitignore": "modify", ".env": "add"})
        self.assertTrue(by[".env"]["unsure"])
        self.assertNotIn("unsure", by[".gitignore"])
        done = self.restore(cp, cid)
        self.assertEqual((self.root / ".env").read_bytes(),
                         b"API_KEY=sk-test\n")
        self.assertEqual(done.kept, [(".env", cp_mod.KEPT_UNSEEN)])
        self.assertEqual((self.root / ".gitignore").read_bytes(), b".env\n")

    def test_renaming_a_skipped_folder_then_restore_keeps_the_files(self):
        self.put("build/out.bin", b"\x00artifact")
        self.put("keep.txt", "k\n")
        cp = self.points()
        cid, changes = self.turn(cp, "t1", lambda: os.rename(
            self.root / "build", self.root / "build2"))
        self.assertEqual([(f["path"], f.get("unsure")) for f in
                          changes["files"]], [("build2/out.bin", True)])
        err = self.refused(cp, cid)
        self.assertEqual(err.code, "nothing")
        # build/ was skipped, so build2/out.bin was never seen; its dates
        # (kept by the rename) are older than the checkpoint.
        self.assertIn("Kept build2/out.bin: its dates say it may be older "
                      "than the checkpoint", err.message)
        self.assertNotIn("already match", err.message)
        self.assertEqual((self.root / "build2/out.bin").read_bytes(),
                         b"\x00artifact")

    def test_a_file_that_cannot_be_dated_is_kept(self):
        self.put("a.txt", "a\n")
        cp = self.points()
        cid, changes = self.turn(cp, "t1", lambda: self.put("new.txt", "n\n"))
        self.assertNotIn("unsure", changes["files"][0])
        cp.birth = lambda root, rel: None
        err = self.refused(cp, cid)
        self.assertIn("Kept new.txt: could not tell when it was made",
                      err.message)
        self.assertTrue((self.root / "new.txt").exists())

    def test_a_hidden_file_is_kept_even_when_it_looks_new(self):
        # .env was saved again (a new birth time) after the checkpoint,
        # while git still hid it; then the agent unignored it. The
        # checkpoint's hidden list alone says it was there before.
        git(self.root, "init", "-q")
        self.put(".gitignore", ".env\n")
        self.put(".env", "API_KEY=sk-test\n")
        git(self.root, "add", ".gitignore")
        git(self.root, "commit", "-qm", "init")
        cp = self.points()
        cid, _changes = self.turn(cp, "t1",
                                  lambda: self.put(".gitignore", "#\n"))
        cp.birth = lambda root, rel: time.time_ns() + 10**12
        done = self.restore(cp, cid)
        self.assertEqual((self.root / ".env").read_bytes(),
                         b"API_KEY=sk-test\n")
        self.assertEqual(done.kept, [(".env", cp_mod.KEPT_UNSEEN)])

    def test_a_checkpoint_with_no_hidden_list_keeps_new_files(self):
        # A state whose listing hid too much to record (or an older one)
        # cannot say what was out of sight: a new file is kept.
        self.put("a.txt", "a\n")
        cp = self.points()
        cid, _changes = self.turn(cp, "t1", lambda: (
            self.put("new.txt", "n\n"), self.put("a.txt", "b\n")))
        real = cp.store.load_seen
        with mock.patch.object(cp.store, "load_seen",
                               side_effect=lambda n: (real(n)[0], None)):
            done = self.restore(cp, cid)
        self.assertTrue((self.root / "new.txt").exists())
        self.assertEqual((self.root / "a.txt").read_bytes(), b"a\n")
        self.assertEqual(done.kept, [("new.txt", cp_mod.KEPT_UNSEEN)])

    def test_a_file_made_by_the_agent_is_removed(self):
        self.put("a.txt", "a\n")
        cp = self.points()
        cid, changes = self.turn(cp, "t1", lambda: (
            self.put("new.txt", "n\n"), self.put("a.txt", "b\n")))
        done = self.restore(cp, cid)
        self.assertFalse((self.root / "new.txt").exists())
        self.assertEqual((done.files, done.kept), (2, []))

    # -- guards no other test caught -------------------------------------

    def test_prepare_looks_at_each_file_itself(self):
        # The scan's cache can miss a change; prepare's own look cannot.
        self.put("a.txt", "a\n")
        cp = self.points()
        cid, _ = self.turn(cp, "t1", lambda: self.put("a.txt", "agent\n"))
        stale = cp_mod.Snapshot(dict(cp._last_entries()), 0, [])
        self.put("a.txt", "hand\n")
        with mock.patch.object(cp, "scan", return_value=stale):
            err = self.refused(cp, cid)
        self.assertEqual(err.code, "changed")
        self.assertEqual((self.root / "a.txt").read_bytes(), b"hand\n")

    def test_a_missing_object_is_refused(self):
        self.put("a.txt", "a\n")
        cp = self.points()
        cid, _ = self.turn(cp, "t1", lambda: self.put("a.txt", "agent\n"))
        os.unlink(cp.store.object_path(sha(b"a\n")))
        err = self.refused(cp, cid)
        self.assertEqual((err.code, err.message), (
            "unreadable", "Nothing was restored: part of that checkpoint is "
                          "missing."))

    def test_collect_waits_for_a_journal(self):
        self.put("a.txt", "a\n")
        cp = self.points()
        self.turn(cp, "t1", lambda: self.put("a.txt", "b\n"))
        stray = sha(b"stray\n")
        cp.store.put_object(stray, b"stray\n")
        cp.store.journal_file.write_text("{}")
        self.assertEqual(cp.store.collect(), 0)
        self.assertTrue(cp.store.has_object(stray))
        os.unlink(cp.store.journal_file)
        self.assertEqual(cp.store.collect(), 1)
        self.assertFalse(cp.store.has_object(stray))

    def test_the_sweep_keeps_a_store_that_owes_a_rollback(self):
        other = "claude:owes-a-rollback"
        ocp = Checkpoints(other, str(self.root), home=self.home)
        self.turn(ocp, "t1", lambda: self.put("a.txt", "y\n"))
        ocp.store.journal_file.write_text("{}")
        removed = cp_mod.sweep(self.home, KEY, 0, max_total=0)
        self.assertNotIn(cp_mod._slug(other), removed)
        self.assertTrue(ocp.store.journal_file.exists())

    def test_a_file_hashed_in_the_moment_it_was_written_is_hashed_again(self):
        self.put("a.txt", "a\n")
        cp = self.points()
        cp.scan(budget=False)
        cache = cp.store.load_cache()
        entry = cache["a.txt"]
        # Written in the same instant it was hashed: the cache cannot be
        # trusted for it, whatever its stat says.
        self.assertLessEqual(entry.v - entry.mtime, cp_mod.RACY_NS)
        # A stored object, so only the racy check stands between the
        # cache and a wrong hash.
        cp.store.put_object(sha(b"wrong\n"), b"wrong\n")
        cache["a.txt"] = Entry(entry.k, entry.mode, sha(b"wrong\n"),
                               entry.size, entry.mtime, entry.ctime,
                               entry.ino, entry.v)
        cp.store.save_cache(cache)
        cp._cache = None
        again = cp.scan(budget=False)
        self.assertEqual(again.entries["a.txt"].d, sha(b"a\n"))

    def test_a_turn_segment_needs_the_same_turn(self):
        self.put("a.txt", "a\n")
        cp = self.points()
        snap = cp.scan(budget=False)
        store = cp.store
        store.save_state(snap, cp_mod.BEFORE, checkpoint_id="c1", turn="t1",
                         ts=1.0, prev_entries=None)
        self.put("a.txt", "b\n")
        snap2 = cp.scan(budget=False)
        row = store.save_state(snap2, cp_mod.AFTER, checkpoint_id="",
                               turn="t2", ts=2.0, prev_entries=snap.entries)
        self.assertEqual(row["seg"], cp_mod.OUTSIDE)
        row = store.save_state(snap2, cp_mod.AFTER, checkpoint_id="",
                               turn="", ts=3.0, prev_entries=snap2.entries)
        self.assertEqual(row["seg"], cp_mod.OUTSIDE)

    def test_walk_skips_names_that_are_not_utf8(self):
        if sys.platform == "darwin":
            self.skipTest("APFS refuses file names that are not UTF-8")
        self.put("ok.txt", "ok\n")
        self.put("d/fine.txt", "f\n")
        os.close(os.open(os.fsencode(str(self.root)) + b"/d/bad\xff.txt",
                         os.O_CREAT | os.O_WRONLY, 0o644))
        listing, _why = cp_mod._walk(str(self.root), float("inf"), 100,
                                     lambda: 0.0)
        self.assertEqual(listing.paths, ["d/fine.txt", "ok.txt"])
        # Its folder was not seen in full: a restore keeps what is there.
        self.assertEqual(listing.hidden, ["d"])
        # At the root, the walk cannot say what it left out.
        os.close(os.open(os.fsencode(str(self.root)) + b"/bad\xff.txt",
                         os.O_CREAT | os.O_WRONLY, 0o644))
        listing, _why = cp_mod._walk(str(self.root), float("inf"), 100,
                                     lambda: 0.0)
        self.assertIsNone(listing.hidden)

    def test_skipped_folders_match_without_case_on_a_case_blind_volume(self):
        self.put("Node_Modules/x.js", "x\n")
        # SKIP_DIRS holds "Pods": folded on both sides, "pods" matches too.
        self.put("pods/y.m", "y\n")
        self.put("a.txt", "a\n")
        listing, _why = cp_mod._walk(str(self.root), float("inf"), 100,
                                     lambda: 0.0, fold=True)
        self.assertEqual(listing.paths, ["a.txt"])
        self.assertEqual(sorted(listing.hidden), ["Node_Modules", "pods"])
        # What counts unseen matches by case and NFC on every volume (an
        # extra match only keeps files), so a case-sensitive walk skips it
        # too.
        listing, _why = cp_mod._walk(str(self.root), float("inf"), 100,
                                     lambda: 0.0, fold=False)
        self.assertNotIn("Node_Modules/x.js", listing.paths)
        self.assertIn("Node_Modules", listing.hidden)
        self.assertFalse(path_ok(".GIT/config"))



class TestSecondReview(AllOrNothing):
    """Greptile's review of the final-review fixes (PR 2021)."""

    def test_ignoring_a_file_is_no_change_and_does_not_block_restore(self):
        git(self.root, "init", "-q")
        self.put(".gitignore", "*.log\n")
        self.put("notes.txt", "mine\n")
        git(self.root, "add", ".gitignore")
        git(self.root, "commit", "-qm", "init")
        cp = self.points()
        cid, changes = self.turn(cp, "t1", lambda: self.put(
            ".gitignore", "*.log\nnotes.txt\n"))
        # The file is still there: ignoring it changed nothing about it.
        self.assertEqual([(f["path"], f["kind"]) for f in changes["files"]],
                         [(".gitignore", "modify")])
        done = self.restore(cp, cid)
        self.assertEqual(done.files, 1)
        self.assertEqual((self.root / ".gitignore").read_bytes(), b"*.log\n")
        self.assertEqual((self.root / "notes.txt").read_bytes(), b"mine\n")

    def test_an_ignored_file_deleted_later_is_still_seen_as_deleted(self):
        git(self.root, "init", "-q")
        self.put("notes.txt", "mine\n")
        cp = self.points()
        cid, _ = self.turn(cp, "t1", lambda: self.put(".gitignore",
                                                      "notes.txt\n"))
        _cid2, changes = self.turn(cp, "t2", lambda: os.unlink(
            self.root / "notes.txt"))
        self.assertEqual([(f["path"], f["kind"]) for f in changes["files"]],
                         [("notes.txt", "delete")])

    def _fifo_reader_returns(self, read) -> bool:
        import threading
        fifo = self.root / "pipe"
        os.mkfifo(fifo)
        got = []
        worker = threading.Thread(target=lambda: got.append(read()),
                                  daemon=True)
        worker.start()
        worker.join(3)
        if worker.is_alive():  # free the blocked open, then fail
            os.close(os.open(fifo, os.O_WRONLY | os.O_NONBLOCK))
            worker.join(3)
            return False
        return True

    def test_a_file_swapped_for_a_fifo_never_blocks_a_read(self):
        root = os.open(self.root, os.O_RDONLY)
        try:
            self.assertTrue(self._fifo_reader_returns(
                lambda: Checkpoints._read_at(root, "pipe")))
        finally:
            os.close(root)

    def test_a_probe_racing_a_fifo_swap_never_blocks(self):
        # The stat saw a regular file; by the open it is a FIFO.
        self.put("plain", "x\n")
        regular = os.stat(self.root / "plain")
        real_stat = os.stat

        def racing(path, *a, **kw):
            return regular if path == "pipe" else real_stat(path, *a, **kw)

        got = []

        def read():
            with mock.patch.object(cp_mod.os, "stat", side_effect=racing):
                got.append(cp_mod.probe(str(self.root), "pipe"))

        self.assertTrue(self._fifo_reader_returns(read))
        self.assertEqual(got, ["other"])

    def test_the_journal_s_folder_is_synced_before_any_file_changes(self):
        self.put("a.txt", "a\n")
        cp = self.points()
        cid, _ = self.turn(cp, "t1", lambda: self.put("a.txt", "b\n"))
        prep = cp.prepare(cid)
        order = []
        real_sync, real_put = cp_mod._fsync_dir, cp._put
        with mock.patch.object(cp_mod, "_fsync_dir", side_effect=lambda p: (
                order.append(("sync", str(p))), real_sync(p))), \
                mock.patch.object(cp, "_put", side_effect=lambda op: (
                    order.append(("put", op.path)), real_put(op))):
            cp.apply(prep)
        first_put = order.index(("put", "a.txt"))
        self.assertTrue(any(kind == "sync" and Path(p) == cp.store.dir
                            for kind, p in order[:first_put]))



class TestThirdReview(AllOrNothing):
    """Greptile's review of the second-review fixes (PR 2021)."""

    def test_a_folder_sync_failing_after_the_result_is_saved_keeps_it(self):
        self.put("a.txt", "a\n")
        cp = self.points()
        cid, _ = self.turn(cp, "t1", lambda: self.put("a.txt", "b\n"))
        prep = cp.prepare(cid)
        wrote = []
        real_put = cp._put

        def put(op):
            wrote.append(op.path)
            real_put(op)

        def sync(path):
            if wrote:  # after the files changed: the result's save
                raise OSError(errno.EIO, "Input/output error")

        with mock.patch.object(cp, "_put", side_effect=put), \
                mock.patch.object(cp_mod, "_fsync_dir", side_effect=sync):
            done = cp.apply(prep)
        self.assertEqual((self.root / "a.txt").read_bytes(), b"a\n")
        cp.store._index = None
        self.assertEqual(cp.store.rows()[-1]["kind"], cp_mod.RESTORED)
        # The history matches the files: the undo is not refused.
        self.restore(cp, done.pre_id)
        self.assertEqual((self.root / "a.txt").read_bytes(), b"b\n")

    def test_a_journal_that_cannot_be_made_durable_restores_nothing(self):
        self.put("a.txt", "a\n")
        cp = self.points()
        cid, _ = self.turn(cp, "t1", lambda: self.put("a.txt", "b\n"))
        prep = cp.prepare(cid)
        with mock.patch.object(cp_mod, "_fsync_dir", side_effect=OSError(
                errno.EIO, "Input/output error")):
            with self.assertRaises(Refused) as caught:
                cp.apply(prep)
        self.assertIn("Nothing was restored", caught.exception.message)
        self.assertEqual((self.root / "a.txt").read_bytes(), b"b\n")
        self.assertFalse(cp.store.journal_file.exists())

    def test_tracked_files_count_toward_the_file_cap(self):
        git(self.root, "init", "-q")
        for i in range(4):
            self.put(f"old{i}.txt", "o\n")
        cp = self.points(max_files=6)
        self.assertNotIsInstance(cp.scan(budget=False), cp_mod.Skipped)

        def ignore_and_add():
            self.put(".gitignore", "old*.txt\n")
            for i in range(4):
                self.put(f"new{i}.txt", "n\n")

        cid, _ = self.turn(cp, "t1", ignore_and_add)
        got = cp.scan(budget=False)
        self.assertIsInstance(got, cp_mod.Skipped)
        self.assertEqual(got.reason, "files")



class TestFourthReview(AllOrNothing):
    """Greptile's review of the third-review fixes (PR 2021)."""

    def test_renaming_a_folder_does_not_count_its_old_names(self):
        for i in range(4):
            self.put(f"lib/f{i}.txt", f"{i}\n")
        cp = self.points(max_files=6)
        cid, changes = self.turn(cp, "t1", lambda: os.rename(
            self.root / "lib", self.root / "src"))
        self.assertIsNotNone(changes)
        self.assertEqual(sorted(f["kind"] for f in changes["files"]),
                         ["add"] * 4 + ["delete"] * 4)
        got = cp.scan(budget=False)
        self.assertNotIsInstance(got, cp_mod.Skipped)
        self.assertEqual(len(got.entries), 4)

    def test_a_session_in_the_home_folder_leaves_swe_s_own_data_out(self):
        # The working folder is the home whose ~/.swe/data holds the store.
        self.put("notes.txt", "n\n")
        cp = Checkpoints(KEY, str(self.root), home=self.root)
        cid, changes = self.turn(cp, "t1", lambda: self.put("notes.txt",
                                                            "m\n"))
        self.assertTrue(any(cp.store.dir.rglob("*")))
        self.assertEqual([f["path"] for f in changes["files"]],
                         ["notes.txt"])
        got = cp.scan(budget=False)
        self.assertEqual(sorted(got.entries), ["notes.txt"])
        done = self.restore(cp, cid)
        self.assertEqual(done.files, 1)
        self.assertEqual((self.root / "notes.txt").read_bytes(), b"n\n")

    def test_a_store_from_before_the_fix_drops_swe_s_own_data(self):
        # An older keeper put ~/.swe/data in its states; the next scan
        # must not carry those paths forward.
        self.put("notes.txt", "n\n")
        cp = Checkpoints(KEY, str(self.root), home=self.root)
        own, cp._own = cp._own, None
        self.turn(cp, "t1", lambda: self.put("notes.txt", "m\n"))
        self.assertTrue(any(p.startswith(own + "/")
                            for p in cp._last_entries()))
        cp._own = own
        got = cp.scan(budget=False)
        self.assertEqual(sorted(got.entries), ["notes.txt"])

    def test_the_files_count_names_kept_files_too(self):
        git(self.root, "init", "-q")
        self.put(".gitignore", ".env\n")
        self.put(".env", "API_KEY=sk-test\n")
        self.put("a.txt", "a\n")
        git(self.root, "add", ".gitignore", "a.txt")
        git(self.root, "commit", "-qm", "init")
        cp = self.points()
        cid, _ = self.turn(cp, "t1", lambda: (
            self.put(".gitignore", "#\n"), self.put("a.txt", "b\n")))
        # The page named three files: two to put back, .env kept.
        self.assertEqual(self.refused(cp, cid, files=2).code, "stale")
        done = self.restore(cp, cid, files=3)
        self.assertEqual(done.kept, [(".env", cp_mod.KEPT_UNSEEN)])



class TestFifthReview(AllOrNothing):
    """Greptile's review of the fourth-review fixes (PR 2021)."""

    def _synced(self):
        """Patch os.fsync in the module to record each synced inode."""
        inodes = []
        real = os.fsync

        def sync(fd):
            inodes.append(os.fstat(fd).st_ino)
            return real(fd)

        return inodes, mock.patch.object(cp_mod.os, "fsync", side_effect=sync)

    def test_a_turn_that_changed_nothing_says_so(self):
        self.put("a.txt", "a\n")
        cp = self.points()
        _cid, changes = self.turn(cp, "t1", lambda: (
            self.put("a.txt", "b\n"), self.put("a.txt", "a\n")))
        self.assertEqual(changes["files"], [])
        self.assertEqual(changes["cause"], cp_mod.TURN)

    def test_a_folder_a_restore_makes_is_synced_in_its_parent(self):
        self.put("sub/x.txt", "x\n")
        cp = self.points()
        cid, _ = self.turn(cp, "t1", lambda: shutil.rmtree(self.root / "sub"))
        inodes, patch = self._synced()
        with patch:
            self.restore(cp, cid)
        self.assertEqual((self.root / "sub/x.txt").read_bytes(), b"x\n")
        self.assertIn(os.stat(self.root).st_ino, inodes)

    def test_a_rollback_removal_is_synced(self):
        self.put("b/x.txt", "x\n")
        self.put("c.txt", "c\n")
        cp = self.points()
        cid, _ = self.turn(cp, "t1", lambda: (
            os.unlink(self.root / "b/x.txt"), self.put("c.txt", "agent\n")))
        prep = cp.prepare(cid)
        inodes, patch = self._synced()
        failed = []

        def hook(path):
            if path == "c.txt":
                failed.append(len(inodes))
                raise OSError(errno.EIO, "Input/output error")

        cp._before_apply = hook
        with patch:
            with self.assertRaises(Refused):
                cp.apply(prep)
        self.assertFalse((self.root / "b/x.txt").exists())
        self.assertIn(os.stat(self.root / "b").st_ino, inodes[failed[0]:])


if __name__ == "__main__":
    unittest.main()
