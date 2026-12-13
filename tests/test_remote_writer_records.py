"""Continue in SWE and Claude Code's per-process records.

The folder check (``supervise.local_folder_writer_pids``) counts every
``claude`` process whose current directory is the session's folder,
because a plain ``claude`` names no session in its arguments. Claude Code
writes one record per live process at ``<config dir>/sessions/<pid>.json``
(``pid``, ``sessionId``, ``procStart``, ``entrypoint``, ``name``, ...).
The hub reads it only to narrow the refusal, and only a record it can
trust narrows anything.

The rules the matrix below checks for every combination of up to three
folder processes, each in one record state, under three config-home
layouts, with and without a process that names the session in its
arguments:

1. A process whose trusted record names another session never blocks,
   and its pid never appears in the message.
2. A process with no trusted record (absent, unreadable, malformed, a pid
   that is not its filename's, a ``procStart`` that is not the live
   process's start, no ``sessionId``, a process ``ps`` cannot place)
   blocks exactly as before.
3. A process whose trusted record names this session blocks; the Claude
   desktop app gets its own wording with the session's name, anything
   else the terminal wording with that pid.
4. The message lists only pids that block.
5. Records are read from the session's account home when it has one,
   else from ``~/.claude``; a record anywhere else is no record.
6. A process that names the session in its arguments always blocks.
"""

from __future__ import annotations

import calendar
import itertools
import json
import os
import re
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from swe.remote import hub as hub_mod
from swe.remote import supervise
from swe.sessions.models import Session

from tests._tempdir import temp_dir

SID = "8d1af3b5-0000-4000-8000-00000000a001"
OTHER = "8d1af3b5-0000-4000-8000-00000000b002"
NAME = "Software license status"
# Sun Dec 13 05:36:48 2026 UTC, the start time in the record Kai saw.
BASE_START = 1797140208

_DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep",
           "Oct", "Nov", "Dec")


def proc_start(epoch: int) -> str:
    """``epoch`` the way Claude Code writes ``procStart``: ``ps -o lstart``
    in UTC, English names whatever the locale."""
    t = time.gmtime(epoch)
    return (f"{_DAYS[t.tm_wday]} {_MONTHS[t.tm_mon - 1]} {t.tm_mday:2d} "
            f"{t.tm_hour:02d}:{t.tm_min:02d}:{t.tm_sec:02d} {t.tm_year}")


# Record states. ``trusted`` is what the hub may believe; ``session`` is
# the session such a record names, when trusted.
STATES = {
    "absent": dict(trusted=False),
    "unreadable_dir": dict(trusted=False),
    "binary": dict(trusted=False),
    "malformed": dict(trusted=False),
    "not_object": dict(trusted=False),
    "wrong_pid": dict(trusted=False),
    "pid_as_text": dict(trusted=False),
    "stale_start": dict(trusted=False),
    "bad_start": dict(trusted=False),
    "huge_year": dict(trusted=False),
    "no_session": dict(trusted=False),
    "ps_lost_it": dict(trusted=False),
    "other": dict(trusted=True, session=OTHER),
    "this_desktop": dict(trusted=True, session=SID, desktop=True, name=NAME),
    "this_desktop_unnamed": dict(trusted=True, session=SID, desktop=True,
                                 name=""),
    # A title with no UTF-8 form (a lone surrogate JSON lets through):
    # the reply could not carry it, so the unnamed wording.
    "this_desktop_bad_name": dict(trusted=True, session=SID, desktop=True,
                                  name=""),
    "this_terminal": dict(trusted=True, session=SID, desktop=False),
}


