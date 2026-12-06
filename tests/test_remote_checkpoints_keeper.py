"""G19 checkpoints through the keeper, the hub route and a satellite.

docs/specs/G19-checkpoints.md, "States": one test per row, named as the
table names it. A keeper runs on a thread of this process with the
scripted ``FakeAdapter``, here taught one more step, ``edit``, which
changes the session's working folder from inside a turn (as the agent
would). Checkpoints are on only where a test passes a
:class:`Checkpoints` to the keeper. Every working folder is a temp
folder outside any git repo; nothing sleeps.
"""

import errno
import os
import threading
import unittest
from pathlib import Path
from unittest import mock

from swe.remote import protocol
from swe.remote.adapters import fake
from swe.remote.adapters.base import StartSpec
from swe.remote.checkpoints import Checkpoints, Refused
from swe.remote.keeper import discovery
from swe.remote.keeper.process import CHECKPOINT_TYPES

from tests._tempdir import temp_dir
from tests.test_remote_agent import SatelliteCase
from tests.test_remote_checkpoints import crash_restore, fingerprint, walk
from tests.test_remote_hub import _session
from tests.test_remote_hub_keeper import KeeperHubCase
from tests.test_remote_keeper import S, WAIT, KeeperCase, kill


class EditingAdapter(fake.FakeAdapter):
    """The fake agent, able to change its working folder in a turn."""

    def _do_edit(self, turn, fn) -> None:
        fn(Path(self.spec.cwd))


def edit(fn) -> fake.Step:
    """A turn step that calls ``fn(cwd)``."""
    return fake.Step("edit", {"fn": fn})


def write(rel: str, data: str):
    def go(cwd: Path) -> None:
        path = cwd / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(data)
    return go


def remove(rel: str):
    return lambda cwd: os.unlink(cwd / rel)


def head(events) -> int:
    """The ``at`` a client sends: the seq of the newest checkpoint or
    change event it has."""
    return max((e["seq"] for e in events
                if e.get("type") in CHECKPOINT_TYPES), default=0)


# ---------------------------------------------------------------------
# The keeper


class CpKeeperCase(KeeperCase):
    def setUp(self) -> None:
        super().setUp()
        self.work = Path(os.path.realpath(temp_dir(self)))
        (self.work / "notes.md").write_text("v1\n")
        (self.work / "gone.txt").write_text("bring me back\n")
        self.original = walk(self.work)

    def factory(self) -> fake.FakeAdapter:
        opts = dict(self.plans.pop(0)) if self.plans else {}
        adapter = EditingAdapter(clock=self.clock, **opts)
        self.adapters.append(adapter)
        return adapter

    def cp_keeper(self, *plans, points: Checkpoints | None = None, **kw):
        self.points = points or Checkpoints(S, str(self.work),
                                            home=self.home)
        return self.keeper(*plans, checkpoints=self.points,
                           spec=StartSpec(S, str(self.work),
                                          harness="claude"), **kw)

    @staticmethod
    def agent_turn(*extra) -> list:
        return [edit(write("notes.md", "agent\n")), edit(remove("gone.txt")),
                edit(write("new/made.txt", "new\n")), *extra,
                fake.say("done")]

    def turn(self, feed, text: str = "edit", **kw) -> tuple[dict, dict]:
        """Send one turn; its ``checkpoint.created`` and
        ``changes.updated``."""
        self.assertEqual(self.send(feed, text, **kw)["status"], "accepted")
        created = feed.event("checkpoint.created")
        changes = feed.event("changes.updated", cause="turn")
        return created, changes

    def restore(self, feed, checkpoint_id: str, at: int | None = None,
                **kw) -> dict:
        kw.setdefault("command_id", self.cid())
        return feed.client.request(
            "restore", checkpoint_id=checkpoint_id,
            at=head(feed.events()) if at is None else at, **kw)


