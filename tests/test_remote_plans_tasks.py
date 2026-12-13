"""G20: plans, plan approvals and task rows, per adapter.

The seed rows harness.json gets for each harness, held to what each
adapter proves; then, for each adapter, what its fixtures say about
``plan.updated``, the plan approval and ``task.updated``: replayed from
the recordings where they exist, and from hand-written wire lines
(marked synthetic, as in docs/specs/G20-plans-tasks.md) where none does.
"""

from __future__ import annotations

import copy
import dataclasses
import json
import unittest
from pathlib import Path
from unittest import mock

from swe.remote.adapters import acp as acp_adapter
from swe.remote.adapters import claude_wire, codex_wire, opencode_wire
from swe.remote.adapters import events as ev
from swe.remote.adapters import registry
from swe.remote.adapters.base import Answer, Caps, TurnInput
from swe.remote.adapters.fallback import SESSION_FALLBACK, SESSION_SEED
from tests.test_remote_claude_adapter import _FakeCase

PROTOCOLS = Path(__file__).resolve().parent / "fixtures" / "protocols"
BOOLS = ("steer", "plan_mode", "rollback", "fork", "stop_task")


def _load(path: Path) -> list:
    return [json.loads(line) for line in path.read_text().splitlines()
            if line.strip()]


def _of(events: list, etype: str) -> list:
    return [e for e in events if e.get("type") == etype]


def _caps(row) -> Caps:
    return Caps(**{k: row[k] for k in BOOLS},
                options=frozenset(row["options"]))


class TestSeedRows(unittest.TestCase):
    """Each row is its adapter's PROVEN, default argv and floor."""

    CASES = {
        "claude": (claude_wire.PROVEN, claude_wire.DEFAULT_ARGV,
                   claude_wire.MIN_VERSION),
        "codex": (codex_wire.PROVEN, codex_wire.DEFAULT_ARGV,
                  codex_wire.MIN_VERSION),
        "opencode": (opencode_wire.PROVEN, opencode_wire.DEFAULT_ARGV,
                     opencode_wire.MIN_VERSION),
        "qwen-code": (acp_adapter.PROVEN, None, None),
    }

    def test_every_row_is_what_its_adapter_proves(self):
        self.assertEqual(set(SESSION_SEED), set(self.CASES))
        for harness, (proven, argv, floor) in self.CASES.items():
            with self.subTest(harness=harness):
                row = SESSION_SEED[harness]
                self.assertEqual(_caps(row), dataclasses.replace(
                    proven, steer_effect=""))
                self.assertEqual(row["adapter"],
                                 SESSION_FALLBACK[harness]["adapter"])
                if argv is None:
                    # The ACP adapter probes acp.ACP_FALLBACK's flags.
                    self.assertNotIn("argv", row)
                else:
                    self.assertEqual(tuple(row["argv"]), argv)
                if floor is None:
                    self.assertNotIn("min_version", row)
                else:
                    self.assertEqual(row["min_version"], floor)
                # steer_effect is the adapter's, never harness.json's.
                self.assertNotIn("steer_effect", row)

    def test_the_recorded_versions_back_the_floors(self):
        self.assertTrue((PROTOCOLS / "codex_appserver"
                         / codex_wire.MIN_VERSION).is_dir())
        self.assertTrue((PROTOCOLS / "opencode_serve"
                         / opencode_wire.MIN_VERSION).is_dir())
        self.assertEqual(acp_adapter.RECORDED[0], "qwen-code")
        self.assertTrue((PROTOCOLS / "acp"
                         / "-".join(acp_adapter.RECORDED)).is_dir())

    def test_unrecorded_acp_agents_get_no_row(self):
        for harness in ("gemini", "kimi", "devin", "cursor", "copilot"):
            self.assertIn(harness, SESSION_FALLBACK)
            self.assertNotIn(harness, SESSION_SEED)

    def test_a_seeded_entry_resolves_to_the_proven_caps(self):
        for harness, (proven, _argv, _floor) in self.CASES.items():
            with self.subTest(harness=harness):
                entry = {"capabilities": {"session": json.loads(
                    json.dumps(dict(SESSION_SEED[harness])))}}
                resolved = registry.adapter_for(harness, {harness: entry},
                                                which=None)
                self.assertTrue(resolved.ok, resolved)
                self.assertEqual(resolved.source, "registry")
                self.assertEqual(resolved.caps, dataclasses.replace(
                    proven, steer_effect=""))