def record_for(pid: int, state: str) -> dict | bytes | str | None:
    start = proc_start(BASE_START + pid)
    good = {"pid": pid, "sessionId": SID, "cwd": "/w",
            "startedAt": (BASE_START + pid + 12) * 1000, "procStart": start,
            "kind": "interactive", "entrypoint": "cli", "status": "idle"}
    if state == "absent":
        return None
    if state == "binary":
        return b"\xff\xfe\x00{"
    if state == "malformed":
        return '{"pid": ' + str(pid) + ', "sessionId": '
    if state == "not_object":
        return json.dumps([pid, SID])
    if state == "wrong_pid":
        return dict(good, pid=pid + 1)
    if state == "pid_as_text":
        return dict(good, pid=str(pid))
    if state == "stale_start":
        # The file of an earlier process that had this pid.
        return dict(good, procStart=proc_start(BASE_START + pid - 3600))
    if state == "bad_start":
        return dict(good, procStart="yesterday")
    if state == "huge_year":
        return dict(good, procStart="Sun Dec 13 05:36:48 10000000000")
    if state == "no_session":
        return {k: v for k, v in good.items() if k != "sessionId"}
    if state == "ps_lost_it":
        return good
    if state == "other":
        return dict(good, sessionId=OTHER, entrypoint="claude-desktop",
                    name="Another chat")
    if state == "this_desktop":
        return dict(good, entrypoint="claude-desktop", name=NAME)
    if state == "this_desktop_unnamed":
        return {k: v for k, v in dict(good, entrypoint="claude-desktop").items()
                if k != "name"}
    if state == "this_desktop_bad_name":
        return dict(good, entrypoint="claude-desktop", name="\ud800")
    if state == "this_terminal":
        return good
    raise AssertionError(state)


def write_record(sessions: Path, pid: int, state: str) -> None:
    sessions.mkdir(parents=True, exist_ok=True)
    path = sessions / f"{pid}.json"
    if state == "unreadable_dir":
        path.mkdir()
        return
    body = record_for(pid, state)
    if body is None:
        return
    if isinstance(body, bytes):
        path.write_bytes(body)
    elif isinstance(body, str):
        path.write_text(body)
    else:
        path.write_text(json.dumps(body))


DESKTOP = ('This session is open in the Claude desktop app as "{name}". '
           "Close or archive it there, then try again.")
DESKTOP_UNNAMED = ("This session is open in the Claude desktop app. "
                   "Close or archive it there, then try again.")


def listed_pids(message: str) -> set[int]:
    """The pids a refusal names: the ones in its ``(pid ...)`` or
    ``(pids ...)`` parenthesis."""
    found = re.findall(r"\(pids? ([0-9, ]+)\)", message)
    return {int(p) for group in found for p in group.replace(",", " ").split()}


def kind_of(message: str) -> str:
    if message.startswith("This session is open in the Claude desktop app"):
        return "desktop"
    if "still has this session open in a terminal" in message:
        return "terminal"
    if "may have this session open" in message:
        return "folder"
    return "unknown"


