"""Checkpoints of a session's working folder, and restoring one (G19).

The design, its rules and the reasons for them are in
``docs/specs/G19-checkpoints.md``. In short:

- A **state** is a snapshot of the working folder (the **root**): per
  path, a file's content (stored once, by SHA-256, in an object store),
  its permission bits and stat, or a symlink's target text. The keeper
  takes one right before it hands a turn to the agent (``before``) and
  one when the turn ends (``after``); a restore takes one before it
  writes anything (``pre``, the recovery checkpoint) and one after
  (``restored``).
- Two states in a row make a **segment**: ``turn`` (a turn's before and
  after), ``restore`` (a restore's doing) or ``outside`` (anything else:
  between turns, a turn the keeper did not see end).
- A restore to checkpoint C puts back C's entry for every path changed
  in a turn or restore segment after C, and refuses when any of those
  paths changed outside one, or does not match what the store last saw.
  It is all or nothing: a failure part way rolls back, and a crash part
  way is rolled back by the next keeper of the session from the journal.

Every read and write of the folder opens the path one folder at a time
from the root with ``O_NOFOLLOW`` and works through that folder's
descriptor, so nothing is read or written outside the root, and nothing
under a ``.git`` (or ``.hg``, ``.svn``) part is ever touched.

This module is stdlib only and prints nothing. The keeper
(``keeper/process.py``) owns one :class:`Checkpoints` per session and
turns its answers into events.
"""

from __future__ import annotations

import collections
import difflib
import errno
import hashlib
import json
import logging
import re
import os
import secrets
import shutil
import stat
import subprocess
import sys
import time
import unicodedata
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable

from swe.paths import data_dir_for, remote_dir_for
# The redaction the adapters apply to text before it is logged: a diff
# leaves the machine in the keeper's log and the hub's stream.
from swe.reports.transcripts import _redact_secrets

logger = logging.getLogger(__name__)

# -- limits (docs/specs/G19-checkpoints.md, "The time budget") ---------

MAX_FILES = 50_000
BUDGET_S = 2.0
MAX_NEW_BYTES = 512 << 20
MAX_FILE_BYTES = 32 << 20
MAX_STATES = 100
MAX_AGE_S = 30 * 86400.0
MAX_TOTAL_BYTES = 4 << 30
GC_EVERY = 10
# A file modified this close to the moment it was hashed is hashed
# again next time, whatever its stat says (a write in the same instant
# as the read).
RACY_NS = 2_000_000_000
# Diffs at the end of a turn.
DIFF_FILES = 200
DIFF_BUDGET_S = 1.0
DIFF_MAX_CHARS = 8000
DIFF_MAX_LINES = 300
EVENT_DIFF_CHARS = 48_000
LIST_MAX = 1000
EXACT_LINES = 5000
# A file larger than this gets no line counts in a change set (reading
# and splitting it is not worth holding the keeper's loop for).
COUNT_MAX_BYTES = 4 << 20
# Paths a state keeps of what it saw and left out (ignored, skipped);
# past this it keeps none and counts nothing absent as surely new.
HIDDEN_MAX = 10_000
# Ids remembered as skipped or pruned, for a clearer refusal.
GONE_KEPT = 500
# Paths named in a refusal.
NAMED = 10

VCS_PARTS = frozenset({".git", ".hg", ".svn"})
# Folders the walk (outside git) never enters: files.SKIP_DIRS plus
# virtual environments. Kept here so this module imports no route code.
SKIP_DIRS = frozenset({
    "node_modules", "bower_components", "__pycache__", "venv", ".venv",
    "site-packages", "build", "dist", "target", "DerivedData",
    "Pods", "Carthage", "coverage", "htmlcov",
}) | VCS_PARTS

TMP_PREFIX = ".swe-restore-"

# State kinds, and segment kinds.
BEFORE, AFTER, PRE, RESTORED = "before", "after", "pre", "restored"
TURN, RESTORE, OUTSIDE = "turn", "restore", "outside"

_DIR_FLAGS = (os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
              | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0))
# O_NONBLOCK: a file swapped for a FIFO between its stat and its open must
# not hold the keeper's command loop waiting for a writer. It changes
# nothing for a regular file, and every open checks the type it got.
_READ_FLAGS = (os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
               | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_CLOEXEC", 0))
_NEW_FLAGS = (os.O_WRONLY | os.O_CREAT | os.O_EXCL
              | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0))


def enabled(home: Path | None = None) -> bool:
    """``remote.checkpoints`` in config.json: on unless it is ``false``."""
    from swe.configuration import load_config
    from swe.paths import config_file_for

    try:
        section = load_config(config_file_for(home)).get("remote")
    except Exception:  # an unreadable config is the default: on
        return True
    return not (isinstance(section, dict)
                and section.get("checkpoints") is False)


def store_root(home: Path | None = None) -> Path:
    """``~/.swe/data/checkpoints``."""
    return data_dir_for(home) / "checkpoints"


def _slug(key: str) -> str:
    # protocol.key_slug, spelled here so the keeper's import of this
    # module stays small.
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:24]


# ---------------------------------------------------------------------
# Entries


class Entry:
    """One path in a state. ``k`` is ``f`` (a file whose content is
    stored), ``b`` (a file over ``MAX_FILE_BYTES``: stat only) or ``l``
    (a symlink). ``d`` is the content's SHA-256 for ``f``, the target
    text for ``l``, empty for ``b``. ``v`` is when (ns) it was hashed."""

    __slots__ = ("k", "mode", "d", "size", "mtime", "ctime", "ino", "v")

    def __init__(self, k: str, mode: int, d: str, size: int, mtime: int,
                 ctime: int, ino: int, v: int) -> None:
        self.k, self.mode, self.d = k, mode, d
        self.size, self.mtime, self.ctime, self.ino, self.v = \
            size, mtime, ctime, ino, v

    def same(self, other: "Entry | None") -> bool:
        """Whether the two hold the same thing (stat aside)."""
        if other is None or other.k != self.k:
            return False
        if self.k == "l":
            return self.d == other.d
        if self.k == "b":
            return (self.size, self.mtime, self.mode) == \
                (other.size, other.mtime, other.mode)
        return self.d == other.d and self.mode == other.mode

    def token(self) -> str:
        """A short name for what it holds: equal tokens, same content."""
        if self.k == "b":
            what = f"b:{self.size}:{self.mtime}:{self.mode:o}"
        elif self.k == "l":
            what = f"l:{self.d}"
        else:
            what = f"f:{self.mode:o}:{self.d}"
        return hashlib.sha256(what.encode("utf-8", "surrogatepass")) \
            .hexdigest()[:16]

    def stat_key(self) -> tuple:
        return (self.size, self.mtime, self.ctime, self.ino)

    def pack(self) -> list:
        return [self.k, self.mode, self.d, self.size, self.mtime,
                self.ctime, self.ino, self.v]

    @classmethod
    def unpack(cls, raw: list) -> "Entry":
        return cls(*raw)


def same(a: Entry | None, b: Entry | None) -> bool:
    if a is None or b is None:
        return a is None and b is None
    return a.same(b)


def token(e: Entry | None) -> str | None:
    return None if e is None else e.token()


# ---------------------------------------------------------------------
# Paths and the safe file-system walk


def path_ok(rel: str) -> bool:
    """A relative path with no ``..``, no empty part, no NUL and no
    version-control part."""
    if not rel or rel.startswith("/") or "\x00" in rel or "\\" in rel:
        return False
    parts = rel.split("/")
    # Case folded: on a case-insensitive volume ``.GIT`` is ``.git``.
    return all(p and p not in (".", "..") and p.casefold() not in VCS_PARTS
               for p in parts)


class Unsafe(Exception):
    """A path that cannot be reached without leaving the root (a part is
    a symlink, or not a folder)."""


def _open_root(root: str) -> int:
    return os.open(root, _DIR_FLAGS)


def _open_parent(root: str, rel: str, *, create: bool = False,
                 made: list[str] | None = None) -> tuple[int, str]:
    """``(fd of the folder that holds rel, last part)``, opened one part
    at a time from the root with ``O_NOFOLLOW``. ``create`` makes
    missing folders (appending each to ``made``). Raises
    ``FileNotFoundError`` for a missing folder and :class:`Unsafe` for a
    part that is a symlink or a file."""
    if not path_ok(rel):
        raise Unsafe(rel)
    parts = rel.split("/")
    fd = _open_root(root)
    done: list[str] = []
    try:
        for part in parts[:-1]:
            try:
                nxt = os.open(part, _DIR_FLAGS, dir_fd=fd)
            except FileNotFoundError:
                if not create:
                    raise
                os.mkdir(part, 0o755, dir_fd=fd)
                # The new folder's name is durable before anything in it.
                os.fsync(fd)
                if made is not None:
                    made.append("/".join(done + [part]))
                nxt = os.open(part, _DIR_FLAGS, dir_fd=fd)
            except OSError as exc:
                if exc.errno in (errno.ELOOP, errno.ENOTDIR, errno.EMLINK):
                    raise Unsafe(rel) from exc
                raise
            os.close(fd)
            fd = nxt
            done.append(part)
    except BaseException:
        os.close(fd)
        raise
    return fd, parts[-1]


def _hash_fd(fd: int, limit: int) -> tuple[str, bytes]:
    chunks = []
    total = 0
    while True:
        chunk = os.read(fd, 1 << 20)
        if not chunk:
            break
        total += len(chunk)
        if total > limit:
            raise _TooBig()
        chunks.append(chunk)
    data = b"".join(chunks)
    return hashlib.sha256(data).hexdigest(), data


class _TooBig(Exception):
    pass


def _write_all(fd: int, data: bytes) -> None:
    """Every byte of ``data``: ``os.write`` may write fewer (a full disk
    answers with a short count before it answers with an error)."""
    view = memoryview(data)
    while view:
        n = os.write(fd, view)
        if n <= 0:
            raise OSError(errno.ENOSPC, "No space left on device")
        view = view[n:]


class _Folders:
    """The open folder descriptors of one scan: the chain from the root
    to the folder looked at last, each opened from the one before it
    with ``O_NOFOLLOW``. The paths of a scan come sorted, so a file's
    folder is almost always the last one, or one step from it."""

    def __init__(self, root: str) -> None:
        self.root = root
        self.chain: list[tuple[str, int]] = []

    def parent(self, rel: str) -> tuple[int, str]:
        """``(fd of rel's folder, rel's last part)``; the fd stays owned
        here. Raises like :func:`_open_parent`."""
        if not path_ok(rel):
            raise Unsafe(rel)
        parts = rel.split("/")
        folders = parts[:-1]
        keep = 0
        while keep < len(self.chain) and keep < len(folders) + 1 \
                and self.chain[keep][0] == "/".join(folders[:keep]):
            keep += 1
        for _path, fd in self.chain[keep:]:
            os.close(fd)
        del self.chain[keep:]
        if not self.chain:
            self.chain.append(("", _open_root(self.root)))
        while len(self.chain) <= len(folders):
            at = len(self.chain) - 1
            try:
                fd = os.open(folders[at], _DIR_FLAGS, dir_fd=self.chain[-1][1])
            except OSError as exc:
                if exc.errno in (errno.ELOOP, errno.ENOTDIR, errno.EMLINK):
                    raise Unsafe(rel) from exc
                raise
            self.chain.append(("/".join(folders[:at + 1]), fd))
        return self.chain[-1][1], parts[-1]

    def close(self) -> None:
        for _path, fd in self.chain:
            os.close(fd)
        self.chain = []


