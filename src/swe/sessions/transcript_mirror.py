"""A local copy of Claude Code and Codex transcripts, kept past the
harnesses' own retention (#1918).

Both harnesses are meant to delete transcripts after about 30 days. This
module copies each one into ``~/.swe/data/transcripts/`` while it still
exists, so the session stays listed and readable afterwards. Claude Code
does not always prune, so a pass also *hands over* a transcript nothing
has written to for ``handover_days`` (30 by default, ``mirror.json``):
once its copy is proven identical, the harness's file is removed and
swe's copy is the only one (:func:`_handover`). ``swe session restore``
puts one back.

Layout keeps the source's structure::

    transcripts/claude/<project-slug>/<uuid>.jsonl
    transcripts/claude/<project-slug>/<uuid>/subagents/<agent>.jsonl
    transcripts/codex/<path under sessions/ or archived_sessions/>
    transcripts/accounts/<vendor>/<account id>/<same, per SWE account home>
    transcripts/manifest.json     what was copied from where
    transcripts/mirror.json       the on/off switch and the last pass

Rules that keep user data safe, in the order they matter:

- **A mirror copy is never deleted by a pass.** Not when its source
  disappears (that is the feature), not when a copy fails, not to make
  room. The one thing a pass removes is its own half-written temp file.
  :func:`purge` is the only code that deletes a copy: one session the
  user named, whose source is gone, only the files the manifest ties to
  it, never through a symlink (``swe session mirror --purge=<id>``).
  Handover never touches anything under the mirror root.
- **A harness transcript is deleted only by a handover, and only when
  swe provably holds the same bytes.** Per file, every one of these must
  hold, or the file stays and the reason is counted: the harness is in
  :data:`MIRRORED`; the file is a regular file (not a symlink) inside a
  :class:`Root`, with no symlink on its path; it is a session's own
  transcript, named so ``swe session restore`` finds it (a Claude
  ``<project>/<session uuid>.jsonl``, a Codex rollout with a thread
  uuid); its mtime is older than
  ``handover_days``; the manifest entry for its copy records exactly this
  source path, harness and stat (``ino``, ``size``, ``mtime_ns``), and was
  not restored within ``handover_days``; the copy is a plain file inside
  the mirror; the SHA-256 of the source equals that of the copy's plain
  bytes (a zstd frame is decoded); the source's stat did not move while
  it was hashed, nor between the hash and the unlink; and no process has
  it open. "Open" is asked of ``lsof`` (macOS ships it); when ``lsof`` is
  missing or answers with an error, a Claude session is still checked
  against Claude Code's live-session registry (``<home>/sessions/*.json``
  with a live ``pid``) and a Codex rollout is kept, since Codex holds its
  rollout open with no registry to ask. A Claude session goes together
  with every ``*.jsonl`` in its ``<id>/subagents/`` folder, all or none;
  the two folders are then removed only if empty (``rmdir``, never a tree
  delete). The pass unlinks, never ``rmtree``s; an error on one file
  skips that file. A pass whose manifest could not be read hands nothing
  over. The entry records ``handed_over_at``, and the copy is an orphan
  from then on: the same pass compresses it.
- **A restore never overwrites.** :func:`restore` puts a copy back at
  the source path the manifest recorded, only when nothing is there, and
  its last step is a hard link that fails if a file appeared meanwhile.
- **A copy is a clone where it can be.** On APFS ``clonefile(2)`` makes a
  copy-on-write clone: no bytes move, no extra disk is used while the
  source exists, and the blocks outlive the source. Anywhere else (or on
  any error) the file is streamed.
- **A copy is atomic.** Bytes go to a temp name beside the target, are
  synced, then renamed over it, so a crash leaves the old copy or the new
  one and never half a file.
- **A shrinking source cannot erase history.** When the source is now
  smaller than the copy it would replace, the old copy is kept first as a
  hard link named ``<file>.shrunk-<mtime_ns>`` (not ``.jsonl``, so nothing
  lists or indexes it).
- **A copy keeps its source's mtime**, because a session's timestamp is
  its transcript's mtime and a mirrored row must sort where it did.
- **Only the manifest says which source a copy came from.** Losing it
  loses no transcript: the next pass copies again, and the read side
  falls back to the files themselves.

Mirroring rides :func:`swe.sessions.search_writer.sources`, the one
enumeration the search indexer also uses, so a pass costs no extra
directory walk: it is handed that list. That list leaves Claude Code's
subagent transcripts out (search never indexes them), so the pass adds
them itself: one ``scandir`` of each Claude session's
``<uuid>/subagents/`` folder (:func:`_subagent_sources`). Codex has no
such folder: a spawned thread is a rollout of its own, already listed.
Nothing in this module reads a transcript's bytes except the copy itself
and the handover's hash, so no value derived from here goes into
``parse_cache``.
"""

from __future__ import annotations

import contextlib
import errno
import hashlib
import json
import os
import re
import stat as stat_mod
import sys
import uuid
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

from swe.paths import (
    account_homes_for,
    atomic_write_text,
    locked_beside,
    swe_dir_for,
    transcripts_dir_for,
)

# The harnesses that prune their own transcripts. The rest keep theirs.
MIRRORED = ("claude", "codex")

MANIFEST_FILE = "manifest.json"
STATE_FILE = "mirror.json"
MANIFEST_VERSION = 1
# The manifest is rewritten after this many copies, so a pass killed
# midway has recorded most of what it did (an unrecorded copy is only
# copied again, never lost).
FLUSH_EVERY = 100
SHRUNK_SUFFIX = ".shrunk-"
# The folder Claude Code keeps a session's subagent transcripts in:
# ``<project>/<session id>/subagents/<agent>.jsonl``.
SUBAGENTS = "subagents"
# A transcript nothing has written to for this many days is handed over:
# swe keeps the copy and removes the harness's file (:func:`_handover`).
HANDOVER_DAYS = 30
DAY_S = 86400
# ``lsof`` is asked about this many files per run, well under ARG_MAX.
LSOF_BATCH = 200
LSOF_TIMEOUT_S = 60


class MirrorBusy(Exception):
    """Another pass holds the mirror lock and ``wait`` was false."""


# -- layout --------------------------------------------------------------


@dataclass(frozen=True)
class Root:
    """One directory a harness keeps transcripts in, and where its
    copies go."""

    harness: str
    path: str  # resolved, as ``search_writer._walk`` resolves it
    prefix: str  # subdirectory of the mirror root
    account_home: str  # "" for the harness's own home
    home: str = ""  # the harness home directory this root sits in


def roots(home: Path) -> list[Root]:
    """Every transcript root :func:`search_writer.sources` walks for the
    mirrored harnesses, with its mirror prefix."""
    out: list[Root] = []

    def add(harness: str, homedir: Path, prefix: str, account: str, subdirs) -> None:
        for sub in subdirs:
            out.append(Root(harness, os.path.realpath(homedir / sub), prefix, account,
                            str(homedir)))

    add("claude", home / ".claude", "claude", "", ("projects",))
    add("codex", home / ".codex", "codex", "", ("sessions", "archived_sessions"))
    for vendor, subdirs in (("claude", ("projects",)),
                            ("codex", ("sessions", "archived_sessions"))):
        for account_home in account_homes_for(vendor, home):
            add(vendor, account_home, f"accounts/{vendor}/{account_home.parent.name}",
                str(account_home), subdirs)
    return out


def _mirror_rel(path: str, harness: str, table: list[Root],
                origin: str | None = None) -> tuple[str, str] | None:
    """``(mirror-relative path, account_home)`` for a resolved source
    path, or None when the harness is not mirrored. A file that sits
    outside every root (a symlink pointing elsewhere) goes under a folder
    named for a hash of its path, so two of them cannot collide, inside
    the mirror root of the harness home it was found in (``origin``), so
    it keeps its account."""
    if harness not in MIRRORED:
        return None
    for root in table:
        if root.harness == harness and path.startswith(root.path + os.sep):
            return f"{root.prefix}/{path[len(root.path) + 1:]}", root.account_home
    digest = hashlib.sha1(path.encode("utf-8", "surrogateescape")).hexdigest()[:12]
    name = os.path.basename(path)
    # Shaped so the listing's scans reach it: Claude only enters project
    # folders whose name starts with "-", and Codex globs `*/*/*/*.jsonl`
    # (dated) and `*.jsonl` (flat).
    prefix, account = harness, ""
    for root in table:
        if root.harness == harness and origin is not None and root.home == origin:
            prefix, account = root.prefix, root.account_home
            break
    if harness == "claude":
        return f"{prefix}/-external-{digest}/{name}", account
    return f"{prefix}/external/{digest}/0/{name}", account


# -- settings ------------------------------------------------------------


def _state_path(home: Path | None) -> Path:
    return transcripts_dir_for(home) / STATE_FILE


def load_state(home: Path | None = None) -> dict:
    """``{"enabled": bool, "last_pass": {...}}``. Mirroring is on until
    someone says ``--off``: it is a copy on local disk, and a machine
    that never opts in should still keep what it would lose."""
    try:
        data = json.loads(_state_path(home).read_text())
    except (OSError, ValueError):
        return {"enabled": True}
    return data if isinstance(data, dict) else {"enabled": True}


def is_enabled(home: Path | None = None) -> bool:
    return load_state(home).get("enabled") is not False


def _update_state(home: Path | None, change) -> dict:
    path = _state_path(home)
    _ensure_dir(path.parent, transcripts_dir_for(home))
    with locked_beside(path):
        data = load_state(home)
        change(data)
        atomic_write_text(path, json.dumps(data, indent=2, sort_keys=True) + "\n", private=True)
        return data


def set_enabled(home: Path | None, enabled: bool) -> None:
    _update_state(home, lambda data: data.update(enabled=bool(enabled)))