class TestKeeperRestore(CpKeeperCase):
    def test_restore_roundtrip_events_and_files(self):
        keeper = self.cp_keeper({"turns": [self.agent_turn()]})
        feed = self.connect(keeper)
        feed.live()
        created, changes = self.turn(feed)
        cid = created["data"]["checkpoint_id"]
        self.assertEqual((created["turn_id"], created["data"]["files"]),
                         ("t1", 2))
        self.assertNotIn("skipped", created["data"])
        self.assertEqual((changes["turn_id"], changes["data"]["checkpoint_id"]),
                         ("t1", cid))
        self.assertEqual(
            {f["path"]: f["kind"] for f in changes["data"]["files"]},
            {"notes.md": "modify", "gone.txt": "delete",
             "new/made.txt": "add"})
        after_turn = walk(self.work)

        reply = self.restore(feed, cid, command_id="r1", by="phone")
        self.assertEqual((reply["status"], reply["op"]),
                         ("accepted", "restore"))
        pre = feed.event("checkpoint.created", note="Saved before a restore")
        undo = pre["data"]["checkpoint_id"]
        self.assertNotIn("turn_id", pre)
        self.assertEqual(pre["command_id"], "r1")
        back = feed.event("changes.updated", cause="restore")
        self.assertEqual((back["data"]["checkpoint_id"], back["command_id"]),
                         (cid, "r1"))
        done = feed.event("checkpoint.restored")
        self.assertEqual(done["data"], {"checkpoint_id": cid, "files": 3,
                                        "by": "phone", "undo_id": undo})
        result = feed.result("r1")
        self.assertEqual((result["data"]["ok"], result["data"]["note"]),
                         (True, "Restored 3 files."))
        self.assertLess(pre["seq"], back["seq"])
        self.assertLess(back["seq"], done["seq"])
        self.assertLess(done["seq"], result["seq"])
        self.assertEqual(walk(self.work), self.original)
        self.assertEqual(keeper._cp_head, done["seq"])

        # Undo: the restore's own checkpoint puts back what it changed.
        self.assertEqual(self.restore(feed, undo, command_id="r2")["status"],
                         "accepted")
        self.assertTrue(feed.result("r2")["data"]["ok"])
        self.assertEqual(walk(self.work), after_turn)

    def test_restore_refused_while_turn_open(self):
        keeper = self.cp_keeper({"turns": [
            [edit(write("notes.md", "agent\n")), fake.say("one")],
            [edit(write("other.txt", "second turn\n")), fake.ask("go on?")]]})
        feed = self.connect(keeper)
        feed.live()
        created, _ = self.turn(feed)
        self.send(feed, "again")
        feed.event("approval.requested")
        self.assertEqual(feed.event("checkpoint.created")["turn_id"], "t2")
        before = fingerprint(self.work)
        reply = self.restore(feed, created["data"]["checkpoint_id"])
        self.assertEqual((reply["status"], reply["reason"]), (
            "rejected",
            "Nothing was restored: a turn is running. Wait for it to end."))
        self.assertEqual(fingerprint(self.work), before)
        self.assertEqual(feed.events("checkpoint.restored"), [])

    def test_restore_with_agent_parked(self):
        keeper = self.cp_keeper({"turns": [self.agent_turn()]})
        feed = self.connect(keeper)
        feed.live()
        created, _ = self.turn(feed)
        self.assertEqual(feed.client.request(
            "park", command_id=self.cid())["status"], "accepted")
        feed.event("session.state", state="parked")
        reply = self.restore(feed, created["data"]["checkpoint_id"],
                             command_id="r1")
        self.assertEqual(reply["status"], "accepted")
        self.assertTrue(feed.result("r1")["data"]["ok"])
        self.assertEqual(walk(self.work), self.original)
        # Files only: the agent was not woken for it.
        self.assertEqual(self.status(feed)["agent"], "parked")
        self.assertEqual(len(self.adapters), 1)

    def test_two_devices_second_refused(self):
        keeper = self.cp_keeper({"turns": [self.agent_turn()]})
        phone = self.connect(keeper)
        phone.live()
        laptop = self.connect(keeper)
        laptop.live()
        created, _ = self.turn(phone)
        laptop.event("changes.updated", cause="turn")
        cid = created["data"]["checkpoint_id"]
        seen = head(laptop.events())
        self.assertEqual(seen, head(phone.events()))
        first = self.restore(phone, cid, at=seen, command_id="r1",
                             by="phone")
        self.assertEqual(first["status"], "accepted")
        phone.result("r1")
        second = self.restore(laptop, cid, at=seen, command_id="r2",
                              by="laptop")
        self.assertEqual((second["status"], second["reason"]), (
            "rejected", "Nothing was restored: the files changed since you "
                        "looked. Look again."))
        self.assertEqual(len(phone.events("checkpoint.restored")), 1)
        # Looking again, the second device learns there is nothing left
        # to restore.
        third = self.restore(laptop, cid, at=head(phone.events()),
                             command_id="r3")
        self.assertEqual((third["status"], third["reason"]), (
            "rejected", "Nothing to restore: the files already match that "
                        "checkpoint."))

    def test_an_at_from_before_a_newer_turn_is_stale(self):
        keeper = self.cp_keeper({"turns": [
            [edit(write("notes.md", "one\n"))],
            [edit(write("other.txt", "two\n"))]]})
        feed = self.connect(keeper)
        feed.live()
        created, _ = self.turn(feed)
        old = head(feed.events())
        self.turn(feed, "again")
        reply = self.restore(feed, created["data"]["checkpoint_id"], at=old)
        self.assertEqual(reply["status"], "rejected")
        self.assertIn("changed since you looked", reply["reason"])

    def test_restore_duplicate_id_restores_once(self):
        keeper = self.cp_keeper({"turns": [self.agent_turn()]})
        feed = self.connect(keeper)
        feed.live()
        created, _ = self.turn(feed)
        cid = created["data"]["checkpoint_id"]
        at = head(feed.events())
        self.assertEqual(self.restore(feed, cid, at=at,
                                      command_id="r1")["status"], "accepted")
        feed.result("r1")
        again = self.restore(feed, cid, at=at, command_id="r1")
        self.assertEqual((again["status"], again["first"]),
                         ("duplicate", "accepted"))
        known = feed.client.request("has_command", command_id="r1")
        self.assertEqual((known["known"], known["status"]),
                         (True, "accepted"))
        replay = self.connect(keeper)
        replay.live()
        self.assertEqual(len(replay.events("checkpoint.restored")), 1)
        self.assertEqual(len([e for e in replay.events("command.receipt")
                              if e["command_id"] == "r1"]), 1)

    def test_restore_refused_file_changed_since(self):
        keeper = self.cp_keeper({"turns": [self.agent_turn()]})
        feed = self.connect(keeper)
        feed.live()
        created, _ = self.turn(feed)
        (self.work / "notes.md").write_text("the person's edit\n")
        before = fingerprint(self.work)
        reply = self.restore(feed, created["data"]["checkpoint_id"])
        self.assertEqual((reply["status"], reply["reason"]), (
            "rejected", "Nothing was restored: 1 file changed outside the "
                        "agent's turns: notes.md."))
        self.assertEqual(fingerprint(self.work), before)

    def test_a_file_changed_between_turns_is_refused(self):
        keeper = self.cp_keeper({"turns": [
            [edit(write("notes.md", "agent\n"))],
            [edit(write("other.txt", "two\n"))]]})
        feed = self.connect(keeper)
        feed.live()
        created, _ = self.turn(feed)
        (self.work / "notes.md").write_text("between turns\n")
        self.turn(feed, "again")
        reply = self.restore(feed, created["data"]["checkpoint_id"])
        self.assertEqual(reply["status"], "rejected")
        self.assertIn("1 file changed outside the agent's turns: notes.md",
                      reply["reason"])
        self.assertEqual((self.work / "notes.md").read_text(),
                         "between turns\n")

    def test_skipped_when_too_many_files(self):
        points = Checkpoints(S, str(self.work), home=self.home, max_files=1)
        keeper = self.cp_keeper(
            {"turns": [[edit(write("notes.md", "agent\n"))]]}, points=points)
        feed = self.connect(keeper)
        feed.live()
        self.send(feed)
        created = feed.event("checkpoint.created")
        self.assertEqual(
            (created["turn_id"], created["data"]["skipped"],
             created["data"]["note"]),
            ("t1", True, "No checkpoint: this folder has more than 1 files."))
        self.assertTrue(keeper.sync(WAIT))
        self.assertEqual(walk(self.work)["notes.md"][2], b"agent\n")
        self.assertEqual(feed.events("changes.updated"), [])
        reply = self.restore(feed, created["data"]["checkpoint_id"])
        self.assertEqual((reply["status"], reply["reason"]), (
            "rejected", "Nothing was restored: no checkpoint was taken "
                        "before that turn."))

    def test_bad_and_unknown_restores_are_rejected(self):
        keeper = self.cp_keeper({"turns": [self.agent_turn()]})
        feed = self.connect(keeper)
        feed.live()
        created, _ = self.turn(feed)
        cid = created["data"]["checkpoint_id"]
        at = head(feed.events())
        for bad in ({"checkpoint_id": "", "at": at},
                    {"checkpoint_id": cid},
                    {"checkpoint_id": cid, "at": True},
                    {"checkpoint_id": cid, "at": -1},
                    {"checkpoint_id": cid, "at": at, "files": "3"},
                    {"checkpoint_id": cid, "at": at, "by": 7},
                    {"checkpoint_id": "x" * 300, "at": at}):
            reply = feed.client.request("restore", command_id=self.cid(),
                                        **bad)
            self.assertEqual((reply["status"], reply["reason"]),
                             ("rejected", "bad_request"), bad)
        reply = self.restore(feed, "cp-nosuchthing")
        self.assertEqual(reply["reason"],
                         "Nothing was restored: there is no such checkpoint.")
        reply = self.restore(feed, cid, files=99)
        self.assertIn("changed since you looked", reply["reason"])
        self.assertEqual(walk(self.work)["notes.md"][2], b"agent\n")

    def test_a_session_without_checkpoints_says_so(self):
        keeper = self.keeper({"turns": [[fake.say("hi")]]},
                             spec=StartSpec(S, str(self.work),
                                            harness="claude"))
        feed = self.connect(keeper)
        feed.live()
        self.send(feed)
        feed.event("turn.ended")
        self.assertTrue(keeper.sync(WAIT))
        self.assertEqual(feed.events("checkpoint.created"), [])
        reply = self.restore(feed, "cp-x", at=0)
        self.assertEqual((reply["status"], reply["reason"]),
                         ("rejected", "This session takes no checkpoints."))

    def test_a_send_that_beats_the_turn_end_note_keeps_the_turn_s_changes(self):
        # The end of turn 1 is logged, but its note to the loop is held
        # back (as when a send is already in the inbox): the send that
        # starts turn 2 must first close turn 1's checkpoint, or turn 1's
        # change set is lost.
        keeper = self.cp_keeper({"turns": [
            [edit(write("notes.md", "turn one\n")), fake.say("one")],
            [edit(write("new/made.txt", "turn two\n")), fake.say("two")]]})
        held = []
        real = keeper._note

        def note(sink, what):
            if what in ("turn_ended", "idle") and not held:
                held.append(what)
                return
            if held and held[0] == "turn_ended" and what == "idle" \
                    and len(held) == 1:
                held.append(what)
                return
            real(sink, what)

        keeper._note = note
        feed = self.connect(keeper)
        feed.live()
        self.send(feed, "one")
        feed.event("turn.ended")
        self.send(feed, "two")
        feed.event("message.completed", text="two")
        feed.event("turn.ended")
        sets = {e["turn_id"]: [f["path"] for f in e["data"]["files"]]
                for e in feed.events("changes.updated")}
        self.assertEqual(sets.get("t1"), ["notes.md"])

    def test_a_restore_that_beats_the_turn_end_note_sees_the_turn(self):
        # The turn's end is logged, its note to the loop held back: the
        # restore must close the turn's checkpoint first. Its change set
        # is then logged, so the client's ``at`` is stale, and the
        # restore is refused as such (never "Nothing to restore").
        keeper = self.cp_keeper({"turns": [
            [edit(write("notes.md", "turn one\n")), fake.say("one")]]})
        real = keeper._note

        def note(sink, what):
            if what in ("turn_ended", "idle"):
                return
            real(sink, what)

        keeper._note = note
        feed = self.connect(keeper)
        feed.live()
        self.send(feed, "one")
        feed.event("turn.ended")
        created = feed.event("checkpoint.created")
        reply = self.restore(feed, created["data"]["checkpoint_id"],
                             at=created["seq"], command_id="r1")
        self.assertEqual((reply["status"], reply["reason"]), (
            "rejected", "Nothing was restored: the files changed since you "
                        "looked. Look again."))
        changes = feed.event("changes.updated", cause="turn")
        self.assertEqual(changes["turn_id"], "t1")
        reply = self.restore(feed, created["data"]["checkpoint_id"],
                             at=changes["seq"], command_id="r2")
        self.assertEqual(reply["status"], "accepted")
        self.assertTrue(feed.result("r2")["data"]["ok"])

    def test_a_turn_the_agent_dies_in_still_logs_its_changes(self):
        keeper = self.cp_keeper({"turns": [
            [edit(write("notes.md", "half done\n")), fake.exit_agent()]]})
        feed = self.connect(keeper)
        feed.live()
        self.send(feed)
        feed.event("session.state", state="agent_down")
        changes = feed.event("changes.updated", cause="turn")
        self.assertEqual(changes["turn_id"], "t1")
        created = feed.events("checkpoint.created")[0]
        reply = self.restore(feed, created["data"]["checkpoint_id"],
                             command_id="r1")
        self.assertEqual(reply["status"], "accepted")
        self.assertTrue(feed.result("r1")["data"]["ok"])
        self.assertEqual(walk(self.work), self.original)

    def test_restart_rebuilds_the_head_from_the_log(self):
        keeper = self.cp_keeper({"turns": [self.agent_turn()]})
        feed = self.connect(keeper)
        feed.live()
        created, _ = self.turn(feed)
        at = head(feed.events())
        self.assertEqual(keeper._cp_head, at)
        keeper.stop()
        self.assertTrue(keeper.done)

        second = self.cp_keeper()
        self.assertEqual(second._cp_head, at)
        feed = self.connect(second)
        feed.live()
        stale = self.restore(feed, created["data"]["checkpoint_id"],
                             at=at - 1)
        self.assertEqual(stale["status"], "rejected")
        reply = self.restore(feed, created["data"]["checkpoint_id"], at=at,
                             command_id="r1")
        self.assertEqual(reply["status"], "accepted")
        self.assertTrue(feed.result("r1")["data"]["ok"])
        self.assertEqual(walk(self.work), self.original)

    def test_crash_mid_restore_rolls_back(self):
        keeper = self.cp_keeper({"turns": [self.agent_turn()]})
        feed = self.connect(keeper)
        feed.live()
        created, _ = self.turn(feed)
        cid = created["data"]["checkpoint_id"]
        at = head(feed.events())
        after_turn = walk(self.work)
        kill(keeper)
        # The restore runs in a process that dies after one file.
        self.assertEqual(crash_restore(self, self.home, self.work, S, cid,
                                       1), 3)
        self.assertNotEqual(walk(self.work), after_turn)

        second = self.cp_keeper()
        feed = self.connect(second)
        feed.live()
        note, = [e for e in feed.events("error")
                 if e["data"]["code"] == "restore_interrupted"]
        self.assertEqual((note["data"]["fatal"], note["data"]["message"]), (
            False, "A restore did not finish. The files were put back as they "
                   "were before it."))
        self.assertEqual(walk(self.work), after_turn)
        self.assertFalse([p for p in walk(self.work)
                          if ".swe-restore-" in p])
        reply = self.restore(feed, cid, at=at, command_id="r1")
        self.assertEqual(reply["status"], "accepted")
        self.assertTrue(feed.result("r1")["data"]["ok"])
        self.assertEqual(walk(self.work), self.original)

    def test_a_half_done_restore_is_rolled_back_with_checkpoints_off(self):
        keeper = self.cp_keeper({"turns": [self.agent_turn()]})
        feed = self.connect(keeper)
        feed.live()
        created, _ = self.turn(feed)
        cid = created["data"]["checkpoint_id"]
        after_turn = walk(self.work)
        kill(keeper)
        crash_restore(self, self.home, self.work, S, cid, 1)
        # remote.checkpoints turned off meanwhile: no snapshots, no new
        # restores, but the half-done one is still rolled back and said.
        points = Checkpoints(S, str(self.work), home=self.home)
        points.active = False
        second = self.cp_keeper(points=points)
        feed = self.connect(second)
        feed.live()
        self.assertTrue([e for e in feed.events("error")
                         if e["data"]["code"] == "restore_interrupted"])
        self.assertEqual(walk(self.work), after_turn)
        reply = self.restore(feed, cid, command_id="r1")
        self.assertEqual((reply["status"], reply["reason"]), (
            "rejected", "This session takes no checkpoints."))


