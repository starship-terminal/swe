"""Handover: the transcript mirror removes a harness's stale transcript
once swe's copy is proven to hold the same bytes.

Everything runs in a throwaway HOME, with clones off so the streamed copy
path runs everywhere. ``_open_files`` (lsof) is patched to "nothing is
open" unless a test is about it, so results do not depend on the machine.
The properties under test: a source goes only when every check holds, a
copy is never deleted, a Claude session goes with its subagents or not at
all, a dry run deletes nothing, and restore brings a session back.
"""

import json
import os
import shutil
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

from swe.harness.doctor import mirror_lines
from swe.sessions import transcript_mirror as mirror
from swe.sessions import zstd_copy
from tests.test_json_output import decode, run_swe
from tests.test_transcript_mirror import (
    CLAUDE_ID,
    CODEX_STEM,
    MirrorCase,
    claude_records,
    codex_records,
    write_jsonl,
)

AGENT = "agent-a1b2c3d4e5f607182"
OTHER_AGENT = "agent-a9f8e7d6c5b4a3921"
OTHER_ID = "99999999-8888-7777-6666-555555555555"
DAY = 86400
REAL_OPEN_FILES = mirror._open_files


def days_ago(days: float) -> float:
    return time.time() - days * DAY


class HandoverCase(MirrorCase):
    def setUp(self):
        super().setUp()
        # MirrorCase keeps handover off for the suites about copying.
        mirror.set_handover(self.home, enabled=True)
        self.open_patch = mock.patch.object(mirror, "_open_files", return_value=set())
        self.open_files = self.open_patch.start()
        self.addCleanup(self.open_patch.stop)

    def old_claude(self, session_id=CLAUDE_ID, age=40, **kw) -> Path:
        return write_jsonl(
            self.home / ".claude/projects/-work-proj" / f"{session_id}.jsonl",
            claude_records(**kw), days_ago(age))

    def old_codex(self, stem=CODEX_STEM, age=40, **kw) -> Path:
        return write_jsonl(
            self.home / ".codex/sessions/2026/09/01" / f"{stem}.jsonl",
            codex_records(**kw), days_ago(age))

    def subagents(self, source: Path, ages=(40, 40)) -> list[Path]:
        folder = source.parent / source.stem / "subagents"
        names = (AGENT, OTHER_AGENT)
        return [write_jsonl(folder / f"{name}.jsonl", claude_records(f"sub {name}"),
                            days_ago(age))
                for name, age in zip(names, ages)]

    def copy_of(self, source: Path) -> Path:
        if source.parent.name == "subagents":
            session = source.parent.parent
            return (self.mirror_root / "claude" / session.parent.name / session.name
                    / "subagents" / source.name)
        if ".codex" in source.parts:
            return self.mirror_root / "codex/2026/09/01" / source.name
        return self.mirror_root / "claude" / source.parent.name / source.name

    def rel(self, source: Path) -> str:
        return str(self.copy_of(source).relative_to(self.mirror_root))

    def entry(self, source: Path) -> dict:
        return mirror.load_manifest(self.home)[self.rel(source)]

    def edit_manifest(self, change) -> None:
        path = mirror.manifest_path(self.home)
        body = json.loads(path.read_text())
        change(body["files"])
        path.write_text(json.dumps(body))

    def mirror_without_handover(self) -> None:
        mirror.set_handover(self.home, enabled=False)
        self.sync()
        mirror.set_handover(self.home, enabled=True)