def _days_value(value) -> int | None:
    """A ``handover_days`` value as a whole number of days, or None when
    it is not one (a bool, a fraction, a string, negative)."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def handover_settings(home: Path | None = None) -> dict:
    """``{"enabled": bool, "days": int}``: whether a pass hands stale
    transcripts over, and after how many days without a write. On, at
    :data:`HANDOVER_DAYS`, until ``mirror.json`` says otherwise:
    ``"handover": false`` or ``"handover_days": 0`` turns it off. A
    ``handover_days`` that is not a whole number of days also reads as
    off: a setting swe cannot read never deletes anything."""
    state = load_state(home)
    raw = state.get("handover_days", HANDOVER_DAYS)
    days = _days_value(raw)
    enabled = state.get("handover") is not False and days is not None and days > 0
    return {"enabled": enabled, "days": days if days is not None else 0}


def set_handover(home: Path | None, *, enabled: bool | None = None,
                 days: int | None = None) -> dict:
    """Change the handover settings in ``mirror.json`` and return
    :func:`handover_settings`. ``days`` 0 turns it off. Turning it on
    while the stored days are 0 (or unreadable) restores the default."""
    if days is not None and _days_value(days) is None:
        raise ValueError("handover days must be a whole number of days, 0 or more")

    def change(data: dict) -> None:
        if days is not None:
            data["handover_days"] = days
        if enabled is not None:
            data["handover"] = bool(enabled)
            if enabled and not _days_value(data.get("handover_days", HANDOVER_DAYS)):
                data["handover_days"] = HANDOVER_DAYS

    _update_state(home, change)
    return handover_settings(home)


# -- manifest ------------------------------------------------------------


def manifest_path(home: Path | None = None) -> Path:
    return transcripts_dir_for(home) / MANIFEST_FILE


_manifest_cache: dict[str, tuple[tuple, dict]] = {}


def _manifest_signature(path: Path) -> tuple | None:
    try:
        st = path.stat()
    except OSError:
        return None
    return (st.st_ino, st.st_size, st.st_mtime_ns)


# Entry fields that must be numbers for a reader to use them. A value of
# another type reads as 0 (the stat then never matches, so a live source
# is copied again, which is what an unknown stat should mean).
_NUMERIC_FIELDS = ("ino", "mtime_ns", "size", "mirror_size", "plain_size", "copied_at",
                   "handed_over_at", "restored_at")


def _is_number(value) -> bool:
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and value == value and value not in (float("inf"), float("-inf")))


def _clean_entry(value) -> dict | None:
    """The entry as readers may use it, or None when it cannot be read: not
    an object, no ``source`` path string, no ``harness`` string, or an
    ``account_home`` that is not a string. Wrong-typed numbers read as 0."""
    if not isinstance(value, dict):
        return None
    if not isinstance(value.get("source"), str) or not value["source"]:
        return None
    if not isinstance(value.get("harness"), str):
        return None
    account = value.get("account_home")
    if account is not None and not isinstance(account, str):
        return None
    clean = dict(value)
    clean["account_home"] = account or ""
    compressed = clean.get("compressed")
    if compressed is not None and compressed != "zstd":
        clean.pop("compressed", None)
    for field in _NUMERIC_FIELDS:
        if field in clean and not _is_number(clean[field]):
            clean[field] = 0
    return clean


def _read_manifest_full(path: Path) -> tuple[dict, dict, bool]:
    """``(raw, entries, corrupt)``: ``raw`` is the file's ``files`` object
    exactly as stored, ``entries`` only the well-formed ones, cleaned
    (:func:`_clean_entry`). A missing file is empty and not corrupt."""
    try:
        data = json.loads(path.read_text())
    except FileNotFoundError:
        return {}, {}, False
    except (OSError, ValueError, RecursionError):
        return {}, {}, True
    files = data.get("files") if isinstance(data, dict) else None
    if not isinstance(files, dict):
        return {}, {}, True
    entries = {}
    for key, value in files.items():
        clean = _clean_entry(value)
        if clean is not None:
            entries[key] = clean
    return files, entries, False


def _read_manifest(path: Path) -> tuple[dict, bool]:
    """``(entries, corrupt)``: only the well-formed entries, so no reader
    ever sees a malformed one. A missing file is empty and not corrupt."""
    _raw, entries, corrupt = _read_manifest_full(path)
    return entries, corrupt


def load_manifest(home: Path | None = None) -> dict[str, dict]:
    """``{mirror-relative path: entry}``; empty when there is none or it
    cannot be read. Never raises, and is cheap to call again: the parse is
    kept until the file's stat changes."""
    path = manifest_path(home)
    signature = _manifest_signature(path)
    if signature is None:
        return {}
    cached = _manifest_cache.get(str(path))
    if cached is not None and cached[0] == signature:
        return cached[1]
    entries, _ = _read_manifest(path)
    _manifest_cache[str(path)] = (signature, entries)
    return entries


def _write_manifest(home: Path | None, entries: dict, raw: dict | None = None,
                    before: dict | None = None) -> None:
    """Write ``entries``. Given the ``raw`` file and the ``before`` entries
    it was read as, only what the caller changed is written: an entry it
    added or changed takes its new value, one it removed goes, and every
    other key keeps its stored value verbatim, a malformed one included,
    so no writer ever drops an entry it could not read."""
    if raw is not None:
        before = before or {}
        merged = dict(raw)
        for key in before:
            if key not in entries:
                merged.pop(key, None)
        for key, value in entries.items():
            if before.get(key) != value:
                merged[key] = value
        entries = merged
    body = {"version": MANIFEST_VERSION, "files": entries}
    atomic_write_text(manifest_path(home), json.dumps(body, indent=1, sort_keys=True) + "\n",
                      private=True)


def _ensure_dir(path: Path, stop: Path) -> None:
    """``mkdir -p`` with 0700 on every directory from ``stop`` down:
    ``mkdir(parents=True, mode=...)`` applies the mode to the leaf only."""
    missing = []
    current = path
    while not current.exists() and current != stop and current != current.parent:
        missing.append(current)
        current = current.parent
    if not current.exists():
        current.mkdir(parents=True, mode=0o700, exist_ok=True)
    for directory in reversed(missing):
        with contextlib.suppress(FileExistsError):
            directory.mkdir(mode=0o700)


# -- one pass ------------------------------------------------------------


@dataclass
class MirrorResult:
    files: int = 0  # mirrored-harness transcripts the enumeration held
    copied: int = 0  # streamed copies
    cloned: int = 0  # copy-on-write clones (macOS/APFS): no bytes moved
    unchanged: int = 0
    orphaned: int = 0  # copies whose source is gone: kept, as intended
    compressed: int = 0  # orphaned copies turned into a zstd frame this pass
    failed: int = 0
    conflicts: int = 0  # a copy owned by another source: left alone
    unreadable: int = 0  # a copy whose manifest entry cannot be read: left alone
    copied_bytes: int = 0
    cloned_bytes: int = 0
    unchanged_bytes: int = 0
    orphaned_bytes: int = 0
    seconds: float = 0.0
    # Handover (:func:`_handover`). ``handover_days`` is the threshold the
    # pass applied, None when it did not run (off, or the pass stopped).
    handover_days: int | None = None
    handover_dry_run: bool = False
    handed_over: int = 0  # harness files removed, their copy now the only one
    handed_over_bytes: int = 0
    would_hand_over: int = 0  # a dry run: what it would have removed
    would_hand_over_bytes: int = 0
    handover_skipped: int = 0  # stale files kept, by reason below
    handover_skipped_reasons: dict = field(default_factory=dict)  # {reason: files}
    # {harness: {"files", "bytes"}}: handed over, or in a dry run would be.
    handover_by_harness: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {k: getattr(self, k) for k in (
            "files", "copied", "cloned", "unchanged", "orphaned", "compressed", "failed", "conflicts", "unreadable",
            "copied_bytes", "cloned_bytes", "unchanged_bytes", "orphaned_bytes", "seconds",
            "handover_days", "handover_dry_run", "handed_over", "handed_over_bytes",
            "would_hand_over", "would_hand_over_bytes", "handover_skipped",
            "handover_skipped_reasons", "handover_by_harness")}


def _unchanged(entry: dict | None, path: str, st: os.stat_result, dest: Path) -> bool:
    if not entry or entry.get("source") != path:
        return False
    if (entry.get("size"), entry.get("mtime_ns"), entry.get("ino")) != (
            st.st_size, st.st_mtime_ns, st.st_ino):
        return False
    try:
        return os.stat(dest).st_size == entry.get("mirror_size")
    except OSError:
        return False  # the copy is gone: copy again


_ZSTD_MAGIC = b"\x28\xb5\x2f\xfd"
# zstd -3: the level measured against these transcripts. Fast to write
# and to read, and about a third of the plain file.
_ZSTD_LEVEL = "3"


def _compress_orphan(dest: Path, root: Path) -> bool:
    """Replace a plain orphaned copy with a zstd frame of the same bytes.

    The frame is written beside the copy, decoded back, and renamed over
    it only when the decoded bytes match. A crash leaves the plain copy
    or the frame, never half of either. A copy that is already a frame,
    or one ``zstd`` cannot encode, is left alone. Returns whether this
    call compressed it, and the plain length it stored."""
    import shutil
    import subprocess

    # The spelled path has to be the file, inside the real root, with no
    # symlink on the way. Following one would rewrite another account's
    # copy when transcripts/claude points at an account folder.
    if not _inside(str(dest), str(root)):
        return False, 0
    tool = shutil.which("zstd")
    if tool is None:
        return False, 0
    try:
        with open(dest, "rb") as handle:
            head = handle.read(4)
            if head.startswith(_ZSTD_MAGIC):
                return False, 0
            plain = head + handle.read()
    except OSError:
        return False, 0
    tmp = dest.parent / f".{dest.name}.{os.getpid()}-{uuid.uuid4().hex}.tmp"
    try:
        # --stream-size writes the plain length into the frame header.
        # A reader can then skip an unchanged frame without decoding it.
        # A build of zstd without the flag falls back to a header that
        # omits the length; the reader decodes that one.
        sized = subprocess.run(
            [tool, f"-{_ZSTD_LEVEL}", "-q", "-c", f"--stream-size={len(plain)}"],
            input=plain, capture_output=True, check=False)
        done = sized if sized.returncode == 0 and sized.stdout.startswith(_ZSTD_MAGIC) else subprocess.run(
            [tool, f"-{_ZSTD_LEVEL}", "-q", "-c"],
            input=plain, capture_output=True, check=True)
        if not done.stdout.startswith(_ZSTD_MAGIC):
            return False, 0
        back = subprocess.run(
            [tool, "-d", "-q", "-c"], input=done.stdout, capture_output=True, check=True)
        if back.stdout != plain:
            return False, 0
        with open(tmp, "xb") as out:
            out.write(done.stdout)
            out.flush()
            os.fsync(out.fileno())
        os.chmod(tmp, 0o600)
        # Keep the source's mtime: a listed session sorts by it.
        st = os.stat(dest)
        os.utime(tmp, ns=(st.st_atime_ns, st.st_mtime_ns))
        os.replace(tmp, dest)
        return True, len(plain)
    except (OSError, subprocess.CalledProcessError):
        return False, 0
    finally:
        with contextlib.suppress(OSError):
            os.unlink(tmp)


