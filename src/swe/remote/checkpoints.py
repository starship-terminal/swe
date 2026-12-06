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
import os
import secrets
import shutil
import stat
import subprocess
import time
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
_READ_FLAGS = (os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
               | getattr(os, "O_CLOEXEC", 0))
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
    return all(p and p not in (".", "..") and p not in VCS_PARTS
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


def _utf8(raw: bytes) -> str | None:
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return None


def list_paths(root: str, deadline: float, max_files: int,
               clock: Callable[[], float] = time.monotonic
               ) -> tuple[list[str] | None, str | None]:
    """The paths a checkpoint holds, or ``(None, reason)``. Git's view in
    a work tree (tracked, and untracked but not ignored), a walk that
    never enters a symlink elsewhere."""
    left = None if deadline == float("inf") \
        else max(0.05, deadline - clock())
    try:
        proc = subprocess.run(
            ["git", "-c", "core.fsmonitor=false", "-C", root, "ls-files",
             "-z", "--cached", "--others", "--exclude-standard"],
            capture_output=True, timeout=left, check=False,
            env={**os.environ, "GIT_OPTIONAL_LOCKS": "0",
                 "GIT_TERMINAL_PROMPT": "0"})
    except subprocess.TimeoutExpired:
        return None, "time"
    except OSError:
        proc = None
    if proc is not None and proc.returncode == 0:
        out: set[str] = set()
        for raw in proc.stdout.split(b"\x00"):
            if not raw:
                continue
            rel = _utf8(raw)
            if rel is None or not path_ok(rel):
                continue
            out.add(rel)
            if len(out) > max_files:
                return None, "files"
        return sorted(out), None
    return _walk(root, deadline, max_files, clock)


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
          clock: Callable[[], float]) -> tuple[list[str] | None, str | None]:
    out: list[str] = []
    stack = [""]
    while stack:
        if clock() > deadline:
            return None, "time"
        rel_dir = stack.pop()
        try:
            fd = _open_dir(root, rel_dir)
        except (OSError, Unsafe):
            continue
        try:
            with os.scandir(fd) as it:
                items = [(d.name, d.is_dir(follow_symlinks=False),
                          d.is_file(follow_symlinks=False) or d.is_symlink())
                         for d in it]
        except OSError:
            continue
        finally:
            os.close(fd)
        for name, is_dir, is_file in items:
            rel = f"{rel_dir}/{name}" if rel_dir else name
            if not path_ok(rel):
                continue
            if is_dir:
                if name not in SKIP_DIRS:
                    stack.append(rel)
            elif is_file:
                out.append(rel)
                if len(out) > max_files:
                    return None, "files"
    return sorted(out), None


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
    t: int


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


@dataclass
class Prepared:
    target: dict           # the index row of the checkpoint restored to
    pre: Snapshot
    ops: list[Op]
    by: str = ""


@dataclass
class Restored:
    pre_id: str
    files: int
    changes: dict          # the changes.updated data
    ops: list[Op] = field(default_factory=list)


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
        for d in (self.dir, self.objects, self.states):
            os.makedirs(d, mode=0o700, exist_ok=True)

    # -- small atomic files ----------------------------------------

    @staticmethod
    def _write(path: Path, data: bytes) -> None:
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
                   prev_entries: dict[str, Entry] | None) -> dict:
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
                "changed": changed, "t": snap.t}
        self._write(self._state_path(n), zlib.compress(
            json.dumps(body, separators=(",", ":")).encode(
                "utf-8", "surrogatepass"), 3))
        row = {"n": n, "id": checkpoint_id, "kind": kind, "turn": turn,
               "ts": ts, "seg": seg, "files": len(snap.entries)}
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
    """Whether a keeper holds the session with this slug: its lock in
    ``data/remote/keepers/<slug>`` is taken (the same slug names both
    folders)."""
    folder = remote_dir_for(home) / "keepers" / slug
    if not folder.is_dir():
        return False
    try:
        fd = os.open(folder / "keeper.lock", os.O_RDWR | os.O_CREAT, 0o600)
    except OSError:
        return True  # cannot tell: keep it
    try:
        import fcntl
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return True
        fcntl.flock(fd, fcntl.LOCK_UN)
        return False
    finally:
        os.close(fd)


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
    if len(lines) <= DIFF_MAX_LINES:
        text = "\n".join(lines)
        if len(text) <= DIFF_MAX_CHARS:
            out["diff"] = text
    return out