class WriterRecordMatrix(unittest.TestCase):
    """Every combination, run in process against ``_writer_refusal``."""

    def setUp(self):
        self.tmp = temp_dir(self)
        self.work = self.tmp / "work"
        self.work.mkdir()

    def refusal(self, case: Path, pids: list[int], states: dict[int, str],
                layout: str, argv: list[int]) -> str | None:
        home = case / "home"
        account = case / "accounts" / "claude" / "a1" / "home"
        session = Session(timestamp=0, agent="Claude Code",
                          path=str(self.work), session_id=SID,
                          tool_name="claude",
                          account_home=str(account) if layout != "default"
                          else "")
        where = {"default": home / ".claude", "account": account,
                 "account_misplaced": home / ".claude"}[layout]
        for pid in pids:
            write_record(where / "sessions", pid, states[pid])
        live = {pid: BASE_START + pid for pid in pids
                if states[pid] != "ps_lost_it"}
        handler = SimpleNamespace(_state=SimpleNamespace(home=home))
        with mock.patch.object(supervise, "_local_writer_pids",
                               return_value=list(argv)), \
                mock.patch.object(supervise, "local_folder_writer_pids",
                                  return_value=sorted(pids)), \
                mock.patch.object(supervise, "_start_times", create=True,
                                  side_effect=lambda asked: {
                                      p: live[p] for p in asked if p in live}), \
                mock.patch.object(Path, "home", return_value=home):
            return hub_mod._Handler._writer_refusal(handler, session)

    def expected(self, pids, states, layout, argv):
        trusted = {}
        if layout != "account_misplaced":
            trusted = {pid: STATES[states[pid]] for pid in pids
                       if STATES[states[pid]]["trusted"]}

        def holder_message(holders, others=()):
            # Every blocking pid is named, except a desktop-app holder,
            # which is named by its session's title.
            desktop = [pid for pid in holders
                       if trusted.get(pid, {}).get("session") == SID
                       and trusted[pid].get("desktop")]
            if desktop:
                rest = {p for p in holders if p not in desktop} | set(others)
                return ("desktop", rest, trusted[desktop[0]]["name"])
            return ("terminal", set(holders) | set(others), None)

        # A process naming the session in its arguments always holds it;
        # the folder's other processes are judged by their records.
        blocking = [pid for pid in sorted(pids) if pid not in argv
                    and trusted.get(pid, {}).get("session") != OTHER]
        this = [pid for pid in blocking
                if trusted.get(pid, {}).get("session") == SID]
        unknown = [pid for pid in blocking if pid not in this]
        holders = list(argv) + this
        if holders:
            return holder_message(holders, unknown)
        if not unknown:
            return None
        return ("folder", set(unknown), None)

    def test_every_combination_of_records_layouts_and_writers(self):
        names = list(STATES)
        base_pids = (41001, 41002, 41003)
        cases = 0
        for size in (1, 2, 3):
            for combo in itertools.combinations_with_replacement(names, size):
                pids = list(base_pids[:size])
                states = dict(zip(pids, combo))
                for layout in ("default", "account", "account_misplaced"):
                    for argv in ([], [pids[0]]):
                        cases += 1
                        case = self.tmp / f"c{cases}"
                        label = (combo, layout, argv)
                        got = self.refusal(case, pids, states, layout, argv)
                        want = self.expected(pids, states, layout, argv)
                        if want is None:
                            self.assertIsNone(got, label)
                            continue
                        self.assertIsNotNone(got, label)
                        kind, want_pids, name = want
                        self.assertEqual(kind_of(got), kind, (label, got))
                        if kind == "desktop":
                            self.assertTrue(got.startswith(
                                DESKTOP.format(name=name) if name
                                else DESKTOP_UNNAMED), (label, got))
                        self.assertEqual(listed_pids(got), want_pids,
                                         (label, got))
                        if kind == "folder":
                            self.assertIn(str(self.work), got, label)
                        # Never a pid that does not block.
                        other = {pid for pid in pids
                                 if states[pid] == "other"
                                 and layout != "account_misplaced"
                                 and pid not in argv}
                        self.assertFalse(listed_pids(got) & other,
                                         (label, got))
        self.assertGreater(cases, 6000)

    def test_kais_case_one_idle_session_among_five_in_one_folder(self):
        # Five desktop sessions open in one repo; the one being continued
        # is open in the desktop app, the other four name other sessions.
        pids = [10291, 22936, 23822, 24088, 24533]
        states = {pid: "other" for pid in pids}
        states[22936] = "this_desktop"
        got = self.refusal(self.tmp / "kai", pids, states, "default", [])
        self.assertEqual(got, DESKTOP.format(name=NAME))
        # Closed there: Continue goes ahead.
        states[22936] = "other"
        self.assertIsNone(self.refusal(self.tmp / "kai2", pids, states,
                                       "default", []))

    def test_a_holder_and_an_unrecorded_process_are_both_named(self):
        # Seen in review: 55855 recorded for this session, 61290 with no
        # record. Naming only 55855 sends the person into a second refusal.
        got = self.refusal(self.tmp / "t", [55855, 61290],
                           {55855: "this_terminal", 61290: "absent"},
                           "default", [])
        self.assertEqual(listed_pids(got), {55855, 61290})
        self.assertTrue(got.startswith(
            "claude still has this session open in a terminal (pid 55855)"), got)
        self.assertIn("close it as well (pid 61290).", got)
        got = self.refusal(self.tmp / "d", [55855, 61290, 61291],
                           {55855: "this_desktop", 61290: "absent",
                            61291: "malformed"}, "default", [])
        self.assertEqual(got, DESKTOP.format(name=NAME) + " 2 claude processes "
                         f"running in {self.work} may have it open too; close "
                         "them as well (pids 61290, 61291).")

    def test_an_argv_holder_and_a_bare_folder_process_are_both_named(self):
        # 55855 runs `claude --resume SID`; bare 61290 also sits in the
        # folder with no record. One refusal names both.
        got = self.refusal(self.tmp / "a", [55855, 61290],
                           {55855: "absent", 61290: "absent"},
                           "default", [55855])
        self.assertEqual(listed_pids(got), {55855, 61290})
        self.assertTrue(got.startswith(
            "claude still has this session open in a terminal (pid 55855)"), got)

    def test_an_argv_holder_still_refuses_when_the_folder_check_fails(self):
        handler = SimpleNamespace(_state=SimpleNamespace(home=self.tmp))
        session = Session(timestamp=0, agent="Claude Code",
                          path=str(self.work), session_id=SID,
                          tool_name="claude")
        with mock.patch.object(supervise, "_local_writer_pids",
                               return_value=[4242]), \
                mock.patch.object(
                    supervise, "local_folder_writer_pids",
                    side_effect=supervise.WriterCheckFailed("ps")):
            got = hub_mod._Handler._writer_refusal(handler, session)
        self.assertEqual(listed_pids(got), {4242})
        self.assertEqual(kind_of(got), "terminal")

    def test_a_check_that_cannot_run_still_refuses(self):
        handler = SimpleNamespace(_state=SimpleNamespace(home=self.tmp))
        session = Session(timestamp=0, agent="Claude Code",
                          path=str(self.work), session_id=SID,
                          tool_name="claude")
        with mock.patch.object(supervise, "_local_writer_pids",
                               return_value=[]), \
                mock.patch.object(
                    supervise, "local_folder_writer_pids",
                    side_effect=supervise.WriterCheckFailed("ps")):
            got = hub_mod._Handler._writer_refusal(handler, session)
        self.assertIn("could not check", got)

    def test_records_never_narrow_another_harness(self):
        # Only Claude Code writes these records: a codex process in the
        # folder blocks whatever a file of that name says.
        home = self.tmp / "home"
        write_record(home / ".claude" / "sessions", 41001, "other")
        handler = SimpleNamespace(_state=SimpleNamespace(home=home))
        session = Session(timestamp=0, agent="Codex", path=str(self.work),
                          session_id=SID, tool_name="codex")
        with mock.patch.object(supervise, "_local_writer_pids",
                               return_value=[]), \
                mock.patch.object(supervise, "local_folder_writer_pids",
                                  return_value=[41001]), \
                mock.patch.object(supervise, "_start_times", create=True,
                                  return_value={41001: BASE_START + 41001}):
            got = hub_mod._Handler._writer_refusal(handler, session)
        self.assertEqual(listed_pids(got), {41001})
        self.assertEqual(kind_of(got), "folder")