def _plain_bytes(path: str) -> bytes:
    """The transcript's bytes. A zstd frame decodes first. Raises
    ``OSError`` when a frame cannot be decoded, so a caller that is
    about to replace the file can refuse instead of guessing."""
    from swe.sessions import zstd_copy

    plain = zstd_copy.plain(path)
    if plain is not None:
        return plain
    with open(path, "rb") as handle:
        return handle.read()


def _keep_shrunk(dest: Path, written: int) -> None:
    """Before ``dest`` is replaced by something smaller, keep it under a
    second name. A hard link, so no bytes move and no gap opens.

    ``written`` is the incoming plain length. A frame is shorter than the
    transcript it holds, so the comparison uses the decoded length: a
    restored source that is shorter than the saved history still keeps
    the frame, even when it is longer than the frame itself.

    A frame that cannot be decoded raises. Replacing it then would drop
    the only copy of that history, so the caller leaves the file alone.
    Two histories of the same length get different names: the stamp is a
    hash of the bytes, and a name that already exists is kept only when
    those bytes match."""
    if not dest.exists():
        return
    old_bytes = _plain_bytes(str(dest))
    if len(old_bytes) <= written:
        return
    digest = hashlib.sha256(old_bytes).hexdigest()[:16]
    backup = dest.with_name(f"{dest.name}{SHRUNK_SUFFIX}{digest}")
    try:
        os.link(dest, backup)
    except FileExistsError:
        if _plain_bytes(str(backup)) != old_bytes:
            spare = dest.with_name(
                f"{dest.name}{SHRUNK_SUFFIX}{digest}-{os.getpid()}")
            os.link(dest, spare)


def _clone(source: str, target: str) -> None:
    """``clonefile(2)``: a copy-on-write clone on APFS. No bytes move and
    no extra disk is used while the source exists; the blocks stay alive
    after the harness deletes the source. ``target`` must not exist.
    Raises ``OSError`` for anything that stops it (not macOS, a missing
    symbol, another volume, a filesystem without clones)."""
    import ctypes

    if sys.platform != "darwin":
        raise OSError(errno.ENOTSUP, "clonefile is macOS only")
    try:
        fn = ctypes.CDLL(None, use_errno=True).clonefile
    except (AttributeError, OSError) as exc:
        raise OSError(errno.ENOTSUP, "clonefile is unavailable") from exc
    fn.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint32]
    fn.restype = ctypes.c_int
    if fn(os.fsencode(source), os.fsencode(target), 0) != 0:
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code), source)


def _copy(source: str, dest: Path, root: Path, *,
          exclusive: bool = False) -> tuple[os.stat_result, int, str]:
    """Put a copy of ``source`` at ``dest`` atomically: a clone where the
    filesystem can, else a streamed copy. Returns ``(stat, bytes, how)``
    with ``how`` ``"cloned"`` or ``"copied"``.

    ``exclusive`` is the restore direction: ``dest`` must not exist and
    is never replaced. Its folder must resolve to itself (no symlink on
    the way, since the recorded source path is already resolved), and the
    last step is a hard link, which fails with ``FileExistsError`` if a
    file appeared at ``dest`` meanwhile. The stat returned is then the
    published file's, taken before it was published.

    The stat is what the manifest records, and it never claims more than
    the copy holds. Cloning: the source is stat'ed *before* the clone, so
    a source that grew in between yields a clone with more than the
    recorded size, and the next pass sees a changed stat and clones
    again. Streaming: the stat comes from the open handle before the
    first byte is read, for the same reason. ``bytes`` is the copy's own
    size (``mirror_size``), never the source's."""
    if exclusive:
        # Check before creating anything, so no folder is made through a
        # link, and again after, in case one was swapped in meanwhile.
        existing = dest.parent
        while not os.path.lexists(existing) and existing != existing.parent:
            existing = existing.parent
        if not _resolves_to_itself(str(existing)):
            raise OSError(errno.ELOOP, "a folder on the way is a symlink", str(existing))
    elif not _resolves_to_itself(str(root)) or not _under(str(dest), str(root)):
        raise OSError(errno.EINVAL, "a mirror copy goes under the mirror's real root", str(dest))
    else:
        # Forward: no folder between the root and the copy may be a link,
        # or the copy could replace a file in another account's folder.
        existing = dest.parent
        while not os.path.lexists(existing) and existing != root:
            existing = existing.parent
        if not _resolves_to_itself(str(existing)):
            raise OSError(errno.ELOOP, "a mirror folder is a symlink", str(existing))
    _ensure_dir(dest.parent, root)
    if not _resolves_to_itself(str(dest.parent)):
        raise OSError(errno.ELOOP, "a folder on the way is a symlink", str(dest.parent))
    # A name nothing has created: clonefile refuses an existing target.
    tmp = str(dest.parent / f".{dest.name}.{os.getpid()}-{uuid.uuid4().hex}.tmp")
    try:
        try:
            st = os.stat(source)
            _clone(source, tmp)
            how = "cloned"
            written = os.stat(tmp).st_size
        except OSError:
            # No clone here: stream it, exactly as before.
            with contextlib.suppress(OSError):
                os.unlink(tmp)  # our own temp name, if a clone half-made it
            how = "copied"
            with open(source, "rb") as src, open(tmp, "xb") as out:
                st = os.fstat(src.fileno())
                written = 0
                while True:
                    chunk = src.read(1 << 20)
                    if not chunk:
                        break
                    out.write(chunk)
                    written += len(chunk)
                out.flush()
                os.fsync(out.fileno())
        # A clone carries the source's times already; this pins both
        # paths to the stat the manifest records.
        os.utime(tmp, ns=(st.st_atime_ns, st.st_mtime_ns))
        os.chmod(tmp, 0o600)
        if exclusive:
            # The stat of exactly the bytes written, before anything else
            # can reach them: the file published next is this inode, so a
            # harness append after it reads as a change on the next pass.
            published = os.stat(tmp)
            _link_new(tmp, dest)
            os.unlink(tmp)
            return published, written, how
        try:
            _keep_shrunk(dest, written)
        except OSError:
            # The copy is a frame we cannot read. Replacing it would drop
            # the only copy of that history, so the source waits.
            raise
        os.replace(tmp, dest)
        return st, written, how
    except BaseException:
        # Our own unfinished file, never a transcript.
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


@contextlib.contextmanager
def _reading_plain(path: str):
    """Yield a path whose bytes are the transcript, decoding a zstd frame
    to a temp file for the duration of the call."""
    import tempfile

    from swe.sessions import zstd_copy

    plain = zstd_copy.plain(path)
    if plain is None:
        yield path
        return
    handle = tempfile.NamedTemporaryFile(prefix=".restore-", suffix=".jsonl", delete=False)
    try:
        handle.write(plain)
        handle.close()
        os.chmod(handle.name, 0o600)
        # ``_copy`` stamps the published file with this temp's times. A
        # frame keeps the source mtime, so the restored session keeps it
        # too, instead of looking newly active.
        st = os.stat(path)
        os.utime(handle.name, ns=(st.st_atime_ns, st.st_mtime_ns))
        yield handle.name
    finally:
        with contextlib.suppress(OSError):
            os.unlink(handle.name)


def _link_new(tmp: str, dest: Path) -> None:
    """Give ``tmp`` the name ``dest`` without ever replacing a file
    there: a hard link fails with ``FileExistsError`` when ``dest``
    exists. A filesystem that refuses hard links fails the restore
    rather than fall back to a rename, which would replace."""
    os.link(tmp, dest, follow_symlinks=False)


@dataclass(frozen=True)
class _Subagent:
    """A subagent transcript found beside a Claude session: the shape
    :func:`sync` reads from a ``search_writer.Source``."""

    path: str
    harness: str
    home: str | None


def _in_root(path: str, harness: str, table: list[Root]) -> bool:
    return any(root.harness == harness and path.startswith(root.path + os.sep)
               for root in table)


def _subagent_sources(source, table: list[Root]) -> list[_Subagent]:
    """The subagent transcripts Claude Code keeps beside the session
    transcript ``source`` (``<project>/<id>.jsonl``): every plain
    ``*.jsonl`` directly in ``<project>/<id>/subagents/``, by name.

    Only for a transcript inside a harness root, so each copy lands in the
    session's own folder in the mirror (``<id>/subagents/``), where
    :func:`_session_rels` ties it to the session and nothing lists it. A
    linked session or ``subagents`` folder is not entered and a linked
    file is left out, as the walk never follows a link: a copy is only
    ever made of a file inside the harness's own tree. Hidden names are
    skipped. Nothing is read but the folder listing."""
    if source.harness != "claude" or not source.path.endswith(".jsonl") \
            or not _in_root(source.path, "claude", table):
        return []
    session_dir = source.path[:-len(".jsonl")]
    folder = os.path.join(session_dir, SUBAGENTS)
    if os.path.islink(session_dir) or os.path.islink(folder):
        return []
    found: list[str] = []
    try:
        with os.scandir(folder) as entries:
            for entry in entries:
                if entry.name.startswith(".") or not entry.name.endswith(".jsonl"):
                    continue
                try:
                    if not entry.is_file(follow_symlinks=False):
                        continue
                except OSError:
                    continue
                found.append(entry.path)
    except OSError:
        return []  # no such folder: the usual case
    home = getattr(source, "home", None)
    return [_Subagent(path, "claude", home) for path in sorted(found)]


def _with_subagents(sources: Iterable, table: list[Root]):
    """``sources``, each Claude session followed by its subagent
    transcripts (:func:`_subagent_sources`)."""
    for source in sources:
        yield source
        yield from _subagent_sources(source, table)


# -- handover ------------------------------------------------------------
#
# The one place a pass deletes a file outside the mirror: a harness's own
# transcript, once swe's copy is proven to hold the same bytes. See the
# module docstring for the rules; every check below is one of them.