class TestClaudeReplays(unittest.TestCase):
    """claude_stream 2.1.328: plan approvals, subagent rows, stop."""

    DIR = PROTOCOLS / "claude_stream" / "2.1.328"

    def replay(self, name: str) -> list:
        events = claude_wire.replay(_load(self.DIR / f"{name}.jsonl"))
        for event in events:
            self.assertEqual(ev.validate(event), [], event)
        return events

    def test_no_recording_sends_a_plan(self):
        for path in sorted((PROTOCOLS / "claude_stream").rglob("*.jsonl")):
            events = claude_wire.replay(_load(path))
            self.assertEqual(_of(events, "plan.updated"), [], path.name)

    def test_a_kept_plan_is_a_plan_approval_answered_deny(self):
        events = self.replay("plan_mode")
        [asked] = [e for e in _of(events, "approval.requested")
                   if e["data"]["kind"] == "plan"]
        self.assertTrue(asked["data"]["prompt"].startswith("# Plan"))
        self.assertEqual([o["kind"] for o in asked["data"]["options"]],
                         ["allow", "deny"])
        [answer] = [e for e in _of(events, "approval.resolved")
                    if e["data"]["request_id"]
                    == asked["data"]["request_id"]]
        self.assertEqual((answer["data"]["source"],
                          answer["data"]["decision"]), ("user", "deny"))
        # Plan mode stays on after a plan is kept: nothing turns it off
        # before the turn ends (the recorder turns it off after).
        ended = next(e for e in _of(events, "turn.ended")
                     if e["turn_id"] == asked["turn_id"])
        between = events[events.index(answer):events.index(ended)]
        self.assertFalse([e for e in _of(between, "session.options")
                          if e["data"]["options"].get("plan_mode", {})
                          .get("value") is False])

    def test_an_approved_plan_leaves_plan_mode(self):
        events = self.replay("plan_approve")
        asked = [e for e in _of(events, "approval.requested")
                 if e["data"]["kind"] == "plan"]
        self.assertEqual(len(asked), 1)
        rid = asked[0]["data"]["request_id"]
        [answer] = [e for e in _of(events, "approval.resolved")
                    if e["data"]["request_id"] == rid]
        self.assertEqual(answer["data"]["decision"], "allow")
        after = events[events.index(answer):]
        modes = [e["data"]["options"]["plan_mode"]["value"]
                 for e in _of(after, "session.options")
                 if "plan_mode" in e["data"]["options"]]
        self.assertEqual(modes[-1], False)

    def test_a_subagent_runs_then_completes_under_its_turn(self):
        events = self.replay("subagent")
        tasks = _of(events, "task.updated")
        self.assertEqual([t["data"]["status"] for t in tasks],
                         ["running", "completed"])
        turn = _of(events, "turn.started")[0]["turn_id"]
        for task in tasks:
            data = task["data"]
            self.assertEqual(data["kind"], "subagent")
            self.assertEqual(data["parent_turn_id"], turn)
            # Stop is offered only while it runs.
            self.assertEqual(data["can_stop"], data["status"] == "running")
        task_id = tasks[0]["data"]["task_id"]
        steps = [e for e in _of(events, "tool.started")
                 if e["data"].get("task_id") == task_id]
        self.assertEqual([s["data"]["name"] for s in steps], ["Read"])
        # The title is the task's own description; task_progress names
        # a step ("Reading notes.txt") and never renames it.
        self.assertEqual({t["data"]["title"] for t in tasks},
                         {"Read first line of notes.txt"})

    def test_stop_task_ends_it_stopped(self):
        events = self.replay("stop_task")
        tasks = _of(events, "task.updated")
        self.assertEqual([(t["data"]["status"], t["data"]["can_stop"])
                          for t in tasks],
                         [("running", True), ("stopped", False)])

    def test_stop_is_never_offered_without_the_cap(self):
        lines = _load(self.DIR / "subagent.jsonl")
        without = dataclasses.replace(claude_wire.PROVEN, stop_task=False)
        with mock.patch.object(claude_wire, "PROVEN", without):
            events = claude_wire.replay(lines)
        tasks = _of(events, "task.updated")
        self.assertTrue(tasks)
        self.assertTrue(all(t["data"]["can_stop"] is False for t in tasks))