class RecordFileTest(unittest.TestCase):
    """Only a small regular file is read as a record; nothing hangs."""

    def setUp(self):
        self.config = temp_dir(self) / ".claude"
        self.sessions = self.config / "sessions"
        self.sessions.mkdir(parents=True)
        self.pid = 41001
        self.path = self.sessions / f"{self.pid}.json"
        self.good = json.dumps(record_for(self.pid, "this_desktop"))
        self.live = mock.patch.object(
            supervise, "_start_times",
            return_value={self.pid: BASE_START + self.pid})
        self.live.start()
        self.addCleanup(self.live.stop)

    def records(self):
        """``claude_process_records`` in a thread, failing if it hangs."""
        out = []
        worker = threading.Thread(target=lambda: out.append(
            supervise.claude_process_records([self.pid], self.config)),
            daemon=True)
        worker.start()
        worker.join(5)
        self.assertFalse(worker.is_alive(), "the record read blocked")
        return out[0]

    def test_a_regular_file_is_read(self):
        self.path.write_text(self.good)
        self.assertEqual(self.records()[self.pid].name, NAME)

    def test_a_fifo_is_no_record_and_does_not_block(self):
        if not hasattr(os, "mkfifo"):
            self.skipTest("no FIFOs here")
        os.mkfifo(self.path)
        self.assertEqual(self.records(), {})

    def test_a_link_is_no_record_even_to_a_good_file(self):
        real = self.sessions / "elsewhere.json"
        real.write_text(self.good)
        self.path.symlink_to(real)
        self.assertEqual(self.records(), {})

    def test_a_link_to_an_endless_device_is_no_record(self):
        if not os.path.exists("/dev/zero"):
            self.skipTest("no /dev/zero here")
        self.path.symlink_to("/dev/zero")
        self.assertEqual(self.records(), {})

    def test_an_oversized_file_is_no_record(self):
        padded = json.loads(self.good)
        padded["pad"] = "x" * (supervise._RECORD_MAX_BYTES + 1)
        self.path.write_text(json.dumps(padded))
        self.assertEqual(self.records(), {})