class TestKeeperRecovery(CpKeeperCase):
    """A restore left half done is settled, and said, before the next
    turn, before the next restore, and at keeper start (second review of
    PR 2021)."""

    def stuck(self, cid: str) -> None:
        """A restore whose rollback could not write: its journal stays."""
        prep = self.points.prepare(cid)
        real_put = self.points._put
        calls = []

        def put(op):
            calls.append(op.path)
            if len(calls) == 2:
                raise OSError(errno.EIO, "Input/output error")
            return real_put(op)
        with mock.patch.object(self.points, "_put", side_effect=put), \
                mock.patch.object(self.points, "_write_entry",
                                  side_effect=OSError(errno.EACCES, "denied")):
            with self.assertRaises(Refused):
                self.points.apply(prep)
        self.assertTrue(self.points.store.journal_file.exists())

    def note(self, feed) -> dict:
        notes = [e for e in feed.events("error")
                 if e["data"]["code"] == "restore_interrupted"]
        self.assertEqual(len(notes), 1, notes)
        return notes[0]

    def test_a_stuck_rollback_is_tried_again_before_the_next_turn(self):
        keeper = self.cp_keeper({"turns": [self.agent_turn(),
                                           [fake.say("again")]]})
        feed = self.connect(keeper)
        feed.live()
        created, _ = self.turn(feed)
        after_turn = walk(self.work)
        self.stuck(created["data"]["checkpoint_id"])
        self.assertEqual(self.send(feed, "again")["status"], "accepted")
        second = feed.event("checkpoint.created")
        while second.get("turn_id") != "t2":
            second = feed.until(lambda f: f["t"] == "event" and f["e"][
                "type"] == "checkpoint.created" and f["e"].get(
                    "turn_id") == "t2", "t2's checkpoint")["e"]
        note = self.note(feed)
        self.assertLess(note["seq"], second["seq"])
        self.assertIn("put back as they were before it",
                      note["data"]["message"])
        self.assertFalse(self.points.store.journal_file.exists())
        self.assertEqual(walk(self.work), after_turn)

    def test_a_stuck_rollback_is_tried_again_before_the_next_restore(self):
        keeper = self.cp_keeper({"turns": [self.agent_turn()]})
        feed = self.connect(keeper)
        feed.live()
        created, _ = self.turn(feed)
        cid = created["data"]["checkpoint_id"]
        self.stuck(cid)
        reply = self.restore(feed, cid, command_id="r1")
        self.assertEqual(reply["status"], "accepted")
        result = feed.result("r1")
        self.assertTrue(result["data"]["ok"])
        self.assertLess(self.note(feed)["seq"], result["seq"])
        self.assertEqual(walk(self.work), self.original)

    def test_a_restore_killed_after_its_commit_is_logged_with_undo(self):
        keeper = self.cp_keeper({"turns": [self.agent_turn()]})
        feed = self.connect(keeper)
        feed.live()
        created, _ = self.turn(feed)
        cid = created["data"]["checkpoint_id"]
        after_turn = walk(self.work)
        kill(keeper)
        crash_restore(self, self.home, self.work, S, cid, "commit")
        self.assertEqual(walk(self.work), self.original)

        second = self.cp_keeper()
        feed = self.connect(second)
        feed.live()
        back, = [e for e in feed.events("changes.updated")
                 if e["data"].get("cause") == "restore"]
        self.assertEqual(back["data"]["checkpoint_id"], cid)
        done, = feed.events("checkpoint.restored")
        self.assertEqual((done["data"]["checkpoint_id"], done["data"]["files"]),
                         (cid, 3))
        self.assertIn("A restore finished",
                      self.note(feed)["data"]["message"])
        self.assertEqual(walk(self.work), self.original)
        # Undo, from the id the keeper logged.
        reply = self.restore(feed, done["data"]["undo_id"], command_id="u1")
        self.assertEqual(reply["status"], "accepted")
        self.assertTrue(feed.result("u1")["data"]["ok"])
        self.assertEqual(walk(self.work), after_turn)

    def test_a_keeper_that_logged_its_restore_and_died_is_not_logged_twice(self):
        keeper = self.cp_keeper({"turns": [self.agent_turn()]})
        feed = self.connect(keeper)
        feed.live()
        created, _ = self.turn(feed)
        cid = created["data"]["checkpoint_id"]
        saved = {}
        real_close = self.points.close_restore

        def close():
            saved["j"] = self.points.store.journal_file.read_bytes()
            real_close()
        with mock.patch.object(self.points, "close_restore", side_effect=close):
            self.assertEqual(self.restore(feed, cid, command_id="r1")["status"],
                             "accepted")
            self.assertTrue(feed.result("r1")["data"]["ok"])
        kill(keeper)
        # The journal named the restore's command.
        import json
        self.assertEqual(json.loads(saved["j"])["command_id"], "r1")
        # It died right after logging, before the journal went.
        self.points.store.journal_file.write_bytes(saved["j"])

        second = self.cp_keeper()
        feed = self.connect(second)
        feed.live()
        self.assertEqual(len(feed.events("checkpoint.restored")), 1)
        self.assertFalse(self.points.store.journal_file.exists())

    def test_a_restore_killed_after_its_commit_gets_its_true_result(self):
        # Third review: the command must not end "lost when the keeper
        # stopped"; the next keeper logs its result, ok.
        keeper = self.cp_keeper({"turns": [self.agent_turn()]})
        feed = self.connect(keeper)
        feed.live()
        created, _ = self.turn(feed)
        cid = created["data"]["checkpoint_id"]
        kill(keeper)
        crash_restore(self, self.home, self.work, S, cid, "commit", "r-dead")

        second = self.cp_keeper()
        feed = self.connect(second)
        feed.live()
        result, = [e for e in feed.events("command.result")
                   if e.get("command_id") == "r-dead"]
        self.assertEqual((result["data"]["ok"], result["data"]["note"]),
                         (True, "Restored 3 files."))
        done, = feed.events("checkpoint.restored")
        self.assertEqual(done.get("command_id"), "r-dead")
        back, = [e for e in feed.events("changes.updated")
                 if e["data"].get("cause") == "restore"]
        self.assertEqual(back.get("command_id"), "r-dead")

    def test_a_restore_killed_part_way_gets_a_failed_result(self):
        keeper = self.cp_keeper({"turns": [self.agent_turn()]})
        feed = self.connect(keeper)
        feed.live()
        created, _ = self.turn(feed)
        cid = created["data"]["checkpoint_id"]
        after_turn = walk(self.work)
        kill(keeper)
        crash_restore(self, self.home, self.work, S, cid, 1, "r-half")

        second = self.cp_keeper()
        feed = self.connect(second)
        feed.live()
        result, = [e for e in feed.events("command.result")
                   if e.get("command_id") == "r-half"]
        self.assertFalse(result["data"]["ok"])
        self.assertEqual(result["data"]["note"], (
            "A restore did not finish. The files were put back as they "
            "were before it."))
        self.assertEqual(walk(self.work), after_turn)

    def test_the_journal_stays_until_the_result_is_on_disk(self):
        # Greptile: the journal goes only once the command's result is
        # written and synced; else the next recovery logs what is missing.
        keeper = self.cp_keeper({"turns": [self.agent_turn()]})
        feed = self.connect(keeper)
        feed.live()
        created, _ = self.turn(feed)
        cid = created["data"]["checkpoint_id"]
        with mock.patch.object(keeper.log, "flush", return_value=False):
            self.assertEqual(self.restore(feed, cid, command_id="r1")["status"],
                             "accepted")
            self.assertTrue(feed.result("r1")["data"]["ok"])
        self.assertTrue(self.points.store.journal_file.exists())
        # A recovery whose log still cannot sync keeps it too.
        with mock.patch.object(keeper.log, "flush", return_value=False):
            keeper._recover_restore(sweep=False)
        self.assertTrue(self.points.store.journal_file.exists())
        # The next turn or restore settles it first: no second result,
        # no second restore event, no notice (all was logged), and the
        # journal goes.
        keeper._recover_restore(sweep=False)
        self.assertFalse(self.points.store.journal_file.exists())
        logged = list(keeper.log.read_back())
        self.assertEqual(len([r for r in logged
                              if r["type"] == "command.result"
                              and r.get("command_id") == "r1"]), 1)
        self.assertEqual(len([r for r in logged
                              if r["type"] == "checkpoint.restored"]), 1)
        self.assertEqual([r for r in logged if r["type"] == "error"], [])

    def test_the_undo_checkpoint_is_logged_before_any_file_changes(self):
        keeper = self.cp_keeper({"turns": [self.agent_turn()]})
        feed = self.connect(keeper)
        feed.live()
        created, _ = self.turn(feed)
        cid = created["data"]["checkpoint_id"]
        order = []
        real_emit = keeper._emit

        def emit(event, *a, **kw):
            order.append(("event", event["type"],
                          event.get("data", {}).get("note")))
            return real_emit(event, *a, **kw)
        self.points._before_apply = lambda path: order.append(("file", path))
        with mock.patch.object(keeper, "_emit", side_effect=emit):
            reply = self.restore(feed, cid, command_id="r1")
            self.assertEqual(reply["status"], "accepted")
            self.assertTrue(feed.result("r1")["data"]["ok"])
        pre = order.index(("event", "checkpoint.created",
                           "Saved before a restore"))
        first_file = next(i for i, o in enumerate(order) if o[0] == "file")
        self.assertLess(pre, first_file)