class TestTasksEndWithTheirAgent(unittest.TestCase):
    """A task still running when the CLI goes ends stopped: no restarted
    CLI ever reports on it, and the hub's snapshot drops it."""

    def test_an_exit_stops_every_running_task(self):
        state = claude_wire.StreamState("s", clock=lambda: 9.0,
                                        run_id="00000001")
        out = []
        state.tasks["t9"] = {"kind": "subagent", "status": "running",
                             "title": "Count", "parent": "t-1"}
        state.tasks["t8"] = {"kind": "subagent", "status": "completed",
                             "title": "Done", "parent": "t-1"}
        out += state.exited("claude exited with code 3")
        stopped = _of(out, "task.updated")
        self.assertEqual([(t["data"]["task_id"], t["data"]["status"],
                           t["data"]["can_stop"]) for t in stopped],
                         [("t9", "stopped", False)])
        for event in out:
            self.assertEqual(ev.validate(event), [], event)
        # Once only: a close after the exit says nothing more.
        self.assertEqual(_of(state.closed(), "task.updated"), [])

    def test_the_snapshot_drops_tasks_whose_agent_went(self):
        from swe.remote.sync import Fold

        for gone in (ev.session_state("s", "agent_down"),
                     ev.turn_ended("s", "t1", "keeper_lost")):
            fold = Fold()
            fold.add(ev.task_updated("s", "a1", "subagent", "running"))
            fold.add(ev.session_state("s", "idle"))
            self.assertEqual(len(fold.view()["tasks"]), 1)
            fold.add(gone)
            self.assertEqual(fold.view()["tasks"], [], gone["type"])


def _inject(lines: list, after, extra: list) -> list:
    """``lines`` with ``extra`` server lines after the first that
    ``after`` accepts, at the same time and process."""
    out = copy.deepcopy(lines)
    for index, line in enumerate(out):
        if after(line):
            made = [{"proc": line.get("proc", 0), "dir": "in",
                     "t": line.get("t", 0), "msg": msg} for msg in extra]
            return out[:index + 1] + made + out[index + 1:]
    raise AssertionError("no line to inject after")


