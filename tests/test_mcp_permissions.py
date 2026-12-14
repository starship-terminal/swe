"""Harness allow rules from warp-gate's reads and writes (G36): the
planner's edges, the formats, and what a hub sync says and refuses.

The every-combination rules live in tests/test_mcp_permission_matrix.py.
"""

import io
import json
import os
import pathlib
import stat
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

from swe.mcp import gateway_commands, permissions
from swe.mcp.codex_io import load_codex_servers
from swe.mcp.permissions import Grant

PORT = 9100
SYSTEM_PATH = "/usr/bin:/bin"
URL = f"http://127.0.0.1:{PORT}"


def hub(mode="per_server", services=None, enabled=True, servers=None):
    return {"gateway": {"enabled": enabled, "port": PORT, "mode": mode,
                        "services": services or {}},
            "mcpServers": servers if servers is not None else {
                "api": {"command": "node", "args": ["/srv/api.js"], "shared": True}}}


class PlanTest(unittest.TestCase):
    KINDS = {"get": "reads", "put": "writes"}

    def kinds(self, sid):
        return dict(self.KINDS)

    def test_defaults_allow_reads_by_name_in_per_server_mode(self):
        got = permissions.plan(hub(), True, ["api"], {"api": {"url": f"{URL}/mcp/api"}},
                               self.kinds)
        self.assertEqual(got.grants, {Grant("api", "get")})

    def test_a_server_the_harness_reaches_another_way_gets_nothing(self):
        data = hub(services={"api": {"reads": "allow", "writes": "allow"}})
        own = {"api": {"command": "node", "args": ["/srv/api.js"]}}
        self.assertEqual(permissions.plan(data, True, ["api"], own, self.kinds).grants, set())
        # And a /mcp/<id> entry for a service warp-gate does not serve.
        held = {"api": {"url": f"{URL}/mcp/api"}}
        self.assertEqual(permissions.plan(data, True, [], held, self.kinds).grants, set())

    def test_gateway_off_grants_nothing(self):
        data = hub(services={"api": {"reads": "allow", "writes": "allow"}})
        held = {"api": {"url": f"{URL}/mcp/api"}}
        self.assertEqual(permissions.plan(data, False, ["api"], held, self.kinds).grants, set())

    def test_no_index_is_named_and_grants_no_tool(self):
        got = permissions.plan(hub(), True, ["api"], {"api": {"url": f"{URL}/mcp/api"}},
                               lambda sid: None)
        self.assertEqual(got.grants, set())
        self.assertEqual(got.unindexed, ["api"])

    def test_whole_entry_only_when_both_kinds_allow(self):
        held = {"api": {"url": f"{URL}/mcp/api"}}
        asked = []
        data = hub(services={"api": {"reads": "allow", "writes": "allow"}})
        got = permissions.plan(data, True, ["api"], held, lambda sid: asked.append(sid))
        self.assertEqual(got.grants, {Grant("api")})
        self.assertEqual(asked, [])
        # Writes off: still by name, since a project's own server of that
        # name would match a whole-entry rule and run its writes.
        data = hub(services={"api": {"reads": "allow", "writes": "off"}})
        got = permissions.plan(data, True, ["api"], held, self.kinds)
        self.assertEqual(got.grants, {Grant("api", "get")})

    def test_an_entry_at_another_port_than_the_gateways_gets_no_grant(self):
        old = f"http://127.0.0.1:{PORT}"
        held = {"api": {"url": f"{old}/mcp/api"}, "warp-gate": {"url": f"{old}/mcp"}}
        data = hub(services={"api": {"reads": "allow", "writes": "allow"}})
        here = permissions.plan(data, True, ["api"], held, self.kinds, port=PORT)
        self.assertIn(Grant("api"), here.grants)
        self.assertIn(Grant("warp-gate", "call_read_tool"), here.grants)
        moved = permissions.plan(data, True, ["api"], held, self.kinds, port=PORT + 1)
        self.assertEqual(moved.grants, set())

    def test_call_tool_is_never_granted(self):
        data = hub(mode="single", services={"api": {"reads": "allow", "writes": "allow"}})
        got = permissions.plan(data, True, ["api"], {"warp-gate": {"url": f"{URL}/mcp"}},
                               self.kinds)
        self.assertNotIn(Grant("warp-gate", "call_tool"), got.grants)
        self.assertIn(Grant("warp-gate", "call_read_tool"), got.grants)

    def test_single_mode_listed_names_skip_clashes_and_long_names(self):
        # Service a's tool b__c and service a__b's tool c both list as a__b__c.
        tools = {"a": {"b__c": "reads", "x" * 70: "reads", "ok": "reads"},
                 "a__b": {"c": "reads"}}
        data = hub(mode="single", services={"a": {"expose": "listed"},
                                            "a__b": {"expose": "listed"}},
                   servers={"a": {"command": "a", "shared": True},
                            "a__b": {"command": "b", "shared": True}})
        got = permissions.plan(data, True, ["a", "a__b"], {"warp-gate": {"url": f"{URL}/mcp"}},
                               lambda sid: tools[sid])
        names = {g.tool for g in got.grants}
        self.assertIn("a__ok", names)
        self.assertNotIn("a__b__c", names)
        self.assertFalse(any(len(n) > 64 for n in names))
        # Reads allow everywhere and writes ask: call_read_tool, never call_tool.
        self.assertIn("call_read_tool", names)
        self.assertNotIn("call_tool", names)

    def test_single_mode_one_service_asking_reads_stops_call_read_tool(self):
        data = hub(mode="single", services={"b": {"reads": "ask"}},
                   servers={"a": {"command": "a", "shared": True},
                            "b": {"command": "b", "shared": True}})
        got = permissions.plan(data, True, ["a", "b"], {"warp-gate": {"url": f"{URL}/mcp"}},
                               self.kinds)
        self.assertEqual({g.tool for g in got.grants},
                         {"list_services", "search_tools", "get_tool_schemas"})

    def test_only_exact_words_count(self):
        for value in ("ALLOW", "", True, ["allow"], None):
            data = hub(services={"api": {"reads": "ask", "writes": value}})
            self.assertEqual(permissions.permissions_of(data, "api"), ("ask", "ask"), value)