# ---------------------------------------------------------------------
# The hub route, and a satellite's session


class CpRuntime:
    """Keepers the runtime spawns take checkpoints of their ``cwd``,
    stored under the spawning hub's (or satellite's) throwaway home;
    their fake agent can edit files."""

    def factory(self, resolved):
        def make() -> fake.FakeAdapter:
            opts = dict(self.plans.pop(0)) if self.plans else {}
            adapter = EditingAdapter(resolved, clock=self.clock, **opts)
            self.adapters.append(adapter)
            return adapter
        return make

    def spawn(self, key, home=None, env=None, runtime=None):
        self.assertIsNotNone(home)  # never the real ~/.swe
        spec = discovery.read_spec(key, home)
        self.keeper_options = {"checkpoints": Checkpoints(
            key, spec["cwd"], home=Path(home))}
        return super().spawn(key, home=home, env=env, runtime=runtime)

    def seed(self) -> None:
        (self.work / "notes.md").write_text("v1\n")
        (self.work / "gone.txt").write_text("bring me back\n")
        self.original = walk(self.work)

    @staticmethod
    def agent_turn() -> list:
        return [edit(write("notes.md", "agent\n")), edit(remove("gone.txt")),
                fake.say("done")]


class TestHubRoute(CpRuntime, KeeperHubCase):
    def setUp(self) -> None:
        super().setUp()
        self.seed()

    def launched(self) -> tuple[str, str, int]:
        key = self.launch(self.agent_turn())
        changes = self.feed.event("changes.updated", cause="turn")
        self.drain(key)
        at = head(self.journal(key))
        self.assertEqual(at, self.keepers[0]._cp_head)
        return key, changes["data"]["checkpoint_id"], at

    def test_restore_route_roundtrip(self):
        status, out = self.call("GET", "/v1/status")
        self.assertIn(protocol.FEATURE_CHECKPOINT_RESTORE, out["features"])
        key, cid, at = self.launched()
        status, out = self.post(key, "restore", {
            "checkpoint_id": cid, "at": at, "command_id": "r1"})
        self.assertEqual((status, out), (200, {
            "ok": True, "receipt": "accepted", "command_id": "r1"}))
        result = self.feed.result("r1")
        self.assertEqual((result["data"]["ok"], result["data"]["op"]),
                         (True, "restore"))
        self.assertEqual(walk(self.work), self.original)
        self.drain(key)
        stored = self.store().get_command("r1")
        self.assertEqual((stored.op, stored.status, stored.result["ok"]),
                         ("restore", "accepted", True))

    def test_restore_duplicate_id_is_answered_from_the_store(self):
        key, cid, at = self.launched()
        body = {"checkpoint_id": cid, "at": at, "command_id": "r1"}
        self.assertEqual(self.post(key, "restore", body)[0], 200)
        self.feed.result("r1")
        status, out = self.post(key, "restore", body)
        self.assertEqual((status, out["receipt"]), (200, "accepted"))
        self.drain(key)
        restored = [e for e in self.journal(key)
                    if e["type"] == "checkpoint.restored"]
        self.assertEqual(len(restored), 1)

    def test_restore_duplicate_answer_says_duplicate(self):
        key, cid, at = self.launched()
        body = {"checkpoint_id": cid, "at": at, "command_id": "r1"}
        self.post(key, "restore", body)
        self.feed.result("r1")
        status, out = self.post(key, "restore", body)
        self.assertIs(out.get("duplicate"), True)

    def test_restore_route_refusal_is_409_with_the_sentence(self):
        key, cid, at = self.launched()
        (self.work / "notes.md").write_text("the person's edit\n")
        status, out = self.post(key, "restore", {
            "checkpoint_id": cid, "at": at, "command_id": "r1"})
        self.assertEqual((status, out["error"]["code"],
                          out["error"]["message"]), (
            409, "restore_refused",
            "Nothing was restored: 1 file changed outside the agent's "
            "turns: notes.md."))
        self.assertEqual(self.store().get_command("r1").status, "rejected")
        self.assertEqual((self.work / "notes.md").read_text(),
                         "the person's edit\n")
        # A stale ``at`` the same way.
        status, out = self.post(key, "restore", {
            "checkpoint_id": cid, "at": at - 1})
        self.assertEqual((status, out["error"]["code"]),
                         (409, "restore_refused"))
        self.assertIn("changed since you looked", out["error"]["message"])

    def test_restore_route_bad_body(self):
        key, cid, at = self.launched()
        for body in ({"at": at}, {"checkpoint_id": cid},
                     {"checkpoint_id": cid, "at": -2},
                     {"checkpoint_id": cid, "at": at, "files": True}):
            status, out = self.post(key, "restore", body)
            self.assertEqual((status, out["error"]["code"]),
                             (422, "bad_command"), body)

    def test_restore_route_not_kept(self):
        self.end(self.srv)
        self.srv = self.hub(sessions=[_session()])
        status, out = self.post("claude:s1", "restore",
                                {"checkpoint_id": "cp-x", "at": 1})
        self.assertEqual((status, out["error"]["code"]), (409, "not_kept"))

    def test_restore_route_keeper_down(self):
        key, cid, at = self.launched()
        rt = self.srv.state.runtime
        # The hub's own look at a dropped keeper ends either way (lost,
        # or exited); wait for it rather than for one outcome.
        looked = threading.Event()
        recover = rt._recover

        def recovered(owned, gen):
            try:
                recover(owned, gen)
            finally:
                looked.set()

        self.enterContext(mock.patch.object(rt, "_recover", recovered))
        kill(self.keepers[0])
        self.assertTrue(looked.wait(WAIT))
        self.assertFalse(rt.session(key).connected)
        status, out = self.post(key, "restore", {
            "checkpoint_id": cid, "at": at, "command_id": "r1"})
        self.assertEqual((status, out["error"]["code"],
                          out["error"]["message"]),
                         (409, "control_failed", "the session is not running"))
        self.assertEqual(walk(self.work)["notes.md"][2], b"agent\n")