def _surely_gone(path: str) -> bool:
    """Whether nothing is at ``path``. Only a look that says so counts:
    one that is refused (a folder that may be listed and not searched)
    leaves the path there for all a checkpoint can tell, where
    ``os.path.lexists`` would call it absent."""
    try:
        os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        return True
    except OSError:
        return False
    return False


def _fsync_dir(path: Path | str) -> None:
    """Sync a folder, so the renames and new names in it survive a power
    loss."""
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def probe(root: str, rel: str) -> Entry | None | str:
    """What is at ``rel`` now, read safely: an :class:`Entry`, None when
    nothing is there, ``"dir"`` for a folder, ``"other"`` for anything
    else (a socket, a part that is not a folder). Raises
    :class:`Unsafe` for a symlinked part."""
    try:
        pfd, name = _open_parent(root, rel)
    except FileNotFoundError:
        return None
    except NotADirectoryError:
        return "other"
    try:
        try:
            st = os.stat(name, dir_fd=pfd, follow_symlinks=False)
        except FileNotFoundError:
            return None
        if stat.S_ISLNK(st.st_mode):
            return Entry("l", 0, os.readlink(name, dir_fd=pfd), st.st_size,
                         st.st_mtime_ns, st.st_ctime_ns, st.st_ino, 0)
        if stat.S_ISDIR(st.st_mode):
            return "dir"
        if not stat.S_ISREG(st.st_mode):
            return "other"
        mode = st.st_mode & 0o777
        if st.st_size > MAX_FILE_BYTES:
            return Entry("b", mode, "", st.st_size, st.st_mtime_ns,
                         st.st_ctime_ns, st.st_ino, 0)
        fd = os.open(name, _READ_FLAGS, dir_fd=pfd)
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                return "other"  # swapped since its stat
            try:
                digest, _data = _hash_fd(fd, MAX_FILE_BYTES)
            except _TooBig:
                return Entry("b", mode, "", st.st_size, st.st_mtime_ns,
                             st.st_ctime_ns, st.st_ino, 0)
        finally:
            os.close(fd)
        return Entry("f", mode, digest, st.st_size, st.st_mtime_ns,
                     st.st_ctime_ns, st.st_ino, time.time_ns())
    finally:
        os.close(pfd)


# -- when a file was made --------------------------------------------

# Linux stamps a file (its birth time too) from the clock that moves once
# a timer tick, CLOCK_REALTIME_COARSE, which reads up to a tick (1 to
# 10 ms) behind time.time_ns(). Python has no name for it; it is 5 on
# every Linux.
_CLOCK_REALTIME_COARSE = 5
# How long a snapshot waits for that clock to pass its own time, and how
# often it looks. A tick is the most it ever needs; a clock that still
# has not passed (the wall clock was set back) is waited for no longer,
# and files made in that time are kept as possibly older.
SETTLE_S = 0.25
SETTLE_STEP_S = 0.0005


def stamp_ns() -> int:
    """Now (ns) on the clock files are stamped with: no file made from
    here on is born before it. On Linux that clock runs up to a tick
    behind ``time.time_ns()``, so a file made a moment after a
    checkpoint read its time is born before that time."""
    if sys.platform.startswith("linux"):
        try:
            return time.clock_gettime_ns(_CLOCK_REALTIME_COARSE)
        except (AttributeError, OSError, ValueError):
            pass
    return time.time_ns()


_STATX = None


def _statx_birth(dir_fd: int, name: str) -> int | None:
    """Linux: the birth time (ns) from statx(2), when the file system
    keeps one. Python has no os.statx before 3.15, so through libc."""
    global _STATX
    if _STATX is None:
        try:
            import ctypes
            libc = ctypes.CDLL(None, use_errno=True)
            fn = libc.statx
            fn.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int,
                           ctypes.c_uint, ctypes.c_void_p]
            fn.restype = ctypes.c_int
            _STATX = (ctypes, fn)
        except (OSError, AttributeError):
            _STATX = False
    if not _STATX:
        return None
    ctypes, fn = _STATX
    buf = ctypes.create_string_buffer(256)
    at_symlink_nofollow, statx_btime = 0x100, 0x800
    if fn(dir_fd, os.fsencode(name), at_symlink_nofollow, statx_btime,
          buf) != 0:
        return None
    raw = buf.raw
    mask = int.from_bytes(raw[0:4], "little")
    if not mask & statx_btime:
        return None
    sec = int.from_bytes(raw[80:88], "little", signed=True)
    nsec = int.from_bytes(raw[88:92], "little")
    return sec * 1_000_000_000 + nsec


def birth_ns(root: str, rel: str) -> int | None:
    """When the file at ``rel`` was made (ns), or None when the system
    cannot say. Looked up through its folder, never through a link."""
    try:
        pfd, name = _open_parent(root, rel)
    except (OSError, Unsafe):
        return None
    try:
        st = os.stat(name, dir_fd=pfd, follow_symlinks=False)
        ns = getattr(st, "st_birthtime_ns", None)
        if isinstance(ns, int) and ns > 0:
            return ns
        sec = getattr(st, "st_birthtime", None)
        if isinstance(sec, (int, float)) and sec > 0:
            return int(sec * 1_000_000_000)
        return _statx_birth(pfd, name)
    except OSError:
        return None
    finally:
        os.close(pfd)


@dataclass(frozen=True)
class NameRules:
    """How a volume tells names apart: whether it ignores case, and
    whether it ignores Unicode normalisation (NFC and NFD are one name).
    APFS ignores normalisation whether or not it ignores case."""
    case: bool = False
    norm: bool = False

    def __bool__(self) -> bool:
        return self.case or self.norm


def ident(rel: str, fold: "NameRules | bool") -> str:
    """The name a volume knows ``rel`` by, each rule on its own: where it
    ignores normalisation ``café`` (NFC or NFD) is one name; where it
    ignores case ``Logs`` is ``logs``. ``True`` means both."""
    if not fold:
        return rel
    case = norm = True
    if isinstance(fold, NameRules):
        case, norm = fold.case, fold.norm
    if norm:
        rel = unicodedata.normalize("NFC", rel)
    return rel.casefold() if case else rel


def under(hidden: Iterable[str], rel: str,
          fold: "NameRules | bool" = True) -> bool:
    """Whether ``rel`` is one of ``hidden`` or inside one of them. For a
    removal it folds case and NFC whatever the volume does (the default):
    an extra match only keeps a file, never removes one, so the volume
    probes never decide what a restore may delete."""
    rel = ident(rel, fold)
    return any(rel == h or rel.startswith(h + "/")
               for h in (ident(h, fold) for h in hidden))


# Why a restore keeps a file the checkpoint lacks. The rule: a restore
# removes a path only when the target checkpoint positively saw it
# absent, that is its folder was listed in full by that checkpoint (not
# ignored, skipped, a nested repository or submodule, unreadable, or
# holding a name that is not UTF-8) and the path was not in it. The birth
# time is a second guard on top, never the reason to remove.
KEPT_UNSEEN = "unseen"
KEPT_OLD = "old"
KEPT_UNKNOWN = "unknown"
_KEPT_WHY = {
    KEPT_UNSEEN: ("the checkpoint did not look there",
                  "the checkpoint did not look there"),
    KEPT_OLD: ("its dates say it may be older than the checkpoint",
               "their dates say they may be older than the checkpoint"),
    KEPT_UNKNOWN: ("could not tell when it was made",
                   "could not tell when they were made"),
}


def why_kept(root: str, rel: str, since_ns: int,
             hidden: list[str] | None,
             birth: Callable[[str, str], int | None] = None,  # type: ignore[assignment]
             fold: "NameRules | bool" = False) -> str | None:
    """None when a restore to the state taken at ``since_ns`` (whose
    listing left out ``hidden``; None: it cannot say what it left out)
    may remove the file at ``rel``; else why it keeps it."""
    if hidden is None or under(hidden, rel):  # case and NFC always
        return KEPT_UNSEEN
    made = (birth or birth_ns)(root, rel)
    if made is None:
        return KEPT_UNKNOWN
    return None if made > since_ns else KEPT_OLD


def _case_blind(root: str) -> bool:
    """Whether the volume of ``root`` ignores case: judged on the first
    name (the root's own, then names in it) that has a case variant and
    gives a clear answer; with none, as macOS volumes do. Used for
    refusals and wording only, never to decide a removal."""
    names: list[tuple[str, str]] = []
    head, name = os.path.split(root.rstrip("/"))
    if name:
        names.append((head, name))
    try:
        with os.scandir(root) as it:
            for i, entry in enumerate(it):
                if i >= 1000:
                    break
                names.append((root, entry.name))
    except OSError:
        pass
    for head, name in names:
        other = name.swapcase()
        if other == name:
            continue
        same = _same_entry(os.path.join(head, name),
                           os.path.join(head, other))
        if same is not None:  # inconclusive: try the next name
            return same
    return sys.platform == "darwin"


def _same_entry(path: str, other: str) -> bool | None:
    """Whether two names reach one directory entry, never following a
    link: True, False (``path`` is there and ``other`` is not, or is
    another entry), or None when it cannot tell (``path`` itself could
    not be looked at)."""
    try:
        a = os.lstat(path)
    except OSError:
        return None
    try:
        b = os.lstat(other)
    except FileNotFoundError:
        return False
    except OSError:
        return None
    return (a.st_dev, a.st_ino) == (b.st_dev, b.st_ino)


def _norm_blind(root: str) -> bool:
    """Whether the volume of ``root`` holds NFC and NFD as one name,
    judged on a name in the root's path or in the root that has both
    forms; with none to judge by, as macOS volumes (APFS, HFS+) do."""
    names: list[tuple[str, str]] = []
    path = root.rstrip("/")
    while path and path != "/":
        head, name = os.path.split(path)
        names.append((head, name))
        path = head
    try:
        with os.scandir(root) as it:
            for i, entry in enumerate(it):
                if i >= 1000:
                    break
                names.append((root, entry.name))
    except OSError:
        pass
    for head, name in names:
        nfc = unicodedata.normalize("NFC", name)
        nfd = unicodedata.normalize("NFD", name)
        if nfc != nfd:
            other = nfd if name == nfc else nfc
            same = _same_entry(os.path.join(head, name),
                               os.path.join(head, other))
            if same is not None:  # inconclusive: try the next name
                return same
    return sys.platform == "darwin"


def _utf8(raw: bytes) -> str | None:
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return None


@dataclass
class Listing:
    """What a checkpoint holds, and what it saw but leaves out.

    ``hidden`` names the paths that exist and are not held: folders git
    ignores or the walk skips (``"node_modules"``), and ignored files.
    A path under one of them may have been there all along, so a restore
    never takes a file there for one an agent made. None when the list
    was too long to keep: then nothing absent counts as surely new."""

    paths: list[str]
    hidden: list[str] | None


def _git(root: str, args: list[str], left: float | None
         ) -> subprocess.CompletedProcess | None:
    try:
        return subprocess.run(
            ["git", "-c", "core.fsmonitor=false", "-C", root, *args],
            capture_output=True, timeout=left, check=False,
            env={**os.environ, "GIT_OPTIONAL_LOCKS": "0",
                 "GIT_TERMINAL_PROMPT": "0"})
    except OSError:
        return None