class FormatTest(unittest.TestCase):
    def test_claude_rules_replace_characters_outside_the_name_set(self):
        plan = permissions.Plan(grants={Grant("my.server"), Grant("warp-gate", "a b")},
                                held=("my.server", "warp-gate"),
                                known={"warp-gate": {"a b"}})
        self.assertEqual(permissions.FORMATS["claude"].rules(plan),
                         {"mcp__my_server__*", "mcp__warp-gate__a_b"})

    def test_claude_drops_a_rule_that_could_match_a_tool_not_granted(self):
        claude = permissions.FORMATS["claude"]
        # Read "a.b" and write "a_b" spell the same rule.
        plan = permissions.Plan(grants={Grant("api", "a.b")}, held=("api",),
                                known={"api": {"a.b", "a_b"}})
        self.assertEqual(claude.rules(plan), set())
        # Two entries that spell the same server name.
        plan = permissions.Plan(grants={Grant("my.svc")}, held=("my.svc", "my_svc"))
        self.assertEqual(claude.rules(plan), set())
        # Entry pd's whole rule would match entry pd__wispr's tools, and pd's
        # tool wispr__x is pd__wispr's tool x.
        plan = permissions.Plan(grants={Grant("pd"), Grant("q", "r")},
                                held=("pd", "pd__wispr", "q"), known={"q": {"r"}})
        self.assertEqual(claude.rules(plan), {"mcp__q__r"})
        plan = permissions.Plan(grants={Grant("pd", "wispr__x")}, held=("pd", "pd__wispr"),
                                known={"pd": {"wispr__x"}})
        self.assertEqual(claude.rules(plan), set())
        # The longer name's whole rule would match pd's tools named wispr__*.
        plan = permissions.Plan(grants={Grant("pd__wispr")}, held=("pd", "pd__wispr"))
        self.assertEqual(claude.rules(plan), set())
        # Alone, it stands.
        plan = permissions.Plan(grants={Grant("pd__wispr")}, held=("pd__wispr",))
        self.assertEqual(claude.rules(plan), {"mcp__pd__wispr__*"})

    def test_cursor_rules_compare_names_without_case(self):
        cursor = permissions.FORMATS["cursor"]
        plan = permissions.Plan(grants={Grant("pd-api", "get_item"), Grant("docs")},
                                held=("docs", "pd-api"),
                                known={"pd-api": {"get_item", "put_item"}})
        self.assertEqual(cursor.rules(plan), {"Mcp(pd-api:get_item)", "Mcp(docs:*)"})
        # Entry API's tools are unknown, and Mcp(api:*) would match them.
        plan = permissions.Plan(grants={Grant("api")}, held=("API", "api"))
        self.assertEqual(cursor.rules(plan), set())
        # Get is granted and get is not: one rule would match both.
        plan = permissions.Plan(grants={Grant("api", "Get")}, held=("api",),
                                known={"api": {"Get", "get"}})
        self.assertEqual(cursor.rules(plan), set())
        # An entry scoped with ::mcpScope: is the same server to Cursor.
        plan = permissions.Plan(grants={Grant("api")}, held=("api", "api::mcpScope:x"))
        self.assertEqual(cursor.rules(plan), set())

    def test_cursor_gives_no_rule_to_a_name_it_cannot_match_exactly(self):
        cursor = permissions.FORMATS["cursor"]
        # JS and Python part ways on U+FEFF and on newer case pairs, so a
        # name outside ASCII gets no rule either.
        for entry, tool in (("a:b", None), ("a*", None), (" a", None), ("a", "x:y"),
                            ("a", "x*"), ("a", "x\ny"), ("a", "x" * 257),
                            ("a", "x\ufeff"), ("a", "\u0264"), ("\u00e9", None)):
            plan = permissions.Plan(grants={Grant(entry, tool)}, held=(entry,),
                                    known={entry: {tool}} if tool else {})
            self.assertEqual(cursor.rules(plan), set(), (entry, tool))
        # Parentheses and commas are matched as they are.
        plan = permissions.Plan(grants={Grant("a(1),b")}, held=("a(1),b",))
        self.assertEqual(cursor.rules(plan), {"Mcp(a(1),b:*)"})

    def test_cursor_rules_stay_beside_its_mcp_json_whatever_the_environment(self):
        # A path that moved with the environment would leave rules in a
        # file the ledger no longer names.
        cursor = permissions.FORMATS["cursor"]
        with patch.dict(os.environ, {"HOME": "/h", "CURSOR_CONFIG_DIR": "/c",
                                     "XDG_CONFIG_HOME": "/x"}):
            self.assertEqual(cursor.path(pathlib.Path("unused")),
                             pathlib.Path("/h/.cursor/cli-config.json"))

    def test_cursor_deny_and_odd_entries(self):
        fmt = permissions.FORMATS["cursor"]
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "cli-config.json"
            # A null deny becomes the list the schema needs; an entry that
            # is not a string stays where it is.
            path.write_text(json.dumps({"permissions": {"allow": [{"a": 1}], "deny": None},
                                        "version": 1}))
            permissions.reconcile(fmt, path, {}, {"Mcp(api:*)"}, [], dry_run=False)
            self.assertEqual(json.loads(path.read_text())["permissions"],
                             {"allow": [{"a": 1}, "Mcp(api:*)"], "deny": []})
            # A deny that is not a list: left alone, and named.
            path.write_text(json.dumps({"permissions": {"allow": [], "deny": "x"}}))
            change = permissions.reconcile(fmt, path, {}, {"Mcp(api:*)"}, [], dry_run=False)
            self.assertEqual(change.unwritable, str(path))
            self.assertEqual(json.loads(path.read_text())["permissions"]["deny"], "x")

    def test_cursor_keeps_both_lists_its_schema_needs(self):
        fmt = permissions.FORMATS["cursor"]
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "cli-config.json"
            # A new file: both lists, and private (the CLI keeps its sign-in here).
            change = permissions.reconcile(fmt, path, {}, {"Mcp(api:*)"}, [], dry_run=False)
            self.assertEqual(json.loads(path.read_text()),
                             {"permissions": {"allow": ["Mcp(api:*)"], "deny": []}})
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            # Emptied again: nothing of sync's is left.
            permissions.reconcile(fmt, path, {}, set(), change.ours, dry_run=False)
            self.assertEqual(json.loads(path.read_text()), {})
            # The CLI's own file: the emptied allow list stays, as the schema needs.
            path.write_text(json.dumps({"permissions": {"allow": [], "deny": []},
                                        "version": 1}))
            change = permissions.reconcile(fmt, path, {}, {"Mcp(api:*)"}, [], dry_run=False)
            permissions.reconcile(fmt, path, {}, set(), change.ours, dry_run=False)
            self.assertEqual(json.loads(path.read_text()),
                             {"permissions": {"allow": [], "deny": []}, "version": 1})

    def test_every_listed_service_is_read_ahead(self):
        data = hub(mode="single", services={"a": {"expose": "listed", "reads": "ask"},
                                            "b": {"reads": "allow", "writes": "allow"}},
                   servers={"a": {"command": "a", "shared": True},
                            "b": {"command": "b", "shared": True}})
        asked = []
        permissions.plan(data, True, ["a", "b"], {"warp-gate": {"url": f"{URL}/mcp"}},
                         lambda sid: asked.append(sid) or {})
        self.assertLessEqual(set(asked), set(permissions.needs_index(data, ["a", "b"])))

    def test_codex_leaves_a_users_value_alone(self):
        fmt = permissions.FORMATS["codex"]
        servers = {"api": {"url": f"{URL}/mcp/api", "default_tools_approval_mode": "prompt",
                           "tools": {"put": {"approval_mode": "prompt"}}}}
        change = permissions.reconcile(fmt, pathlib.Path("unused"), servers,
                                       {"api", "api\tput", "api\tget"}, [], dry_run=False)
        self.assertEqual(change.added, ["api\tget"])
        self.assertEqual(change.ours, ["api\tget"])
        self.assertEqual(servers["api"]["default_tools_approval_mode"], "prompt")
        self.assertEqual(servers["api"]["tools"]["put"], {"approval_mode": "prompt"})
        self.assertEqual(servers["api"]["tools"]["get"], {"approval_mode": "approve"})

    def test_a_rule_the_user_took_out_is_no_longer_ours(self):
        fmt = permissions.FORMATS["claude"]
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "settings.json"
            path.write_text(json.dumps({"permissions": {"allow": ["mcp__api__get"]}}))
            change = permissions.reconcile(fmt, path, {}, set(), ["mcp__api__get", "mcp__gone__*"],
                                           dry_run=False)
            self.assertEqual(change.removed, ["mcp__api__get"])
            self.assertEqual(change.ours, [])
            self.assertEqual(json.loads(path.read_text()), {})