# Why a stale transcript was kept. Each skipped file counts under one.
SKIP_SYMLINK = "symlink"  # the file, or a folder on its path, is a link
SKIP_NOT_FILE = "not a file"
SKIP_FRESH = "written recently"  # a subagent file of a stale session
SKIP_NO_COPY = "no copy"  # no manifest entry, or the copy is not a plain file in the mirror
SKIP_NOT_TIED = "copy not tied"  # the entry names another source or harness, or cannot be read
SKIP_STALE_RECORD = "copy out of date"  # the entry's stat is not the file's
SKIP_RESTORED = "restored recently"
SKIP_DIFFERS = "copy differs"  # the hashes do not match
SKIP_CHANGED = "changed while checked"
SKIP_OPEN = "open"  # a process has it open
SKIP_LIVE = "live session"  # Claude Code's registry has a live process for it
SKIP_UNKNOWN_OPEN = "open check unavailable"  # no lsof answer, and no registry to ask
SKIP_ERROR = "error"
# A name ``swe session restore`` could not find it by: a Claude file whose
# stem is not a session uuid (an old top-level ``agent-*.jsonl``), a Codex
# file with no thread uuid. It stays where it is.
SKIP_NOT_SESSION = "not a session file"
_SESSION_UUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
                           r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")


@dataclass
class _Handing:
    """One file of a handover group, checked as far as its stat."""

    rel: str
    path: str
    harness: str
    st: os.stat_result


def _root_of(path: str, harness: str, table: list[Root]) -> Root | None:
    for root in table:
        if root.harness == harness and path.startswith(root.path + os.sep):
            return root
    return None


def _stat_key(st: os.stat_result) -> tuple:
    return (st.st_ino, st.st_size, st.st_mtime_ns)


def _check_handing(path: str, harness: str, table: list[Root], entries: dict,
                   unreadable: set, mirror_root: Path, cutoff: float, now: float,
                   restore_window: float) -> tuple[_Handing | None, str]:
    """``(file, "")`` when ``path`` passes every check that needs no
    read of its bytes, else ``(None, reason)``."""
    if harness not in MIRRORED:
        return None, SKIP_NOT_TIED
    if _root_of(path, harness, table) is None or not _resolves_to_itself(path):
        return None, SKIP_SYMLINK
    try:
        st = os.lstat(path)
    except OSError:
        return None, SKIP_ERROR
    if stat_mod.S_ISLNK(st.st_mode):
        return None, SKIP_SYMLINK
    if not stat_mod.S_ISREG(st.st_mode):
        return None, SKIP_NOT_FILE
    if st.st_mtime >= cutoff:
        return None, SKIP_FRESH
    located = _mirror_rel(path, harness, table)
    if located is None:
        return None, SKIP_NOT_TIED
    rel = located[0]
    if rel in unreadable:
        return None, SKIP_NOT_TIED
    entry = entries.get(rel)
    if entry is None:
        return None, SKIP_NO_COPY
    if entry.get("source") != path or entry.get("harness") != harness:
        return None, SKIP_NOT_TIED
    restored = entry.get("restored_at") or 0
    if restored and now - restored < restore_window:
        return None, SKIP_RESTORED
    if (entry.get("ino"), entry.get("size"), entry.get("mtime_ns")) != _stat_key(st):
        return None, SKIP_STALE_RECORD
    if not _inside(str(mirror_root / rel), str(mirror_root)):
        return None, SKIP_NO_COPY
    return _Handing(rel, path, harness, st), ""


def _session_group(path: str, harness: str, check) -> tuple[list[_Handing], str, int]:
    """The files a handover of the transcript at ``path`` removes together:
    the file itself, and for a Claude session every ``*.jsonl`` in its
    ``<id>/subagents/`` folder. ``(files, "", n)`` when every one passes
    ``check``, else ``([], reason, n)`` with the first failure's reason;
    ``n`` is how many files the group holds, so a skip counts them all."""
    paths = [path]
    if harness == "claude":
        session_dir = path[:-len(".jsonl")]
        folder = os.path.join(session_dir, SUBAGENTS)
        for directory in (session_dir, folder):
            if not os.path.lexists(directory):
                break
            if not _resolves_to_itself(directory) or not os.path.isdir(directory):
                return [], SKIP_SYMLINK, 1
        else:
            try:
                names = sorted(os.listdir(folder))
            except OSError:
                return [], SKIP_ERROR, 1
            # Hidden names are never copied; they stay, and keep the folder.
            paths += [os.path.join(folder, name) for name in names
                      if not name.startswith(".") and name.endswith(".jsonl")]
    group: list[_Handing] = []
    for each in paths:
        found, reason = check(each)
        if found is None:
            return [], reason, len(paths)
        group.append(found)
    return group, "", len(paths)


def _sha256(path: str, expect: os.stat_result) -> str | None:
    """The SHA-256 of the file at ``path``, read without following a link,
    or None when its stat differs from ``expect`` before or after the
    read (it changed, or it is another file now)."""
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    try:
        if _stat_key(os.fstat(fd)) != _stat_key(expect):
            return None
        digest = hashlib.sha256()
        while True:
            chunk = os.read(fd, 1 << 20)
            if not chunk:
                break
            digest.update(chunk)
        if _stat_key(os.fstat(fd)) != _stat_key(expect):
            return None
        return digest.hexdigest()
    finally:
        os.close(fd)


def _copy_sha256(path: str) -> str:
    """The SHA-256 of a copy's plain bytes: a zstd frame is decoded first.
    Raises ``OSError`` when it cannot be read or decoded."""
    from swe.sessions import zstd_copy

    plain = zstd_copy.plain(path)
    if plain is not None:
        return hashlib.sha256(plain).hexdigest()
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while True:
            chunk = handle.read(1 << 20)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _open_files(paths: list[str]) -> set[str] | None:
    """Which of ``paths`` some process has open, by ``lsof`` (every macOS
    ships ``/usr/sbin/lsof``). A file counts as open when lsof names its
    path or its inode. None when lsof is missing, times out, or reports
    any error: then nothing is known to be closed.

    lsof exits 1 whenever one named file is not open, so the exit status
    cannot tell "none open" from "failed"; stderr can (``-w`` silences
    its warnings, so what is left there is an error)."""
    import shutil
    import subprocess

    tool = shutil.which("lsof") or ("/usr/sbin/lsof" if os.path.exists("/usr/sbin/lsof")
                                     else None)
    if tool is None:
        return None
    inodes: dict[int, list[str]] = {}
    for path in paths:
        with contextlib.suppress(OSError):
            inodes.setdefault(os.lstat(path).st_ino, []).append(path)
    found: set[str] = set()
    for start in range(0, len(paths), LSOF_BATCH):
        batch = paths[start:start + LSOF_BATCH]
        try:
            done = subprocess.run([tool, "-w", "-n", "-P", "-F", "in", "--", *batch],
                                  capture_output=True, timeout=LSOF_TIMEOUT_S, check=False)
        except (OSError, subprocess.SubprocessError):
            return None
        if done.returncode not in (0, 1) or done.stderr.strip():
            return None
        wanted = set(batch)
        for line in done.stdout.decode("utf-8", "surrogateescape").splitlines():
            if line.startswith("n") and line[1:] in wanted:
                found.add(line[1:])
            elif line.startswith("i") and line[1:].isdigit():
                found.update(p for p in inodes.get(int(line[1:]), ()) if p in wanted)
    return found


def _live_claude_sessions(homes: Iterable[str]) -> set[tuple[str, str]]:
    """``(claude home, session id)`` for every session Claude Code's own
    registry (``<home>/sessions/<pid>.json``) says a live process owns."""
    import glob

    live: set[tuple[str, str]] = set()
    for home in homes:
        for path in glob.glob(os.path.join(glob.escape(home), "sessions", "*.json")):
            try:
                with open(path, encoding="utf-8") as handle:
                    data = json.load(handle)
            except (OSError, ValueError, RecursionError):
                continue
            if not isinstance(data, dict):
                continue
            sid, pid = data.get("sessionId"), data.get("pid")
            if not isinstance(sid, str) or not sid or isinstance(pid, bool) \
                    or not isinstance(pid, int):
                continue
            if _pid_alive(pid):
                live.add((home, sid))
    return live


def _pid_alive(pid: int) -> bool:
    if pid < 1:
        return False  # kill(0, 0) would signal this process's own group
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True  # alive, just not ours to signal
    except (OSError, OverflowError):
        return False


def _remove_empty(folder: str) -> None:
    """``rmdir`` a real folder that is now empty; anything else stays."""
    if os.path.isdir(folder) and _resolves_to_itself(folder):
        with contextlib.suppress(OSError):
            os.rmdir(folder)


def _count_harness(result: MirrorResult, harness: str, files: int, size: int) -> None:
    slot = result.handover_by_harness.setdefault(harness, {"files": 0, "bytes": 0})
    slot["files"] += files
    slot["bytes"] += size