class TestCodexPlans(unittest.TestCase):
    """codex_appserver: no recording plans, so the mapping is synthetic."""

    DIR = PROTOCOLS / "codex_appserver" / "0.170.0"

    def test_no_recording_sends_a_plan_or_a_task(self):
        for path in sorted((PROTOCOLS / "codex_appserver").rglob("*.jsonl")):
            events = codex_wire.replay(_load(path))
            self.assertEqual(_of(events, "plan.updated"), [], path.name)
            self.assertEqual(_of(events, "task.updated"), [], path.name)
            self.assertFalse([e for e in _of(events, "approval.requested")
                              if e["data"]["kind"] == "plan"], path.name)

    def test_plan_steps_map_to_v2_statuses_in_the_open_turn(self):
        # synthetic: turn/plan/updated inside the recorded hello turn.
        lines = _inject(
            _load(self.DIR / "hello.jsonl"),
            lambda line: line.get("msg", {}).get("method") == "turn/started",
            [{"method": "turn/plan/updated", "params": {
                "explanation": "Two steps",
                "plan": [{"step": "Read the code", "status": "completed"},
                         {"step": "Fix the bug", "status": "inProgress"},
                         {"step": "Run tests", "status": "pending"},
                         {"step": "Odd", "status": "somethingNew"},
                         "not a step"]}}])
        events = codex_wire.replay(lines)
        [plan] = _of(events, "plan.updated")
        self.assertEqual(ev.validate(plan), [])
        self.assertEqual(plan["turn_id"],
                         _of(events, "turn.started")[0]["turn_id"])
        self.assertEqual(plan["data"]["text"], "Two steps")
        self.assertEqual(
            [(i["text"], i["status"]) for i in plan["data"]["items"]],
            [("Read the code", "completed"), ("Fix the bug", "in_progress"),
             ("Run tests", "pending"), ("Odd", "pending")])

    def test_a_finished_plan_item_keeps_the_steps(self):
        # synthetic: the steps, then the finished plan item (text only).
        lines = _inject(
            _load(self.DIR / "hello.jsonl"),
            lambda line: line.get("msg", {}).get("method") == "turn/started",
            [{"method": "turn/plan/updated", "params": {
                "plan": [{"step": "Read", "status": "completed"},
                         {"step": "Fix", "status": "inProgress"}]}},
             {"method": "item/completed", "params": {"item": {
                 "type": "plan", "id": "plan-1",
                 "text": "Read, then fix."}}}])
        plans = _of(codex_wire.replay(lines), "plan.updated")
        self.assertEqual(len(plans), 2)
        self.assertEqual(plans[1]["data"]["text"], "Read, then fix.")
        self.assertEqual(plans[1]["data"]["items"], plans[0]["data"]["items"])
        self.assertEqual(len(plans[1]["data"]["items"]), 2)

    def test_a_later_turn_never_gets_an_earlier_turns_steps(self):
        # synthetic: steps in the first turn, a text-only plan item in
        # the second.
        lines = _load(self.DIR / "options.jsonl")
        starts = [i for i, line in enumerate(lines)
                  if line.get("msg", {}).get("method") == "turn/started"]
        self.assertGreaterEqual(len(starts), 2)
        first, second = starts[0], starts[1]
        made = lambda line, msg: {"proc": line.get("proc", 0), "dir": "in",
                                  "t": line.get("t", 0), "msg": msg}
        lines = (lines[:first + 1]
                 + [made(lines[first], {"method": "turn/plan/updated",
                                        "params": {"plan": [{
                                            "step": "Old",
                                            "status": "completed"}]}})]
                 + lines[first + 1:second + 1]
                 + [made(lines[second], {"method": "item/completed",
                                         "params": {"item": {
                                             "type": "plan", "id": "p2",
                                             "text": "A new plan"}}})]
                 + lines[second + 1:])
        plans = _of(codex_wire.replay(lines), "plan.updated")
        self.assertEqual([p["data"]["items"] for p in plans],
                         [[{"text": "Old", "status": "completed"}], []])
        self.assertNotEqual(plans[0]["turn_id"], plans[1]["turn_id"])

    def test_a_plan_outside_a_turn_is_dropped(self):
        lines = _inject(
            _load(self.DIR / "hello.jsonl"),
            lambda line: line.get("msg", {}).get("method") == "thread/started",
            [{"method": "turn/plan/updated", "params": {
                "plan": [{"step": "x", "status": "pending"}]}}])
        self.assertEqual(_of(codex_wire.replay(lines), "plan.updated"), [])


class TestAcpPlans(unittest.TestCase):
    """acp: qwen-code 0.28.0 sent no plan, so the mapping is synthetic."""

    DIR = PROTOCOLS / "acp" / "-".join(acp_adapter.RECORDED)

    def test_no_fixture_sends_a_plan_or_a_task(self):
        for path in sorted((PROTOCOLS / "acp").rglob("*.jsonl")):
            events = acp_adapter.replay(_load(path))
            self.assertEqual(_of(events, "plan.updated"), [], path.name)
            self.assertEqual(_of(events, "task.updated"), [], path.name)
            self.assertFalse([e for e in _of(events, "approval.requested")
                              if e["data"]["kind"] == "plan"], path.name)

    def _plan(self, entries) -> list:
        lines = _inject(
            _load(self.DIR / "hello.jsonl"),
            lambda line: line.get("msg", {}).get("params", {}).get(
                "update", {}).get("sessionUpdate") == "agent_message_chunk",
            [{"jsonrpc": "2.0", "method": "session/update", "params": {
                "sessionId": "00000000-0000-4000-8000-000000000001",
                "update": {"sessionUpdate": "plan", "entries": entries}}}])
        events = acp_adapter.replay(lines)
        for event in events:
            self.assertEqual(ev.validate(event), [], event)
        return _of(events, "plan.updated")

    def test_plan_entries_become_steps(self):
        [plan] = self._plan([
            {"content": "Look", "status": "completed", "priority": "high"},
            {"content": "Change", "status": "in_progress"},
            {"content": "Check", "status": "weird"},
            {"content": "", "status": "pending"}])
        self.assertEqual(
            [(i["text"], i["status"]) for i in plan["data"]["items"]],
            [("Look", "completed"), ("Change", "in_progress"),
             ("Check", "pending")])
        self.assertIsNotNone(plan["turn_id"])

    def test_an_empty_plan_is_sent_so_the_card_clears(self):
        [plan] = self._plan([])
        self.assertEqual(plan["data"]["items"], [])