def list_paths(root: str, deadline: float, max_files: int,
               clock: Callable[[], float] = time.monotonic,
               fold: "NameRules | bool" = False
               ) -> tuple[Listing | None, str | None]:
    """The paths a checkpoint holds, or ``(None, reason)``. Git's view in
    a work tree (tracked, and untracked but not ignored), a walk that
    never enters a symlink elsewhere. ``fold``: the volume ignores case,
    so ``Build`` is the skipped ``build``."""
    def left() -> float | None:
        return None if deadline == float("inf") \
            else max(0.05, deadline - clock())
    try:
        proc = _git(root, ["ls-files", "-z", "--cached", "--others",
                           "--exclude-standard"], left())
    except subprocess.TimeoutExpired:
        return None, "time"
    if proc is not None and proc.returncode == 0:
        out: set[str] = set()
        unseen: list[str] = []
        unseen_root = False
        for raw in proc.stdout.split(b"\x00"):
            if not raw:
                continue
            rel = _utf8(raw)
            if rel is None or not path_ok(rel):
                # Not named here, so not seen: a nested repository
                # ("lib/"), a .git part, a name that is not UTF-8. What
                # it covers is kept by any restore.
                area = _unseen_area(raw)
                if area is None:
                    unseen_root = True
                else:
                    unseen.append(area)
                continue
            out.add(rel)
            if len(out) > max_files:
                return None, "files"
        try:
            ignored = _git(root, ["ls-files", "-z", "--others", "--ignored",
                                  "--exclude-standard", "--directory"],
                           left())
        except subprocess.TimeoutExpired:
            return None, "time"
        hidden: list[str] | None = None
        if ignored is not None and ignored.returncode == 0 \
                and not unseen_root:
            hidden = list(unseen)
            for raw in ignored.stdout.split(b"\x00"):
                rel = _utf8(raw.rstrip(b"/")) if raw else None
                if rel:
                    hidden.append(rel)
                if len(hidden) > HIDDEN_MAX:
                    hidden = None
                    break
        if hidden is not None:
            # Git names the files; which folders were seen in full comes
            # from reading them here (git skips one it cannot read, and
            # still exits 0).
            dirs, why = _walk(root, deadline, max_files, clock, fold,
                              skip_names=(), skip_paths=hidden, files=False)
            if dirs is None:
                return None, why
            hidden = None if dirs.hidden is None else hidden + dirs.hidden
            if hidden is not None and len(hidden) > HIDDEN_MAX:
                hidden = None
        return Listing(sorted(out), hidden), None
    return _walk(root, deadline, max_files, clock, fold)


def _unseen_area(raw: bytes) -> str | None:
    """The folder a listed name that cannot be a checkpoint path stands
    for: ``lib/`` (a nested repository) is ``lib``; ``a/.git/x`` is
    ``a/.git``; a name that is not UTF-8 stands for its whole folder.
    None when that folder is the root."""
    raw = raw.rstrip(b"/")
    parts = raw.split(b"/")
    for i, part in enumerate(parts):
        name = _utf8(part)
        if name is None:  # not UTF-8: its folder was not fully seen
            return "/".join(_utf8(p) or "" for p in parts[:i]) or None
        if name.casefold() in VCS_PARTS or name in ("", ".", ".."):
            return "/".join(_utf8(p) or "" for p in parts[:i + 1]) or None
    return _utf8(raw) or None


def _open_dir(root: str, rel_dir: str) -> int:
    """An fd for the folder ``rel_dir`` (``""`` is the root), opened one
    part at a time with ``O_NOFOLLOW``."""
    if not rel_dir:
        return _open_root(root)
    pfd, name = _open_parent(root, rel_dir)
    try:
        return os.open(name, _DIR_FLAGS, dir_fd=pfd)
    except OSError as exc:
        if exc.errno in (errno.ELOOP, errno.ENOTDIR):
            raise Unsafe(rel_dir) from exc
        raise
    finally:
        os.close(pfd)


def _walk(root: str, deadline: float, max_files: int,
          clock: Callable[[], float], fold: "NameRules | bool" = False, *,
          skip_names: Iterable[str] = SKIP_DIRS,
          skip_paths: Iterable[str] = (), files: bool = True
          ) -> tuple[Listing | None, str | None]:
    """The files under ``root`` (with ``files``) and the folders it did
    not read in full: each folder is read here, from the filesystem, so
    one it could not read (permissions, an I/O error, a race) is unseen
    with all under it, and so is the folder of a name that is not UTF-8.
    ``skip_names`` are folder names it does not enter (SKIP_DIRS),
    ``skip_paths`` folders it does not enter (git's ignored ones); both
    are recorded unseen. ``hidden`` is None when the root itself could
    not be read in full, or past HIDDEN_MAX."""
    out: list[str] = []
    hidden: list[str] | None = []
    # What is not entered (and so counts unseen) matches by case and NFC
    # whatever the volume does: an extra match only keeps more.
    skip = {ident(d, True) for d in skip_names}
    skip_at = {ident(p, True) for p in skip_paths}
    seen_entries = 0
    root_dev: int | None = None
    stack = [""]
    while stack:
        if clock() > deadline:
            return None, "time"
        rel_dir = stack.pop()
        try:
            fd = _open_dir(root, rel_dir)
        except (OSError, Unsafe):
            # Could not look in: not seen.
            if not rel_dir:
                hidden = None
            elif hidden is not None:
                hidden.append(rel_dir)
            continue
        try:
            # Another volume mounted inside the folder (its own name
            # rules, its own device): never entered, so never seen.
            dev = os.fstat(fd).st_dev
            if root_dev is None:
                root_dev = dev
            elif dev != root_dev:
                if hidden is not None:
                    hidden.append(rel_dir)
                continue
            with os.scandir(fd) as it:
                items = [(d.name, d.is_dir(follow_symlinks=False),
                          d.is_file(follow_symlinks=False) or d.is_symlink())
                         for d in it]
        except OSError:
            if not rel_dir:
                hidden = None
            elif hidden is not None:
                hidden.append(rel_dir)
            continue
        finally:
            os.close(fd)
        if not files:
            # Reading folders for git: one with a .git of its own is a
            # nested repository or a submodule, git's to hide, with its
            # own ignore rules: unseen, not entered.
            if rel_dir and any(ident(name, True) == ".git"
                               for name, _d, _f in items):
                if hidden is not None:
                    hidden.append(rel_dir)
                continue
            # Bounded like the listing: past it, the state cannot say
            # what it left out (so no restore removes anything new).
            seen_entries += len(items)
            if seen_entries > max_files * 4:
                return Listing([], None), None
        for name, is_dir, is_file in items:
            rel = f"{rel_dir}/{name}" if rel_dir else name
            try:
                rel.encode("utf-8")
            except UnicodeEncodeError:
                # Not valid UTF-8 (the events are JSON): left out, so its
                # folder was not fully seen.
                if not rel_dir:
                    hidden = None
                elif hidden is not None:
                    hidden.append(rel_dir)
                continue
            if not path_ok(rel):
                if hidden is not None:
                    hidden.append(rel)
                continue
            if is_dir:
                if ident(name, True) not in skip \
                        and ident(rel, True) not in skip_at:
                    stack.append(rel)
                elif hidden is not None:
                    hidden.append(rel)
            elif is_file and files:
                out.append(rel)
                if len(out) > max_files:
                    return None, "files"
            if hidden is not None and len(hidden) > HIDDEN_MAX:
                hidden = None
    return Listing(sorted(out), sorted(hidden) if hidden is not None
                   else None), None


# ---------------------------------------------------------------------
# The store


class Refused(Exception):
    """A restore that must not run; the message is for the person."""

    def __init__(self, message: str, code: str = "restore_refused") -> None:
        super().__init__(message)
        self.message = message
        self.code = code


@dataclass
class Snapshot:
    """A scan's result, not yet saved as a state."""

    entries: dict[str, Entry]
    # When it was taken (``time.time_ns()``): what a file's birth time
    # is held against. No file made before then is born after it, and
    # the scan waits (``Checkpoints._settle``), before it reads any
    # file, until no file made from then on is born at or before it.
    t: int
    # What the listing saw and left out (``Listing.hidden``).
    hidden: list[str] | None = None


@dataclass
class Skipped:
    reason: str
    note: str


@dataclass
class Op:
    path: str
    frm: Entry | None   # what is there now (the pre state)
    to: Entry | None    # what the restore puts there
    tmp: str = ""
    # For a removal: names the checkpoint held that share this path's
    # case-folded NFC form, looked at on the disk right before the unlink.
    aliases: list[str] = field(default_factory=list)


@dataclass
class Prepared:
    target: dict           # the index row of the checkpoint restored to
    pre: Snapshot
    ops: list[Op]
    by: str = ""
    # Files the plan would remove that the restore keeps: (path, why).
    kept: list[tuple[str, str]] = field(default_factory=list)


@dataclass
class Restored:
    pre_id: str
    files: int
    changes: dict          # the changes.updated data
    ops: list[Op] = field(default_factory=list)
    kept: list[tuple[str, str]] = field(default_factory=list)