def _handover(mirror_root: Path, table: list[Root], walked: dict, entries: dict,
              unreadable: set, days: int, result: MirrorResult, *,
              dry_run: bool = False, should_stop=None) -> set[str]:
    """Remove each harness transcript in ``walked`` that nothing has
    written to for ``days`` days and whose copy holds the same bytes (the
    rules in the module docstring), and mark its manifest entry
    ``handed_over_at``. ``walked`` maps a mirror-relative path to the
    ``(source path, harness, is_subagent)`` this pass enumerated; a Claude
    subagent transcript goes only with its session. Returns the
    mirror-relative paths whose source it removed. A dry run checks
    everything, hashes included, and removes nothing."""
    now = time.time()
    window = days * DAY_S
    cutoff = now - window
    result.handover_days = days
    result.handover_dry_run = dry_run

    def check(harness: str):
        return lambda path: _check_handing(path, harness, table, entries, unreadable,
                                           mirror_root, cutoff, now, window)

    def skip(files: int, reason: str) -> None:
        result.handover_skipped += files
        reasons = result.handover_skipped_reasons
        reasons[reason] = reasons.get(reason, 0) + files

    # 1. Stale session transcripts in the harness roots, and their groups.
    groups: list[tuple[Root, list[_Handing]]] = []
    for path, harness, subagent in walked.values():
        if should_stop is not None and should_stop():
            return set()
        if subagent or harness not in MIRRORED or not path.endswith(".jsonl"):
            continue
        root = _root_of(path, harness, table)
        if root is None:
            continue  # reached through a link from outside: never handed over
        if harness == "claude" and len(path[len(root.path) + 1:].split(os.sep)) != 2:
            continue  # only <project>/<id>.jsonl is a Claude session
        try:
            if os.lstat(path).st_mtime >= cutoff:
                continue  # not due yet: not counted
        except OSError:
            continue
        name = os.path.basename(path)
        restorable = (_SESSION_UUID.match(name[:-len(".jsonl")]) if harness == "claude"
                      else _thread_of_name(name))
        if not restorable:
            skip(1, SKIP_NOT_SESSION)
            continue
        group, reason, size = _session_group(path, harness, check(harness))
        if not group:
            skip(size, reason)
            continue
        groups.append((root, group))
    if not groups:
        return set()

    # 2. Open files and live sessions, asked once for the whole pass.
    opened = _open_files([f.path for _root, group in groups for f in group])
    claude_homes = sorted({root.home for root, _group in groups if root.harness == "claude"})
    live = _live_claude_sessions(claude_homes) if claude_homes else set()

    handed: set[str] = set()
    for root, group in groups:
        if should_stop is not None and should_stop():
            break
        main = group[0]
        if root.harness == "claude" and (root.home, Path(main.path).stem) in live:
            skip(len(group), SKIP_LIVE)
            continue
        if opened is None:
            # No lsof answer. Claude Code appends and closes, and its live
            # sessions are in the registry checked above; Codex keeps its
            # rollout open and has no registry, so a rollout stays.
            if root.harness != "claude":
                skip(len(group), SKIP_UNKNOWN_OPEN)
                continue
        elif any(f.path in opened for f in group):
            skip(len(group), SKIP_OPEN)
            continue
        # 3. The bytes: each source's hash must be its copy's.
        reason = ""
        for handing in group:
            try:
                digest = _sha256(handing.path, handing.st)
            except OSError:
                reason = SKIP_ERROR
                break
            if digest is None:
                reason = SKIP_CHANGED
                break
            try:
                if _copy_sha256(str(mirror_root / handing.rel)) != digest:
                    reason = SKIP_DIFFERS
                    break
            except OSError:
                reason = SKIP_NO_COPY
                break
        if reason:
            skip(len(group), reason)
            continue
        size = sum(f.st.st_size for f in group)
        if dry_run:
            result.would_hand_over += len(group)
            result.would_hand_over_bytes += size
            _count_harness(result, root.harness, len(group), size)
            continue
        # 4. Remove: subagents first and the session last, so a failure
        # part way leaves the session itself in place. Each file is
        # stat'ed again just before it goes.
        removed: list[_Handing] = []
        for handing in group[1:] + group[:1]:
            try:
                again = os.lstat(handing.path)
                if (not stat_mod.S_ISREG(again.st_mode)
                        or _stat_key(again) != _stat_key(handing.st)
                        or not _resolves_to_itself(handing.path)):
                    reason = SKIP_CHANGED
                    break
                os.unlink(handing.path)
            except OSError:
                reason = SKIP_ERROR
                break
            removed.append(handing)
        for handing in removed:
            entries[handing.rel] = {**entries[handing.rel], "handed_over_at": round(now, 3)}
            handed.add(handing.rel)
            result.handed_over += 1
            result.handed_over_bytes += handing.st.st_size
            _count_harness(result, root.harness, 1, handing.st.st_size)
        if reason:
            skip(len(group) - len(removed), reason)
            continue
        if root.harness == "claude":
            session_dir = main.path[:-len(".jsonl")]
            _remove_empty(os.path.join(session_dir, SUBAGENTS))
            _remove_empty(session_dir)
    return handed


def sync(home: Path, sources: Iterable, should_stop=None, *, wait: bool = True,
         dry_run: bool = False) -> MirrorResult:
    """Copy every mirrored-harness file in ``sources`` that is new or
    changed, hand over the ones nothing has written to for
    ``handover_days`` (:func:`_handover`, when :func:`handover_settings`
    has it on), and count the copies whose source is gone.

    ``sources`` is what :func:`search_writer.sources` returned (anything
    with ``path`` and ``harness``); the caller owns the enumeration. Each
    Claude session's subagent transcripts are copied too, beside its copy
    (:func:`_subagent_sources`), and counted in ``files``.
    No mirror copy is deleted; the only harness files removed are the
    handed-over ones. ``dry_run`` copies as usual and runs every handover
    check, at the stored days even while handover is off, but removes
    nothing: ``would_hand_over`` says what would go. Raises
    :class:`MirrorBusy` when ``wait`` is false and another pass is
    running."""
    started = time.monotonic()
    result = MirrorResult()
    root = transcripts_dir_for(home)
    table = roots(home)
    _ensure_dir(root, root.parent)
    # Copies are written under the root's real path, so the check in
    # ``_copy`` can tell a linked folder inside the mirror (which could
    # land a copy on another account's) from the root's own spelling.
    root = Path(os.path.realpath(root))
    with _pass_lock(home, wait):
        raw, entries, corrupt = _read_manifest_full(manifest_path(home))
        before = dict(entries)
        unreadable = set(raw) - set(entries)
        if corrupt:
            # Never overwrite what cannot be read: set it aside, and the
            # copies below rebuild the record.
            with contextlib.suppress(OSError):
                os.replace(manifest_path(home),
                           manifest_path(home).with_name(f"{MANIFEST_FILE}.corrupt-{int(time.time())}"))
        seen: set[str] = set()
        # rel -> (source path, harness, is a subagent transcript): what
        # the handover may consider, only files this pass found.
        walked: dict[str, tuple[str, str, bool]] = {}
        dirty = False
        pending = 0
        stopped = False
        try:
            for source in _with_subagents(sources, table):
                if should_stop is not None and should_stop():
                    stopped = True
                    break
                located = _mirror_rel(source.path, source.harness, table,
                                      getattr(source, "home", None))
                if located is None:
                    continue
                rel, account_home = located
                result.files += 1
                seen.add(rel)
                walked.setdefault(rel, (source.path, source.harness,
                                        isinstance(source, _Subagent)))
                dest = root / rel
                try:
                    st = os.stat(source.path)
                except OSError:
                    continue  # gone between the walk and now: orphan next pass
                if rel in unreadable:
                    # Its record cannot be read, so whether this source
                    # owns the copy is unknown: leave the copy alone.
                    result.unreadable += 1
                    continue
                entry = entries.get(rel)
                if (entry is not None and entry.get("source") != source.path
                        and not _is_gone(entry)):
                    # Two live sources claim one mirror path. Whichever
                    # got there first keeps it: overwriting could lose
                    # the only copy of the other. (A recorded source that
                    # is gone is a moved harness home: the same session
                    # at a new place, so this one takes over.)
                    result.conflicts += 1
                    continue
                if _unchanged(entry, source.path, st, dest):
                    result.unchanged += 1
                    result.unchanged_bytes += entry.get("mirror_size", 0)
                    continue
                try:
                    taken, written, how = _copy(source.path, dest, root)
                except OSError:
                    result.failed += 1
                    continue
                entries[rel] = {
                    "harness": source.harness,
                    "source": source.path,
                    "account_home": account_home,
                    "ino": taken.st_ino,
                    "mtime_ns": taken.st_mtime_ns,
                    "size": taken.st_size,
                    "mirror_size": written,
                    "copied_at": round(time.time(), 3),
                }
                if how == "cloned":
                    result.cloned += 1
                    result.cloned_bytes += written
                else:
                    result.copied += 1
                    result.copied_bytes += written
                dirty = True
                pending += 1
                if pending >= FLUSH_EVERY:
                    _write_manifest(home, entries, raw, before)
                    pending = 0
            # Hand over what nothing has written to for handover_days,
            # before the orphan step, so the same pass compresses those
            # copies. Not after a stop, and not when the manifest could
            # not be read: its record is what ties a copy to its source.
            handover = handover_settings(home)
            if not stopped and not corrupt and (handover["enabled"] or dry_run):
                if dirty and not dry_run:
                    # Every copy this pass made is on record before any
                    # source goes, so a crash cannot leave a handed-over
                    # session with no entry to restore it from.
                    _write_manifest(home, entries, raw, before)
                    pending = 0
                handed = _handover(root, table, walked, entries, unreadable,
                                   handover["days"] or HANDOVER_DAYS, result,
                                   dry_run=dry_run, should_stop=should_stop)
                if handed:
                    dirty = True
                    seen -= handed
                    _write_manifest(home, entries, raw, before)
            # Copies whose source is no longer anywhere: kept, then
            # stored as a zstd frame so the only remaining copy is small.
            # A frame that will not decode is left plain.
            for rel, entry in entries.items():
                if rel in seen or os.path.lexists(entry.get("source", "")):
                    continue
                dest = root / rel
                if not dest.is_file() or SHRUNK_SUFFIX in dest.name:
                    continue
                compressed, plain_size = _compress_orphan(dest, root)
                if compressed:
                    # A new dict: ``before`` holds the old one, so the
                    # write records the new field instead of the stored
                    # entry. ``plain_size`` is the copy's own length.
                    # ``size`` stays the source stat taken before the
                    # copy, which can be shorter than what the copy holds.
                    entry = {
                        **entry,
                        "compressed": "zstd",
                        "mirror_size": dest.stat().st_size,
                        "plain_size": plain_size,
                    }
                    entries[rel] = entry
                    dirty = True
                    result.compressed += 1
                result.orphaned += 1
                result.orphaned_bytes += entry.get("mirror_size", 0)
        finally:
            if dirty or corrupt:
                _write_manifest(home, entries, None if corrupt else raw, before)
    result.seconds = round(time.monotonic() - started, 3)
    stamp = {**result.as_dict(), "finished_at": time.time()}
    with contextlib.suppress(OSError):
        _update_state(home, lambda data: data.update(last_pass=stamp))
    return result


@contextlib.contextmanager
def _pass_lock(home: Path, wait: bool):
    """One pass at a time per machine: the hub's loop, ``swe session
    index`` and ``swe session mirror`` can all run it."""
    path = manifest_path(home)
    if wait:
        with locked_beside(path):
            yield
        return
    try:
        import fcntl
    except ImportError:  # pragma: no cover - Windows: locked_beside is a no-op too
        yield
        return
    with open(str(path) + ".lock", "a+") as handle:
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise MirrorBusy("another transcript mirror pass is running") from None
        yield