# ---------------------------------------------------------------------
# One session's checkpoints, as the keeper uses them


def _new_id() -> str:
    return "cp-" + secrets.token_hex(6)


def _count(n: int, one: str, many: str | None = None) -> str:
    return f"{n} {one if n == 1 else (many or one + 's')}"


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
        self._cache: dict[str, Entry] | None = None
        self._last: tuple[int, dict[str, Entry]] | None = None
        self._pending: tuple[str, Snapshot] | None = None
        # The open turn's before state: (turn id, checkpoint id, entries).
        self._before: tuple[str, str, dict[str, Entry]] | None = None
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

    def scan(self, *, budget: bool = True) -> Snapshot | Skipped:
        """A snapshot of the folder as it is now, its new contents
        stored. With ``budget`` it gives up (``Skipped``) past the time
        or byte budget; never past ``max_files`` either way."""
        if not os.path.isdir(self.root):
            return Skipped("missing", "No checkpoint: the working folder "
                           "is gone.")
        start = self.clock()
        deadline = start + self.budget_s if budget else float("inf")
        paths, why = list_paths(self.root, deadline, self.max_files,
                                self.clock)
        if paths is None:
            return self._skip(why or "time")
        self.store.ensure()
        cache = self._cache_map()
        t = time.time_ns()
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
        return Snapshot(entries, t)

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
        self._before = (turn_id, cid, snap.entries)
        self._prune()
        return True

    def drop_before(self) -> None:
        self._pending = None

    def after_turn(self, turn_id: str) -> dict | None:
        """Take the snapshot a turn ended with. Returns the
        ``changes.updated`` data when the turn changed anything, else
        None. A turn with no ``before`` state saves nothing: its changes
        count as made outside a turn."""
        before, self._before = self._before, None
        if before is None or before[0] != turn_id:
            return None
        _turn, cid, old = before
        try:
            got = self.scan(budget=False)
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
        if not changed:
            return None
        return self._changes(changed, old, got.entries, cause=TURN,
                             checkpoint_id=cid)

    def _changes(self, changed: list[str], old: dict[str, Entry],
                 new: dict[str, Entry], *, cause: str,
                 checkpoint_id: str) -> dict:
        files = []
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
            if (a is not None and a.k == "b") or (b is not None and b.k == "b"):
                item["big"] = True
            elif (a is None or a.k == "f") and (b is None or b.k == "f") \
                    and self.clock() < budget_end \
                    and max(a.size if a else 0, b.size if b else 0) \
                    <= COUNT_MAX_BYTES:
                # Past the budget nothing more is read: the rest of the
                # files are listed without counts or diffs.
                want = i < DIFF_FILES
                try:
                    stats = file_diff(
                        path,
                        self.store.get_object(a.d) if a is not None else None,
                        self.store.get_object(b.d) if b is not None else None,
                        want_text=want)
                except (OSError, zlib.error):
                    stats = {}
                text = stats.pop("diff", None)
                if text is not None:
                    clean = _redact_secrets(text)
                    # A redaction that took whole lines away would leave
                    # hunk counts that lie: no diff then, only counts.
                    text = clean if clean.count("\n") == text.count("\n") \
                        else None
                item.update(stats)
                if text is not None and diff_chars + len(text) \
                        <= EVENT_DIFF_CHARS:
                    item["diff"] = text
                    diff_chars += len(text)
            files.append(item)
        out: dict = {"files": files, "cause": cause,
                     "checkpoint_id": checkpoint_id}
        if len(changed) > LIST_MAX:
            out["more"] = len(changed) - LIST_MAX
        return out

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
        if not plan:
            raise Refused("Nothing to restore: the files already match that "
                          "checkpoint.", "nothing")
        if files is not None and files != len(plan):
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
        ops = [Op(p, got.entries.get(p), old.get(p)) for p in plan]
        bad = []
        for op in ops:
            if not path_ok(op.path):
                bad.append(op.path)
                continue
            try:
                now = probe(self.root, op.path)
            except Unsafe:
                bad.append(op.path)
                continue
            if isinstance(now, str) or not same(now, op.frm):
                bad.append(op.path)
        if bad:
            raise Refused(
                f"Nothing was restored: {_count(len(bad), 'file')} changed "
                f"outside the agent's turns: {_named(bad)}.", "changed")
        for op in ops:
            if op.to is not None and op.to.k == "f" \
                    and not self.store.has_object(op.to.d):
                raise Refused("Nothing was restored: part of that "
                              "checkpoint is missing.", "unreadable")
        return Prepared(target, got, ops)

    def apply(self, prep: Prepared) -> Restored:
        """Carry out a prepared restore. All or nothing: any failure
        rolls back what was done and raises :class:`Refused` with
        "Nothing was restored: ...". Returns what to log."""
        pre_id = _new_id()
        prev = self._last_entries()
        row = self.store.save_state(prep.pre, PRE, checkpoint_id=pre_id,
                                    ts=self.wall(), prev_entries=prev)
        self._last = (row["n"], prep.pre.entries)
        tag = secrets.token_hex(4)
        for i, op in enumerate(prep.ops):
            op.tmp = f"{TMP_PREFIX}{tag}-{i}"
        journal = {"target": prep.target["id"], "pre": pre_id,
                   "ops": [{"path": op.path,
                            "from": op.frm.pack() if op.frm else None,
                            "to": op.to.pack() if op.to else None,
                            "tmp": op.tmp} for op in prep.ops],
                   "dirs": []}
        self.store._write(self.store.journal_file,
                          json.dumps(journal).encode("utf-8",
                                                     "surrogatepass"))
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
                    journal).encode("utf-8", "surrogatepass"))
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
                                        prev_entries=prep.pre.entries)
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
            if isinstance(exc, Refused):
                if left:
                    exc.message += f" Left as they were: {_named(left)}."
                raise exc
            if isinstance(exc, Unsafe):
                msg = (f"Nothing was restored: a folder on the way to "
                       f"{exc} is now a symlink or a file.")
                if left:
                    msg += f" Left as they were: {_named(left)}."
                raise Refused(msg, "changed") from exc
            if isinstance(exc, OSError):
                why = exc.strerror or str(exc)
                msg = f"Nothing was restored: {why}."
                if left:
                    msg += f" Left as they were: {_named(left)}."
                raise Refused(msg, "failed") from exc
            raise
        self._last = (row["n"], entries)
        try:
            os.unlink(self.store.journal_file)
        except OSError:
            pass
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
        return Restored(pre_id, len(prep.ops), changes, prep.ops)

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
            except FileNotFoundError:
                pass
            finally:
                os.close(pfd)
            return
        op = Op(rel, None, entry, f"{TMP_PREFIX}back-{secrets.token_hex(4)}")
        self._stage(op, [])
        self._put(op)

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
        """Roll back a restore a dead keeper left half done. Returns the
        sentence to log, or None when there was nothing to do."""
        try:
            journal = json.loads(self.store.journal_file.read_bytes())
        except FileNotFoundError:
            return None
        except (OSError, ValueError):
            journal = None
        if not isinstance(journal, dict):
            try:
                os.unlink(self.store.journal_file)
            except OSError:
                pass
            return ("A restore was interrupted when the session's keeper "
                    "stopped, and its record could not be read. Check the "
                    "files the agent changed.")
        ops = []
        for raw in journal.get("ops") or []:
            try:
                ops.append(Op(str(raw["path"]),
                              Entry.unpack(raw["from"]) if raw["from"] else None,
                              Entry.unpack(raw["to"]) if raw["to"] else None,
                              str(raw.get("tmp") or "")))
            except (KeyError, TypeError, ValueError):
                continue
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
        self._clear(ops, [str(d) for d in journal.get("dirs") or []])
        if stuck:
            # Kept: the next restore or keeper start tries these again.
            return ("A restore was interrupted when the session's keeper "
                    f"stopped, and {_count(len(stuck), 'file')} could not "
                    f"be put back yet: {_named(stuck)}. It is tried again "
                    "before the next restore and when the keeper starts.")
        try:
            os.unlink(self.store.journal_file)
        except OSError:
            pass
        msg = ("A restore was interrupted when the session's keeper "
               "stopped. The files were put back as they were before it.")
        if left:
            msg += (f" {_count(len(left), 'file')} had changed since and "
                    f"were left as they are: {_named(left)}.")
        return msg

    def sweep(self) -> None:
        try:
            sweep(self.home, self.session_key, self.wall())
        except OSError:
            logger.exception("sweeping old checkpoints")