class Store:
    """One session's shadow store: ``~/.swe/data/checkpoints/<slug>``."""

    def __init__(self, session_key: str, home: Path | None = None) -> None:
        self.session_key = session_key
        self.dir = store_root(home) / _slug(session_key)
        self.objects = self.dir / "objects"
        self.states = self.dir / "states"
        self.index_file = self.dir / "index.json"
        self.cache_file = self.dir / "cache.json.z"
        self.journal_file = self.dir / "restore.json"
        self._index: dict | None = None

    def ensure(self) -> None:
        made = not self.dir.is_dir()
        for d in (self.dir, self.objects, self.states):
            os.makedirs(d, mode=0o700, exist_ok=True)
        if made:  # the store's own name, durable before anything in it
            _fsync_dir(self.dir.parent)

    # -- small atomic files ----------------------------------------

    @staticmethod
    def _write(path: Path, data: bytes, *, sync_dir: bool = False) -> None:
        """Write ``path`` whole and rename it into place, then sync its
        folder. Only a ``sync_dir`` write (the restore journal, which
        must be durable before any working file changes) raises when the
        folder sync fails: for the rest the new file is already in place,
        and a raise after the rename would tell the caller it was not."""
        tmp = path.with_name(f".{path.name}.{secrets.token_hex(4)}")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            try:
                _write_all(fd, data)
                os.fsync(fd)
            finally:
                os.close(fd)
            os.replace(tmp, path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        # The rename itself is durable only once its folder is synced: a
        # journal whose entry a power loss dropped would leave a half
        # restore that no keeper knows to roll back.
        try:
            _fsync_dir(path.parent)
        except OSError:
            if sync_dir:
                raise

    def index(self) -> dict:
        if self._index is None:
            try:
                raw = json.loads(self.index_file.read_text("utf-8"))
            except (OSError, ValueError):
                raw = {}
            if not isinstance(raw, dict):
                raw = {}
            raw.setdefault("next", 1)
            raw.setdefault("states", [])
            raw.setdefault("gone", [])
            raw.setdefault("skipped", [])
            raw.setdefault("saves", 0)
            self._index = raw
        return self._index

    def save_index(self) -> None:
        self.ensure()
        self._write(self.index_file, json.dumps(
            self.index(), separators=(",", ":")).encode("utf-8"))

    # -- objects -----------------------------------------------------

    def object_path(self, digest: str) -> Path:
        return self.objects / digest[:2] / digest

    def has_object(self, digest: str) -> bool:
        return self.object_path(digest).exists()

    def put_object(self, digest: str, data: bytes) -> int:
        """Store ``data`` under its digest; the bytes written (0 when it
        was there)."""
        path = self.object_path(digest)
        if path.exists():
            return 0
        os.makedirs(path.parent, mode=0o700, exist_ok=True)
        blob = zlib.compress(data, 1)
        self._write(path, blob)
        return len(blob)

    def get_object(self, digest: str) -> bytes:
        """The content, checked against its digest."""
        data = zlib.decompress(self.object_path(digest).read_bytes())
        if hashlib.sha256(data).hexdigest() != digest:
            raise OSError(f"checkpoint object {digest[:12]} is damaged")
        return data

    # -- states ------------------------------------------------------

    def _state_path(self, n: int) -> Path:
        return self.states / f"{n:08d}.json.z"

    def load_entries(self, n: int) -> dict[str, Entry]:
        raw = json.loads(zlib.decompress(self._state_path(n).read_bytes()))
        return {p: Entry.unpack(e) for p, e in raw["entries"].items()}

    def load_seen(self, n: int) -> tuple[int, list[str] | None]:
        """A state's time (ns) and what its listing hid."""
        raw = json.loads(zlib.decompress(self._state_path(n).read_bytes()))
        hidden = raw.get("hidden")
        return int(raw.get("t") or 0), (list(hidden) if isinstance(
            hidden, list) else None)

    def load_changed(self, n: int) -> list[str]:
        raw = json.loads(zlib.decompress(self._state_path(n).read_bytes()))
        return list(raw.get("changed") or [])

    def rows(self) -> list[dict]:
        return list(self.index()["states"])

    def row_for(self, checkpoint_id: str) -> dict | None:
        for row in self.index()["states"]:
            if row.get("id") == checkpoint_id:
                return row
        return None

    def save_state(self, snap: Snapshot, kind: str, *, checkpoint_id: str,
                   turn: str = "", ts: float,
                   prev_entries: dict[str, Entry] | None,
                   of: str = "") -> dict:
        """Save one state; its row in the index. ``prev_entries`` is the
        last state's (None when there is none or it is unknown: every
        path counts as changed)."""
        self.ensure()
        idx = self.index()
        prev = idx["states"][-1] if idx["states"] else None
        if prev_entries is None and prev is not None:
            try:
                prev_entries = self.load_entries(prev["n"])
            except (OSError, ValueError, zlib.error):
                prev_entries = None
        changed = diff_paths(prev_entries or {}, snap.entries) \
            if prev_entries is not None or prev is None \
            else sorted(snap.entries)
        if kind == AFTER and prev is not None and prev["kind"] == BEFORE \
                and prev.get("turn") == turn and turn:
            seg = TURN
        elif kind == RESTORED:
            seg = RESTORE
        else:
            seg = OUTSIDE
        n = idx["next"]
        body = {"entries": {p: e.pack() for p, e in snap.entries.items()},
                "changed": changed, "t": snap.t, "hidden": snap.hidden}
        self._write(self._state_path(n), zlib.compress(
            json.dumps(body, separators=(",", ":")).encode(
                "utf-8", "surrogatepass"), 3))
        row = {"n": n, "id": checkpoint_id, "kind": kind, "turn": turn,
               "ts": ts, "seg": seg, "files": len(snap.entries)}
        if of:  # a restore's result names the pre state it started from
            row["of"] = of
        idx["next"] = n + 1
        idx["states"].append(row)
        idx["saves"] = int(idx.get("saves") or 0) + 1
        self.save_index()
        return row

    def note_skipped(self, checkpoint_id: str) -> None:
        idx = self.index()
        idx["skipped"] = (idx["skipped"] + [checkpoint_id])[-GONE_KEPT:]
        self.save_index()

    # -- the stat cache ----------------------------------------------

    def load_cache(self) -> dict[str, Entry]:
        try:
            raw = json.loads(zlib.decompress(self.cache_file.read_bytes()))
            return {p: Entry.unpack(e) for p, e in raw.items()}
        except (OSError, ValueError, zlib.error, TypeError):
            return {}

    def save_cache(self, cache: dict[str, Entry]) -> None:
        self.ensure()
        self._write(self.cache_file, zlib.compress(json.dumps(
            {p: e.pack() for p, e in cache.items()},
            separators=(",", ":")).encode("utf-8", "surrogatepass"), 1))

    # -- pruning -----------------------------------------------------

    def prune(self, now: float, *, max_states: int = MAX_STATES,
              max_age: float = MAX_AGE_S, gc_every: int = GC_EVERY,
              cache: dict[str, Entry] | None = None) -> int:
        """Drop states past the count and the age (never the newest), and
        objects nothing names. Returns the states dropped."""
        idx = self.index()
        rows = idx["states"]
        keep_from = max(0, len(rows) - max_states)
        while keep_from < len(rows) - 1 \
                and now - float(rows[keep_from].get("ts") or 0) > max_age:
            keep_from += 1
        dropped = rows[:keep_from]
        if dropped:
            idx["states"] = rows[keep_from:]
            idx["gone"] = (idx["gone"] + [r["id"] for r in dropped
                                          if r.get("id")])[-GONE_KEPT:]
            self.save_index()
            for row in dropped:
                try:
                    os.unlink(self._state_path(row["n"]))
                except OSError:
                    pass
        if dropped or int(idx.get("saves") or 0) % max(1, gc_every) == 0:
            self.collect(cache)
        return len(dropped)

    def collect(self, cache: dict[str, Entry] | None = None) -> int:
        """Remove objects no state and no cache entry names; the count."""
        if self.journal_file.exists():
            return 0  # a restore may still need its objects
        named: set[str] = set()
        for row in self.index()["states"]:
            try:
                entries = self.load_entries(row["n"])
            except (OSError, ValueError, zlib.error):
                # Unreadable: keep every object rather than guess.
                return 0
            named.update(e.d for e in entries.values() if e.k == "f")
        for e in (cache if cache is not None else self.load_cache()).values():
            if e.k == "f":
                named.add(e.d)
        removed = 0
        try:
            buckets = list(os.scandir(self.objects))
        except OSError:
            return 0
        for bucket in buckets:
            if not bucket.is_dir(follow_symlinks=False):
                continue
            for obj in os.scandir(bucket.path):
                if obj.name not in named and not obj.name.startswith("."):
                    try:
                        os.unlink(obj.path)
                        removed += 1
                    except OSError:
                        pass
        return removed


def _keeper_alive(home: Path | None, slug: str) -> bool:
    """Whether a keeper may hold the session with this slug (its folder
    ``data/remote/keepers/<slug>`` shares the slug). Looked at without
    taking its lock, so a keeper starting at that moment never finds the
    lock taken: the pid in its ``keeper.json`` is a live process, or its
    lock file was touched in the last ten minutes (a keeper starting
    before it wrote keeper.json). When unsure, it is alive."""
    folder = remote_dir_for(home) / "keepers" / slug
    if not folder.is_dir():
        return False
    try:
        raw = json.loads((folder / "keeper.json").read_text("utf-8"))
        pid = int(raw.get("pid") or 0) if isinstance(raw, dict) else 0
    except FileNotFoundError:
        pid = 0
    except (OSError, ValueError, TypeError):
        return True  # cannot tell: keep it
    if pid > 0:
        try:
            os.kill(pid, 0)
            return True
        except PermissionError:
            return True  # someone else's process: alive
        except OSError:
            pass
    try:
        touched = os.stat(folder / "keeper.lock").st_mtime
    except FileNotFoundError:
        return False
    except OSError:
        return True
    return time.time() - touched < 600


def diff_paths(a: dict[str, Entry], b: dict[str, Entry]) -> list[str]:
    """Paths whose entry differs between two states."""
    out = [p for p, e in b.items() if not e.same(a.get(p))]
    out.extend(p for p in a if p not in b)
    return sorted(out)


def sweep(home: Path | None, keep: str, now: float, *,
          max_age: float = MAX_AGE_S,
          max_total: int = MAX_TOTAL_BYTES) -> list[str]:
    """Remove other sessions' stores unused for ``max_age``, then the
    least recently used ones while all of them hold more than
    ``max_total`` bytes. ``keep`` is a session key never removed.
    Returns the slugs removed."""
    root = store_root(home)
    keep_slug = _slug(keep)
    try:
        dirs = [d for d in os.scandir(root) if d.is_dir(follow_symlinks=False)]
    except OSError:
        return []
    sized = []
    for d in dirs:
        try:
            used = os.stat(os.path.join(d.path, "index.json")).st_mtime
        except OSError:
            used = d.stat(follow_symlinks=False).st_mtime
        total = 0
        for base, _subdirs, files in os.walk(d.path):
            for name in files:
                try:
                    total += os.lstat(os.path.join(base, name)).st_size
                except OSError:
                    pass
        sized.append((used, total, d))
    removed = []
    sized.sort(key=lambda t: t[0])
    total_all = sum(t[1] for t in sized)
    for used, size, d in sized:
        if d.name == keep_slug or _keeper_alive(home, d.name):
            # A running keeper holds this store in memory: never pulled
            # from under it.
            continue
        if now - used > max_age or total_all > max_total:
            if os.path.exists(os.path.join(d.path, "restore.json")):
                continue  # its keeper still owes a rollback
            shutil.rmtree(d.path, ignore_errors=True)
            removed.append(d.name)
            total_all -= size
    return removed


# ---------------------------------------------------------------------
# Diffs


def _text(data: bytes) -> str | None:
    if b"\x00" in data[:8192]:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


_SECRET_NAMES = ("credentials", "secrets", ".netrc", ".npmrc", ".pypirc",
                 ".envrc",
                 ".pgpass", ".htpasswd", "id_rsa", "id_dsa", "id_ecdsa",
                 "id_ed25519")
_SECRET_SUFFIXES = (".pem", ".key", ".p12", ".pfx", ".jks", ".keystore",
                    ".kdbx", ".ppk", ".asc", ".gpg")


# A changed line that looks like it sets a secret: NAME_SECRET=, *_TOKEN=,
# *PASSWORD*=, *API_KEY=, *PRIVATE_KEY= (any case, any quoting), or a URL
# that carries a user and password. Its file's diff stays on the machine.
_SECRET_LINE = re.compile(
    r"(?i)(?:[A-Z0-9_.-]*(?:SECRET|TOKEN|PASSWORD|PASSWD|PWD|API_?KEY|"
    r"ACCESS_?KEY|PRIVATE_?KEY|CREDENTIALS?)[A-Z0-9_.-]*[\"']?\s*[:=])"
    r"|(?:[a-z][a-z0-9+.-]*://[^\s/:@]+:[^\s/@]+@)")


def secret_lines(diff: str) -> bool:
    """Whether a diff adds or removes a line that looks like a secret."""
    return any(line[:1] in "+-" and not line.startswith(("+++", "---"))
               and _SECRET_LINE.search(line) for line in diff.splitlines())


def secret_name(path: str) -> bool:
    """Whether a file's name says it holds secrets (``.env``, keys,
    credentials): its diff never leaves the machine."""
    name = path.rsplit("/", 1)[-1].casefold()
    return (name == ".env" or name.startswith(".env.")
            or name.endswith(".env") or name.startswith("id_")
            or name.startswith(_SECRET_NAMES)
            or name.endswith(_SECRET_SUFFIXES))


def _approx(a: list[str], b: list[str]) -> tuple[int, int]:
    ca, cb = collections.Counter(a), collections.Counter(b)
    added = sum(max(0, n - ca[line]) for line, n in cb.items())
    removed = sum(max(0, n - cb[line]) for line, n in ca.items())
    return added, removed


def file_diff(path: str, old: bytes | None, new: bytes | None, *,
              want_text: bool) -> dict:
    """``{added, removed, diff?, binary?}`` for one file's change."""
    a = _text(old) if old is not None else ""
    b = _text(new) if new is not None else ""
    if a is None or b is None:
        return {"binary": True}
    la, lb = a.splitlines(), b.splitlines()
    if not want_text or len(la) > EXACT_LINES or len(lb) > EXACT_LINES:
        added, removed = _approx(la, lb)
        return {"added": added, "removed": removed}
    lines = list(difflib.unified_diff(
        la, lb, fromfile=f"a/{path}" if old is not None else "/dev/null",
        tofile=f"b/{path}" if new is not None else "/dev/null",
        n=3, lineterm=""))
    added = sum(1 for ln in lines[2:] if ln.startswith("+"))
    removed = sum(1 for ln in lines[2:] if ln.startswith("-"))
    out: dict = {"added": added, "removed": removed}
    text = "\n".join(lines) if len(lines) <= DIFF_MAX_LINES else None
    if text is not None and len(text) <= DIFF_MAX_CHARS:
        out["diff"] = text
    else:
        out["long"] = True
    return out


# ---------------------------------------------------------------------
# One session's checkpoints, as the keeper uses them


def _new_id() -> str:
    return "cp-" + secrets.token_hex(6)


def _count(n: int, one: str, many: str | None = None) -> str:
    return f"{n} {one if n == 1 else (many or one + 's')}"


def _alias_why(root: str, rel: str, names: Iterable[str]) -> str | None:
    """Disk evidence, at this moment, on whether ``rel`` is one file with
    a name the checkpoint held (``names``: same case-folded NFC form): a
    reason to keep it, or None when every such name is missing or is
    another file. Never the volume probes; never follows a link."""
    names = [q for q in names if q != rel]
    if not names:
        return None
    try:
        mine = os.lstat(os.path.join(root, rel))
    except FileNotFoundError:
        return None  # nothing there to remove
    except OSError:
        return "alias?:" + names[0]
    for q in names:
        try:
            theirs = os.lstat(os.path.join(root, q))
        except FileNotFoundError:
            continue  # missing: they are not one file
        except OSError:
            return "alias?:" + q  # cannot tell: keep it
        if (theirs.st_dev, theirs.st_ino) == (mine.st_dev, mine.st_ino):
            return "alias:" + q
    return None


def _kept_note(kept: list[tuple[str, str]]) -> str:
    """" Kept .env: the checkpoint did not look there, so the restore
    cannot be sure the agent made it." for each reason."""
    if not kept:
        return ""
    by: dict[str, list[str]] = {}
    for path, why in kept:
        by.setdefault(why, []).append(path)
    out = []
    for why, paths in sorted(by.items()):
        if why.startswith(("alias:", "alias?:")):
            q = why.split(":", 1)[1]
            for path in sorted(paths):
                held = (f"under the same name with its accents written "
                        f"differently" if unicodedata.normalize("NFC", q)
                        == unicodedata.normalize("NFC", path) else f"as {q}")
                out.append(
                    f" Kept {path}: the checkpoint holds it {held}, and this "
                    "disk holds both names as one file." if
                    why.startswith("alias:") else
                    f" Kept {path}: could not tell whether this disk holds it "
                    f"and {q} as one file.")
            continue
        one = len(paths) == 1
        text = _KEPT_WHY.get(why, (why, why))[0 if one else 1]
        out.append(f" Kept {_named(paths)}: {text}, so the restore cannot "
                   f"be sure the agent made {'it' if one else 'them'}.")
    return "".join(out)


def _under_link(entries: dict, rel: str) -> bool:
    """Whether a folder on the way to ``rel`` was a symlink in this
    state: a state never reads through a link, so what lies there was
    not seen."""
    parts = rel.split("/")
    for i in range(1, len(parts)):
        e = entries.get("/".join(parts[:i]))
        if e is not None and e.k == "l":
            return True
    return False


def _twins(paths: Iterable[str], fold: "NameRules | bool"
           ) -> tuple[str, str] | None:
    """The first two of ``paths`` this volume holds as one file, by its
    own name rules (each on its own), or None."""
    if not fold:
        return None
    first: dict[str, str] = {}
    for p in paths:
        twin = first.setdefault(ident(p, fold), p)
        if twin != p:
            return twin, p
    return None


def _what(entry: "Entry | None") -> str:
    """"a file", "a link" or "absent", for a sentence."""
    if entry is None:
        return "absent"
    return "a link" if entry.k == "l" else "a file"


def _rollback_note(left: list[str], stuck: list[str]) -> str:
    """What a rollback could not undo, said exactly: a path it could not
    write still holds what the restore wrote; one someone else changed
    during the restore holds their version."""
    out = ""
    others = [p for p in left if p not in stuck]
    if others:
        out += (f" Left as someone else changed "
                f"{'it' if len(others) == 1 else 'them'} during the restore: "
                f"{_named(others)}.")
    if stuck:
        one = len(stuck) == 1
        out += (f" {_named(stuck)} {'has' if one else 'have'} the "
                f"checkpoint's version"
                + ("; the rest is as it was" if not others else "")
                + f". The rollback could not write {'it' if one else 'them'}"
                " back; it is tried again before the next turn or restore.")
    return out


def _named(paths: Iterable[str]) -> str:
    paths = sorted(paths)
    shown = ", ".join(paths[:NAMED])
    rest = len(paths) - NAMED
    return shown + (f" and {rest} more" if rest > 0 else "")


class Checkpoints:
    """The keeper's handle on one session's checkpoints.

    The keeper calls :meth:`before_turn` right before a turn starts,
    :meth:`commit_before` once it has the turn's id (or
    :meth:`drop_before` when the turn did not start), :meth:`after_turn`
    when the turn ends, :meth:`prepare` and :meth:`apply` for a restore,
    and :meth:`recover` when it starts. Not thread safe: the keeper's
    command loop is its one caller.
    """

    def __init__(self, session_key: str, cwd: str, *,
                 home: Path | None = None,
                 clock: Callable[[], float] = time.monotonic,
                 wall: Callable[[], float] = time.time,
                 budget_s: float = BUDGET_S, max_files: int = MAX_FILES,
                 max_new_bytes: int = MAX_NEW_BYTES,
                 max_states: int = MAX_STATES) -> None:
        self.session_key = session_key
        self.cwd = cwd
        self.root = os.path.realpath(cwd)
        self.home = home
        self.store = Store(session_key, home)
        self.clock = clock
        self.wall = wall
        self.budget_s = budget_s
        self.max_files = max_files
        self.max_new_bytes = max_new_bytes
        self.max_states = max_states
        # Whether snapshots are taken (``remote.checkpoints``). Off, the
        # keeper still finishes a restore an earlier keeper left half
        # done, and refuses new ones.
        self.active = True
        self.fold = NameRules(_case_blind(self.root), _norm_blind(self.root))
        try:
            self.dev: int | None = os.stat(self.root).st_dev
        except OSError:
            self.dev = None
        # What recover() found already done (a restore whose result was
        # saved before its keeper stopped), for the keeper to log.
        self.finished: dict | None = None
        # The command id of the restore recover() last looked at.
        self.recovered_command = ""
        # SWE's own data folder (this store, the keeper's log), when the
        # session runs above it (from $HOME): never part of a snapshot,
        # or every scan would see its own bookkeeping as changes.
        own = os.path.relpath(os.path.realpath(data_dir_for(home)), self.root)
        self._own = None if own == ".." or own.startswith("../") \
            or os.path.isabs(own) else own
        # How a file's birth time is read, and the clock files are
        # stamped with (test seams).
        self.birth: Callable[[str, str], int | None] = birth_ns
        self.stamp: Callable[[], int] = stamp_ns
        self._cache: dict[str, Entry] | None = None
        self._last: tuple[int, dict[str, Entry]] | None = None
        self._pending: tuple[str, Snapshot] | None = None
        # The open turn's before state: (turn id, checkpoint id, snapshot).
        self._before: tuple[str, str, Snapshot] | None = None
        # Test hook: called with each op's path right before it is
        # applied (a crash or a change in the middle of a restore).
        self._before_apply: Callable[[str], None] | None = None

    @property
    def open_turn(self) -> str | None:
        """The turn whose ``before`` state waits for its ``after``."""
        return self._before[0] if self._before is not None else None

    # -- scanning ----------------------------------------------------

    def _cache_map(self) -> dict[str, Entry]:
        if self._cache is None:
            self._cache = self.store.load_cache()
        return self._cache

    def _last_entries(self) -> dict[str, Entry] | None:
        rows = self.store.rows()
        if not rows:
            return None
        n = rows[-1]["n"]
        if self._last is not None and self._last[0] == n:
            return self._last[1]
        try:
            entries = self.store.load_entries(n)
        except (OSError, ValueError, zlib.error):
            return None
        self._last = (n, entries)
        return entries

    def scan(self, *, budget: bool = True, settle: bool = True
             ) -> Snapshot | Skipped:
        """A snapshot of the folder as it is now, its new contents
        stored. With ``budget`` it gives up (``Skipped``) past the time
        or byte budget; never past ``max_files`` either way. With
        ``settle`` it is one a restore may go back to (a ``before`` or
        ``pre`` state): it waits for the file clock (:meth:`_settle`)."""
        if not os.path.isdir(self.root):
            return Skipped("missing", "No checkpoint: the working folder "
                           "is gone.")
        start = self.clock()
        deadline = start + self.budget_s if budget else float("inf")
        listing, why = list_paths(self.root, deadline, self.max_files,
                                  self.clock, self.fold)
        if listing is None:
            return self._skip(why or "time")
        paths = listing.paths
        if self._own is not None:
            paths = [p for p in paths if not self._mine(p)]
        # A file the last state had stays tracked while it is there, even
        # when the listing no longer shows it (a turn that added it to
        # .gitignore): it was not deleted, and calling it deleted would
        # make a restore bring back a file that is still on disk.
        last = self._last_entries() or {}
        if last:
            listed = set(paths)
            # By the volume's identity: on a case-blind disk Readme.md,
            # renamed README.md, is listed (under its new name). Only
            # those still there count: a renamed folder's old names would
            # double the count for files that exist once.
            listed_ids = {ident(p, self.fold) for p in paths} \
                if self.fold else listed
            kept = [p for p in last
                    if ident(p, self.fold) not in listed_ids and path_ok(p)
                    and not self._mine(p)
                    and os.path.lexists(os.path.join(self.root, p))]
            if kept:
                paths = sorted(listed.union(kept))
                if len(paths) > self.max_files:
                    return self._skip("files")
        self.store.ensure()
        hidden = None if listing.hidden is None else list(listing.hidden)
        cache = self._cache_map()
        t = time.time_ns()
        # Before any file is read, not after: an edit someone makes
        # while this waits is then in the snapshot, not the turn's.
        if settle:
            self._settle(t)
        entries: dict[str, Entry] = {}
        new_bytes = 0
        folders = _Folders(self.root)
        try:
            for i, rel in enumerate(paths):
                if budget and i % 32 == 0 and self.clock() > deadline:
                    self.store.save_cache(cache)
                    return self._skip("time")
                entry, data = self._entry(rel, cache.get(rel), t, folders)
                if entry is None:
                    # Listed, still there, yet no entry: a folder (a
                    # submodule), a file it could not read, anything
                    # else. Not seen, so never recorded as absent.
                    if hidden is not None and not _surely_gone(
                            os.path.join(self.root, rel)):
                        hidden.append(rel)
                    continue
                if data is not None:
                    new_bytes += self.store.put_object(entry.d, data)
                    if budget and new_bytes > self.max_new_bytes:
                        cache[rel] = entry
                        self.store.save_cache(cache)
                        return self._skip("bytes")
                cache[rel] = entry
                entries[rel] = entry
        finally:
            folders.close()
        for gone in [p for p in cache if p not in entries]:
            del cache[gone]
        self.store.save_cache(cache)
        if hidden is not None and len(hidden) > HIDDEN_MAX:
            hidden = None
        return Snapshot(entries, t, hidden)

    def _settle(self, t: int) -> None:
        """Wait until the clock files are stamped with has passed ``t``,
        a snapshot's time: from then on every new file is born after
        the snapshot. Without it, on Linux, a file made within a timer
        tick of the snapshot is born before ``t`` and a restore keeps
        it as possibly older (an Undo right after a restore kept files
        the restore had just brought back). The wait is what is left
        of the tick ``t`` was read in, normally 10 ms at most; a file
        made after a wait that was given up is kept as before."""
        end = time.monotonic() + SETTLE_S
        while self.stamp() <= t and time.monotonic() < end:
            time.sleep(SETTLE_STEP_S)

    def _mine(self, rel: str) -> bool:
        """Whether ``rel`` is in SWE's own data folder."""
        own = self._own
        if own is None:
            return False
        rel, own = ident(rel, True), ident(own, True)
        return rel == own or rel.startswith(own + "/")

    def _skip(self, why: str) -> Skipped:
        notes = {
            "files": f"No checkpoint: this folder has more than "
                     f"{self.max_files:,} files.",
            "time": f"No checkpoint: reading this folder took longer than "
                    f"{self.budget_s:g} s. The next turn tries again.",
            "bytes": "No checkpoint: this folder has too much new content "
                     "to copy at once. The next turn tries again.",
            "missing": "No checkpoint: the working folder is gone.",
        }
        return Skipped(why, notes.get(why, "No checkpoint was taken."))

    def _entry(self, rel: str, cached: Entry | None, t: int,
               folders: "_Folders | None" = None
               ) -> tuple[Entry | None, bytes | None]:
        """The entry for ``rel`` now, and its content when it was read
        and is not stored yet. The last snapshot's hash is reused for a
        file whose stat is unchanged (and was not written in the moment
        it was hashed). Looked at through its folder's descriptor, so a
        folder swapped for a symlink is never looked through."""
        own = folders is None
        try:
            pfd, name = _open_parent(self.root, rel) if own \
                else folders.parent(rel)
        except (OSError, Unsafe):
            return None, None
        try:
            st = os.stat(name, dir_fd=pfd, follow_symlinks=False)
            if self.dev is not None and st.st_dev != self.dev:
                # On another volume mounted inside the folder (git lists
                # across mounts): not in a checkpoint, and unseen.
                return None, None
            target = os.readlink(name, dir_fd=pfd) \
                if stat.S_ISLNK(st.st_mode) else ""
            got = None
            if stat.S_ISREG(st.st_mode) and st.st_size <= MAX_FILE_BYTES \
                    and not (cached is not None and cached.k == "f"
                             and cached.stat_key() == (
                                 st.st_size, st.st_mtime_ns, st.st_ctime_ns,
                                 st.st_ino)
                             and cached.mode == st.st_mode & 0o777
                             and cached.v - cached.mtime > RACY_NS
                             and self.store.has_object(cached.d)):
                try:
                    got = self._read_at(pfd, name)
                except _TooBig:
                    got = "big"
        except OSError:
            return None, None
        finally:
            if own:
                os.close(pfd)
        if stat.S_ISLNK(st.st_mode):
            return Entry("l", 0, target, st.st_size, st.st_mtime_ns,
                         st.st_ctime_ns, st.st_ino, t), None
        if not stat.S_ISREG(st.st_mode):
            return None, None
        mode = st.st_mode & 0o777
        key = (st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_ino)
        if st.st_size > MAX_FILE_BYTES:
            return Entry("b", mode, "", *key, t), None
        if cached is not None and cached.k == "f" \
                and cached.stat_key() == key and cached.mode == mode \
                and cached.v - cached.mtime > RACY_NS \
                and self.store.has_object(cached.d):
            return Entry("f", mode, cached.d, *key, cached.v), None
        if got == "big":
            return Entry("b", mode, "", *key, t), None
        if got is None:
            return None, None
        data, fst = got
        # What was read is what is recorded: its own stat, not the one
        # looked at before the read.
        fkey = (fst.st_size, fst.st_mtime_ns, fst.st_ctime_ns, fst.st_ino)
        digest = hashlib.sha256(data).hexdigest()
        entry = Entry("f", fst.st_mode & 0o777, digest, *fkey, t)
        return entry, (None if self.store.has_object(digest) else data)

    @staticmethod
    def _read_at(pfd: int, name: str) -> tuple[bytes, os.stat_result] | None:
        """A file's bytes and stat, opened in its folder without
        following a symlink. Raises ``_TooBig`` past ``MAX_FILE_BYTES``."""
        try:
            fd = os.open(name, _READ_FLAGS, dir_fd=pfd)
        except OSError:
            return None
        try:
            fst = os.fstat(fd)
            if not stat.S_ISREG(fst.st_mode):
                return None
            return _hash_fd(fd, MAX_FILE_BYTES)[1], fst
        except OSError:
            return None
        finally:
            os.close(fd)

    def _read(self, rel: str) -> tuple[bytes, os.stat_result] | None:
        """A file's bytes and stat, opened without following any
        symlink. Raises ``_TooBig`` past ``MAX_FILE_BYTES``."""
        try:
            pfd, name = _open_parent(self.root, rel)
        except (OSError, Unsafe):
            return None
        try:
            fd = os.open(name, _READ_FLAGS, dir_fd=pfd)
        except OSError:
            return None
        finally:
            os.close(pfd)
        try:
            fst = os.fstat(fd)
            if not stat.S_ISREG(fst.st_mode):
                return None
            data = _hash_fd(fd, MAX_FILE_BYTES)[1]
            return data, fst
        except OSError:
            return None
        finally:
            os.close(fd)

    # -- turns -------------------------------------------------------

    def before_turn(self) -> dict:
        """Take the snapshot a turn starts from. Returns the
        ``checkpoint.created`` data to log once the turn has its id:
        ``{checkpoint_id, files?, note?, skipped?}``."""
        cid = _new_id()
        self._pending = None
        try:
            got = self.scan(budget=True)
        except OSError as exc:
            logger.exception("checkpoint scan failed")
            got = Skipped("error", f"No checkpoint: {exc.strerror or exc}.")
        if isinstance(got, Skipped):
            try:
                self.store.note_skipped(cid)
            except OSError:
                pass
            return {"checkpoint_id": cid, "note": got.note, "skipped": True}
        self._pending = (cid, got)
        return {"checkpoint_id": cid, "files": len(got.entries)}

    def commit_before(self, turn_id: str) -> bool:
        """Save the pending snapshot as the turn's ``before`` state."""
        pending, self._pending = self._pending, None
        self._before = None
        if pending is None:
            return False
        cid, snap = pending
        prev = self._last_entries()
        row = self.store.save_state(snap, BEFORE, checkpoint_id=cid,
                                    turn=turn_id, ts=self.wall(),
                                    prev_entries=prev)
        self._last = (row["n"], snap.entries)
        self._before = (turn_id, cid, snap)
        self._prune()
        return True

    def drop_before(self) -> None:
        self._pending = None

    def after_turn(self, turn_id: str) -> dict | None:
        """Take the snapshot a turn ended with. Returns the
        ``changes.updated`` data, with no files when the turn left the
        folder as it found it (the page then knows the keeper measured
        nothing, rather than nothing measured). None when no snapshot was
        taken: a turn with no ``before`` state saves nothing, and its
        changes count as made outside a turn."""
        before, self._before = self._before, None
        if before is None or before[0] != turn_id:
            return None
        _turn, cid, start = before
        old = start.entries
        try:
            # No restore goes back to an ``after`` state, so nothing is
            # held against its time: it reads the files at once, and an
            # edit made after the turn ended is not taken for the turn's.
            got = self.scan(budget=False, settle=False)
        except OSError:
            logger.exception("checkpoint scan at turn end failed")
            return None
        if isinstance(got, Skipped):
            return None
        row = self.store.save_state(got, AFTER, checkpoint_id="",
                                    turn=turn_id, ts=self.wall(),
                                    prev_entries=self._last_entries())
        self._last = (row["n"], got.entries)
        self._prune()
        changed = diff_paths(old, got.entries)
        return self._changes(changed, old, got.entries, cause=TURN,
                             checkpoint_id=cid, since=start)

    def _changes(self, changed: list[str], old: dict[str, Entry],
                 new: dict[str, Entry], *, cause: str,
                 checkpoint_id: str, since: Snapshot | None = None) -> dict:
        """A ``changes.updated``'s data. ``since`` is the turn's before
        state: a file it lacks counts as ``add`` only when it was surely
        made after it, else it is marked ``unsure`` (a restore keeps it).
        """
        files = []
        index: dict[str, list[str]] = {}

        def held() -> dict[str, list[str]]:
            """The before state's names by case-folded NFC form, once."""
            if not index and since is not None:
                for q in since.entries:
                    index.setdefault(ident(q, True), []).append(q)
            return index
        budget_end = self.clock() + DIFF_BUDGET_S
        diff_chars = 0
        for i, path in enumerate(changed[:LIST_MAX]):
            a, b = old.get(path), new.get(path)
            kind = "add" if a is None else "delete" if b is None else "modify"
            item: dict = {"path": path, "kind": kind}
            if a is not None:
                item["from"] = a.token()
            if b is not None:
                item["to"] = b.token()
            if a is None and since is not None and (
                    _alias_why(self.root, path,
                               held().get(ident(path, True), ())) is not None
                    or _under_link(since.entries, path) or why_kept(
                        self.root, path, since.t, since.hidden, self.birth,
                        self.fold)):
                item["unsure"] = True
            if (a is not None and a.k == "b") or (b is not None and b.k == "b"):
                item["big"] = True
            elif (a is None or a.k == "f") and (b is None or b.k == "f"):
                if self.clock() >= budget_end \
                        or max(a.size if a else 0, b.size if b else 0) \
                        > COUNT_MAX_BYTES:
                    # Past the budget nothing more is read: the rest of
                    # the files are listed without counts or diffs.
                    item["no_diff"] = "budget"
                else:
                    self._count(item, path, a, b, want=i < DIFF_FILES)
                    text = item.pop("diff", None)
                    if text is not None:
                        if diff_chars + len(text) <= EVENT_DIFF_CHARS:
                            item["diff"] = text
                            diff_chars += len(text)
                        else:
                            item["no_diff"] = "budget"
            files.append(item)
        out: dict = {"files": files, "cause": cause,
                     "checkpoint_id": checkpoint_id}
        if len(changed) > LIST_MAX:
            out["more"] = len(changed) - LIST_MAX
        return out

    def _count(self, item: dict, path: str, a: Entry | None,
               b: Entry | None, *, want: bool) -> None:
        """``+N −M`` for one file, and its diff text when it may leave the
        machine: never for a file whose name looks like a secret, nor one
        whose diff the secret redaction would change."""
        try:
            stats = file_diff(
                path,
                self.store.get_object(a.d) if a is not None else None,
                self.store.get_object(b.d) if b is not None else None,
                want_text=want)
        except (OSError, zlib.error):
            return
        text = stats.pop("diff", None)
        long = stats.pop("long", False)
        item.update(stats)
        if stats.get("binary"):
            return
        if secret_name(path):
            item["no_diff"] = "secret"
            return
        if text is not None and (_redact_secrets(text) != text
                                 or secret_lines(text)):
            item["no_diff"] = "secret"
            return
        if text is not None:
            item["diff"] = text
        elif long:
            item["no_diff"] = "long"
        elif not want:
            item["no_diff"] = "budget"

    def _prune(self) -> None:
        try:
            self.store.prune(self.wall(), max_states=self.max_states,
                             cache=self._cache_map())
        except OSError:
            logger.exception("pruning checkpoints")

    # -- restore -----------------------------------------------------

    def describe_missing(self, checkpoint_id: str) -> str:
        idx = self.store.index()
        if checkpoint_id in idx["skipped"]:
            return ("Nothing was restored: no checkpoint was taken before "
                    "that turn.")
        if checkpoint_id in idx["gone"]:
            return ("Nothing was restored: that checkpoint was removed to "
                    "save space.")
        return "Nothing was restored: there is no such checkpoint."

    def prepare(self, checkpoint_id: str, *, files: int | None = None
                ) -> Prepared:
        """Everything a restore to ``checkpoint_id`` will do, checked
        against the disk. Raises :class:`Refused`; writes nothing to
        the folder."""
        if self.store.journal_file.exists():
            note = self.recover()
            if self.finished is not None:
                # Finished already; a keeper logs its events before it
                # prepares, so here nothing is left to say.
                self.close_restore()
            if self.store.journal_file.exists():
                raise Refused("Nothing was restored: " + (
                    note or "an earlier restore could not be undone yet."),
                    "stuck")
        rows = self.store.rows()
        at = next((i for i, r in enumerate(rows)
                   if r.get("id") == checkpoint_id
                   and r.get("kind") in (BEFORE, PRE)), None)
        if at is None:
            raise Refused(self.describe_missing(checkpoint_id),
                          "unknown_checkpoint")
        target = rows[at]
        try:
            old = self.store.load_entries(target["n"])
        except (OSError, ValueError, zlib.error):
            raise Refused("Nothing was restored: that checkpoint could not "
                          "be read.", "unreadable") from None
        touched: set[str] = set()
        outside: set[str] = set()
        for row in rows[at + 1:]:
            try:
                changed = self.store.load_changed(row["n"])
            except (OSError, ValueError, zlib.error):
                raise Refused("Nothing was restored: a later checkpoint "
                              "could not be read.", "unreadable") from None
            (touched if row.get("seg") in (TURN, RESTORE)
             else outside).update(changed)
        got = self.scan(budget=False)
        if isinstance(got, Skipped):
            raise Refused("Nothing was restored: " + got.note[0].lower()
                          + got.note[1:], "too_large")
        last = self._last_entries() or {}
        outside.update(diff_paths(last, got.entries))
        plan = sorted(p for p in touched
                      if not same(old.get(p), got.entries.get(p)))
        # Two planned names this volume holds as one file (they differ
        # only in case or accents: a rename between them): putting one
        # back would remove the other.
        twins = _twins(plan, self.fold)
        if twins is not None:
            twin, p = twins
            how = ("their accents are written differently"
                   if unicodedata.normalize("NFC", twin)
                   == unicodedata.normalize("NFC", p)
                   else "their names differ only in case")
            raise Refused(
                f"Nothing was restored: the agent's turns renamed a file "
                f"between {twin} and {p}, two names this disk holds as one "
                f"file ({how}), so a restore cannot put back one name "
                "without removing the other.", "renamed")
        # A file the checkpoint lacks is removed only when it was surely
        # made after it: one its listing hid, or one that cannot be
        # dated, may have been there all along, and is kept.
        try:
            since, hidden = self.store.load_seen(target["n"])
        except (OSError, ValueError, zlib.error):
            since, hidden = 0, None
        # Names the checkpoint held, by case-folded NFC form: a removal
        # is gated on what the disk shows about them, never the probes.
        held: dict[str, list[str]] = {}
        for q in old:
            held.setdefault(ident(q, True), []).append(q)
        kept = []
        for p in plan:
            if old.get(p) is None:
                why = _alias_why(self.root, p,
                                 held.get(ident(p, True), ())) or why_kept(
                    self.root, p, since, hidden, self.birth, self.fold)
                if why:
                    kept.append((p, why))
        if kept:
            keep = {p for p, _why in kept}
            plan = [p for p in plan if p not in keep]
        if not plan:
            raise Refused(("Nothing to restore: every file it would change "
                           "is one it keeps." if kept else
                           "Nothing to restore: the files already match "
                           "that checkpoint.") + _kept_note(kept), "nothing")
        # ``files`` counts every path the confirm named, kept ones too: the
        # page cannot always tell which of the agent's new files a restore
        # keeps, and says "Remove if new" for those.
        if files is not None and files != len(plan) + len(kept):
            raise Refused("Nothing was restored: the files changed since "
                          "you looked. Look again.", "stale")
        conflicts = [p for p in plan if p in outside]
        if conflicts:
            raise Refused(
                f"Nothing was restored: {_count(len(conflicts), 'file')} "
                f"changed outside the agent's turns: {_named(conflicts)}.",
                "changed")
        big = [p for p in plan
               if (old.get(p) is not None and old[p].k == "b")
               or (got.entries.get(p) is not None
                   and got.entries[p].k == "b")]
        if big:
            raise Refused(
                f"Nothing was restored: {_count(len(big), 'file')} too "
                f"large to keep a copy of: {_named(big)}.", "too_large")
        ops = [Op(p, got.entries.get(p), old.get(p),
                  aliases=[q for q in held.get(ident(p, True), ())
                           if q != p] if old.get(p) is None else [])
               for p in plan]
        # Each path is looked at once more; what is wrong is said as it
        # is, without claiming who changed it.
        for op in ops:
            if not path_ok(op.path):
                raise Refused(f"Nothing was restored: {op.path} is not a "
                              "path a restore may write.", "changed")
            try:
                now = probe(self.root, op.path)
            except Unsafe:
                raise Refused(
                    f"Nothing was restored: a folder on the way to "
                    f"{op.path} is now a link or a file, so a restore "
                    "cannot reach it safely.", "changed") from None
            if now == "dir":
                raise Refused(
                    f"Nothing was restored: {op.path} was "
                    f"{_what(op.to)} at that checkpoint and is now a "
                    "folder.", "changed")
            if now == "other":
                raise Refused(
                    f"Nothing was restored: {op.path} is now neither a "
                    "file, a link nor a folder.", "changed")
            if not same(now, op.frm):
                raise Refused(
                    f"Nothing was restored: {op.path} changed while the "
                    "restore was being prepared. Look again.", "changed")
        for op in ops:
            if op.to is not None and op.to.k == "f" \
                    and not self.store.has_object(op.to.d):
                raise Refused("Nothing was restored: part of that "
                              "checkpoint is missing.", "unreadable")
        return Prepared(target, got, ops, kept=kept)

    def apply(self, prep: Prepared,
              on_pre: Callable[[str], None] | None = None, *,
              close: bool = True, command_id: str = "") -> Restored:
        """Carry out a prepared restore. All or nothing: any failure
        rolls back what was done and raises :class:`Refused` with
        "Nothing was restored: ...". Returns what to log. ``on_pre`` is
        called with the recovery checkpoint's id once it is saved and
        before anything is written, so the keeper logs it first: Undo is
        then offered whatever happens next. ``close=False`` keeps the
        journal after success until :meth:`close_restore`, for a caller
        that logs the restore first (the keeper)."""
        pre_id = _new_id()
        prev = self._last_entries()
        row = self.store.save_state(prep.pre, PRE, checkpoint_id=pre_id,
                                    ts=self.wall(), prev_entries=prev)
        self._last = (row["n"], prep.pre.entries)
        if on_pre is not None:
            on_pre(pre_id)
        tag = secrets.token_hex(4)
        for i, op in enumerate(prep.ops):
            op.tmp = f"{TMP_PREFIX}{tag}-{i}"
        journal = {"target": prep.target["id"], "pre": pre_id,
                   "command_id": command_id,
                   "ops": [{"path": op.path,
                            "from": op.frm.pack() if op.frm else None,
                            "to": op.to.pack() if op.to else None,
                            "tmp": op.tmp} for op in prep.ops],
                   "dirs": []}
        try:
            self.store._write(self.store.journal_file,
                              json.dumps(journal).encode("utf-8",
                                                         "surrogatepass"),
                              sync_dir=True)
        except OSError as exc:
            # No working file has changed yet: no journal, no restore.
            try:
                os.unlink(self.store.journal_file)
            except OSError:
                pass
            raise Refused("Nothing was restored: the restore's record "
                          f"could not be saved ({exc.strerror or exc}).",
                          "failed") from None
        done: list[Op] = []
        made: list[str] = []
        try:
            # Stage every new file in full beside its target.
            for op in prep.ops:
                if op.to is not None:
                    self._stage(op, made)
            if made:
                journal["dirs"] = made
                self.store._write(self.store.journal_file, json.dumps(
                    journal).encode("utf-8", "surrogatepass"), sync_dir=True)
            # Removals first, then the renames.
            order = [op for op in prep.ops if op.to is None] + \
                [op for op in prep.ops if op.to is not None]
            for op in order:
                if self._before_apply is not None:
                    self._before_apply(op.path)
                now = probe(self.root, op.path)
                if isinstance(now, str) or not same(now, op.frm):
                    raise Refused(f"Nothing was restored: {op.path} changed "
                                  "while the restore ran.", "changed")
                if op.to is None and op.aliases:
                    # Looked at on the disk at the moment of the unlink.
                    why = _alias_why(self.root, op.path, op.aliases)
                    if why is not None:
                        raise Refused(
                            f"Nothing was restored: {op.path} and "
                            f"{why.split(':', 1)[1]} may be one file on this "
                            "disk, so it was not removed.", "renamed")
                # Counted as done before it is tried: a rename that
                # went through and an fsync after it that failed must
                # still be rolled back (the rollback looks at the disk,
                # so a path that never changed is left alone).
                done.append(op)
                self._put(op)
            # Check, then record the result.
            entries = dict(prep.pre.entries)
            for op in prep.ops:
                now = probe(self.root, op.path)
                if isinstance(now, str) or not same(now, op.to):
                    raise Refused(f"Nothing was restored: {op.path} did not "
                                  "come out as the checkpoint has it.",
                                  "failed")
                if now is None:
                    entries.pop(op.path, None)
                else:
                    entries[op.path] = now
            # The result is recorded inside the guarded part: a store
            # that cannot save it rolls the files back too.
            snap = Snapshot(entries, time.time_ns())
            row = self.store.save_state(snap, RESTORED, checkpoint_id="",
                                        ts=self.wall(),
                                        prev_entries=prep.pre.entries,
                                        of=pre_id)
        except BaseException as exc:
            self.store._index = None  # reread: a failed save may be half in
            self._last = None
            left, stuck = self._rollback(prep.ops, done, made)
            if not stuck:
                try:
                    os.unlink(self.store.journal_file)
                except OSError:
                    pass
            # A path the rollback could not write keeps the journal: the
            # next restore, or the next keeper, tries it again.
            tail = _rollback_note(left, stuck)
            if stuck:
                # Some files hold what the restore wrote: "Nothing was
                # restored" would be untrue.
                head = "The restore failed part way: "
                if isinstance(exc, Refused):
                    why = exc.message.removeprefix("Nothing was restored: ")
                elif isinstance(exc, OSError):
                    why = (exc.strerror or str(exc)) + "."
                else:
                    why = f"{exc}."
                raise Refused(head + why + tail, "partial") from exc
            if isinstance(exc, Refused):
                exc.message += tail
                raise exc
            if isinstance(exc, Unsafe):
                raise Refused(f"Nothing was restored: a folder on the way to "
                              f"{exc} is now a symlink or a file." + tail,
                              "changed") from exc
            if isinstance(exc, OSError):
                why = exc.strerror or str(exc)
                raise Refused(f"Nothing was restored: {why}." + tail,
                              "failed") from exc
            raise
        self._last = (row["n"], entries)
        # Without ``close``, the journal stays until the keeper has logged
        # the restore's events (close_restore): a keeper that dies before
        # then leaves it to the next one, which finds the result saved
        # and logs them.
        self._clear(prep.ops, [])
        if close:
            self.close_restore()
        self._prune()
        paths = sorted(op.path for op in prep.ops)
        try:
            changes = self._changes(paths, prep.pre.entries, entries,
                                    cause=RESTORE,
                                    checkpoint_id=prep.target["id"])
        except Exception:  # the files are restored: say so, plainly
            logger.exception("describing a restore's changes")
            changes = {"files": [{"path": p, "kind": "modify"}
                                 for p in paths[:LIST_MAX]],
                       "cause": RESTORE, "checkpoint_id": prep.target["id"]}
        return Restored(pre_id, len(prep.ops), changes, prep.ops,
                        kept=list(prep.kept))

    def _stage(self, op: Op, made: list[str]) -> None:
        to = op.to
        assert to is not None
        pfd, _name = _open_parent(self.root, op.path, create=True, made=made)
        try:
            if to.k == "l":
                os.symlink(to.d, op.tmp, dir_fd=pfd)
                return
            data = self.store.get_object(to.d)
            fd = os.open(op.tmp, _NEW_FLAGS, 0o600, dir_fd=pfd)
            try:
                _write_all(fd, data)
                os.fchmod(fd, to.mode)
                os.fsync(fd)
            finally:
                os.close(fd)
        finally:
            os.close(pfd)

    def _put(self, op: Op) -> None:
        pfd, name = _open_parent(self.root, op.path)
        try:
            if op.to is None:
                os.unlink(name, dir_fd=pfd)
            else:
                os.replace(op.tmp, name, src_dir_fd=pfd, dst_dir_fd=pfd)
            os.fsync(pfd)
        finally:
            os.close(pfd)

    def _write_entry(self, rel: str, entry: Entry | None) -> None:
        """Put ``entry`` at ``rel`` (None removes it), through a
        temporary file and a rename."""
        if entry is None:
            pfd, name = _open_parent(self.root, rel)
            try:
                os.unlink(name, dir_fd=pfd)
                os.fsync(pfd)  # the removal survives a power loss
            except FileNotFoundError:
                pass
            finally:
                os.close(pfd)
            return
        op = Op(rel, None, entry, f"{TMP_PREFIX}back-{secrets.token_hex(4)}")
        try:
            self._stage(op, [])
            self._put(op)
        except BaseException:
            # Its own copy goes: a rollback tried again on a full disk
            # must not leave one more each time.
            self._clear([op], [])
            raise

    def _rollback(self, ops: list[Op], done: list[Op],
                  made: list[str]) -> tuple[list[str], list[str]]:
        """Undo ``done`` (each path back to its ``frm``), remove staged
        files and made folders. Returns the paths left as they are
        (changed by someone else since, or could not be written), and of
        those the ones that could not be written."""
        left: list[str] = []
        stuck: list[str] = []
        for op in reversed(done):
            try:
                now = probe(self.root, op.path)
                if not isinstance(now, str) and same(now, op.frm):
                    continue
                if isinstance(now, str) or not same(now, op.to):
                    # Written by someone else since the restore wrote
                    # it: theirs stays, and is named.
                    left.append(op.path)
                    continue
                self._write_entry(op.path, op.frm)
            except (OSError, Unsafe):
                logger.exception("rolling back %s", op.path)
                left.append(op.path)
                stuck.append(op.path)
        self._clear(ops, made)
        return left, stuck

    def _clear(self, ops: Iterable[Op], made: list[str]) -> None:
        for op in ops:
            if not op.tmp:
                continue
            try:
                pfd, _name = _open_parent(self.root, op.path)
            except (OSError, Unsafe):
                continue
            try:
                os.unlink(op.tmp, dir_fd=pfd)
            except OSError:
                pass
            finally:
                os.close(pfd)
        for rel in sorted(made, key=len, reverse=True):
            try:
                pfd, name = _open_parent(self.root, rel)
            except (OSError, Unsafe):
                continue
            try:
                os.rmdir(name, dir_fd=pfd)
            except OSError:
                pass
            finally:
                os.close(pfd)

    def recover(self) -> str | None:
        """Roll back a restore that did not finish (a keeper that died
        in it, or a rollback that could not write). Returns the sentence
        to tell the person, or None when there was nothing to do.

        Once the folder has a later state (a turn ran since), rolling
        back would mix the restore's files with the turn's: the files
        are then left as they are, and the person is told which ones
        the restore had changed."""
        self.recovered_command = ""
        try:
            journal = json.loads(self.store.journal_file.read_bytes())
        except FileNotFoundError:
            return None
        except (OSError, ValueError):
            journal = None
        if isinstance(journal, dict):
            # The restore's command, so the keeper can log its result.
            self.recovered_command = str(journal.get("command_id") or "")
        if not isinstance(journal, dict):
            try:
                os.unlink(self.store.journal_file)
            except OSError:
                pass
            return ("A restore did not finish, and its record could not be "
                    "read. Check the files the agent changed.")
        ops = []
        for raw in journal.get("ops") or []:
            try:
                ops.append(Op(str(raw["path"]),
                              Entry.unpack(raw["from"]) if raw["from"] else None,
                              Entry.unpack(raw["to"]) if raw["to"] else None,
                              str(raw.get("tmp") or "")))
            except (KeyError, TypeError, ValueError):
                continue
        made = [str(d) for d in journal.get("dirs") or []]
        rows = self.store.rows()
        pre = next((r for r in rows if r.get("id") == journal.get("pre")),
                   None)
        after = [] if pre is None else [r for r in rows if r["n"] > pre["n"]]
        if after and after[0].get("kind") == RESTORED \
                and after[0].get("of") == journal.get("pre"):
            # The restore's own result is saved: it finished, and the
            # keeper stopped before it removed the journal or said so.
            return self._finished(journal, ops, pre, after[0])
        later = pre is None or bool(after)
        if later:
            changed = []
            for op in ops:
                try:
                    now = probe(self.root, op.path) if path_ok(op.path) \
                        else None
                except Unsafe:
                    continue
                if (now is None and op.to is None) \
                        or (isinstance(now, Entry) and same(now, op.to)):
                    changed.append(op.path)
            self._clear(ops, [])
            try:
                os.unlink(self.store.journal_file)
            except OSError:
                pass
            msg = ("A restore did not finish, and the folder has been worked "
                   "on since, so it was not undone: the files are left as "
                   "they are.")
            if changed:
                msg += (f" {_count(len(changed), 'file')} still as the "
                        f"restore wrote {'it' if len(changed) == 1 else 'them'}"
                        f": {_named(changed)}.")
            return msg
        left: list[str] = []
        stuck: list[str] = []
        for op in reversed(ops):
            if not path_ok(op.path):
                continue
            try:
                now = probe(self.root, op.path)
            except Unsafe:
                left.append(op.path)
                continue
            if not isinstance(now, str) and same(now, op.frm):
                continue
            if not isinstance(now, str) and same(now, op.to):
                try:
                    self._write_entry(op.path, op.frm)
                except (OSError, Unsafe):
                    stuck.append(op.path)
                continue
            left.append(op.path)
        self._clear(ops, made)
        if stuck:
            # Kept: the next restore, turn or keeper start tries again.
            return (f"A restore did not finish, and {_count(len(stuck), 'file')}"
                    f" could not be put back yet: {_named(stuck)}. It is "
                    "tried again before the next turn or restore.")
        try:
            os.unlink(self.store.journal_file)
        except OSError:
            pass
        msg = ("A restore did not finish. The files were put back as they "
               "were before it.")
        if left:
            msg += (f" {_count(len(left), 'file')} had changed since and "
                    f"were left as they are: {_named(left)}.")
        return msg

    def _finished(self, journal: dict, ops: list[Op], pre: dict,
                  result: dict) -> str:
        """A restore whose result was saved before its keeper stopped:
        ``self.finished`` holds what the keeper logs for it (its changes,
        and the Undo checkpoint); the journal stays until it has
        (close_restore)."""
        self._clear(ops, [])
        paths = sorted(op.path for op in ops)
        try:
            changes = self._changes(
                paths, self.store.load_entries(pre["n"]),
                self.store.load_entries(result["n"]), cause=RESTORE,
                checkpoint_id=str(journal.get("target") or ""))
        except Exception:  # the files are restored: say so, plainly
            logger.exception("describing a finished restore's changes")
            changes = {"files": [], "cause": RESTORE,
                       "checkpoint_id": str(journal.get("target") or ""),
                       "more": len(paths)}
        self.finished = {"target": str(journal.get("target") or ""),
                         "pre": str(journal.get("pre") or ""),
                         "files": len(paths), "changes": changes}
        return (f"A restore finished, and its keeper stopped or could not "
                f"save its outcome before closing its record: "
                f"{_count(len(paths), 'file')} restored. Undo this restore "
                "is offered as usual.")

    def close_restore(self) -> None:
        """A finished restore's events are logged: its journal goes."""
        self.finished = None
        try:
            os.unlink(self.store.journal_file)
        except OSError:
            pass

    def sweep(self) -> None:
        try:
            sweep(self.home, self.session_key, self.wall())
        except OSError:
            logger.exception("sweeping old checkpoints")