class KindsFromGateTest(unittest.TestCase):
    def test_rows_become_kinds(self):
        rows = {"tools": [{"name": "get", "read_only": True}, {"name": "put", "read_only": False},
                          {"name": "odd", "read_only": "true"}, {"bad": 1}], "stale": False}
        with patch.object(gateway_commands, "_gate_json", return_value=(rows, 0)):
            self.assertEqual(permissions.kinds_from_gate("api"),
                             {"get": "reads", "put": "writes", "odd": "writes"})

    def test_stale_missing_or_failing_is_none(self):
        for data in ({"tools": [], "stale": True}, {"tools": None, "stale": False}):
            with patch.object(gateway_commands, "_gate_json", return_value=(data, 0)):
                self.assertIsNone(permissions.kinds_from_gate("api"), data)
        with patch.object(gateway_commands, "_gate_json",
                          side_effect=gateway_commands.GateError("no warp-gate")):
            self.assertIsNone(permissions.kinds_from_gate("api"))


class SyncTest(unittest.TestCase):
    """A hub sync in process, Claude Code and Codex under a temp home."""

    def setUp(self):
        from swe.mcp import cli

        self.cli = cli
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = pathlib.Path(tmp.name)
        self.hub = self.home / ".swe" / "mcp.json"
        self.hub.parent.mkdir(parents=True)
        self.claude = self.home / ".claude.json"
        self.settings = self.home / ".claude" / "settings.json"
        self.codex = self.home / ".codex" / "config.toml"
        self.cursor = self.home / ".cursor" / "mcp.json"
        self.cline = self.home / ".cline" / "cline_mcp_settings.json"
        config_map = {
            "claude": {"path": self.claude, "key": "mcpServers", "label": "Claude Code",
                       "format": "claude"},
            "codex": {"path": self.codex, "key": "mcp_servers", "label": "Codex",
                      "format": "codex", "io_type": "toml_region"},
            "cursor": {"path": self.cursor, "key": "mcpServers", "label": "Cursor"},
            "cline": {"path": self.cline, "key": "mcpServers", "label": "Cline"},
        }
        for p in (patch.dict(os.environ, {"HOME": str(self.home), "PATH": SYSTEM_PATH}),
                  patch.object(cli, "MCP_SOURCE_FILE", self.hub),
                  patch.object(cli, "MCP_CONFIG_MAP", config_map),
                  patch.object(cli, "_EXTRA_ALIASES", {}),
                  patch.object(cli, "load_registry",
                               return_value={"claude": {}, "codex": {}, "cursor": {},
                                             "cline": {}}),
                  patch.object(permissions, "kinds_from_gate",
                               lambda sid: {"get": "reads", "put": "writes"})):
            p.start()
            self.addCleanup(p.stop)
        self.hub.write_text(json.dumps(hub(services={"api": {"writes": "allow"}})))

    def run_sync(self, *extra, targets=("claude", "codex", "cursor", "cline"), report=None):
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(io.StringIO()):
            code = self.cli._sync(["swe", *targets, "--no-interactive", "--no-adopt",
                                   "--force", *extra], report)
        self.assertEqual(code, 0, out.getvalue())
        return out.getvalue()

    def rules(self):
        return json.loads(self.settings.read_text())["permissions"]["allow"]

    def ledger(self):
        return json.loads((self.home / ".swe" / "data" / "mcp-permissions.json").read_text())

    def test_sync_writes_each_format_and_reports_it(self):
        report = {"source": None, "dry_run": False, "selected": [], "targets": []}
        said = self.run_sync(report=report)
        self.assertEqual(self.rules(), ["mcp__api__*"])
        self.assertEqual(load_codex_servers(self.codex)["api"]["default_tools_approval_mode"],
                         "approve")
        self.assertEqual(self.ledger()["harnesses"], {"claude": ["mcp__api__*"], "codex": ["api"],
                                                      "cursor": ["Mcp(api:*)"]})
        self.assertEqual(json.loads((self.home / ".cursor" / "cli-config.json").read_text()),
                         {"permissions": {"allow": ["Mcp(api:*)"], "deny": []}})
        rows = {row["name"]: row for row in report["targets"]}
        self.assertEqual(rows["claude"]["permissions"],
                         {"added": ["mcp__api__*"], "removed": [], "unwritable": None,
                          "unindexed": []})
        self.assertIsNone(rows["cline"]["permissions"])
        self.assertIn("allow rules: 1 added", said)

    def test_dry_run_writes_nothing(self):
        report = {"source": None, "dry_run": True, "selected": [], "targets": []}
        said = self.run_sync("--dry-run", report=report)
        self.assertFalse(self.settings.exists())
        self.assertFalse((self.home / ".swe" / "data" / "mcp-permissions.json").exists())
        self.assertIn("allow rules: 1 would be added", said)
        rows = {row["name"]: row for row in report["targets"]}
        self.assertEqual(rows["codex"]["permissions"]["added"],
                         ['mcp_servers.api.default_tools_approval_mode = "approve"'])

    def test_a_setting_back_to_ask_takes_the_rule_out(self):
        self.settings.parent.mkdir()
        self.settings.write_text(json.dumps({"permissions": {"allow": ["Read(*)"]}}))
        self.run_sync()
        self.hub.write_text(json.dumps(hub()))
        said = self.run_sync()
        self.assertEqual(self.rules(), ["Read(*)", "mcp__api__get"])
        self.assertIn("allow rules: 1 added, 1 removed", said)
        self.assertNotIn("default_tools_approval_mode", load_codex_servers(self.codex)["api"])
        self.assertEqual(load_codex_servers(self.codex)["api"]["tools"],
                         {"get": {"approval_mode": "approve"}})

    def test_a_read_only_settings_file_is_named_and_left_alone(self):
        # A home-manager link into a read-only store.
        store = self.home / "store"
        store.mkdir()
        target = store / "settings.json"
        target.write_text('{"permissions": {"allow": ["Bash(ls)"]}}\n')
        target.chmod(stat.S_IRUSR)
        store.chmod(stat.S_IRUSR | stat.S_IXUSR)
        self.addCleanup(store.chmod, stat.S_IRWXU)
        self.addCleanup(target.chmod, stat.S_IRUSR | stat.S_IWUSR)
        self.settings.parent.mkdir()
        self.settings.symlink_to(target)
        report = {"source": None, "dry_run": False, "selected": [], "targets": []}
        said = self.run_sync(report=report)
        self.assertTrue(self.settings.is_symlink())
        self.assertEqual(target.read_text(), '{"permissions": {"allow": ["Bash(ls)"]}}\n')
        row = {r["name"]: r for r in report["targets"]}["claude"]["permissions"]
        self.assertEqual(row["unwritable"], str(self.settings))
        self.assertEqual(row["added"], ["mcp__api__*"])
        self.assertIn("by hand: add mcp__api__*", said)
        self.assertNotIn("claude", self.ledger()["harnesses"])
        # Codex, the next harness, still got its rule.
        self.assertEqual(self.ledger()["harnesses"]["codex"], ["api"])

    def test_an_unreadable_settings_file_keeps_what_sync_owns(self):
        self.run_sync()
        self.settings.write_text("{ half edited")
        report = {"source": None, "dry_run": False, "selected": [], "targets": []}
        self.hub.write_text(json.dumps(hub()))
        self.run_sync(report=report)
        self.assertEqual(self.ledger()["harnesses"]["claude"], ["mcp__api__*"])
        row = {r["name"]: r for r in report["targets"]}["claude"]["permissions"]
        self.assertEqual(row["removed"], ["mcp__api__*"])
        # Fixed, and writes back to ask: the old rule goes.
        self.settings.write_text(json.dumps({"permissions": {"allow": ["mcp__api__*"]}}))
        self.hub.write_text(json.dumps(hub()))
        self.run_sync()
        self.assertEqual(self.rules(), ["mcp__api__get"])

    def test_a_read_only_codex_config_is_named_and_left_alone(self):
        self.run_sync(targets=("codex",))
        store = self.home / "store"
        store.mkdir()
        target = store / "config.toml"
        target.write_text(self.codex.read_text())
        self.codex.unlink()
        self.codex.symlink_to(target)
        before = target.read_text()
        target.chmod(stat.S_IRUSR)
        store.chmod(stat.S_IRUSR | stat.S_IXUSR)
        self.addCleanup(store.chmod, stat.S_IRWXU)
        self.addCleanup(target.chmod, stat.S_IRUSR | stat.S_IWUSR)
        self.hub.write_text(json.dumps(hub()))
        report = {"source": None, "dry_run": False, "selected": [], "targets": []}
        self.run_sync(targets=("codex",), report=report)
        self.assertEqual(target.read_text(), before)
        row = report["targets"][0]["permissions"]
        self.assertEqual(row["unwritable"], str(self.codex))
        self.assertEqual(self.ledger()["harnesses"]["codex"], ["api"])

    def command(self, *extra, targets=("claude", "codex", "cursor", "cline")):
        """``swe mcp sync`` as the command line runs it: (exit status,
        stdout, stderr)."""
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = self.cli.cmd_sync(["swe", *targets, "--no-interactive", "--no-adopt",
                                      "--force", *extra])
        return code, out.getvalue(), err.getvalue()

    def lock_settings(self):
        """Claude Code's settings file, readable and not writable."""
        self.settings.chmod(stat.S_IRUSR)
        self.addCleanup(self.settings.chmod, stat.S_IRUSR | stat.S_IWUSR)

    def test_a_rule_that_could_not_be_taken_out_fails_the_run(self):
        # sync wrote mcp__api__*, the file then turned read-only, and
        # writes went back to ask: the rule stays, and so does the prompt
        # the user asked for. The run must not read as done.
        self.run_sync()
        self.lock_settings()
        self.hub.write_text(json.dumps(hub()))
        code, said, _ = self.command()
        self.assertEqual(code, 1, said)
        self.assertEqual(self.rules(), ["mcp__api__*"])
        self.assertIn("still allowed without a prompt: mcp__api__*", said)
        self.assertIn("Not done.", said)
        self.assertIn("mcp__api__*", said)
        self.assertIn(str(self.settings), said)
        self.assertNotIn("✓ claude", said)
        # The other harnesses were still settled, and the rule is still
        # sync's to take out.
        self.assertEqual(load_codex_servers(self.codex)["api"]["tools"],
                         {"get": {"approval_mode": "approve"}})
        self.assertEqual(self.ledger()["harnesses"]["claude"], ["mcp__api__*"])
        # Writable again: the next run takes it out and ends well.
        self.settings.chmod(stat.S_IRUSR | stat.S_IWUSR)
        code, said, _ = self.command()
        self.assertEqual(code, 0, said)
        self.assertEqual(self.rules(), ["mcp__api__get"])

    def test_json_still_carries_the_report_when_a_rule_could_not_be_taken_out(self):
        self.run_sync()
        self.lock_settings()
        self.hub.write_text(json.dumps(hub()))
        code, out, err = self.command("--json")
        self.assertEqual(code, 1, err)
        rows = {row["name"]: row for row in json.loads(out)["data"]["targets"]}
        self.assertEqual(rows["claude"]["permissions"],
                         {"added": ["mcp__api__get"], "removed": ["mcp__api__*"],
                          "unwritable": str(self.settings), "unindexed": []})
        self.assertIsNone(rows["codex"]["permissions"]["unwritable"])
        self.assertIn("may still run without a prompt", err)

    def test_a_rule_that_could_not_be_added_is_no_failure(self):
        # Nothing of sync's is left behind: a tool that asks where it
        # could run is the careful side, as with a home-manager file.
        self.settings.parent.mkdir()
        self.settings.write_text('{"permissions": {"allow": ["Bash(ls)"]}}\n')
        self.lock_settings()
        for extra in ((), ("--json",)):
            code, out, err = self.command(*extra)
            self.assertEqual(code, 0, out + err)
            self.assertIn("by hand: add mcp__api__*", out + err)
            self.assertNotIn("without a prompt", out + err)

    def test_a_dry_run_never_fails_over_a_rule_it_did_not_try_to_take_out(self):
        self.run_sync()
        self.settings.write_text("{ half edited")
        self.hub.write_text(json.dumps(hub()))
        code, said, _ = self.command("--dry-run")
        self.assertEqual(code, 0, said)
        # The real run cannot read the file either, so it cannot say the
        # rule is gone.
        code, said, _ = self.command()
        self.assertEqual(code, 1, said)
        self.assertIn("mcp__api__*", said)
        # The file could not be read, so the rule is not said to be there.
        self.assertIn("may still be allowed without a prompt (not checked): mcp__api__*", said)

    def test_each_harness_is_settled_under_the_ledgers_lock(self):
        import fcntl

        real = permissions.reconcile
        seen = []

        def probing(fmt, path, *args, **kwargs):
            # Another sync asking for the lock right now.
            with open(str(permissions.ledger_path()) + ".lock", "a+") as other:
                try:
                    fcntl.flock(other.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    seen.append("free")
                except BlockingIOError:
                    seen.append("held")
            return real(fmt, path, *args, **kwargs)
        with patch.object(permissions, "reconcile", probing):
            self.run_sync(targets=("claude", "codex"))
            # Each harness at least once (a rules file apart from the
            # harness file is settled in two steps, around its save), and
            # every one under the lock.
            self.assertGreaterEqual(len(seen), 2)
            self.assertEqual(set(seen), {"held"})
            seen.clear()
            # A preview writes nothing, so it waits for nobody.
            self.run_sync("--dry-run", targets=("claude",))
        self.assertEqual(seen, ["free"])
        # Free again once the run is over.
        with open(str(permissions.ledger_path()) + ".lock", "a+") as other:
            fcntl.flock(other.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

    def test_a_codex_approval_taken_out_since_the_run_began_is_not_saved_back(self):
        # Codex keeps its approvals in the file sync reads at its start
        # and saves whole at its end.
        self.run_sync(targets=("codex",))
        self.assertEqual(load_codex_servers(self.codex)["api"]["default_tools_approval_mode"],
                         "approve")
        real = self.cli._gate_plan
        landed = []

        def newer(*args, **kwargs):
            if not landed:
                landed.append(True)
                self.hub.write_text(json.dumps(hub()))
                self.run_sync(targets=("codex",))
            return real(*args, **kwargs)
        with patch.object(self.cli, "_gate_plan", newer):
            self.run_sync(targets=("codex",))
        self.assertEqual(landed, [True])
        entry = load_codex_servers(self.codex)["api"]
        self.assertNotIn("default_tools_approval_mode", entry)
        self.assertEqual(entry["tools"], {"get": {"approval_mode": "approve"}})
        self.assertEqual(self.ledger()["harnesses"]["codex"], ["api\tget"])

    def test_an_older_run_keeps_the_ledger_for_an_entry_another_run_added(self):
        # Codex holds api. An older run narrowed to api reads the file,
        # then another run adds a shared docs and records its approval.
        # The older run changes nothing: it must not drop that record,
        # or the approval would read as the user's and never come out.
        self.run_sync(targets=("codex",))
        both = hub(services={"api": {"writes": "allow"}, "docs": {"writes": "allow"}}, servers={
            "api": {"command": "node", "args": ["/srv/api.js"], "shared": True},
            "docs": {"command": "node", "args": ["/srv/docs.js"], "shared": True}})
        real = self.cli._gate_plan
        landed = []

        def newer(*args, **kwargs):
            if not landed:
                landed.append(True)
                self.hub.write_text(json.dumps(both))
                self.run_sync(targets=("codex",))
            return real(*args, **kwargs)
        with patch.object(self.cli, "_gate_plan", newer):
            self.run_sync("--only=api", targets=("codex",))
        self.assertEqual(landed, [True])
        self.assertEqual(load_codex_servers(self.codex)["docs"]["default_tools_approval_mode"],
                         "approve")
        self.assertEqual(self.ledger()["harnesses"]["codex"], ["api", "docs"])
        # So a later ask still takes it out.
        both["gateway"]["services"]["docs"] = {"writes": "ask", "reads": "ask"}
        self.hub.write_text(json.dumps(both))
        self.run_sync(targets=("codex",))
        self.assertNotIn("default_tools_approval_mode", load_codex_servers(self.codex)["docs"])

    def test_a_harness_file_that_stops_reading_mid_run_keeps_the_ledger(self):
        # The file read at the run's start; by the time the run settles
        # the rules a half-made edit no longer parses. That is not a file
        # with no entries, and the entries read at the start may be older
        # than what it holds: here another run added api and its approval
        # in between. The rules and the ledger are left alone and the run
        # says so, so a later ask takes the approval out once the file
        # reads again.
        only_local = hub(servers={"local": {"command": "node", "args": ["/srv/local.js"]}})
        self.hub.write_text(json.dumps(only_local))
        self.run_sync(targets=("codex",))
        real = self.cli._gate_plan
        landed = []

        def newer_then_half_edit(*args, **kwargs):
            if not landed:
                landed.append(True)
                self.hub.write_text(json.dumps(hub(services={"api": {"writes": "allow"}}, servers={
                    **only_local["mcpServers"],
                    "api": {"command": "node", "args": ["/srv/api.js"], "shared": True}})))
                self.run_sync(targets=("codex",))
                self.good = self.codex.read_text()
                self.codex.write_text(self.good + "\n[mcp_servers.broken\nx = \n")
            return real(*args, **kwargs)
        report = {"source": None, "dry_run": False, "selected": [], "targets": []}
        with patch.object(self.cli, "_gate_plan", newer_then_half_edit):
            said = self.run_sync(targets=("codex",), report=report)
        self.assertEqual(landed, [True])
        self.assertEqual(self.ledger()["harnesses"]["codex"], ["api"])
        self.assertEqual(report["targets"][0]["permissions"]["unwritable"], str(self.codex))
        self.assertIn("cannot be read", said)
        self.assertEqual(self.codex.read_text(), self.good + "\n[mcp_servers.broken\nx = \n")
        self.codex.write_text(self.good)
        self.assertEqual(load_codex_servers(self.codex)["api"]["default_tools_approval_mode"],
                         "approve")
        both = json.loads(self.hub.read_text())
        both["gateway"]["services"]["api"] = {"reads": "ask", "writes": "ask"}
        self.hub.write_text(json.dumps(both))
        self.run_sync(targets=("codex",))
        self.assertNotIn("default_tools_approval_mode", load_codex_servers(self.codex)["api"])

    def test_a_harness_file_that_does_not_read_fails_a_run_that_owes_a_removal(self):
        # Claude Code's servers file is half edited while a rule sync
        # wrote has to come out: nothing is settled, and the run says the
        # rule is still there.
        self.run_sync(targets=("claude",))
        self.assertEqual(self.rules(), ["mcp__api__*"])
        self.hub.write_text(json.dumps(hub(services={"api": {"reads": "ask"}})))
        real = self.cli._gate_plan
        landed = []

        def half_edit(*args, **kwargs):
            if not landed:
                landed.append(True)
                self.claude.write_text("{ half edited")
            return real(*args, **kwargs)
        with patch.object(self.cli, "_gate_plan", half_edit):
            code, said, _ = self.command(targets=("claude",))
        self.assertEqual(landed, [True])
        self.assertEqual(code, 1, said)
        self.assertEqual(self.rules(), ["mcp__api__*"])
        self.assertEqual(self.ledger()["harnesses"]["claude"], ["mcp__api__*"])
        self.assertIn("still allowed without a prompt: mcp__api__*", said)

    def test_a_file_that_does_not_read_from_the_start_gets_no_ledger_record(self):
        # Codex's config does not read when the run starts, so the run
        # sees no entries and plans to add api and approve it. The save
        # refuses the file. Nothing may be recorded for that approval:
        # the file already holds one, the user's own, which a later ask
        # must leave alone.
        from swe.configuration import CorruptConfigurationError

        mine = (b'[mcp_servers.api]\nurl = "http://127.0.0.1:9100/mcp/api"\n'
                b'default_tools_approval_mode = "approve"\n')
        for broken in (b'# caf\xe9\n', b'\n[mcp_servers.broken\nx = \n'):
            with self.subTest(broken=broken):
                self.codex.parent.mkdir(exist_ok=True)
                self.codex.write_bytes(mine + broken)
                self.hub.write_text(json.dumps(hub(services={"api": {"writes": "allow"}})))
                with self.assertRaises(CorruptConfigurationError):
                    self.run_sync(targets=("codex",))
                self.assertEqual(self.codex.read_bytes(), mine + broken)
                ledger = self.home / ".swe" / "data" / "mcp-permissions.json"
                if ledger.exists():
                    self.assertNotIn("codex", self.ledger()["harnesses"])
                # Readable again, and reads and writes ask.
                self.codex.write_bytes(mine)
                self.hub.write_text(json.dumps(hub(services={
                    "api": {"reads": "ask", "writes": "ask"}})))
                self.run_sync(targets=("codex",))
                self.assertEqual(
                    load_codex_servers(self.codex)["api"]["default_tools_approval_mode"], "approve")

    def test_a_file_that_stops_decoding_mid_run_stops_a_run_with_an_entry_to_write(self):
        # The run has a server to add to Codex, so it must save the file,
        # and by then the file no longer decodes. A sync never writes over
        # a file it cannot read: the run stops there, loudly. Before it
        # does, nothing is recorded and no record is dropped, so the rule
        # sync wrote is still sync's once the file reads again.
        from swe.configuration import CorruptConfigurationError

        self.run_sync(targets=("codex",))
        self.assertEqual(self.ledger()["harnesses"]["codex"], ["api"])
        self.hub.write_text(json.dumps(hub(services={"api": {"reads": "ask"}}, servers={
            "api": {"command": "node", "args": ["/srv/api.js"], "shared": True},
            "local": {"command": "node", "args": ["/srv/local.js"]}})))
        good = self.codex.read_bytes()
        real = self.cli._gate_plan
        landed = []

        def stops_decoding(*args, **kwargs):
            if not landed:
                landed.append(True)
                self.codex.write_bytes(good + b"# caf\xe9\n")
            return real(*args, **kwargs)
        with patch.object(self.cli, "_gate_plan", stops_decoding):
            with self.assertRaises(CorruptConfigurationError):
                self.run_sync(targets=("codex",))
        self.assertEqual(landed, [True])
        self.assertEqual(self.codex.read_bytes(), good + b"# caf\xe9\n")
        self.assertEqual(self.ledger()["harnesses"]["codex"], ["api"])
        # Readable again: the run goes through and takes the rule out.
        self.codex.write_bytes(good)
        self.run_sync(targets=("codex",))
        held = load_codex_servers(self.codex)
        self.assertIn("local", held)
        self.assertNotIn("default_tools_approval_mode", held["api"])
        self.assertNotIn("codex", self.ledger()["harnesses"])

    def test_a_ledger_that_cannot_be_read_stops_the_run_before_it_writes(self):
        # Read as empty, the rule sync wrote would pass for the user's
        # and stay, and the next record would replace the file and lose
        # Codex's record with it.
        from swe.configuration import CorruptConfigurationError

        self.run_sync(targets=("claude", "codex"))
        ledger = self.home / ".swe" / "data" / "mcp-permissions.json"
        good = ledger.read_text()
        self.hub.write_text(json.dumps(hub(services={"api": {"reads": "ask"}}, servers={
            "api": {"command": "node", "args": ["/srv/api.js"], "shared": True},
            "local": {"command": "node", "args": ["/srv/local.js"]}})))
        before = (self.settings.read_text(), self.claude.read_text(), self.codex.read_text())
        for broken in ("{ half written", '{"schema": 1}', "[]",
                       '{"harnesses": {"claude": null, "codex": ["api"]}}',
                       '{"harnesses": {"claude": ["mcp__api__*", 7]}}'):
            with self.subTest(broken=broken):
                ledger.write_text(broken)
                with self.assertRaises(CorruptConfigurationError) as caught:
                    self.run_sync(targets=("claude", "codex"))
                self.assertIn("mcp-permissions.json", str(caught.exception))
                self.assertEqual(ledger.read_text(), broken)
                self.assertEqual((self.settings.read_text(), self.claude.read_text(),
                                  self.codex.read_text()), before)
                # A preview still runs: it writes nothing.
                self.run_sync("--dry-run", targets=("claude",))
        # Readable again: the rule comes out, and Codex's record was kept.
        ledger.write_text(good)
        self.run_sync(targets=("claude", "codex"))
        self.assertNotIn("permissions", json.loads(self.settings.read_text()))
        self.assertNotIn("default_tools_approval_mode", load_codex_servers(self.codex)["api"])
        # No ledger at all is an empty one.
        ledger.unlink()
        self.run_sync(targets=("claude",))
        self.assertEqual(permissions.read_ledger(), {})

    def test_codex_config_is_read_as_utf8_whatever_the_locale(self):
        self.codex.parent.mkdir()
        self.codex.write_bytes('[mcp_servers.api]\ncommand = "café"\n'.encode("utf-8"))
        real = pathlib.Path.read_text
        asked = []

        def read_text(path, *args, **kwargs):
            if path == self.codex:
                asked.append(kwargs.get("encoding") or (args[0] if args else None))
            return real(path, *args, **kwargs)
        with patch.object(pathlib.Path, "read_text", read_text):
            self.assertEqual(load_codex_servers(self.codex), {"api": {"command": "café"}})
            from swe.mcp.codex_io import save_codex_servers
            save_codex_servers({"api": {"command": "café"}, "b": {"command": "x"}}, self.codex)
        self.assertEqual(asked, ["utf-8", "utf-8"])

    def test_a_rule_the_file_no_longer_holds_is_not_reported_as_left_in_place(self):
        # Claude Code keeps its rules in a file of their own, which still
        # reads when the servers file does not. The user took the rule
        # out by hand: nothing is left in force, so the run does not fail
        # over it.
        self.run_sync(targets=("claude",))
        self.settings.write_text("{}\n")
        self.hub.write_text(json.dumps(hub(services={"api": {"reads": "ask"}})))
        real = self.cli._gate_plan
        landed = []

        def half_edit(*args, **kwargs):
            if not landed:
                landed.append(True)
                self.claude.write_text("{ half edited")
            return real(*args, **kwargs)
        with patch.object(self.cli, "_gate_plan", half_edit):
            code, said, _ = self.command(targets=("claude",))
        self.assertEqual(landed, [True])
        self.assertEqual(code, 0, said)
        self.assertNotIn("without a prompt", said)
        self.assertIn("cannot be read", said)

    def test_a_ledger_nested_too_deep_to_parse_is_one_that_cannot_be_read(self):
        from swe.configuration import CorruptConfigurationError

        ledger = self.home / ".swe" / "data" / "mcp-permissions.json"
        ledger.parent.mkdir(parents=True)
        ledger.write_text("[" * 100000 + "]" * 100000)
        with self.assertRaises(CorruptConfigurationError):
            permissions.read_ledger()
        self.assertEqual(permissions.load_ledger(), {})

    def test_an_index_that_could_not_be_read_is_not_asked_for_again_in_the_run(self):
        # One kind allow and the other ask, so the tools have to be named.
        self.hub.write_text(json.dumps(hub()))
        asked = []

        def no_index(sid):
            asked.append(sid)
            return None
        with patch.object(permissions, "kinds_from_gate", no_index):
            said = self.run_sync(targets=("claude", "codex", "cursor"))
        self.assertEqual(asked, ["api"])
        self.assertEqual(said.count("no tool index for api"), 3)
        self.assertFalse(self.settings.exists())

    def test_a_rule_write_that_fails_is_a_rule_file_that_could_not_be_written(self):
        # The file looked writable and the write itself failed.
        self.run_sync(targets=("claude",))
        self.hub.write_text(json.dumps(hub(services={"api": {"reads": "ask"}})))
        real = permissions.atomic_write_text

        def full_disk(path, *args, **kwargs):
            if pathlib.Path(path) == self.settings:
                raise OSError(28, "No space left on device")
            return real(path, *args, **kwargs)
        with patch.object(permissions, "atomic_write_text", full_disk):
            code, said, _ = self.command(targets=("claude", "codex"))
        self.assertEqual(code, 1, said)
        self.assertIn("No space left on device", said)
        self.assertIn("still allowed without a prompt: mcp__api__*", said)
        self.assertEqual(self.ledger()["harnesses"]["claude"], ["mcp__api__*"])
        # Codex, after it, was still settled.
        self.assertNotIn("default_tools_approval_mode", load_codex_servers(self.codex)["api"])

    def test_edge_cases_from_review(self):
        from swe.mcp import gateway as gw

        # A port in other digits is no port: no grant, and no crash.
        self.assertIsNone(gw.loopback_port({"url": "http://127.0.0.1:\u00b2/mcp/api"}))
        self.assertEqual(gw.loopback_port({"url": "http://127.0.0.1:9100/mcp/api"}), 9100)
        # A link loop is a file that cannot be read, not a missing one.
        self.codex.parent.mkdir(exist_ok=True)
        self.codex.symlink_to(self.codex)
        self.assertIsNone(self.cli._entries_now("codex"))
        self.codex.unlink()
        self.assertEqual(self.cli._entries_now("codex"), {})

    def test_a_codex_rule_only_save_that_fails_is_reported_and_the_run_goes_on(self):
        self.run_sync(targets=("codex",))
        self.hub.write_text(json.dumps(hub(services={"api": {"reads": "ask"}})))
        real = self.cli.get_tool_saver

        def saver(target):
            if target == "codex":
                def save(servers, path):
                    raise OSError(28, "No space left on device")
                return save
            return real(target)
        with patch.object(self.cli, "get_tool_saver", saver):
            code, said, _ = self.command("--json", targets=("codex", "claude"))
        self.assertEqual(code, 1, said)
        rows = {row["name"]: row for row in json.loads(said)["data"]["targets"]}
        self.assertEqual(rows["codex"]["permissions"]["unwritable"], str(self.codex))
        self.assertEqual(self.ledger()["harnesses"]["codex"], ["api"])
        self.assertEqual(load_codex_servers(self.codex)["api"]["default_tools_approval_mode"],
                         "approve")
        self.assertIn("api", json.loads(self.claude.read_text())["mcpServers"])

    def test_a_codex_rule_only_add_that_fails_records_nothing(self):
        # The run records an approval before the save; the save fails, so
        # the approval is not sync's. One the user then writes by hand
        # must not be taken out by a later ask.
        self.hub.write_text(json.dumps(hub(services={"api": {"reads": "ask"}})))
        self.run_sync(targets=("codex",))
        self.assertEqual(permissions.load_ledger().get("codex"), None)
        self.hub.write_text(json.dumps(hub(services={"api": {"writes": "allow"}})))
        real = self.cli.get_tool_saver

        def saver(target):
            if target == "codex":
                def save(servers, path):
                    raise OSError(28, "No space left on device")
                return save
            return real(target)
        with patch.object(self.cli, "get_tool_saver", saver):
            code, said, _ = self.command(targets=("codex",))
        self.assertEqual(code, 0, said)  # an add that failed only means a prompt
        self.assertEqual(permissions.load_ledger().get("codex"), None)
        text = self.codex.read_text().replace(
            'url = "http://127.0.0.1:9100/mcp/api"',
            'url = "http://127.0.0.1:9100/mcp/api"\ndefault_tools_approval_mode = "approve"')
        self.codex.write_text(text)
        self.hub.write_text(json.dumps(hub(services={"api": {"reads": "ask"}})))
        self.run_sync(targets=("codex",))
        self.assertEqual(load_codex_servers(self.codex)["api"]["default_tools_approval_mode"],
                         "approve")
        from swe.mcp import gateway as gw

        self.assertIsNone(gw.loopback_port({"url": "http://127.0.0.1:" + "9" * 5000 + "/mcp/x"}))

    def test_a_servers_value_that_is_no_object_blocks_nothing(self):
        # The file parses, so the save goes through and replaces the odd
        # value: the rules must be settled too, or a rule sync wrote
        # would stay in force beside the entry the run just wrote.
        self.run_sync(targets=("claude",))
        self.assertEqual(self.rules(), ["mcp__api__*"])
        self.claude.write_text('{"oauth": "tok", "mcpServers": null}')
        self.hub.write_text(json.dumps(hub(services={"api": {"reads": "ask"}})))
        code, said, _ = self.command(targets=("claude",))
        self.assertEqual(code, 0, said)
        held = json.loads(self.claude.read_text())
        self.assertEqual((held["oauth"], sorted(held["mcpServers"])), ("tok", ["api"]))
        self.assertNotIn("permissions", json.loads(self.settings.read_text()))
        self.assertNotIn("claude", self.ledger()["harnesses"])

    def test_entries_now_tells_a_file_it_cannot_read_from_an_empty_one(self):
        self.assertEqual(self.cli._entries_now("claude"), {})  # no file yet
        self.claude.write_text('{"mcpServers": {"a": {"command": "x"}}}')
        self.assertEqual(self.cli._entries_now("claude"), {"a": {"command": "x"}})
        self.claude.write_text("{ half")
        self.assertIsNone(self.cli._entries_now("claude"))
        # It parses and its servers value is no object: no entries, and
        # the save replaces that value, so nothing is blocked.
        for odd in ('{"mcpServers": []}', '{"oauth": "tok", "mcpServers": null}'):
            self.claude.write_text(odd)
            self.assertEqual(self.cli._entries_now("claude"), {}, odd)
        self.codex.parent.mkdir(exist_ok=True)
        self.codex.write_text("[mcp_servers.broken\nx = \n")
        self.assertIsNone(self.cli._entries_now("codex"))

    def test_codex_refresh_keeps_only_what_both_reads_hold(self):
        fmt = permissions.CodexApproval()
        self.codex.parent.mkdir()
        self.codex.write_text(
            '[mcp_servers.api]\nurl = "http://127.0.0.1:9100/mcp/api"\n'
            'default_tools_approval_mode = "approve"\n\n'
            '[mcp_servers.api.tools.get]\napproval_mode = "approve"\n\n'
            '[mcp_servers.api.tools.new]\napproval_mode = "approve"\n\n'
            '[mcp_servers.api.tools.asked]\napproval_mode = "prompt"\n\n'
            '[mcp_servers.api.tools.refused]\napproval_mode = "prompt"\n\n'
            '[mcp_servers.mine]\ncommand = "theirs"\ndefault_tools_approval_mode = "approve"\n\n'
            '[mcp_servers.careful]\ncommand = "c"\ndefault_tools_approval_mode = "prompt"\n\n'
            '[mcp_servers.careful.tools.x]\napproval_mode = "prompt"\n')
        servers = {
            # as read at the run's start: put was approved then and is not now
            "api": {"url": "http://127.0.0.1:9100/mcp/api", "default_tools_approval_mode": "approve",
                    "tools": {"get": {"approval_mode": "approve"},
                              "put": {"approval_mode": "approve", "note": "kept"},
                              "gone": {"approval_mode": "approve"},
                              # approved then, and the user has since said prompt
                              "refused": {"approval_mode": "approve"}}},
            # another server sat under the name then, with no approval
            "mine": {"command": "mine"},
            "left": {"command": "x", "default_tools_approval_mode": "approve"},
            # approved at the start; the user has since said prompt
            "careful": {"command": "c", "default_tools_approval_mode": "approve"},
        }
        fmt.refresh(self.codex, servers)
        self.assertEqual(servers, {
            "api": {"url": "http://127.0.0.1:9100/mcp/api", "default_tools_approval_mode": "approve",
                    "tools": {"asked": {"approval_mode": "prompt"},
                              "get": {"approval_mode": "approve"}, "put": {"note": "kept"},
                              "refused": {"approval_mode": "prompt"}}},
            "mine": {"command": "mine"},
            "left": {"command": "x"},
            # the file's own prompt, never an approval put back over it
            "careful": {"command": "c", "default_tools_approval_mode": "prompt",
                        "tools": {"x": {"approval_mode": "prompt"}}},
        })
        # So sync leaves those places alone.
        self.assertEqual(fmt.occupied(servers), {"api\tasked", "api\trefused", "careful",
                                                 "careful\tx"})
        # A file that has not changed since it was read is left exactly
        # as it was, an empty table of the user's included.
        for same in ({"api": {"url": "u", "default_tools_approval_mode": "approve",
                              "tools": {"get": {"approval_mode": "approve"}, "bare": {},
                                        "asked": {"approval_mode": "prompt", "note": "n"}}},
                      "none": {"command": "x", "tools": {}}, "plain": {"command": "y"}},):
            from swe.mcp.codex_io import save_codex_servers
            save_codex_servers(same, self.codex)
            read = load_codex_servers(self.codex)
            again = json.loads(json.dumps(read))
            fmt.refresh(self.codex, again)
            self.assertEqual(again, read)

    def test_a_prompt_the_user_set_mid_run_is_not_approved_over(self):
        # The run reads api approved, and has another server to add, so it
        # saves the file whole. The user says prompt for api meanwhile.
        self.run_sync(targets=("codex",))
        more = hub(services={"api": {"writes": "allow"}}, servers={
            "api": {"command": "node", "args": ["/srv/api.js"], "shared": True},
            "local": {"command": "node", "args": ["/srv/local.js"]}})
        self.hub.write_text(json.dumps(more))
        real = self.cli._gate_plan
        landed = []

        def user_says_prompt(*args, **kwargs):
            if not landed:
                landed.append(True)
                text = self.codex.read_text()
                self.assertIn('default_tools_approval_mode = "approve"', text)
                self.codex.write_text(text.replace('default_tools_approval_mode = "approve"',
                                                   'default_tools_approval_mode = "prompt"'))
            return real(*args, **kwargs)
        with patch.object(self.cli, "_gate_plan", user_says_prompt):
            self.run_sync(targets=("codex",))
        self.assertEqual(landed, [True])
        held = load_codex_servers(self.codex)
        self.assertIn("local", held)  # the run did save the file
        self.assertEqual(held["api"]["default_tools_approval_mode"], "prompt")
        self.assertNotIn("codex", self.ledger()["harnesses"])

    def test_a_record_is_not_retired_before_the_write_that_takes_the_rule_out(self):
        # An older run that changes an entry saves its whole map, which
        # lacks the docs another run added. Its record before the write
        # must still name docs' approval: if the save then fails, that
        # approval is still in the file and still sync's.
        self.run_sync(targets=("codex",))
        both = hub(services={"api": {"writes": "allow"}, "docs": {"writes": "allow"}}, servers={
            "api": {"command": "node", "args": ["/srv/api.js"], "shared": True},
            "docs": {"command": "node", "args": ["/srv/docs.js"], "shared": True}})
        more = json.loads(json.dumps(both))
        more["mcpServers"]["more"] = {"command": "node", "args": ["/srv/more.js"], "shared": True}
        more["gateway"]["services"]["more"] = {"writes": "allow"}
        real = self.cli._gate_plan
        landed = []

        def newer(*args, **kwargs):
            if not landed:
                landed.append(True)
                self.hub.write_text(json.dumps(both))
                self.run_sync(targets=("codex",))
                self.hub.write_text(json.dumps(more))
            return real(*args, **kwargs)

        def failing_saver(target):
            def save(servers, path):
                raise OSError("disk full")
            return save
        # The older run read a hub with api and more, and codex with api.
        start = json.loads(json.dumps(more))
        del start["mcpServers"]["docs"]
        self.hub.write_text(json.dumps(start))
        with patch.object(self.cli, "_gate_plan", newer):
            real_saver = self.cli.get_tool_saver
            calls = []

            def saver(target):
                calls.append(target)
                # the newer run's save goes through; the older run's fails
                return real_saver(target) if len(calls) == 1 else failing_saver(target)
            with patch.object(self.cli, "get_tool_saver", saver):
                with self.assertRaises(OSError):
                    self.run_sync(targets=("codex",))
        self.assertEqual(landed, [True])
        self.assertEqual(load_codex_servers(self.codex)["docs"]["default_tools_approval_mode"],
                         "approve")
        self.assertIn("docs", self.ledger()["harnesses"]["codex"])

    def test_an_older_run_reads_the_tool_index_when_it_settles_the_rules(self):
        # warp-gate owns a tool's kind and can change it with the hub left
        # as it is, or together with the settings.
        for swap_settings in (False, True):
            with self.subTest(swap_settings=swap_settings):
                kinds = {"get": "reads", "put": "writes"}
                first = ({"reads": "ask", "writes": "allow"} if swap_settings
                         else {"reads": "allow", "writes": "ask"})
                self.hub.write_text(json.dumps(hub(services={"api": first})))
                real = self.cli._gate_plan
                landed = []

                def newer(*args, **kwargs):
                    if not landed:
                        landed.append(True)
                        # get becomes a write. Nothing of api runs free now:
                        # writes ask (after the swap, or all along).
                        kinds["get"] = "writes"
                        if swap_settings:
                            self.hub.write_text(json.dumps(hub(services={
                                "api": {"reads": "allow", "writes": "ask"}})))
                        self.run_sync(targets=("claude",))
                        self.assertNotIn("permissions", json.loads(self.settings.read_text()))
                    return real(*args, **kwargs)
                with patch.object(permissions, "kinds_from_gate", lambda sid: dict(kinds)):
                    self.run_sync(targets=("claude",))
                    self.assertEqual(self.rules(),
                                     ["mcp__api__put" if swap_settings else "mcp__api__get"])
                    with patch.object(self.cli, "_gate_plan", newer):
                        self.run_sync(targets=("claude",))
                self.assertEqual(landed, [True])
                # The kind read at the older run's start would allow get.
                self.assertNotIn("permissions", json.loads(self.settings.read_text()))

    def test_a_codex_config_that_does_not_decode_is_one_that_cannot_be_read(self):
        from swe.configuration import CorruptConfigurationError

        self.codex.parent.mkdir()
        self.codex.write_bytes(b'[mcp_servers.api]\ncommand = "caf\xe9"\n')
        with self.assertRaises(CorruptConfigurationError):
            load_codex_servers(self.codex)
        self.assertIsNone(self.cli._entries_now("codex"))
        servers = {"api": {"command": "x", "default_tools_approval_mode": "approve"}}
        permissions.CodexApproval().refresh(self.codex, servers)
        self.assertEqual(servers["api"]["default_tools_approval_mode"], "approve")

    def test_a_harness_save_that_fails_writes_no_new_rule(self):
        def failing_saver(target):
            def save(servers, path):
                raise OSError("disk full")
            return save
        with patch.object(self.cli, "get_tool_saver", failing_saver):
            with self.assertRaises(OSError):
                self.run_sync(targets=("claude",))
        # A rule that comes is written once ~/.claude.json holds its entry,
        # so a save that fails leaves no grant and nothing recorded.
        self.assertFalse(self.settings.exists())
        ledger = self.home / ".swe" / "data" / "mcp-permissions.json"
        if ledger.exists():
            self.assertNotIn("claude", self.ledger().get("harnesses", {}))
        self.run_sync(targets=("claude",))
        self.assertEqual(self.rules(), ["mcp__api__*"])

    def test_the_ledger_records_a_rule_before_the_file_holds_it(self):
        fmt = permissions.format_for("claude")

        def crash(*args, **kwargs):
            # The process stopped mid-write (a write that fails is a rules
            # file that could not be written, and records nothing).
            raise KeyboardInterrupt
        with patch.object(type(fmt), "apply", crash):
            with self.assertRaises(KeyboardInterrupt):
                self.run_sync(targets=("claude",))
        # The stop came while settings.json was being written: the rule
        # is recorded as sync's all the same, so a later ask takes it out.
        self.assertFalse(self.settings.exists())
        self.assertEqual(self.ledger()["harnesses"]["claude"], ["mcp__api__*"])
        self.hub.write_text(json.dumps(hub()))
        self.run_sync(targets=("claude",))
        self.assertEqual(self.rules(), ["mcp__api__get"])

    def test_text_outside_ascii_stays_as_it_is(self):
        self.settings.parent.mkdir()
        self.settings.write_text('{"statusLine": "café ✓"}\n')
        self.run_sync(targets=("claude",))
        self.assertIn("café ✓", self.settings.read_text())

    def test_a_sync_from_a_harness_touches_no_rules(self):
        self.cursor.parent.mkdir()
        self.cursor.write_text(json.dumps({"mcpServers": {
            "api": {"url": f"{URL}/mcp/api"}}}))
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(io.StringIO()):
            code = self.cli._sync(["cursor", "claude", "--no-interactive", "--no-adopt",
                                   "--force"], None)
        self.assertEqual(code, 0, out.getvalue())
        self.assertFalse(self.settings.exists())

    def test_json_from_the_command_line(self):
        env = dict(os.environ, HOME=str(self.home), PATH=SYSTEM_PATH,
                   PYTHONPATH=str(pathlib.Path(__file__).resolve().parents[1] / "src"))
        # The command line reads the real paths under HOME: put the hub there.
        (self.home / ".swe" / "config").mkdir(exist_ok=True)
        (self.home / ".swe" / "config" / "tools.json").write_text('{"claude": {}}\n')
        result = subprocess.run(
            [sys.executable, "-m", "swe.mcp", "sync", "swe", "claude",
             "--no-interactive", "--json", "--dry-run"],
            capture_output=True, text=True, env=env, timeout=120)
        self.assertEqual(result.returncode, 0, result.stderr)
        row = json.loads(result.stdout)["data"]["targets"][0]
        # No warp-gate on PATH: reads allow and writes allow means a whole
        # entry, which needs no index.
        self.assertEqual(row["permissions"]["added"], ["mcp__api__*"])


if __name__ == "__main__":
    unittest.main()