class RecordTitleTest(unittest.TestCase):
    def test_controls_are_removed_and_the_title_is_capped(self):
        title = supervise._record_title
        self.assertEqual(title("Fix\x1b[31m the\x07 bug\x00"), "Fix[31m the bug")
        self.assertEqual(title("a\u202eb\u2066c"), "abc")
        self.assertEqual(title("  two\n\tlines  "), "two lines")
        self.assertEqual(title("\ud800"), "")
        self.assertEqual(title("\x1b\x1b"), "")
        self.assertEqual(title(None), "")
        self.assertEqual(title("\U0001F469\u200d\U0001F4BB work"),
                         "\U0001F469\u200d\U0001F4BB work")
        long = title("x" * 500)
        self.assertEqual(len(long), supervise._TITLE_MAX_CHARS)
        self.assertTrue(long.endswith("…"))

    def test_the_refusal_quotes_the_cleaned_title(self):
        session = Session(timestamp=0, agent="Claude Code", path="/w",
                          session_id=SID, tool_name="claude")
        record = supervise.ClaudeProcessRecord(
            41001, SID, "claude-desktop",
            supervise._record_title("\x1b]0;pwned\x07Chat"))
        got = hub_mod._holder_refusal(session, [41001], {41001: record})
        self.assertNotIn("\x1b", got)
        self.assertNotIn("\x07", got)
        self.assertTrue(got.startswith(
            'This session is open in the Claude desktop app as "]0;pwnedChat".'))


class ProcStartTest(unittest.TestCase):
    """``procStart`` against the live start time ``ps`` reports."""

    def test_the_record_format_parses_as_utc(self):
        self.assertEqual(supervise._parse_lstart("Sun Dec 13 05:36:48 2026"),
                         calendar.timegm((2026, 12, 13, 5, 36, 48)))
        self.assertEqual(supervise._parse_lstart("Thu Jan  1 00:00:11 1970"),
                         11)
        for bad in ("", "yesterday", "Sun Dec 13 05:36 2026",
                    "Sun Foo 13 05:36:48 2026", "Sun Dec 99 05:36:48 2026",
                    "Sun Dec 13 05:36:48 10000000000",
                    "Sun Dec 13 99999999999999999999:00:00 2026",
                    None, 12):
            self.assertIsNone(supervise._parse_lstart(bad), bad)

    def test_a_live_process_matches_a_record_written_from_its_start(self):
        # A real child and the real `ps`: the record trusted only while its
        # procStart is the child's own start time.
        proc = subprocess.Popen([sys.executable, "-c",
                                 "import time; time.sleep(30)"])
        self.addCleanup(proc.wait)
        self.addCleanup(proc.kill)
        live = supervise._start_times([proc.pid])
        if proc.pid not in live:
            self.skipTest("ps cannot report a start time here")
        self.assertLess(abs(live[proc.pid] - time.time()), 120)
        config = temp_dir(self) / ".claude"
        sessions = config / "sessions"
        sessions.mkdir(parents=True)
        record = {"pid": proc.pid, "sessionId": SID,
                  "procStart": proc_start(live[proc.pid]),
                  "entrypoint": "claude-desktop", "name": NAME}
        (sessions / f"{proc.pid}.json").write_text(json.dumps(record))
        found = supervise.claude_process_records([proc.pid], config)
        self.assertEqual(found[proc.pid].session_id, SID)
        self.assertEqual(found[proc.pid].entrypoint, "claude-desktop")
        self.assertEqual(found[proc.pid].name, NAME)
        record["procStart"] = proc_start(live[proc.pid] - 3600)
        (sessions / f"{proc.pid}.json").write_text(json.dumps(record))
        self.assertEqual(supervise.claude_process_records([proc.pid], config),
                         {})

    def test_a_process_that_is_gone_has_no_start_time(self):
        proc = subprocess.Popen([sys.executable, "-c", "pass"])
        proc.wait()
        self.assertEqual(supervise._start_times([proc.pid]), {})
        self.assertEqual(supervise._start_times([]), {})

    def test_ps_failing_trusts_nothing(self):
        with mock.patch("swe.remote.supervise.subprocess.run",
                        side_effect=OSError("no ps")):
            self.assertEqual(supervise._start_times([os.getpid()]), {})


if __name__ == "__main__":
    unittest.main()