class TestOpencode(unittest.TestCase):
    """opencode_serve 2.3.2: plan mode is an agent; no plan events."""

    def test_no_recording_sends_a_plan_a_plan_approval_or_a_task(self):
        for path in sorted((PROTOCOLS / "opencode_serve").rglob("*.jsonl")):
            events = opencode_wire.replay(_load(path))
            self.assertEqual(_of(events, "plan.updated"), [], path.name)
            self.assertEqual(_of(events, "task.updated"), [], path.name)
            self.assertFalse([e for e in _of(events, "approval.requested")
                              if e["data"]["kind"] == "plan"], path.name)


class TestClaudeOverTheFake(_FakeCase):
    """The real adapter over tests/fakes/fake_claude.py in ``script`` mode:
    what the end-to-end run drives through the hub, without the hub."""

    def started_script(self):
        adapter, sink, _sid = self.started("script")
        return adapter, sink

    def plan_asked(self, adapter, sink):
        turn = adapter.send_turn(TurnInput("make a plan"))
        asked = self.wait(sink, lambda e: e["type"] == "approval.requested",
                          "the plan approval")
        self.assertEqual(asked["data"]["kind"], "plan")
        self.assertIn("# Plan: append done", asked["data"]["prompt"])
        return turn, asked["data"]["request_id"]

    def test_a_plan_approved_leaves_plan_mode_and_goes_on(self):
        adapter, sink = self.started_script()
        turn, rid = self.plan_asked(adapter, sink)
        adapter.respond(rid, Answer(decision="allow"))
        self.wait_turn(sink, turn)
        events = sink.events
        resolved = [e for e in events if e["type"] == "approval.resolved"]
        self.assertEqual(resolved[-1]["data"]["decision"], "allow")
        modes = [e["data"]["options"]["plan_mode"]["value"]
                 for e in events if e["type"] == "session.options"
                 and "plan_mode" in e["data"]["options"]]
        self.assertEqual(modes[-1], False)

    def test_a_plan_kept_stays_in_plan_mode(self):
        adapter, sink = self.started_script()
        adapter.set_option("plan_mode", True)
        turn, rid = self.plan_asked(adapter, sink)
        adapter.respond(rid, Answer(decision="deny"))
        self.wait_turn(sink, turn)
        modes = [e["data"]["options"]["plan_mode"]["value"]
                 for e in sink.events if e["type"] == "session.options"
                 and "plan_mode" in e["data"]["options"]]
        self.assertEqual(modes[-1], True)

    def test_a_subagent_runs_and_is_stopped(self):
        adapter, sink = self.started_script()
        turn = adapter.send_turn(TurnInput("start a subagent"))
        running = self.wait(sink, lambda e: e["type"] == "task.updated",
                            "the task row")
        self.assertEqual((running["data"]["status"],
                          running["data"]["can_stop"],
                          running["data"]["parent_turn_id"]),
                         ("running", True, turn))
        adapter.stop_task(running["data"]["task_id"])
        stopped = self.wait(sink, lambda e: e["type"] == "task.updated"
                            and e["data"]["status"] == "stopped",
                            "the stopped task")
        self.assertIs(stopped["data"]["can_stop"], False)
        self.wait_turn(sink, turn)


if __name__ == "__main__":
    unittest.main()