def run_pass(home: Path | None = None, should_stop=None, *, wait: bool = True,
             dry_run: bool = False) -> MirrorResult:
    """One pass on its own: enumerate, then :func:`sync`. For the callers
    that have no index pass to ride (the hub with search indexing off,
    ``swe session mirror``)."""
    from swe.sessions import search_writer  # function-local: it imports this module

    home = Path(home) if home is not None else Path.home()
    return sync(home, search_writer.sources(home), should_stop, wait=wait, dry_run=dry_run)


# -- restore, purge and upkeep -------------------------------------------
#
# The only code here that writes outside the mirror root is restore, and
# only at the source path the manifest recorded, only when nothing is
# there. The only code that deletes a copy is purge.


class Refused(Exception):
    """A restore, purge or sweep that would not be safe; the message says
    why, in words a user can act on."""


# The temp names this module writes: a copy's (``_copy``) beside its
# target, and ``atomic_write_text``'s for the two state files in the root.
_COPY_TMP = re.compile(r"^\..+\.\d+-[0-9a-f]{32}\.tmp$")
# A restore's temp beside its target: the same naming, the name captured.
_RESTORE_TMP = re.compile(r"^\.(.+)\.\d+-[0-9a-f]{32}\.tmp$")
_STATE_TMP = re.compile(r"^\.(?:manifest|mirror)\.json\.[A-Za-z0-9_]+\.tmp$")
STALE_TMP_S = 24 * 3600


def _under(path: str, folder: str) -> bool:
    return path.startswith(folder.rstrip(os.sep) + os.sep)


def _real_root(home: Path | None) -> str:
    return os.path.realpath(transcripts_dir_for(home))


def _resolves_to_itself(path: str) -> bool:
    """No ``..``, and no symlink anywhere on the way to ``path``."""
    norm = os.path.normpath(path)
    return path == norm and os.path.realpath(norm) == norm


def _inside(path: str, root: str) -> bool:
    """``path`` is a regular file (not a symlink) inside ``root``, spelled
    without ``..``, and no folder between them is a symlink."""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return (stat_mod.S_ISREG(st.st_mode) and _under(path, root)
            and _resolves_to_itself(path))


def _group_rel(harness: str, account_home: str) -> str:
    """The mirror folder, relative to the root, that holds ``harness``
    copies for an account home (``""`` for the harness's own)."""
    if account_home:
        return f"accounts/{harness}/{Path(account_home).parent.name}"
    return harness


def _group_dir(home: Path | None, harness: str, account_home: str) -> str | None:
    """The real path of a session's account folder in the mirror, spelled
    from the real root and checked before anything is resolved through
    it: None when there is none, :class:`Refused` when it is a link (or
    sits behind one), which could lead into another account's copies."""
    if harness not in MIRRORED:
        return None
    path = os.path.join(_real_root(home), _group_rel(harness, account_home))
    if not os.path.lexists(path):
        return None
    if not _resolves_to_itself(path) or not os.path.isdir(path):
        raise Refused(f"{path} is a link or not a folder; swe will not follow it, since it "
                      "could lead to another account's copies")
    return path


def _same_account(entry: dict, account_home: str) -> bool:
    return os.path.normpath(entry.get("account_home") or "") == \
        os.path.normpath(account_home or "")


def _session_rels(entries: dict, session, home: Path | None) -> tuple[list[str], list[str]]:
    """``(main, extra)`` mirror-relative paths the manifest ties to
    ``session``: its own transcript copies (several for a Claude session
    resumed from another folder, every rollout for a Codex thread) and
    the subagent transcripts in the folder Claude keeps beside one. Only
    entries recorded for the session's own account home count, inside
    its account folder, which must not be a link (:func:`_group_dir`)."""
    group = _group_dir(home, session.tool_name, session.account_home)
    if group is None:
        return [], []
    root = _real_root(home)
    stem = Path(session.session_id).stem
    thread = ""
    if session.tool_name == "codex":
        from swe.sessions.parsers import codex_thread_id  # function-local: parsers imports this module

        thread = codex_thread_id(stem)
    main: list[str] = []
    for rel, entry in entries.items():
        if entry.get("harness") != session.tool_name \
                or not _same_account(entry, session.account_home):
            continue
        path = os.path.join(root, rel)
        if os.path.normpath(path) != path or not _under(path, group):
            continue  # a key spelled with ``..``, or another account's
        name = os.path.basename(rel)
        if not name.endswith(".jsonl"):
            continue
        if thread:
            from swe.sessions.parsers import codex_thread_id

            same = codex_thread_id(name[:-len(".jsonl")]) == thread
        else:
            same = name == f"{stem}.jsonl"
        if same:
            main.append(rel)
    extra: list[str] = []
    if session.tool_name == "claude":
        folders = tuple(f"{rel[:-len('.jsonl')]}/" for rel in main)
        extra = [rel for rel, entry in entries.items()
                 if rel not in main and entry.get("harness") == "claude"
                 and _same_account(entry, session.account_home)
                 and rel.startswith(folders)] if folders else []
    return sorted(main), sorted(extra)


def _thread_of_name(name: str) -> str:
    from swe.sessions.parsers import codex_thread_id  # function-local: parsers imports this module

    return codex_thread_id(name[:-len(".jsonl")] if name.endswith(".jsonl") else name)


def _thread_of(session) -> str:
    """A Codex session's thread uuid, or "" for anything else."""
    if session.tool_name != "codex":
        return ""
    return _thread_of_name(Path(session.session_id).stem)


def restore(home: Path | None, session) -> dict:
    """Put the mirror copy a read of ``session`` would use (the one
    :func:`find_copy` picks, which the listing shows) back at the source
    path its manifest entry recorded, so the harness can resume it.

    Refuses (:class:`Refused`) when anything is at that path, when the
    manifest does not say where the copy came from, when the copy is not
    a plain file inside the mirror, and for a source outside the harness
    roots unless its folder is still there and a link in the harness
    root still points at it (otherwise the restored file would not
    list). Never overwrites: see ``_copy(exclusive=True)``. Raises
    :class:`MirrorBusy` while a pass runs.

    A Claude session's subagent transcripts copied beside that copy go
    back too (:func:`_restore_subagents`), each under the same rules, each
    on its own: one that cannot go back is named in ``subagents_skipped``
    and never stops the session's own restore."""
    home = Path(home) if home is not None else Path(os.path.expanduser("~"))
    root = _real_root(home)
    copy_path = _listed_copy(home, session)
    rel = copy_path[len(root) + 1:]
    with _pass_lock(home, wait=False):
        raw, entries, _corrupt = _read_manifest_full(manifest_path(home))
        before = dict(entries)
        if rel in raw and rel not in entries:
            raise Refused(f"the manifest entry for {rel} cannot be read, so swe cannot tell "
                          "where to put it back")
        entry = entries.get(rel)
        if entry is None:
            raise Refused(f"the copy the listing shows, {copy_path}, has no manifest record of "
                          "where it was copied from, so swe cannot tell where to put it back "
                          "(and will not restore an older copy in its place)")
        if entry.get("harness") != session.tool_name \
                or not _same_account(entry, session.account_home):
            raise Refused(f"the manifest records {rel} for another harness or account home, "
                          "so swe will not restore it for this session")
        target = entry.get("source")
        if not isinstance(target, str) or not os.path.isabs(target) \
                or os.path.normpath(target) != target:
            raise Refused(f"the manifest's source path for {rel} is not a usable path")
        if os.path.lexists(target):
            raise Refused(f"{target} already exists; swe never overwrites a transcript")
        stop = _restore_stop(home, session.tool_name, target)
        try:
            with _reading_plain(copy_path) as source:
                taken, written, how = _copy(source, Path(target), stop, exclusive=True)
        except FileExistsError:
            raise Refused(f"{target} appeared while restoring; swe left it alone") from None
        except OSError as exc:
            raise Refused(f"could not restore to {target}: {exc.strerror or exc}") from None
        # The restored file is the source now. Its stat was taken before
        # it was published, so it describes exactly the bytes the copy
        # holds: the next pass finds the copy current, and anything the
        # harness appends since reads as a change and is copied.
        # ``restored_at`` keeps a handover from taking it straight back
        # (its mtime is the old one) until handover_days have passed.
        entries[rel] = _restored_entry(entry, taken)
        subagents, skipped = _restore_subagents(root, rel, target, entries, session)
        with contextlib.suppress(OSError):
            _write_manifest(home, entries, raw, before)
    return {"harness": session.tool_name, "session_id": session.session_id,
            "account_home": session.account_home or None, "copy": copy_path,
            "target": target, "bytes": written, "how": how,
            "subagents": subagents, "subagents_skipped": skipped}


def _restored_entry(entry: dict, taken: os.stat_result) -> dict:
    """A manifest entry after its copy went back to its source: the
    restored file's stat, stamped ``restored_at``, no ``handed_over_at``."""
    out = {**entry, "ino": taken.st_ino, "mtime_ns": taken.st_mtime_ns,
           "size": taken.st_size, "restored_at": round(time.time(), 3)}
    out.pop("handed_over_at", None)
    return out


def _restore_subagents(root: str, rel: str, target: str, entries: dict,
                       session) -> tuple[list[str], list[dict]]:
    """Put back the subagent transcripts the manifest records under the
    restored copy's folder (``<rel without .jsonl>/subagents/``), once the
    session's own transcript is back at ``target``. Returns ``(restored
    targets, [{target, reason}])`` and updates each restored entry's stat
    in ``entries``, as :func:`restore` does for the session's.

    Each one goes back only to ``<target without .jsonl>/subagents/<its
    name>``, where Claude Code keeps it: an entry recording any other
    source is left alone, so a manifest can never steer a restore
    elsewhere. Never overwrites (``_copy(exclusive=True)``), and a copy
    that is a symlink or behind one is never read."""
    if session.tool_name != "claude":
        return [], []
    prefix = f"{rel[:-len('.jsonl')]}/{SUBAGENTS}/"
    folder = os.path.join(target[:-len(".jsonl")], SUBAGENTS)
    restored: list[str] = []
    skipped: list[dict] = []
    for sub_rel in sorted(entries):
        if not sub_rel.startswith(prefix) or "/" in sub_rel[len(prefix):] \
                or not sub_rel.endswith(".jsonl"):
            continue
        entry = entries[sub_rel]
        if entry.get("harness") != "claude" or not _same_account(entry, session.account_home):
            continue
        source = entry.get("source")
        expected = os.path.join(folder, os.path.basename(sub_rel))
        if source != expected:
            skipped.append({"target": source, "reason": f"recorded outside {folder}"})
            continue
        if os.path.lexists(source):
            skipped.append({"target": source, "reason": "already exists"})
            continue
        copy = os.path.join(root, sub_rel)
        if not _inside(copy, root):
            skipped.append({"target": source, "reason": "its copy is not a plain file "
                                                      "inside the mirror"})
            continue
        try:
            with _reading_plain(copy) as readable:
                taken, _written, _how = _copy(readable, Path(source),
                                              Path(os.path.dirname(target)), exclusive=True)
        except FileExistsError:
            skipped.append({"target": source, "reason": "appeared while restoring"})
            continue
        except OSError as exc:
            skipped.append({"target": source, "reason": str(exc.strerror or exc)})
            continue
        entries[sub_rel] = _restored_entry(entry, taken)
        restored.append(source)
    return restored, skipped