class HandoverTests(HandoverCase):
    def test_a_stale_verified_transcript_is_handed_over(self):
        claude, codex = self.old_claude(), self.old_codex()
        before = {p: p.read_bytes() for p in (claude, codex)}
        result = self.sync()
        self.assertEqual((result.handed_over, result.handover_skipped), (2, 0))
        self.assertEqual(result.handed_over_bytes, sum(len(b) for b in before.values()))
        self.assertEqual(result.handover_days, 30)
        self.assertFalse(result.handover_dry_run)
        self.assertEqual(result.handover_by_harness, {
            "claude": {"files": 1, "bytes": len(before[claude])},
            "codex": {"files": 1, "bytes": len(before[codex])}})
        for source, data in before.items():
            self.assertFalse(os.path.lexists(source))
            # The copy holds the same bytes, compressed or not.
            self.assertEqual(zstd_copy.read_bytes(str(self.copy_of(source))), data)
            entry = self.entry(source)
            self.assertEqual(entry["source"], str(source))
            self.assertAlmostEqual(entry["handed_over_at"], time.time(), delta=60)

    def test_a_fresh_transcript_stays_and_is_not_counted(self):
        claude = self.old_claude(age=29)
        result = self.sync()
        self.assertTrue(claude.exists())
        self.assertEqual((result.handed_over, result.handover_skipped), (0, 0))
        self.assertNotIn("handed_over_at", self.entry(claude))

    def test_a_file_restore_could_not_find_stays(self):
        legacy = write_jsonl(self.home / ".claude/projects/-work-proj/agent-1a2b3c4d.jsonl",
                             claude_records(), days_ago(40))
        nested = write_jsonl(self.home / f".claude/projects/-work-proj/{CLAUDE_ID}/x/{OTHER_ID}.jsonl",
                             claude_records(), days_ago(40))
        odd = write_jsonl(self.home / ".codex/sessions/2026/09/01/notes.jsonl",
                          codex_records(), days_ago(40))
        result = self.sync()
        self.assertEqual(result.copied, 3)
        self.assertTrue(legacy.exists() and nested.exists() and odd.exists())
        # The nested file is no session at all; the other two are counted.
        self.assertEqual(result.handover_skipped_reasons, {mirror.SKIP_NOT_SESSION: 2})

    def test_the_days_setting_moves_the_threshold(self):
        claude = self.old_claude(age=10)
        mirror.set_handover(self.home, days=7)
        result = self.sync()
        self.assertEqual((result.handed_over, result.handover_days), (1, 7))
        self.assertFalse(claude.exists())

    def test_the_handed_over_session_lists_as_mirrored(self):
        self.old_claude()
        self.sync()
        rows = [r for r in self.sessions() if r["id"] == CLAUDE_ID]
        self.assertEqual(len(rows), 1)
        self.assertTrue(rows[0]["mirrored"])

    def test_no_copy_means_no_handover(self):
        claude = self.old_claude()
        with mock.patch.object(mirror, "_copy", side_effect=OSError(5, "disk full")):
            result = self.sync()
        self.assertEqual(result.failed, 1)
        self.assertTrue(claude.exists())
        self.assertEqual(result.handover_skipped_reasons, {mirror.SKIP_NO_COPY: 1})

    def test_a_copy_gone_from_disk_means_no_handover(self):
        claude = self.old_claude()
        self.mirror_without_handover()
        self.copy_of(claude).unlink()
        # The pass cannot copy it again either.
        with mock.patch.object(mirror, "_copy", side_effect=OSError(5, "disk full")):
            result = self.sync()
        self.assertTrue(claude.exists())
        self.assertEqual(result.handed_over, 0)
        self.assertEqual(result.handover_skipped_reasons, {mirror.SKIP_NO_COPY: 1})

    def test_a_copy_with_other_bytes_means_no_handover(self):
        claude = self.old_claude()
        self.mirror_without_handover()
        copy = self.copy_of(claude)
        data = bytearray(copy.read_bytes())
        data[10] ^= 1  # same size and mtime: only the hash can tell
        stat = copy.stat()
        copy.write_bytes(bytes(data))
        os.utime(copy, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        result = self.sync()
        self.assertEqual(result.unchanged, 1)
        self.assertTrue(claude.exists())
        self.assertEqual(result.handover_skipped_reasons, {mirror.SKIP_DIFFERS: 1})
        self.assertNotIn("handed_over_at", self.entry(claude))

    def test_a_copy_tied_to_another_source_means_no_handover(self):
        claude = self.old_claude()
        self.mirror_without_handover()
        other = write_jsonl(self.home / "elsewhere.jsonl", claude_records(), days_ago(40))
        rel = self.rel(claude)
        self.edit_manifest(lambda files: files[rel].update(source=str(other)))
        result = self.sync()
        self.assertEqual(result.conflicts, 1)
        self.assertTrue(claude.exists() and other.exists())
        self.assertEqual(result.handover_skipped_reasons, {mirror.SKIP_NOT_TIED: 1})

    def test_an_out_of_date_record_means_no_handover(self):
        claude = self.old_claude()
        self.mirror_without_handover()
        rel = self.rel(claude)
        # A record whose stat is not the file's (the copy loop passed it
        # as unchanged only because the copy could not be made again).
        self.edit_manifest(lambda files: files[rel].update(size=1))
        with mock.patch.object(mirror, "_copy", side_effect=OSError(5, "disk full")):
            result = self.sync()
        self.assertTrue(claude.exists())
        self.assertEqual(result.handover_skipped_reasons, {mirror.SKIP_STALE_RECORD: 1})

    def test_an_unreadable_manifest_hands_nothing_over(self):
        claude = self.old_claude()
        self.mirror_without_handover()
        mirror.manifest_path(self.home).write_text("{not json")
        result = self.sync()
        self.assertTrue(claude.exists())
        self.assertIsNone(result.handover_days)

    def test_a_symlinked_transcript_and_its_target_stay(self):
        outside = write_jsonl(self.home / "outside/a.jsonl", claude_records(), days_ago(40))
        link = self.home / ".claude/projects/-work-proj" / f"{CLAUDE_ID}.jsonl"
        link.parent.mkdir(parents=True)
        link.symlink_to(outside)
        os.utime(link, (days_ago(40), days_ago(40)), follow_symlinks=False)
        result = self.sync()
        self.assertEqual(result.copied, 1)  # still mirrored
        self.assertEqual(result.handed_over, 0)
        self.assertTrue(link.is_symlink() and outside.is_file())

    def test_a_path_through_a_linked_folder_is_never_removed(self):
        real = self.old_claude()
        linked = real.parent.parent / "-linked"
        linked.symlink_to(real.parent)
        through = linked / real.name
        table = mirror.roots(self.home)
        found, reason = mirror._check_handing(
            str(through), "claude", table, {}, set(), self.mirror_root, time.time(),
            time.time(), 30 * DAY)
        self.assertIsNone(found)
        self.assertEqual(reason, mirror.SKIP_SYMLINK)
        # And through _handover itself, with the link's path as walked.
        self.mirror_without_handover()
        entries = mirror.load_manifest(self.home)
        result = mirror.MirrorResult()
        handed = mirror._handover(
            Path(os.path.realpath(self.mirror_root)), table,
            {"claude/-linked/" + real.name: (str(through), "claude", False)},
            dict(entries), set(), 30, result)
        self.assertEqual(handed, set())
        self.assertTrue(real.exists())
        self.assertEqual(result.handover_skipped_reasons, {mirror.SKIP_SYMLINK: 1})

    def test_a_source_changed_between_hash_and_unlink_stays(self):
        claude = self.old_claude()
        real_hash = mirror._copy_sha256

        def hash_then_append(path):
            digest = real_hash(path)
            with open(claude, "a") as fh:  # the harness resumes right now
                fh.write(json.dumps(claude_records("one more")[0]) + "\n")
            return digest

        with mock.patch.object(mirror, "_copy_sha256", side_effect=hash_then_append):
            result = self.sync()
        self.assertTrue(claude.exists())
        self.assertIn("one more", claude.read_text())
        self.assertEqual(result.handover_skipped_reasons, {mirror.SKIP_CHANGED: 1})
        self.assertNotIn("handed_over_at", self.entry(claude))
        # The next pass copies the change, and the file is fresh now.
        again = self.sync()
        self.assertEqual((again.copied, again.handed_over), (1, 0))

    def test_a_source_changed_while_it_is_hashed_stays(self):
        claude = self.old_claude()
        st = os.lstat(claude)
        real_read = os.read
        appended = []

        def read_then_append(fd, n):
            chunk = real_read(fd, n)
            if chunk and not appended:  # the harness writes once mid-read
                appended.append(True)
                with open(claude, "a") as fh:
                    fh.write("{}\n")
            return chunk

        with mock.patch.object(mirror.os, "read", side_effect=read_then_append):
            self.assertIsNone(mirror._sha256(str(claude), st))
        # A file that is another one by now is refused before any read.
        self.assertIsNone(mirror._sha256(str(claude), st))

    def test_an_unlink_error_skips_the_file_and_the_pass_goes_on(self):
        claude, codex = self.old_claude(), self.old_codex()
        real_unlink = os.unlink

        def refuse_claude(path, *a, **kw):
            if str(path) == str(claude):
                raise PermissionError(13, "denied", str(path))
            return real_unlink(path, *a, **kw)

        with mock.patch.object(mirror.os, "unlink", side_effect=refuse_claude):
            result = self.sync()
        self.assertTrue(claude.exists())
        self.assertFalse(codex.exists())
        self.assertEqual(result.handed_over, 1)
        self.assertEqual(result.handover_skipped_reasons, {mirror.SKIP_ERROR: 1})

    def test_a_copy_is_never_deleted(self):
        claude, codex = self.old_claude(), self.old_codex()
        self.subagents(claude)
        self.sync()
        on_disk = sorted(p for p in self.mirror_root.rglob("*.jsonl"))
        self.assertEqual(len(on_disk), 4)
        self.sync()
        self.assertEqual(sorted(p for p in self.mirror_root.rglob("*.jsonl")), on_disk)

    def test_should_stop_hands_nothing_over(self):
        claude = self.old_claude()
        result = self.sync(should_stop=lambda: True)
        self.assertTrue(claude.exists())
        self.assertIsNone(result.handover_days)


class OpenAndLiveTests(HandoverCase):
    def test_an_open_file_stays(self):
        claude, codex = self.old_claude(), self.old_codex()
        self.open_files.return_value = {str(codex)}
        result = self.sync()
        self.assertTrue(codex.exists())
        self.assertFalse(claude.exists())
        self.assertEqual(result.handover_skipped_reasons, {mirror.SKIP_OPEN: 1})

    def test_without_an_open_check_codex_stays_and_claude_uses_the_registry(self):
        claude, codex = self.old_claude(), self.old_codex()
        self.open_files.return_value = None
        result = self.sync()
        self.assertTrue(codex.exists())
        self.assertFalse(claude.exists())
        self.assertEqual(result.handover_skipped_reasons, {mirror.SKIP_UNKNOWN_OPEN: 1})

    def test_a_live_claude_session_stays(self):
        claude = self.old_claude()
        registry = self.home / ".claude/sessions"
        registry.mkdir(parents=True)
        (registry / f"{os.getpid()}.json").write_text(
            json.dumps({"pid": os.getpid(), "sessionId": CLAUDE_ID, "cwd": "/work/proj"}))
        result = self.sync()
        self.assertTrue(claude.exists())
        self.assertEqual(result.handover_skipped_reasons, {mirror.SKIP_LIVE: 1})

    def test_a_dead_registry_entry_does_not_hold_it(self):
        claude = self.old_claude()
        registry = self.home / ".claude/sessions"
        registry.mkdir(parents=True)
        dead = subprocess.Popen([sys.executable, "-c", "pass"])
        dead.wait()
        (registry / f"{dead.pid}.json").write_text(
            json.dumps({"pid": dead.pid, "sessionId": CLAUDE_ID}))
        result = self.sync()
        self.assertFalse(claude.exists())
        self.assertEqual(result.handed_over, 1)

    @unittest.skipUnless(shutil.which("lsof") or os.path.exists("/usr/sbin/lsof"),
                         "needs lsof")
    def test_lsof_finds_a_file_held_open(self):
        claude, codex = self.old_claude(), self.old_codex()
        with open(codex, "ab"):
            found = REAL_OPEN_FILES([str(claude), str(codex)])
            if found is None:
                self.skipTest("lsof could not answer here")
            self.assertEqual(found, {str(codex)})
            with mock.patch.object(mirror, "_open_files", side_effect=REAL_OPEN_FILES):
                result = self.sync()
        self.assertTrue(codex.exists())
        self.assertFalse(claude.exists())
        self.assertEqual(result.handover_skipped_reasons, {mirror.SKIP_OPEN: 1})

    def test_no_lsof_reads_as_unknown(self):
        with mock.patch("shutil.which", return_value=None), \
                mock.patch.object(mirror.os.path, "exists", return_value=False):
            self.assertIsNone(REAL_OPEN_FILES(["/x"]))

    def test_an_lsof_error_reads_as_unknown(self):
        failed = subprocess.CompletedProcess([], 1, b"", b"lsof: status error on /x\n")
        with mock.patch("shutil.which", return_value="/usr/sbin/lsof"), \
                mock.patch("subprocess.run", return_value=failed):
            self.assertIsNone(REAL_OPEN_FILES(["/x"]))
        timed_out = subprocess.TimeoutExpired("lsof", 60)
        with mock.patch("shutil.which", return_value="/usr/sbin/lsof"), \
                mock.patch("subprocess.run", side_effect=timed_out):
            self.assertIsNone(REAL_OPEN_FILES(["/x"]))
        listed = subprocess.CompletedProcess([], 1, b"p1\nf3\ni42\nn/x\n", b"")
        with mock.patch("shutil.which", return_value="/usr/sbin/lsof"), \
                mock.patch("subprocess.run", return_value=listed):
            self.assertEqual(REAL_OPEN_FILES(["/x", "/y"]), {"/x"})

    def test_an_open_file_named_by_inode_counts(self):
        claude = self.old_claude()
        ino = claude.stat().st_ino
        listed = subprocess.CompletedProcess([], 0, f"p1\nf3\ni{ino}\nn/other/name\n".encode(),
                                             b"")
        with mock.patch("shutil.which", return_value="/usr/sbin/lsof"), \
                mock.patch("subprocess.run", return_value=listed):
            self.assertEqual(REAL_OPEN_FILES([str(claude)]), {str(claude)})


class SubagentTests(HandoverCase):
    def test_a_session_goes_with_its_subagents_and_empty_folders(self):
        claude = self.old_claude()
        subs = self.subagents(claude)
        data = {p: p.read_bytes() for p in [claude, *subs]}
        result = self.sync()
        self.assertEqual(result.handed_over, 3)
        for path, body in data.items():
            self.assertFalse(os.path.lexists(path))
            self.assertEqual(zstd_copy.read_bytes(str(self.copy_of(path))), body)
            self.assertIn("handed_over_at", self.entry(path))
        self.assertFalse((claude.parent / CLAUDE_ID).exists())
        self.assertTrue(claude.parent.is_dir())  # the project folder stays

    def test_a_folder_with_other_files_stays(self):
        claude = self.old_claude()
        subs = self.subagents(claude)
        extra = claude.parent / CLAUDE_ID / "tool-results" / "out.txt"
        extra.parent.mkdir()
        extra.write_text("kept")
        hidden = subs[0].parent / ".notes.jsonl"
        hidden.write_text("kept")
        result = self.sync()
        self.assertEqual(result.handed_over, 3)
        self.assertEqual(extra.read_text(), "kept")
        self.assertEqual(hidden.read_text(), "kept")
        self.assertFalse(any(p.exists() for p in subs))

    def test_one_fresh_subagent_keeps_the_whole_session(self):
        claude = self.old_claude()
        subs = self.subagents(claude, ages=(40, 1))
        result = self.sync()
        self.assertEqual(result.handed_over, 0)
        self.assertTrue(claude.exists() and all(p.exists() for p in subs))
        self.assertEqual(result.handover_skipped_reasons, {mirror.SKIP_FRESH: 3})

    def test_a_subagent_whose_copy_differs_keeps_the_whole_session(self):
        claude = self.old_claude()
        subs = self.subagents(claude)
        self.mirror_without_handover()
        copy = self.copy_of(subs[1])
        stat = copy.stat()
        data = bytearray(copy.read_bytes())
        data[5] ^= 1
        copy.write_bytes(bytes(data))
        os.utime(copy, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        result = self.sync()
        self.assertTrue(claude.exists() and all(p.exists() for p in subs))
        self.assertEqual(result.handover_skipped_reasons, {mirror.SKIP_DIFFERS: 3})

    def test_a_linked_subagent_keeps_the_whole_session(self):
        claude = self.old_claude()
        subs = self.subagents(claude)
        outside = write_jsonl(self.home / "outside/agent.jsonl", claude_records(), days_ago(40))
        (subs[0].parent / "agent-linked.jsonl").symlink_to(outside)
        result = self.sync()
        self.assertTrue(claude.exists() and all(p.exists() for p in subs))
        # The session, its two subagents and the link.
        self.assertEqual(result.handover_skipped_reasons, {mirror.SKIP_SYMLINK: 4})

    def test_a_failed_subagent_unlink_leaves_the_session(self):
        claude = self.old_claude()
        subs = self.subagents(claude)
        real_unlink = os.unlink

        def refuse_second(path, *a, **kw):
            if str(path) == str(subs[1]):
                raise PermissionError(13, "denied", str(path))
            return real_unlink(path, *a, **kw)

        with mock.patch.object(mirror.os, "unlink", side_effect=refuse_second):
            result = self.sync()
        self.assertTrue(claude.exists() and subs[1].exists())
        self.assertFalse(subs[0].exists())
        self.assertEqual(result.handed_over, 1)
        self.assertEqual(result.handover_skipped, 2)


class DryRunAndSettingsTests(HandoverCase):
    def test_a_dry_run_deletes_nothing_and_counts_what_would_go(self):
        claude, codex = self.old_claude(), self.old_codex()
        subs = self.subagents(claude)
        fresh = self.old_claude(OTHER_ID, age=1)
        sizes = {p: p.stat().st_size for p in (claude, codex, *subs)}
        result = self.sync(dry_run=True)
        self.assertTrue(all(p.exists() for p in (claude, codex, fresh, *subs)))
        self.assertEqual(result.handed_over, 0)
        self.assertEqual(result.would_hand_over, 4)
        self.assertEqual(result.would_hand_over_bytes, sum(sizes.values()))
        self.assertTrue(result.handover_dry_run)
        self.assertEqual(result.handover_by_harness, {
            "claude": {"files": 3, "bytes": sizes[claude] + sum(sizes[s] for s in subs)},
            "codex": {"files": 1, "bytes": sizes[codex]}})
        self.assertFalse(any("handed_over_at" in e for e in mirror.load_manifest(self.home).values()))
        # The copies were still made: a dry run is a normal pass otherwise.
        self.assertEqual(result.copied, 5)

    def test_a_dry_run_reports_even_while_handover_is_off(self):
        claude = self.old_claude()
        mirror.set_handover(self.home, enabled=False)
        result = self.sync(dry_run=True)
        self.assertEqual((result.would_hand_over, result.handover_days), (1, 30))
        self.assertTrue(claude.exists())

    def test_off_hands_nothing_over(self):
        claude = self.old_claude()
        mirror.set_handover(self.home, enabled=False)
        result = self.sync()
        self.assertTrue(claude.exists())
        self.assertIsNone(result.handover_days)

    def test_zero_days_is_off(self):
        claude = self.old_claude()
        self.assertFalse(mirror.set_handover(self.home, days=0)["enabled"])
        self.sync()
        self.assertTrue(claude.exists())
        # Turning it on again brings the default days back.
        self.assertEqual(mirror.set_handover(self.home, enabled=True),
                         {"enabled": True, "days": 30})

    def test_settings_default_and_unreadable_values(self):
        state = mirror.transcripts_dir_for(self.home) / mirror.STATE_FILE
        state.unlink()
        self.assertEqual(mirror.handover_settings(self.home), {"enabled": True, "days": 30})
        for bad in ("30", 2.5, True, -1, None):
            state.write_text(json.dumps({"handover_days": bad}))
            self.assertFalse(mirror.handover_settings(self.home)["enabled"], bad)
        with self.assertRaises(ValueError):
            mirror.set_handover(self.home, days=-3)

    def test_status_counts_handed_over_copies(self):
        self.old_claude()
        self.sync()
        body = mirror.status(self.home)
        self.assertEqual(body["handover"], {"enabled": True, "days": 30})
        self.assertEqual(body["handed_over"], 1)
        self.assertGreater(body["handed_over_bytes"], 0)
        self.assertEqual(body["last_pass"]["handed_over"], 1)
        rows = dict(mirror_lines(mirror.audit(self.home)))
        self.assertIn("on, after 30 days", rows["handover"])
        self.assertIn("1 transcript handed over", rows["handover"])
        self.assertIn("1 handed over", rows["last pass"])


class RestoreAndCompressTests(HandoverCase):
    @unittest.skipUnless(shutil.which("zstd"), "needs zstd")
    def test_the_same_pass_compresses_the_handed_over_copy(self):
        claude = self.old_claude()
        data = claude.read_bytes()
        result = self.sync()
        self.assertEqual((result.handed_over, result.compressed, result.orphaned), (1, 1, 1))
        copy = self.copy_of(claude)
        self.assertTrue(zstd_copy.is_frame(copy.read_bytes()[:4]))
        self.assertEqual(zstd_copy.read_bytes(str(copy)), data)
        entry = self.entry(claude)
        self.assertEqual((entry["compressed"], entry["plain_size"]), ("zstd", len(data)))

    def test_restore_brings_a_handed_over_session_back(self):
        claude = self.old_claude()
        subs = self.subagents(claude)
        data = {p: p.read_bytes() for p in [claude, *subs]}
        mtime = claude.stat().st_mtime_ns
        self.sync()
        self.assertFalse(claude.exists())
        result = run_swe(self.home, "session", "restore", CLAUDE_ID)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        for path, body in data.items():
            self.assertEqual(path.read_bytes(), body)
        self.assertEqual(claude.stat().st_mtime_ns, mtime)
        entry = self.entry(claude)
        self.assertNotIn("handed_over_at", entry)
        self.assertIn("restored_at", entry)
        # The restored file is still old, but the next pass leaves it be.
        again = self.sync()
        self.assertEqual(again.handed_over, 0)
        self.assertEqual(again.handover_skipped_reasons, {mirror.SKIP_RESTORED: 3})
        self.assertTrue(claude.exists() and all(p.exists() for p in subs))

    @unittest.skipUnless(shutil.which("zstd"), "needs zstd")
    def test_a_restored_session_with_a_compressed_copy_is_verified_by_its_plain_bytes(self):
        claude = self.old_claude()
        data = claude.read_bytes()
        self.sync()
        self.assertEqual(run_swe(self.home, "session", "restore", CLAUDE_ID).returncode, 0)
        self.assertTrue(zstd_copy.is_frame(self.copy_of(claude).read_bytes()[:4]))
        rel = self.rel(claude)
        # Long after the restore, never resumed: handover takes it again,
        # checking the source against the frame's decoded bytes.
        self.edit_manifest(lambda files: files[rel].update(restored_at=days_ago(31)))
        result = self.sync()
        self.assertEqual(result.handed_over, 1, result.handover_skipped_reasons)
        self.assertFalse(claude.exists())
        self.assertEqual(zstd_copy.read_bytes(str(self.copy_of(claude))), data)


class CommandTests(HandoverCase):
    def mirror_cmd(self, *args):
        return run_swe(self.home, "session", "mirror", *args)

    def test_dry_run_json_reports_and_deletes_nothing(self):
        claude = self.old_claude()
        result = self.mirror_cmd("--dry-run", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        body = decode(result)["data"]
        self.assertTrue(claude.exists())
        self.assertTrue(body["pass"]["handover_dry_run"])
        self.assertEqual(body["pass"]["would_hand_over"], 1)
        self.assertEqual(body["pass"]["handed_over"], 0)
        self.assertEqual(body["pass"]["handover_by_harness"]["claude"]["files"], 1)
        self.assertEqual(body["handover"], {"enabled": True, "days": 30})

    def test_dry_run_text(self):
        claude = self.old_claude()
        result = self.mirror_cmd("--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Dry run: would hand over 1 transcript", result.stdout)
        self.assertIn("claude 1", result.stdout)
        self.assertIn("Nothing was deleted.", result.stdout)
        self.assertTrue(claude.exists())

    def test_a_pass_reports_what_it_handed_over(self):
        claude = self.old_claude()
        result = self.mirror_cmd()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Handed over 1 transcript", result.stdout)
        self.assertIn("swe session restore", result.stdout)
        self.assertIn("Handover is on, after 30 days", result.stdout)
        self.assertFalse(claude.exists())

    def test_settings_change_without_a_pass(self):
        claude = self.old_claude()
        result = self.mirror_cmd("--handover-days=60", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        body = decode(result)["data"]
        self.assertIsNone(body["pass"])
        self.assertEqual(body["handover"], {"enabled": True, "days": 60})
        self.assertTrue(claude.exists())
        state = json.loads((self.mirror_root / "mirror.json").read_text())
        self.assertEqual(state["handover_days"], 60)
        off = self.mirror_cmd("--handover=off")
        self.assertEqual(off.returncode, 0, off.stderr)
        self.assertIn("Handover is off", off.stdout)
        self.assertFalse(mirror.handover_settings(self.home)["enabled"])
        self.mirror_cmd()
        self.assertTrue(claude.exists())
        on = self.mirror_cmd("--handover=on", "--json")
        self.assertEqual(decode(on)["data"]["handover"], {"enabled": True, "days": 60})

    def test_bad_handover_flags_are_refused(self):
        for args in (["--handover=maybe"], ["--handover-days=-1"], ["--handover-days=3.5"],
                     ["--handover"], ["--handover=on", "--handover-days=0"],
                     ["--dry-run", "--status"], ["--dry-run", "--handover=on"],
                     ["--dry-run", "--off"], ["--dry-run", "--purge=x"],
                     ["--handover=on", "--sweep-tmp"], ["--handover-days=3", "--purge=x"]):
            result = self.mirror_cmd(*args)
            self.assertEqual(result.returncode, 1, args)
        self.assertEqual(mirror.handover_settings(self.home), {"enabled": True, "days": 30})

    def test_dry_run_with_mirroring_off_runs_no_pass(self):
        claude = self.old_claude()
        mirror.set_enabled(self.home, False)
        result = self.mirror_cmd("--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Mirroring is off", result.stdout)
        self.assertTrue(claude.exists())

    def test_the_index_command_hands_over_too(self):
        claude = self.old_claude()
        result = run_swe(self.home, "session", "index")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Handed over 1 stale transcript", result.stdout)
        self.assertFalse(claude.exists())


if __name__ == "__main__":
    unittest.main()