class TestSatelliteRestore(CpRuntime, SatelliteCase):
    def setUp(self) -> None:
        super().setUp()
        self.seed()

    def running(self) -> tuple[str, str, str, int]:
        key = self.start(self.agent_turn())
        changes = self.sat.event("changes.updated", cause="turn")
        self.settle(key)
        hub_key = self.listed(key)
        self.push()
        self.assertTrue(self.agent._push_events())
        at = head(self.journal(hub_key))
        self.assertEqual(at, self.keepers[0]._cp_head)
        return key, hub_key, changes["data"]["checkpoint_id"], at

    def test_restore_forwarded_to_satellite(self):
        key, hub_key, cid, at = self.running()
        self.online()
        status, out = self.post(hub_key, "restore", {
            "checkpoint_id": cid, "at": at, "command_id": "r1"})
        self.assertEqual((status, out["receipt"], out["command_id"]),
                         (202, "queued", "r1"), out)
        stored = self.store().get_command("r1")
        self.assertEqual((stored.op, stored.machine, stored.payload),
                         ("restore", self.mid,
                          {"checkpoint_id": cid, "at": at}))
        frame = self.stream()[-1]["data"]
        self.assertEqual((frame["op"], frame["route"], frame["session"],
                          frame["body"]["command_id"]),
                         ("kept", "restore", key, "r1"))
        self.assertEqual(self.deliver(), 1)
        self.finished()
        self.assertTrue(self.sat.result("r1")["data"]["ok"])
        self.assertEqual(walk(self.work), self.original)
        self.settle(key)
        self.push()
        self.feed.result("r1")
        done = self.store().get_command("r1")
        self.assertEqual((done.status, done.result["ok"]),
                         ("accepted", True))

    def test_a_refused_restore_comes_back_as_a_failed_result(self):
        key, hub_key, cid, at = self.running()
        (self.work / "notes.md").write_text("the person's edit\n")
        self.online()
        status, out = self.post(hub_key, "restore", {
            "checkpoint_id": cid, "at": at, "command_id": "r1"})
        self.assertEqual(status, 202, out)
        self.deliver()
        self.finished()
        self.settle(key)
        self.push()
        self.assertEqual(self.agent.runtime.store.get_command("r1").status,
                         "rejected")
        self.assertEqual((self.work / "notes.md").read_text(),
                         "the person's edit\n")

    def test_restore_not_held_for_sleeping_machine(self):
        key, hub_key, cid, at = self.running()
        self.assertFalse(self.srv.state.machine_online(self.mid))
        status, out = self.post(hub_key, "restore", {
            "checkpoint_id": cid, "at": at, "command_id": "r1"})
        self.assertEqual((status, out["error"]["code"]),
                         (409, "machine_offline"))
        self.assertEqual(self.commands(hub_key), [])
        self.assertEqual(self.stream(), [])
        # Waking the machine delivers nothing: it was never held.
        self.back()
        self.assertEqual(self.deliver(), 0)
        self.assertEqual(walk(self.work)["notes.md"][2], b"agent\n")


if __name__ == "__main__":
    unittest.main()