def _listed_copy(home: Path, session) -> str:
    """The copy the listing shows for ``session``: among the plain files
    named ``<session id>.jsonl`` in its account folder, tracked by the
    manifest or not, the newest by mtime (the listing's own rule). Found
    by walking the checked folder without following links, so a newer
    copy a crash left untracked is the one chosen, and restore then
    refuses it rather than bring back older history."""
    group = _group_dir(home, session.tool_name, session.account_home)
    if group is None or not session.session_id:
        raise Refused("swe has no mirror copy of this session")
    root = _real_root(home)
    name = f"{Path(session.session_id).stem}.jsonl"
    found = []
    for folder, _dirs, files in os.walk(group):
        if name in files:
            path = os.path.join(folder, name)
            if _inside(path, root):
                found.append(path)
    if not found:
        raise Refused("swe has no mirror copy of this session (a copy that is a symlink, "
                      "or behind one, is never used)")
    return max(found, key=lambda p: (os.lstat(p).st_mtime_ns, p))


def _restore_stop(home: Path, harness: str, target: str) -> Path:
    """The folder restore may create ``target``'s parents down from, or
    :class:`Refused` when it may not write there at all."""
    table = [root for root in roots(home) if root.harness == harness]
    for root in table:
        if _under(target, root.path):
            if not os.path.isdir(root.home):
                raise Refused(f"{root.home} does not exist, so {harness} is not set up "
                              "there any more")
            return Path(root.home)
    # A source outside every harness root was reached through a link.
    parent = os.path.dirname(target)
    stop = None
    if os.path.isdir(parent):
        stop = Path(parent)
    else:
        for root in table:
            home_dir = os.path.realpath(root.home)
            if os.path.isdir(home_dir) and _under(target, home_dir):
                stop = Path(home_dir)
                break
    if stop is None:
        raise Refused(f"{parent} is gone and is outside {harness}'s home; "
                      "swe will not recreate it")
    if not _linked_from(table, target):
        raise Refused(f"no link in {harness}'s session folders points at {target} any more, "
                      "so a restored file would not list; swe left it alone")
    return stop


def _linked_from(table: list[Root], target: str) -> bool:
    """Whether a symlink inside one of ``table``'s roots resolves to
    ``target``. Only the roots are walked, without following links."""
    for root in table:
        for folder, dirs, files in os.walk(root.path):
            for name in files + dirs:
                path = os.path.join(folder, name)
                if os.path.islink(path) and os.path.realpath(path) == target:
                    return True
    return False


def purge_plan(home: Path | None, session) -> dict:
    """What :func:`purge` would remove for ``session``, without removing
    anything: ``{harness, session_id, account_home, entries, files,
    bytes, untracked}``.

    ``entries`` are the manifest entries tied to the session, ``files``
    the plain files inside the mirror root they name, plus each one's
    ``.shrunk-*`` backups. ``untracked`` are copies of the session the
    manifest does not know: they are named, never removed. Refuses
    (:class:`Refused`) while any of the session's own transcripts still
    exists at its source, and when any file it would remove is a symlink
    or sits behind one."""
    home = Path(home) if home is not None else Path(os.path.expanduser("~"))
    entries = load_manifest(home)
    main, extra = _session_rels(entries, session, home)
    if not main:
        raise Refused("the manifest ties no mirror copy to this session")
    live = [entries[rel]["source"] for rel in main if not _is_gone(entries[rel])]
    if live:
        raise Refused(f"its transcript is still at {live[0]}; a purge only removes the copy "
                      "of a session its harness has deleted")
    # A subagent transcript still on disk is copied again by the next
    # pass anyway: leave its entry and copy.
    rels = main + [rel for rel in extra if _is_gone(entries[rel])]
    root = _real_root(home)
    files: list[str] = []
    skipped: list[str] = []
    for rel in rels:
        path = os.path.join(root, rel)
        if os.path.lexists(path):
            if not _inside(path, root):
                skipped.append(path)
                continue
            files.append(path)
        # The backups are scanned even when the copy itself is gone (a
        # purge interrupted between the two), or they would outlive
        # their entry and no later purge could name them.
        folder, name = os.path.split(path)
        if not os.path.lexists(folder):
            continue
        if not _resolves_to_itself(folder):
            skipped.append(folder)
            continue
        with contextlib.suppress(OSError):
            for child in sorted(os.listdir(folder)):
                rest = child[len(name + SHRUNK_SUFFIX):]
                if child.startswith(name + SHRUNK_SUFFIX) and rest and "/" not in rest and rest[0] not in ". ":
                    backup = os.path.join(folder, child)
                    (files if _inside(backup, root) else skipped).append(backup)
    known = {os.path.join(root, rel) for rel in entries}
    untracked = []
    group = _group_dir(home, session.tool_name, session.account_home)
    if group is not None:
        names = {os.path.basename(rel) for rel in main}
        thread = _thread_of(session)
        for folder, _dirs, names_here in os.walk(group):
            for name in names_here:
                path = os.path.join(folder, name)
                if path in known or not name.endswith(".jsonl"):
                    continue
                # Codex names every rollout of a thread differently: a
                # rollout the manifest never recorded is the thread's too.
                if name in names or (thread and _thread_of_name(name) == thread):
                    untracked.append(path)
    if skipped:
        raise Refused(f"{skipped[0]} is a symlink or not a plain file inside the mirror; "
                      "swe never follows one out of the mirror, so nothing was removed")
    size = 0
    for path in files:
        with contextlib.suppress(OSError):
            size += os.lstat(path).st_size
    return {"harness": session.tool_name, "session_id": session.session_id,
            "account_home": session.account_home or None, "entries": rels,
            "files": files, "bytes": size, "untracked": sorted(untracked)}


def purge(home: Path | None, plan: dict) -> dict:
    """Remove what ``plan`` (from :func:`purge_plan`) listed, and drop its
    manifest entries. The plan is worked out again under the pass lock and
    must name the same files and entries, so nothing is removed that was
    not shown. The copies go first, then the entries: a crash in between
    leaves entries with no copy (``swe doctor`` reports them), never a
    copy that lists again without its record. Raises :class:`MirrorBusy`
    while a pass runs."""
    home = Path(home) if home is not None else Path(os.path.expanduser("~"))
    from swe.sessions.models import Session

    session = Session(timestamp=0, agent="", path="", session_id=plan["session_id"],
                      tool_name=plan["harness"], account_home=plan.get("account_home") or "")
    root = _real_root(home)
    with _pass_lock(home, wait=False):
        _manifest_cache.pop(str(manifest_path(home)), None)
        again = purge_plan(home, session)
        if (again["files"], again["entries"]) != (plan["files"], plan["entries"]):
            raise Refused("the mirror changed since the list was shown; nothing was removed, "
                          "run it again")
        removed: list[str] = []
        for path in again["files"]:
            if not _inside(path, root):
                continue
            try:
                os.unlink(path)
            except FileNotFoundError:
                continue
            removed.append(path)
        raw, entries, corrupt = _read_manifest_full(manifest_path(home))
        purged = [entries[rel] for rel in again["entries"] if rel in entries]
        if not corrupt:
            before = dict(entries)
            for rel in again["entries"]:
                entries.pop(rel, None)
            _write_manifest(home, entries, raw, before)
    return {**again, "removed": removed, "search": _forget_searched(home, again, purged)}


def _search_identity(harness: str, name: str) -> str:
    """The id the search index files a transcript under: the Codex thread
    uuid every rollout of a thread carries, else the file's stem (the
    Claude session id, or a name with no session uuid such as ``notes``)."""
    stem = Path(name).stem
    if harness == "codex":
        return _thread_of_name(stem) or stem
    return stem


def _forget_searched(home: Path, plan: dict, purged: list[dict]) -> str:
    """Drop the purged session from the search index once its copies are
    gone (copies first, or a pass in between reads them again): one
    ``forget_session(home, harness, id, source_path=source)`` per purged
    manifest entry, so a transcript whose name holds no session uuid is
    found by its source path. An older three-argument ``forget_session``
    is called once per id instead, and a search writer without one (it
    indexes no copies) has nothing to forget. Returns ``"forgotten"``,
    ``"none"`` or the reason it could not; a purge never fails over it."""
    from swe.sessions import search_writer  # function-local: it imports this module

    forget = getattr(search_writer, "forget_session", None)
    if forget is None:
        return "none"
    calls = [(entry["harness"], _search_identity(entry["harness"], entry["source"]),
              entry["source"]) for entry in purged]
    if not calls:
        calls = [(plan["harness"], _search_identity(plan["harness"], plan["session_id"]), None)]
    try:
        try:
            for harness, identity, source in calls:
                forget(home, harness, identity, source_path=source)
        except TypeError:
            # A forget_session that takes no source_path: once per id.
            for harness, identity in dict.fromkeys((h, i) for h, i, _s in calls):
                forget(home, harness, identity)
    except Exception as exc:  # IndexBusy, IndexUnavailable, a broken index
        return f"not removed from search: {exc}"
    return "forgotten"


def _age(st: os.stat_result, now: float) -> float:
    """How long ago a temp file was last touched. ``_copy`` sets a temp's
    mtime to its source's before the rename, so the mtime alone can be
    years old for a file written a moment ago: the newer of mtime and
    ctime is the age."""
    return now - max(st.st_mtime, st.st_ctime)


def _stale(path: str, now: float, older_than: float) -> bool:
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return stat_mod.S_ISREG(st.st_mode) and _age(st, now) >= older_than


def _restore_leftovers(home: Path | None, now: float, older_than: float) -> list[str]:
    """A restore's own temp files a crash left: in each folder the
    manifest records a source in (that folder only, never a wider scan),
    named exactly as ``_copy`` names the temp for that source
    (``.<source name>.<pid>-<32 hex>.tmp``). A folder that does not
    resolve to itself is skipped."""
    by_folder: dict[str, set[str]] = {}
    for entry in load_manifest(home).values():
        source = entry.get("source")
        if not isinstance(source, str) or not os.path.isabs(source) \
                or os.path.normpath(source) != source:
            continue
        folder, name = os.path.split(source)
        by_folder.setdefault(folder, set()).add(name)
    found: list[str] = []
    for folder, names in by_folder.items():
        if not os.path.isdir(folder) or not _resolves_to_itself(folder):
            continue
        with contextlib.suppress(OSError):
            for child in os.listdir(folder):
                match = _RESTORE_TMP.match(child)
                if match is None or match.group(1) not in names:
                    continue
                path = os.path.join(folder, child)
                if _stale(path, now, older_than):
                    found.append(path)
    return found


def temp_files(home: Path | None = None, older_than: float = STALE_TMP_S) -> list[str]:
    """This module's own temp files that nothing has touched for
    ``older_than`` seconds: what a hard crash mid-copy leaves under the
    mirror root, and what one mid-restore leaves beside a recorded source
    (:func:`_restore_leftovers`). Plain files only; symlinked folders are
    not entered."""
    root = _real_root(home)
    if not os.path.isdir(root):
        return []
    now = time.time()
    found: list[str] = []
    for folder, _dirs, files in os.walk(root):
        for name in files:
            if not (_COPY_TMP.match(name) or (folder == root and _STATE_TMP.match(name))):
                continue
            path = os.path.join(folder, name)
            if _stale(path, now, older_than):
                found.append(path)
    found += _restore_leftovers(home, now, older_than)
    return sorted(found)


def sweep_temps(home: Path | None = None) -> list[str]:
    """Remove :func:`temp_files` under the pass lock, so no copy or
    restore in flight can lose its temp (a restore holds the same lock).
    Each path is checked again just before it goes. Returns what was
    removed. Raises :class:`MirrorBusy` while a pass runs."""
    home = Path(home) if home is not None else Path(os.path.expanduser("~"))
    if not os.path.isdir(_real_root(home)):
        return []
    root = _real_root(home)
    removed: list[str] = []
    with _pass_lock(home, wait=False):
        leftovers = set(_restore_leftovers(home, time.time(), STALE_TMP_S))
        for path in temp_files(home):
            beside_source = path in leftovers and _resolves_to_itself(path)
            if not (_inside(path, root) or beside_source):
                continue
            with contextlib.suppress(FileNotFoundError):
                os.unlink(path)
                removed.append(path)
    return removed


def audit(home: Path | None = None) -> dict:
    """:func:`status` plus what ``swe doctor`` checks: ``untracked``
    (copies on disk the manifest does not know), ``missing`` (entries
    whose copy is gone) and ``stale_temps``. Read-only."""
    body = status(home)
    root = _real_root(home)
    entries = load_manifest(home)
    on_disk: set[str] = set()
    if os.path.isdir(root):
        for folder, _dirs, files in os.walk(root):
            for name in files:
                if name.endswith(".jsonl"):
                    on_disk.add(os.path.relpath(os.path.join(folder, name), root))
    raw, _readable, _corrupt = _read_manifest_full(manifest_path(home))
    # A copy with an entry swe cannot read is not untracked: it is counted
    # in ``unreadable`` below.
    body["untracked"] = sorted(on_disk - set(entries) - set(raw))
    body["missing"] = sorted(rel for rel in entries if not os.path.isfile(os.path.join(root, rel)))
    body["stale_temps"] = temp_files(home)
    body["unreadable"] = len(set(raw) - set(entries))
    return body


# -- read side -----------------------------------------------------------


def _mirror_path(home: Path | None, rel: str) -> str:
    return os.path.join(os.path.realpath(transcripts_dir_for(home)), rel)


def _is_gone(entry: dict) -> bool:
    return not os.path.lexists(entry.get("source") or "")


def _group(rel: str, entry: dict) -> str:
    return entry.get("account_home") or ""


def listing_roots(harness: str, home: Path | None = None) -> list[tuple[str, str, set[str]]]:
    """Where the session listing should also look for ``harness``:
    ``(base_dir, account_home, skip_basenames)`` per mirror root.

    ``skip_basenames`` are the copies whose source still exists, so only
    sessions the harness has lost are parsed and listed; a copy missing
    from the manifest is not skipped, and the caller drops any session
    whose id is already live. Empty when nothing is mirrored."""
    if harness not in MIRRORED:
        return []
    home = home if home is not None else Path(os.path.expanduser("~"))
    base = transcripts_dir_for(home)
    if not base.is_dir():
        return []
    groups: list[tuple[str, str]] = [("", str(base / harness))]
    accounts = base / "accounts" / harness
    with contextlib.suppress(OSError):
        for child in sorted(os.scandir(accounts), key=lambda e: e.name):
            if child.is_dir():
                groups.append((str(swe_dir_for(home) / "accounts" / harness / child.name / "home"),
                               child.path))
    # A linked group folder, or one behind a link, is read as absent: a
    # link must never show one account's sessions under another home.
    real_root = os.path.realpath(base)
    groups = [(account, path) for account, path in groups
              if os.path.realpath(path) == os.path.join(
                  real_root, os.path.relpath(path, str(base)))]
    skip: dict[str, set[str]] = {account: set() for account, _ in groups}
    for rel, entry in load_manifest(home).items():
        if entry.get("harness") == harness and not _is_gone(entry):
            skip.setdefault(_group(rel, entry), set()).add(os.path.basename(rel))
    return [(path, account, skip.get(account, set()))
            for account, path in groups if os.path.isdir(path)]


def mirror_dir(harness: str, account_home: str = "", home: Path | None = None) -> Path | None:
    """The mirror directory holding ``harness`` transcripts for an
    account home (``""`` for the harness's own), when there is one."""
    if harness not in MIRRORED:
        return None
    home = home if home is not None else Path(os.path.expanduser("~"))
    base = transcripts_dir_for(home)
    path = (base / "accounts" / harness / Path(account_home).parent.name
            if account_home else base / harness)
    return path if path.is_dir() else None


def find_copy(harness: str, session_id: str, account_home: str = "",
              home: Path | None = None) -> Path | None:
    """The mirror copy a read should use for a session: among the copies
    whose file name is ``<session_id>.jsonl`` in the session's account
    folder, the one with the newest mtime (a copy keeps its source's), the
    same rule the listing applies when one id has several files. Uses the
    manifest, and walks the folder only when it holds no entry for the id
    (a lost manifest)."""
    base = mirror_dir(harness, account_home, home)
    if base is None or not session_id:
        return None
    # A linked account folder could lead into another account's copies:
    # it is read as if absent.
    expected = os.path.join(os.path.realpath(transcripts_dir_for(home)),
                            _group_rel(harness, account_home))
    if os.path.realpath(base) != expected or os.path.islink(expected):
        return None
    name = f"{Path(session_id).stem}.jsonl"
    found: list[Path] = []
    for rel in load_manifest(home):
        if os.path.basename(rel) != name:
            continue
        path = Path(_mirror_path(home, rel))
        if path.is_file() and path.is_relative_to(Path(os.path.realpath(base))):
            found.append(path)
    if not found:
        found = [p for p in base.rglob(name) if p.is_file()]
    if not found:
        return None
    return max(found, key=lambda p: (p.stat().st_mtime_ns, str(p)))


def status(home: Path | None = None) -> dict:
    """What the mirror holds and how its last pass went. Read-only. A
    manifest field in the wrong shape (a size that is not a number, a
    source that is not a path) counts as 0 or as not orphaned; it never
    raises."""
    def size(entry: dict) -> int:
        value = entry.get("mirror_size")
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value \
                or value in (float("inf"), float("-inf")):
            return 0
        return int(value)

    entries = load_manifest(home)
    state = load_state(home)
    gone = [e for e in entries.values() if isinstance(e.get("source"), str) and _is_gone(e)]
    # Handed over and not put back since: swe holds the only copy.
    handed = [e for e in gone if e.get("handed_over_at")]
    return {
        "enabled": is_enabled(home),
        "root": str(transcripts_dir_for(home)),
        "entries": len(entries),
        "bytes": sum(size(e) for e in entries.values()),
        "orphaned": len(gone),
        "orphaned_bytes": sum(size(e) for e in gone),
        "handover": handover_settings(home),
        "handed_over": len(handed),
        "handed_over_bytes": sum(size(e) for e in handed),
        "last_pass": state.get("last_pass"),
    }


# -- read-only helpers for search (#1918) ---------------------------------


def source_candidates(rel: str, table: list[Root]) -> list[str]:
    """Where the copy at mirror-relative ``rel`` came from, worked out from
    the layout alone: the inverse of :func:`_mirror_rel`, for a copy the
    manifest no longer records. Most likely first.

    A Claude prefix maps to one root, so its answer is exact. A Codex
    prefix maps to ``sessions/`` and ``archived_sessions/``: a dated path
    (``YYYY/MM/DD/<file>``) names ``sessions/`` first, a flat one only
    ``archived_sessions/``, since Codex writes every live rollout dated.
    Empty when the layout cannot say: an external transcript's folder is a
    hash of its path, and a prefix no current root has belongs to an
    account since removed. Reads nothing."""
    out: list[str] = []
    for root in table:
        if not rel.startswith(root.prefix + "/"):
            continue
        rest = rel[len(root.prefix) + 1:]
        if not rest:
            continue
        if root.harness == "claude" and rest.split("/", 1)[0].startswith("-external-"):
            return []
        if root.harness == "codex":
            if rest.startswith("external/"):
                return []
            # By the root's place in its home, not its name: a symlinked
            # root resolves to a path whose last part can be anything.
            archived = root.path == os.path.realpath(
                os.path.join(root.home, "archived_sessions"))
            if "/" not in rest and not archived:
                continue
        out.append(os.path.join(root.path, rest))
    return out
