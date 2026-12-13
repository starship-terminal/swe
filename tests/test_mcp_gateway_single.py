"""Hub sync with ``gateway.mode: single``, and ``gateway connect``.

With the gateway on and the mode ``single``, a hub sync writes one entry
named ``warp-gate`` into each connected harness and none per shared
server. These tests run ``python -m swe.mcp`` against a throwaway HOME,
one config file per harness format, and read the files back.

No test here may run a real ``warp-gate``: every child gets a PATH that
holds the system folders only.
"""

import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from swe.mcp import gateway
from swe.mcp.codex_io import load_codex_servers
from swe.mcp.formats import get_format_handler

PROJECT_SRC = pathlib.Path(__file__).resolve().parents[1] / "src"
MAC_FIXTURES = (pathlib.Path(__file__).resolve().parents[1] / "app" / "mac" / "Tests"
                / "SWECoreTests" / "Fixtures")
SYSTEM_PATH = "/usr/bin:/bin"
PORT = 9100
GATE = {"url": f"http://127.0.0.1:{PORT}/mcp"}

# harness -> (config path under HOME, the key its servers sit under, format)
HARNESSES = {
    "claude": (".claude.json", "mcpServers", "claude"),
    "cursor": (".cursor/mcp.json", "mcpServers", "standard"),
    "copilot": (".copilot/mcp-config.json", "mcpServers", "copilot"),
    "opencode": (".config/opencode/opencode.json", "mcp", "opencode"),
    "droid": (".factory/mcp.json", "mcpServers", "droid"),
    "codex": (".codex/config.toml", "mcp_servers", "toml"),
}
DESKTOP = "Library/Application Support/Claude/claude_desktop_config.json"
# swe as these tests run it: a temporary HOME does not keep a sync off a
# warp-gate listening on PORT on this machine, so /health is answered here
# as by a warp-gate that is not running (nothing answers), whatever runs.
RUN_SWE = ("import runpy, swe.mcp.gateway as g; "
           "g.health_features = lambda *a, **k: None; "
           "runpy.run_module('swe.mcp', run_name='__main__', alter_sys=True)")


class SingleModeCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = pathlib.Path(self.tmp.name)
        (self.home / ".swe" / "config").mkdir(parents=True)
        (self.home / ".swe" / "config" / "tools.json").write_text(json.dumps(
            {name: {} for name in ("claude", "cursor", "copilot", "opencode", "droid")}) + "\n")
        self.hub = self.home / ".swe" / "mcp.json"
        self.hub.write_text(json.dumps({
            "gateway": {"enabled": True, "port": PORT},
            "mcpServers": {
                "api": {"command": "node", "args": ["/srv/api.js"],
                        "env": {"TOKEN": "${API_TOKEN}"}, "shared": True},
                "notes": {"command": "node", "args": ["/srv/notes.js"], "shared": True},
                "dv__playwright": {"command": "node", "args": ["/srv/pw.js"]},
                "remote": {"url": "https://mcp.example.com/mcp"},
            }}) + "\n")
        secrets = self.home / ".swe" / "secrets" / "mcp"
        secrets.mkdir(parents=True)
        (secrets / ".api_keys").write_text("export API_TOKEN='tok'\n")
        desktop = self.home / DESKTOP
        desktop.parent.mkdir(parents=True)
        desktop.write_text(json.dumps({"mcpServers": {}}) + "\n")

    def tearDown(self):
        self.tmp.cleanup()

    # -- running swe ------------------------------------------------------

    def run_mcp(self, *args):
        env = os.environ.copy()
        env["HOME"] = str(self.home)
        env["PATH"] = SYSTEM_PATH
        env["PYTHONPATH"] = str(PROJECT_SRC) + (
            os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
        return subprocess.run([sys.executable, "-c", RUN_SWE, *args], capture_output=True,
                              text=True, env=env, timeout=120)

    def sync(self, *args, ok=True):
        result = self.run_mcp("sync", "swe", *(args or ("--all",)), "--no-interactive")
        if ok:
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result

    def sync_json(self, *args):
        result = self.sync(*(args or ("--all",)), "--json")
        return {row["name"]: row for row in json.loads(result.stdout)["data"]["targets"]}

    # -- the hub ----------------------------------------------------------

    def hub_data(self):
        return json.loads(self.hub.read_text())

    def edit_hub(self, change):
        data = self.hub_data()
        change(data)
        self.hub.write_text(json.dumps(data) + "\n")

    def set_mode(self, mode):
        self.edit_hub(lambda d: d["gateway"].__setitem__("mode", mode))

    def give(self, *harnesses):
        """A per_server sync first, so each harness holds the shared servers
        before single mode: the run that writes the warp-gate entry keeps
        what a harness reached (G39), so one that held nothing would reach
        nothing through it."""
        self.assertNotEqual(self.hub_data()["gateway"].get("mode"), "single")
        self.sync(*(harnesses or ("--all",)))

    def switch_off(self, harness, *names):
        self.edit_hub(lambda d: d.setdefault("swe", {}).setdefault("disabled", {})
                      .setdefault(harness, []).extend(names))

    # -- harness files ----------------------------------------------------

    def path_of(self, harness):
        return self.home / (DESKTOP if harness == "claude-desktop" else HARNESSES[harness][0])

    def raw(self, harness) -> dict:
        """The harness's servers as its file holds them."""
        path = self.path_of(harness)
        if not path.exists():
            return {}
        if harness == "codex":
            return load_codex_servers(path)
        key = "mcpServers" if harness == "claude-desktop" else HARNESSES[harness][1]
        return json.loads(path.read_text()).get(key, {})

    def servers(self, harness) -> dict:
        """The harness's servers in the canonical shape."""
        fmt = "standard" if harness in ("claude-desktop", "codex") else HARNESSES[harness][2]
        handler = get_format_handler(fmt)
        return {name: handler.parse(entry) for name, entry in self.raw(harness).items()}

    def write(self, harness, servers: dict):
        path = self.path_of(harness)
        path.parent.mkdir(parents=True, exist_ok=True)
        key = "mcpServers" if harness == "claude-desktop" else HARNESSES[harness][1]
        path.write_text(json.dumps({key: servers}) + "\n")

    def assert_per_server(self, harness):
        got = self.servers(harness)
        self.assertNotIn("warp-gate", got, harness)
        self.assertEqual(got["api"], {"url": f"http://127.0.0.1:{PORT}/mcp/api"}, harness)
        self.assertEqual(got["notes"], {"url": f"http://127.0.0.1:{PORT}/mcp/notes"}, harness)

    def assert_single(self, harness):
        got = self.servers(harness)
        self.assertEqual(got.get("warp-gate"), GATE, harness)
        self.assertNotIn("api", got, harness)
        self.assertNotIn("notes", got, harness)
        # Every other server syncs as it always did.
        self.assertEqual(got["dv__playwright"]["command"], "node", harness)
        self.assertEqual(got["remote"]["url"], "https://mcp.example.com/mcp", harness)


class SingleModeSyncTest(SingleModeCase):
    def test_single_mode_writes_one_entry_and_removes_each_per_server_entry(self):
        self.sync()
        for harness in HARNESSES:
            self.assert_per_server(harness)
        self.set_mode("single")
        report = self.sync_json()
        for harness in HARNESSES:
            with self.subTest(harness=harness):
                self.assert_single(harness)
                row = report[harness]
                self.assertEqual(row["gateway_entry"], "added")
                self.assertEqual(row["gateway_removed"], ["api", "notes"])
                self.assertEqual(row["gateway_services"], ["api", "notes"])
                self.assertEqual(row["via_gateway"], [])
                self.assertEqual(row["added"], [])
        # Each format's own spelling of a URL server.
        self.assertEqual(self.raw("claude")["warp-gate"], {"type": "http", **GATE})
        self.assertEqual(self.raw("cursor")["warp-gate"], GATE)
        self.assertEqual(self.raw("opencode")["warp-gate"], {"type": "remote", **GATE})
        self.assertEqual(self.raw("droid")["warp-gate"]["url"], GATE["url"])
        self.assertEqual(self.raw("copilot")["warp-gate"]["url"], GATE["url"])
        self.assertIn("[mcp_servers.warp-gate]", self.path_of("codex").read_text())
        # The name is never a hub server.
        self.assertNotIn("warp-gate", self.hub_data()["mcpServers"])

    def test_a_first_sync_in_single_mode_writes_only_the_one_entry(self):
        self.set_mode("single")
        report = self.sync_json()
        for harness in HARNESSES:
            self.assert_single(harness)
            self.assertEqual(report[harness]["gateway_entry"], "added")
            self.assertEqual(report[harness]["gateway_removed"], [])
            self.assertEqual(sorted(report[harness]["added"]), ["dv__playwright", "remote"])

    def test_per_server_restores_the_entries_and_removes_the_one_entry(self):
        self.give()
        self.set_mode("single")
        self.sync()
        self.set_mode("per_server")
        # No --force: the one entry is swe's own, and the per-server ones
        # are simply not there.
        report = self.sync_json()
        for harness in HARNESSES:
            with self.subTest(harness=harness):
                self.assert_per_server(harness)
                row = report[harness]
                self.assertEqual(row["gateway_entry"], "removed")
                self.assertEqual(row["via_gateway"], ["api", "notes"])
                self.assertEqual(row["gateway_services"], [])
                self.assertEqual(row["gateway_removed"], [])

    def test_a_second_sync_keeps_the_entry_and_rewrites_nothing(self):
        self.set_mode("single")
        self.sync()
        before = {h: self.path_of(h).read_bytes() for h in HARNESSES}
        stamps = {h: self.path_of(h).stat().st_mtime_ns for h in HARNESSES}
        report = self.sync_json()
        for harness in HARNESSES:
            self.assertEqual(report[harness]["gateway_entry"], "kept", harness)
            self.assertEqual(self.path_of(harness).read_bytes(), before[harness], harness)
            self.assertEqual(self.path_of(harness).stat().st_mtime_ns, stamps[harness], harness)

    def test_the_summary_counts_the_entry_once(self):
        self.set_mode("single")
        result = self.sync()
        self.assertIn("claude: 2 added, 1 through the gateway (warp-gate, 2 services), "
                      "warp-gate entry added", result.stdout)
        result = self.sync()
        self.assertRegex(result.stdout, r"claude: [^\n]*1 through the gateway "
                                        r"\(warp-gate, 2 services\)")
        self.edit_hub(lambda d: d["mcpServers"]["notes"].pop("shared"))
        result = self.sync("claude")
        self.assertIn("1 through the gateway (warp-gate, 1 service)", result.stdout)

    def test_a_dry_run_shows_the_entry_to_add_and_each_entry_to_remove(self):
        self.sync()
        self.set_mode("single")
        before = {h: self.path_of(h).read_bytes() for h in HARNESSES}
        result = self.sync("--all", "--dry-run")
        self.assertIn("Dry-run mode: no files will be modified.", result.stdout)
        self.assertRegex(result.stdout, r"cursor: [^\n]*warp-gate entry would be added, "
                                        r"2 per-server entries would be removed \(api, notes\): "
                                        r"reached through warp-gate")
        report = self.sync_json("--all", "--dry-run")
        self.assertEqual((report["cursor"]["gateway_entry"], report["cursor"]["gateway_removed"]),
                         ("added", ["api", "notes"]))
        for harness in HARNESSES:
            self.assertEqual(self.path_of(harness).read_bytes(), before[harness], harness)
            self.assert_per_server(harness)

    def test_a_local_only_harness_gets_no_entry_and_is_reported(self):
        self.set_mode("single")
        result = self.sync()
        self.assertIn("no warp-gate entry: Claude Desktop takes local servers only",
                      result.stdout)
        desktop = self.servers("claude-desktop")
        self.assertNotIn("warp-gate", desktop)
        # It cannot reach the gateway, so it runs its own copy, as before.
        self.assertEqual(desktop["api"], {"command": "node", "args": ["/srv/api.js"],
                                          "env": {"TOKEN": "tok"}})
        self.assertEqual(desktop["notes"]["command"], "node")
        report = self.sync_json()
        row = report["claude-desktop"]
        self.assertEqual((row["gateway_entry"], row["gateway_services"], row["unsupported"]),
                         ("unsupported", [], ["remote"]))

    def test_a_local_only_harness_that_holds_the_entry_loses_it(self):
        self.set_mode("single")
        self.write("claude-desktop", {"warp-gate": GATE})
        report = self.sync_json("claude-desktop")
        self.assertEqual(report["claude-desktop"]["gateway_entry"], "removed")
        self.assertNotIn("warp-gate", self.servers("claude-desktop"))

    def test_with_the_gateway_off_the_mode_changes_nothing(self):
        self.give()
        self.set_mode("single")
        self.sync()
        self.edit_hub(lambda d: d["gateway"].__setitem__("enabled", False))
        report = self.sync_json()
        for harness in HARNESSES:
            got = self.servers(harness)
            self.assertNotIn("warp-gate", got, harness)
            self.assertEqual(got["api"], {"command": "node", "args": ["/srv/api.js"],
                                          "env": {"TOKEN": "tok"}}, harness)
            self.assertEqual(got["notes"]["command"], "node", harness)
            self.assertEqual(report[harness]["gateway_entry"], "removed", harness)
            self.assertEqual(report[harness]["via_gateway"], [], harness)

    def test_a_port_change_moves_the_entry_without_force(self):
        self.set_mode("single")
        self.sync()
        self.edit_hub(lambda d: d["gateway"].__setitem__("port", 9200))
        report = self.sync_json("claude", "opencode", "codex")
        for harness in ("claude", "opencode", "codex"):
            self.assertEqual(report[harness]["gateway_entry"], "updated", harness)
            self.assertEqual(self.servers(harness)["warp-gate"],
                             {"url": "http://127.0.0.1:9200/mcp"}, harness)
        # The harness's own keys beside the URL survive the move.
        self.assertEqual(self.raw("claude")["warp-gate"]["type"], "http")
        self.assertEqual(self.raw("opencode")["warp-gate"]["type"], "remote")

    def test_a_definition_the_harness_changed_goes_only_with_force(self):
        self.set_mode("single")
        own = {"command": "node", "args": ["/srv/api-mine.js"], "env": {"TOKEN": "tok"}}
        self.write("cursor", {"api": own})
        report = self.sync_json("cursor")
        # Not what swe wrote: a conflict like any other, kept without --force.
        self.assertEqual(report["cursor"]["skipped"], ["api"])
        self.assertEqual(report["cursor"]["gateway_removed"], [])
        self.assertEqual(self.servers("cursor")["api"], own)
        self.assertEqual(self.servers("cursor")["warp-gate"], GATE)
        report = self.sync_json("cursor", "--skip-conflicts")
        self.assertEqual(self.servers("cursor")["api"], own)
        report = self.sync_json("cursor", "--force")
        self.assertEqual(report["cursor"]["gateway_removed"], ["api"])
        self.assert_single("cursor")

    def test_the_hubs_own_definition_in_a_harness_goes_without_force(self):
        # What a sync wrote before the gateway was on. Left beside the
        # entry it would be a second road to the same tools, and it is
        # nobody's edit: every format, no --force, --skip-conflicts too.
        self.edit_hub(lambda d: d["gateway"].__setitem__("enabled", False))
        self.sync()
        for harness in HARNESSES:
            self.assertEqual(self.servers(harness)["api"]["command"], "node", harness)
        self.edit_hub(lambda d: d["gateway"].update(enabled=True, mode="single"))
        report = self.sync_json("--all", "--skip-conflicts")
        for harness in HARNESSES:
            with self.subTest(harness=harness):
                self.assertEqual(report[harness]["gateway_removed"], ["api", "notes"])
                self.assertEqual(report[harness]["skipped"], ["dv__playwright", "remote"])
                self.assert_single(harness)
        # Claude Desktop cannot hold the entry, so its copies stay.
        self.assertEqual(self.servers("claude-desktop")["api"]["command"], "node")

    def test_a_shared_server_behind_the_entry_is_not_an_orphan_to_discover(self):
        self.give()
        self.set_mode("single")
        # No harness file holds api or notes: Claude Desktop is not synced.
        (self.home / DESKTOP).unlink()
        self.sync(*HARNESSES)
        result = self.run_mcp("discover", "--json")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        findings = {f["name"]: f["status"] for f in json.loads(result.stdout)["data"]["findings"]}
        self.assertNotIn("api", findings)
        self.assertNotIn("notes", findings)
        result = self.run_mcp("discover", "--apply", "--prune")
        self.assertEqual(sorted(self.hub_data()["mcpServers"]),
                         ["api", "dv__playwright", "notes", "remote"])
        # With no entry anywhere they are orphans again, as before.
        self.edit_hub(lambda d: d["gateway"].__setitem__("enabled", False))
        for harness in HARNESSES:
            self.path_of(harness).unlink()
        result = self.run_mcp("discover", "--json")
        findings = {f["name"]: f["status"] for f in json.loads(result.stdout)["data"]["findings"]}
        self.assertEqual(findings.get("api"), "orphaned")

    def test_another_harness_own_server_of_that_name_does_not_hide_the_entry(self):
        # claude sorts first and holds its own server under the name;
        # cursor holds the gateway's entry. The shared servers are held.
        self.set_mode("single")
        (self.home / DESKTOP).unlink()
        self.write("claude", {"warp-gate": {"command": "node", "args": ["/srv/my-gate.js"]}})
        self.sync("cursor", "--only=warp-gate")
        self.assertEqual(self.servers("cursor"), {"warp-gate": GATE})
        result = self.run_mcp("discover", "--json")
        findings = {f["name"]: f["status"] for f in json.loads(result.stdout)["data"]["findings"]}
        self.assertNotIn("api", findings)
        self.run_mcp("discover", "--apply", "--prune")
        self.assertIn("api", self.hub_data()["mcpServers"])
        self.assertIn("notes", self.hub_data()["mcpServers"])

    def test_a_hub_with_no_server_still_settles_the_entry(self):
        self.set_mode("single")
        self.sync("cursor")
        self.edit_hub(lambda d: d.__setitem__("mcpServers", {}))
        # Nothing to do: the old words, and no file touched.
        self.write("droid", {})
        self.edit_hub(lambda d: d["gateway"].__setitem__("mode", "per_server"))
        result = self.sync("droid")
        self.assertIn("has no servers. Run `swe mcp discover --apply` first.", result.stdout)
        # An entry to take out is still taken out.
        report = self.sync_json("cursor")
        self.assertEqual(report["cursor"]["gateway_entry"], "removed")
        self.assertNotIn("warp-gate", self.servers("cursor"))
        # And one to write is written: the gateway serves nothing yet.
        self.set_mode("single")
        report = self.sync_json("cursor")
        self.assertEqual((report["cursor"]["gateway_entry"], report["cursor"]["gateway_services"]),
                         ("added", []))
        self.assertEqual(self.servers("cursor")["warp-gate"], GATE)

    def test_discover_holds_shared_servers_behind_an_entry_whatever_the_settings(self):
        # A mode change or an uninstall touches no harness file until the
        # sync that follows. In between, the entry is still every shared
        # server's only trace, and prune must not take them from the hub.
        self.set_mode("single")
        (self.home / DESKTOP).unlink()
        self.sync("cursor")
        for change in (lambda d: d["gateway"].__setitem__("mode", "per_server"),
                       lambda d: d["gateway"].__setitem__("enabled", False)):
            self.edit_hub(change)
            result = self.run_mcp("discover", "--json")
            statuses = {f["name"]: f["status"]
                        for f in json.loads(result.stdout)["data"]["findings"]}
            self.assertNotIn("api", statuses)
            self.assertNotIn("notes", statuses)
            self.run_mcp("discover", "--apply", "--prune")
            self.assertEqual(sorted(self.hub_data()["mcpServers"]),
                             ["api", "dv__playwright", "notes", "remote"])

    def test_discover_never_writes_the_entry_over_a_hub_server_of_that_name(self):
        self.set_mode("single")
        self.sync("cursor")
        own = {"command": "node", "args": ["/srv/hub-gate.js"]}
        for stored in (own, {"url": "http://127.0.0.1:7000/mcp"}):
            self.edit_hub(lambda d: d["mcpServers"].__setitem__("warp-gate", dict(stored)))
            result = self.run_mcp("discover", "--json")
            names = [f["name"] for f in json.loads(result.stdout)["data"]["findings"]]
            self.assertNotIn("warp-gate", names)
            self.run_mcp("discover", "--apply", "--prune")
            self.assertEqual(self.hub_data()["mcpServers"]["warp-gate"], stored)

    def test_a_port_change_keeps_headers_on_the_entry(self):
        self.set_mode("single")
        self.write("cursor", {"warp-gate": {**GATE, "headers": {"Authorization": "Bearer t"},
                                            "timeout": 30}})
        self.edit_hub(lambda d: d["gateway"].__setitem__("port", 9200))
        report = self.sync_json("cursor")
        self.assertEqual(report["cursor"]["gateway_entry"], "updated")
        self.assertEqual(self.raw("cursor")["warp-gate"],
                         {"url": "http://127.0.0.1:9200/mcp",
                          "headers": {"Authorization": "Bearer t"}, "timeout": 30})

    def test_enabling_a_shared_server_for_a_connected_harness_only_clears_the_mark(self):
        self.sync("cursor")
        result = self.run_mcp("disable", "api", "--for=cursor")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.set_mode("single")
        self.sync("cursor")
        result = self.run_mcp("enable", "api", "--for=cursor")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        # No /mcp/api URL restored beside the entry.
        self.assert_single("cursor")
        state = self.hub_data().get("swe", {})
        self.assertNotIn("cursor", state.get("disabled", {}))
        self.assertNotIn("cursor", state.get("disabled_defs", {}))

    def test_a_shared_server_switched_off_for_a_harness_is_still_behind_the_entry(self):
        # One set of services for every connected harness: the per-harness
        # switch of a shared server says nothing in single mode.
        self.set_mode("single")
        self.switch_off("cursor", "api")
        report = self.sync_json("cursor")
        self.assertEqual(report["cursor"]["gateway_services"], ["api", "notes"])
        self.assertEqual(report["cursor"]["disabled"], ["api"])
        self.assert_single("cursor")

    def test_a_missing_key_of_a_shared_server_does_not_stop_the_sync(self):
        self.give("claude", "cursor")
        self.edit_hub(lambda d: d["mcpServers"]["notes"].__setitem__(
            "env", {"K": "${MCP_NOTES_KEY}"}))
        self.set_mode("single")
        self.sync("claude", "cursor")
        self.assert_single("claude")
        # A harness that needs the definition itself still needs the key.
        result = self.sync("claude", "claude-desktop", ok=False)
        self.assertEqual(result.returncode, 1)
        self.assertIn("no value for MCP_NOTES_KEY (used by notes)", result.stdout)
        # And so does per_server mode, which hands out a URL: unchanged.
        self.set_mode("per_server")
        self.assertEqual(self.sync("claude", ok=False).returncode, 1)

    def test_strict_ignores_a_server_no_harness_is_handed(self):
        self.set_mode("single")
        result = self.sync("opencode", "--strict")
        self.assertNotIn("Strict mode blocked", result.stdout)
        self.assert_single("opencode")

    def test_prune_keeps_the_entry_and_prunes_the_rest(self):
        self.set_mode("single")
        self.write("cursor", {"mine": {"command": "node", "args": ["/srv/mine.js"]}})
        report = self.sync_json("cursor", "--prune", "--no-adopt")
        self.assertEqual(report["cursor"]["pruned"], ["mine"])
        self.assert_single("cursor")
        report = self.sync_json("cursor", "--prune", "--no-adopt")
        self.assertEqual((report["cursor"]["pruned"], report["cursor"]["gateway_entry"]),
                         ([], "kept"))
        self.assert_single("cursor")

    def test_adoption_and_discover_never_take_the_entry(self):
        self.give()
        self.set_mode("single")
        result = self.sync("--all", "--json")
        self.assertEqual(json.loads(result.stdout)["data"]["adopted"], [])
        result = self.sync("--all", "--json")
        self.assertEqual(json.loads(result.stdout)["data"]["adopted"], [])
        self.assertNotIn("warp-gate", self.hub_data()["mcpServers"])
        self.assertNotIn("disabled", self.hub_data().get("swe", {}))
        result = self.run_mcp("discover", "--json")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        names = [f["name"] for f in json.loads(result.stdout)["data"]["findings"]]
        self.assertNotIn("warp-gate", names)
        result = self.run_mcp("discover", "--apply")
        self.assertNotIn("warp-gate", self.hub_data()["mcpServers"])


class SingleModeConflictTest(SingleModeCase):
    def assert_an_entry_each(self, harness):
        got = self.servers(harness)
        self.assertEqual(got["api"], {"url": f"http://127.0.0.1:{PORT}/mcp/api"})
        self.assertEqual(got["notes"], {"url": f"http://127.0.0.1:{PORT}/mcp/notes"})

    def test_a_harness_server_of_that_name_is_a_conflict_and_is_left_alone(self):
        self.sync("cursor", "claude")
        self.set_mode("single")
        own = {"command": "node", "args": ["/srv/my-gate.js"]}
        raw = self.raw("cursor")
        raw["warp-gate"] = own
        self.write("cursor", raw)
        for flags in ((), ("--force",), ("--force", "--prune", "--no-adopt")):
            with self.subTest(flags=flags):
                result = self.sync("cursor", "claude", *flags)
                self.assertIn("warp-gate entry left out: cursor has its own server by that name",
                              result.stdout)
                report = self.sync_json("cursor", "claude", *flags)
                self.assertEqual(report["cursor"]["gateway_entry"], "conflict")
                self.assertEqual(report["cursor"]["gateway_services"], [])
                self.assertEqual(self.servers("cursor")["warp-gate"], own)
                # With no entry to reach them through, the shared servers
                # keep an entry each there.
                self.assert_an_entry_each("cursor")
                # The harness beside it is not held back.
                self.assert_single("claude")
        # A URL that is not the gateway's endpoint is a conflict too.
        raw = self.raw("cursor")
        raw["warp-gate"] = {"url": "https://gate.example.com/mcp"}
        self.write("cursor", raw)
        self.assertEqual(self.sync_json("cursor")["cursor"]["gateway_entry"], "conflict")
        self.assertEqual(self.servers("cursor")["warp-gate"],
                         {"url": "https://gate.example.com/mcp"})
        # It is never pulled into the hub either.
        self.assertNotIn("warp-gate", self.hub_data()["mcpServers"])

    def test_a_hub_server_of_that_name_is_a_conflict_and_is_left_alone(self):
        own = {"command": "node", "args": ["/srv/my-gate.js"]}
        self.edit_hub(lambda d: d["mcpServers"].__setitem__("warp-gate", own))
        self.set_mode("single")
        result = self.sync("cursor")
        self.assertIn("The hub has its own server named warp-gate", result.stdout)
        self.assertIn("swe mcp rename warp-gate <new>", result.stdout)
        got = self.servers("cursor")
        # It syncs as the server it is, and the shared ones keep an entry each.
        self.assertEqual(got["warp-gate"], own)
        self.assert_an_entry_each("cursor")
        report = self.sync_json("cursor", "--force")
        self.assertIsNone(report["cursor"]["gateway_entry"])
        self.assertEqual(report["cursor"]["via_gateway"], ["api", "notes"])
        self.assertEqual(self.hub_data()["mcpServers"]["warp-gate"], own)

    def test_a_hub_server_of_that_name_takes_the_name_from_an_entry_swe_wrote(self):
        self.give("cursor")
        self.set_mode("single")
        self.sync("cursor")
        self.assert_single("cursor")
        own = {"command": "node", "args": ["/srv/my-gate.js"]}
        self.edit_hub(lambda d: d["mcpServers"].__setitem__("warp-gate", own))
        # A plain sync: the gateway's entry goes, so the per-server
        # entries it falls back to are the only road to each server.
        report = self.sync_json("cursor")
        self.assertEqual(report["cursor"]["gateway_entry"], "removed")
        self.assertEqual(sorted(report["cursor"]["added"]), ["api", "notes", "warp-gate"])
        got = self.servers("cursor")
        self.assertEqual(got["warp-gate"], own)
        self.assert_an_entry_each("cursor")

    def test_a_narrowed_run_under_a_hub_conflict_leaves_the_entry_and_its_servers(self):
        self.give("cursor")
        self.set_mode("single")
        self.sync("cursor")
        own = {"command": "node", "args": ["/srv/my-gate.js"]}
        self.edit_hub(lambda d: d["mcpServers"].__setitem__("warp-gate", own))
        # Not asked about the name: the entry stays, so the servers behind
        # it stay reachable, and no second road is written beside it.
        for flags in (("--only=dv__playwright",), ("--only=dv__playwright", "--force"),
                      ("--only=api", "--force"), ("--except=warp-gate", "--force")):
            report = self.sync_json("cursor", *flags)
            self.assertIsNone(report["cursor"]["gateway_entry"], flags)
            self.assertEqual(report["cursor"]["via_gateway"], [], flags)
            self.assert_single("cursor")
        # A full run with the name switched off for this harness: the
        # hub's server is not written here, the entry goes, and the
        # harness gets its own copy of each shared server.
        self.switch_off("cursor", "warp-gate")
        report = self.sync_json("cursor")
        self.assertEqual(report["cursor"]["gateway_entry"], "removed")
        got = self.servers("cursor")
        self.assertNotIn("warp-gate", got)
        self.assertEqual((got["api"]["command"], got["notes"]["command"]), ("node", "node"))

    def test_a_narrowed_prune_under_a_hub_conflict_does_not_take_the_entry(self):
        self.set_mode("single")
        self.sync("cursor")
        self.edit_hub(lambda d: d["mcpServers"].__setitem__(
            "warp-gate", {"command": "node", "args": ["/srv/my-gate.js"]}))
        for flags in (("--only=api", "--prune"), ("--except=warp-gate", "--prune"),
                      ("--only=dv__playwright", "--prune", "--force")):
            report = self.sync_json("cursor", "--no-adopt", *flags)
            self.assertNotIn("warp-gate", report["cursor"]["pruned"], flags)
            self.assertEqual(self.servers("cursor")["warp-gate"], GATE, flags)

    def test_renaming_the_hubs_server_takes_its_switches_along(self):
        own = {"command": "node", "args": ["/srv/my-gate.js"]}
        self.edit_hub(lambda d: d["mcpServers"].__setitem__("warp-gate", own))
        # Switched off for cursor while it was the hub's server.
        self.switch_off("cursor", "warp-gate")
        result = self.run_mcp("rename", "warp-gate", "mygate")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.hub_data()["swe"]["disabled"], {"cursor": ["mygate"]})
        # A hub entry holding the gateway's own definition was the entry
        # itself: the mark under the name was the connect switch and stays.
        self.edit_hub(lambda d: d["mcpServers"].__setitem__("warp-gate", dict(GATE)))
        self.switch_off("codex", "warp-gate")
        result = self.run_mcp("rename", "warp-gate", "othergate")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.hub_data()["swe"]["disabled"],
                         {"cursor": ["mygate"], "codex": ["warp-gate"]})

    def test_a_hub_server_of_that_name_with_the_gateways_definition_is_the_entry(self):
        self.give("cursor")
        self.edit_hub(lambda d: d["mcpServers"].__setitem__("warp-gate", dict(GATE)))
        self.set_mode("single")
        result = self.sync("cursor")
        self.assertNotIn("The hub has its own server", result.stdout)
        self.assert_single("cursor")
        self.set_mode("per_server")
        report = self.sync_json("cursor")
        # Not synced as a server once the mode says no entry.
        self.assertEqual(report["cursor"]["gateway_entry"], "removed")
        self.assert_per_server("cursor")

    def test_rename_and_remove_leave_the_gateways_own_entry_and_its_switch(self):
        self.give("claude", "cursor", "codex")
        self.set_mode("single")
        self.sync("claude", "cursor", "codex")
        self.switch_off("codex", "warp-gate")
        self.sync("codex")
        held = ("claude", "cursor", "codex")
        before = (self.hub_data()["swe"], {h: self.path_of(h).read_bytes() for h in held})
        for args in (("rename", "warp-gate", "mygate"), ("remove", "warp-gate"),
                     ("remove", "warp-gate", "--from=cursor")):
            result = self.run_mcp(*args)
            self.assertEqual(result.returncode, 1, args)
            self.assertIn("warp-gate is the name of the gateway's own entry", result.stdout, args)
        self.assertEqual((self.hub_data()["swe"],
                          {h: self.path_of(h).read_bytes() for h in held}), before)
        self.assertEqual(before[0]["disabled"], {"codex": ["warp-gate"]})
        self.assertNotIn("warp-gate", self.hub_data()["mcpServers"])

    def test_rename_and_remove_move_only_a_server_that_merely_has_the_name(self):
        self.give("claude")
        self.set_mode("single")
        self.sync("claude")
        own = {"command": "node", "args": ["/srv/my-gate.js"]}
        self.write("cursor", {"warp-gate": own})
        self.write("droid", {"warp-gate": own})
        self.switch_off("codex", "warp-gate")
        result = self.run_mcp("rename", "warp-gate", "mygate", "--json")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(json.loads(result.stdout)["data"]["renamed_in"], ["cursor", "droid"])
        self.assertEqual(self.servers("cursor"), {"mygate": own})
        # The gateway's entry keeps its name, and its switch stays put.
        self.assertEqual(self.servers("claude")["warp-gate"], GATE)
        self.assertEqual(self.hub_data()["swe"]["disabled"], {"codex": ["warp-gate"]})
        self.write("cursor", {"warp-gate": own})
        result = self.run_mcp("remove", "warp-gate", "--json")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(json.loads(result.stdout)["data"]["removed"], ["cursor"])
        self.assertEqual(self.servers("cursor"), {})
        self.assertEqual(self.servers("claude")["warp-gate"], GATE)
        self.assertEqual(self.hub_data()["swe"]["disabled"], {"codex": ["warp-gate"]})

    def test_renaming_the_hubs_own_server_of_that_name_clears_the_conflict(self):
        own = {"command": "node", "args": ["/srv/my-gate.js"]}
        self.edit_hub(lambda d: d["mcpServers"].__setitem__("warp-gate", own))
        self.set_mode("single")
        self.sync("cursor")
        result = self.run_mcp("rename", "warp-gate", "mygate")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.hub_data()["mcpServers"]["mygate"], own)
        self.assertNotIn("warp-gate", self.hub_data()["mcpServers"])
        self.sync("cursor")
        got = self.servers("cursor")
        self.assertEqual((got["mygate"], got["warp-gate"]), (own, GATE))
        self.assertNotIn("api", got)

    def test_add_server_refuses_the_name_for_every_caller(self):
        # The web app's Add calls add_server, not cmd_add.
        from swe.mcp import cli

        with self.assertRaises(cli.AddRefused) as refused:
            cli.add_server("warp-gate", {"command": "node"}, [])
        self.assertIn("gateway's own entry", str(refused.exception))

    def test_the_name_is_refused_as_a_server_name(self):
        for args in (("add", "warp-gate", "--", "node", "/srv/x.js"),
                     ("add", "warp-gate", "--url=https://x.example.com/mcp"),
                     ("rename", "api", "warp-gate"),
                     ("disable", "warp-gate"), ("enable", "warp-gate"),
                     ("disable", "warp-gate", "--for=cursor")):
            result = self.run_mcp(*args)
            self.assertEqual(result.returncode, 1, args)
            self.assertIn("warp-gate is the name of the gateway's own entry", result.stdout, args)
            self.assertIn("swe mcp gateway connect|disconnect <harness>", result.stdout, args)
        result = self.run_mcp("disable", "warp-gate", "--json")
        self.assertEqual((result.returncode, result.stdout), (1, ""))
        self.assertIn("gateway's own entry", result.stderr)
        self.assertEqual(sorted(self.hub_data()["mcpServers"]),
                         ["api", "dv__playwright", "notes", "remote"])


class SingleModeNarrowedRunTest(SingleModeCase):
    """``--only`` and ``--except`` match the entry's name like a server's."""

    def test_a_run_narrowed_to_another_server_leaves_the_gateway_entries_alone(self):
        self.sync("cursor")
        self.set_mode("single")
        report = self.sync_json("cursor", "--only=dv__playwright", "--force")
        self.assertIsNone(report["cursor"]["gateway_entry"])
        self.assert_per_server("cursor")
        # A shared server asked for by name, with no entry in place to reach
        # it through: it keeps its own URL rather than vanish.
        report = self.sync_json("cursor", "--only=api", "--force")
        self.assertEqual((report["cursor"]["gateway_entry"], report["cursor"]["via_gateway"]),
                         (None, ["api"]))
        self.assert_per_server("cursor")
        report = self.sync_json("cursor", "--except=warp-gate")
        self.assertIsNone(report["cursor"]["gateway_entry"])
        self.assert_per_server("cursor")

    def test_a_run_narrowed_to_the_entry_settles_every_per_server_url(self):
        self.sync("cursor")
        self.set_mode("single")
        report = self.sync_json("cursor", "--only=warp-gate")
        self.assertEqual(report["cursor"]["gateway_entry"], "added")
        self.assertEqual(report["cursor"]["gateway_removed"], ["api", "notes"])
        self.assertEqual(report["cursor"]["added"], [])
        self.assert_single("cursor")
        result = self.sync("cursor", "--only=warp*", "--dry-run")
        self.assertNotIn("matched nothing", result.stdout)

    def test_with_the_entry_in_place_a_narrowed_run_writes_no_per_server_url(self):
        self.give("cursor")
        self.set_mode("single")
        self.sync("cursor")
        report = self.sync_json("cursor", "--only=api", "--force")
        self.assertEqual((report["cursor"]["added"], report["cursor"]["via_gateway"],
                          report["cursor"]["gateway_entry"]), ([], [], None))
        self.assert_single("cursor")
        # Back in per_server mode a run that was not asked about the entry
        # leaves it, and does not put a second road to the server beside it.
        self.set_mode("per_server")
        report = self.sync_json("cursor", "--only=api", "--force")
        self.assertEqual((report["cursor"]["added"], report["cursor"]["via_gateway"]), ([], []))
        self.assert_single("cursor")
        self.sync("cursor")
        self.assert_per_server("cursor")

    def test_except_can_leave_a_shared_server_out_and_still_settle_the_entry(self):
        self.sync("cursor")
        self.set_mode("single")
        report = self.sync_json("cursor", "--except=api")
        self.assertEqual(report["cursor"]["gateway_entry"], "added")
        # Its URL goes all the same: beside the entry it would be a
        # second road to the same tools.
        self.assertEqual(sorted(report["cursor"]["gateway_removed"]), ["api", "notes"])
        self.assert_single("cursor")

    def test_a_pattern_that_matches_nothing_is_still_said(self):
        self.set_mode("single")
        result = self.sync("cursor", "--only=ghost,warp-gate")
        self.assertIn("--only matched nothing: ghost", result.stdout)
        self.assertEqual(self.servers("cursor"), {"warp-gate": GATE})
        result = self.sync("cursor", "--only=ghost")
        self.assertIn("No matching servers found in swe.", result.stdout)

    def test_a_harness_source_copies_the_entry_as_any_server(self):
        # Only a hub sync settles the entry; between two harnesses it is a
        # server like the rest, and the off list still holds.
        self.set_mode("single")
        self.sync("claude")
        self.switch_off("cursor", "warp-gate")
        result = self.run_mcp("sync", "claude", "cursor", "droid", "--no-interactive", "--no-adopt")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("warp-gate", self.servers("cursor"))
        self.assertEqual(self.servers("droid")["warp-gate"], GATE)


class DisconnectedHarnessTest(SingleModeCase):
    def test_a_harness_on_the_off_list_gets_no_entry_and_its_own_copies(self):
        self.set_mode("single")
        self.switch_off("cursor", "warp-gate")
        report = self.sync_json("cursor", "claude")
        self.assertEqual(report["cursor"]["gateway_entry"], "off")
        self.assertEqual(report["cursor"]["gateway_services"], [])
        got = self.servers("cursor")
        self.assertNotIn("warp-gate", got)
        self.assertEqual(got["api"], {"command": "node", "args": ["/srv/api.js"],
                                      "env": {"TOKEN": "tok"}})
        self.assertEqual(got["notes"]["command"], "node")
        self.assert_single("claude")
        result = self.sync("cursor")
        self.assertIn("no warp-gate entry: switched off for cursor", result.stdout)

    def test_switching_a_connected_harness_off_takes_the_entry_out(self):
        self.give("cursor")
        self.set_mode("single")
        self.sync("cursor")
        self.switch_off("cursor", "warp-gate")
        report = self.sync_json("cursor")
        self.assertEqual(report["cursor"]["gateway_entry"], "removed")
        self.assertEqual(sorted(report["cursor"]["added"]), ["api", "notes"])
        got = self.servers("cursor")
        self.assertNotIn("warp-gate", got)
        self.assertEqual(got["api"]["command"], "node")


class ConnectCommandTest(SingleModeCase):
    def connect(self, verb, *harnesses, ok=True):
        result = self.run_mcp("gateway", verb, *harnesses, "--json")
        if ok:
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            return json.loads(result.stdout)["data"]
        return result

    def off_list(self):
        return self.hub_data().get("swe", {}).get("disabled", {})

    def test_disconnect_then_connect_switch_the_entry_for_the_named_harnesses(self):
        self.give()
        self.set_mode("single")
        self.sync()
        data = self.connect("disconnect", "cursor", "codex")
        self.assertEqual(data["action"], "disconnect")
        self.assertEqual((data["enabled"], data["mode"]), (True, "single"))
        self.assertEqual(data["synced"], ["cursor", "codex"])
        self.assertEqual(data["failed"], [])
        self.assertEqual(data["harnesses"], [
            {"harness": "cursor", "connected": False, "supported": True,
             "why_not": None, "off": True},
            {"harness": "codex", "connected": False, "supported": True,
             "why_not": None, "off": True}])
        self.assertEqual([(t["name"], t["gateway_entry"], sorted(t["added"]))
                          for t in data["targets"]],
                         [("cursor", "removed", ["api", "notes"]),
                          ("codex", "removed", ["api", "notes"])])
        self.assertEqual(self.off_list(), {"cursor": ["warp-gate"], "codex": ["warp-gate"]})
        for harness in ("cursor", "codex"):
            got = self.servers(harness)
            self.assertNotIn("warp-gate", got)
            self.assertEqual(got["api"], {"command": "node", "args": ["/srv/api.js"],
                                          "env": {"TOKEN": "tok"}})
            self.assertEqual(got["notes"]["command"], "node")
            # Servers that were never behind the gateway are not touched.
            self.assertEqual(got["dv__playwright"]["command"], "node")
        for harness in ("claude", "copilot", "opencode", "droid"):
            self.assert_single(harness)
        # A later full sync keeps it that way.
        self.sync()
        self.assertNotIn("warp-gate", self.servers("cursor"))

        data = self.connect("connect", "cursor")
        self.assertEqual((data["action"], data["synced"]), ("connect", ["cursor"]))
        self.assertEqual(data["harnesses"], [{"harness": "cursor", "connected": True,
                                              "supported": True, "why_not": None, "off": False}])
        self.assertEqual((data["targets"][0]["gateway_entry"],
                          data["targets"][0]["gateway_removed"]), ("added", ["api", "notes"]))
        self.assert_single("cursor")
        self.assertEqual(self.off_list(), {"codex": ["warp-gate"]})
        self.assertNotIn("warp-gate", self.servers("codex"))

    def test_connect_leaves_every_other_server_of_the_harness_as_it_is(self):
        self.set_mode("single")
        self.sync("cursor")
        raw = self.raw("cursor")
        raw["dv__playwright"] = {"command": "node", "args": ["/srv/pw-mine.js"]}
        raw["mine"] = {"command": "node", "args": ["/srv/mine.js"]}
        self.write("cursor", raw)
        self.connect("disconnect", "cursor")
        self.connect("connect", "cursor")
        got = self.servers("cursor")
        self.assertEqual(got["dv__playwright"]["args"], ["/srv/pw-mine.js"])
        self.assertEqual(got["mine"]["args"], ["/srv/mine.js"])
        # connect syncs, but it is no full sync: nothing is adopted.
        self.assertNotIn("mine", self.hub_data()["mcpServers"])

    def test_disconnect_before_any_single_sync_swaps_the_per_server_urls_for_copies(self):
        self.sync("cursor")
        self.assert_per_server("cursor")
        raw = self.raw("cursor")
        raw["notes"] = {"command": "node", "args": ["/srv/notes-mine.js"]}
        self.write("cursor", raw)
        self.set_mode("single")
        data = self.connect("disconnect", "cursor")
        self.assertEqual(data["synced"], ["cursor"])
        self.assertEqual((data["targets"][0]["updated"], data["targets"][0]["skipped"],
                          data["targets"][0]["gateway_entry"]), (["api"], ["notes"], "off"))
        got = self.servers("cursor")
        # swe's own URL became the harness's copy; the one it changed stays.
        self.assertEqual(got["api"], {"command": "node", "args": ["/srv/api.js"],
                                      "env": {"TOKEN": "tok"}})
        self.assertEqual(got["notes"]["args"], ["/srv/notes-mine.js"])
        self.assertNotIn("warp-gate", got)

    def test_a_sync_under_a_hub_name_conflict_never_writes_a_key_with_no_value(self):
        # cursor connected first; then the hub gains its own server named
        # warp-gate, and a shared server's key has no value. The entry is
        # about to go, so the definitions are needed, key and all.
        self.give("cursor")
        self.set_mode("single")
        self.sync("cursor")
        self.edit_hub(lambda d: (
            d["mcpServers"].__setitem__("warp-gate", {"command": "node", "args": ["/g.js"]}),
            d["mcpServers"]["notes"].__setitem__("env", {"K": "${MCP_NOTES_KEY}"})))
        self.switch_off("cursor", "warp-gate")
        before = self.path_of("cursor").read_bytes()
        result = self.sync("cursor", ok=False)
        self.assertEqual(result.returncode, 1)
        self.assertIn("no value for MCP_NOTES_KEY", result.stdout)
        self.assertEqual(self.path_of("cursor").read_bytes(), before)

    def test_connect_and_disconnect_with_no_server_in_the_hub(self):
        self.set_mode("single")
        self.edit_hub(lambda d: d.__setitem__("mcpServers", {}))
        data = self.connect("connect", "cursor")
        self.assertEqual((data["synced"], data["failed"]), (["cursor"], []))
        self.assertEqual(self.servers("cursor"), {"warp-gate": GATE})
        data = self.connect("disconnect", "cursor")
        self.assertEqual((data["synced"], data["harnesses"][0]["connected"]), (["cursor"], False))
        self.assertEqual(self.servers("cursor"), {})

    def test_connect_keeps_a_definition_the_harness_changed_and_says_so(self):
        self.set_mode("single")
        mine = {"command": "node", "args": ["/srv/api-mine.js"], "env": {"TOKEN": "tok"}}
        self.write("cursor", {"api": mine})
        self.switch_off("cursor", "warp-gate")
        data = self.connect("connect", "cursor")
        self.assertEqual(data["synced"], ["cursor"])
        self.assertEqual((data["targets"][0]["skipped"], data["targets"][0]["gateway_removed"]),
                         (["api"], []))
        self.assertEqual(self.servers("cursor")["api"], mine)
        self.assertEqual(self.servers("cursor")["warp-gate"], GATE)
        # Connecting keeps what it reached (G39): notes, which it never
        # held, goes on its off list, so the disconnect hands it nothing.
        self.assertEqual(data["targets"][0]["gateway_kept_off"], ["notes"])
        data = self.connect("disconnect", "cursor")
        self.assertEqual(self.servers("cursor")["api"], mine)
        self.assertEqual(data["targets"][0]["added"], [])
        self.assertNotIn("notes", self.servers("cursor"))

    def test_connect_and_disconnect_refuse_while_the_hub_holds_the_name(self):
        self.set_mode("single")
        self.sync("cursor")
        self.edit_hub(lambda d: d["mcpServers"].__setitem__(
            "warp-gate", {"command": "node", "args": ["/srv/my-gate.js"]}))
        before = (self.hub.read_text(), self.path_of("cursor").read_bytes())
        for verb in ("connect", "disconnect"):
            result = self.connect(verb, "cursor", ok=False)
            self.assertEqual((result.returncode, result.stdout), (1, ""), verb)
            self.assertIn("The hub has its own server named warp-gate", result.stderr)
            self.assertIn("swe mcp rename warp-gate <new>", result.stderr)
        # Nothing moved: the entry, the servers behind it and the switch.
        self.assertEqual((self.hub.read_text(), self.path_of("cursor").read_bytes()), before)

    def test_in_per_server_mode_only_the_list_changes(self):
        self.sync()
        before = {h: self.path_of(h).read_bytes() for h in HARNESSES}
        data = self.connect("disconnect", "cursor")
        self.assertEqual((data["mode"], data["synced"], data["targets"]), ("per_server", [], []))
        self.assertEqual(data["harnesses"][0]["off"], True)
        self.assertEqual(self.off_list(), {"cursor": ["warp-gate"]})
        result = self.run_mcp("gateway", "connect", "cursor")
        self.assertEqual(result.returncode, 0)
        self.assertIn("cursor: will connect once the gateway is on in single mode", result.stdout)
        self.assertIn("the mode is per_server", result.stdout)
        self.assertEqual(self.off_list(), {})
        self.edit_hub(lambda d: d["gateway"].update(enabled=False, mode="single"))
        result = self.run_mcp("gateway", "disconnect", "cursor")
        self.assertIn("cursor: will stay out once the gateway is on in single mode",
                      result.stdout)
        self.assertIn("the gateway is off", result.stdout)
        for harness in HARNESSES:
            self.assertEqual(self.path_of(harness).read_bytes(), before[harness], harness)

    def test_text_output_says_what_the_sync_did(self):
        self.set_mode("single")
        self.sync("cursor")
        result = self.run_mcp("gateway", "disconnect", "cursor")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("warp-gate entry removed", result.stdout)
        self.assertIn("cursor disconnected", result.stdout)
        result = self.run_mcp("gateway", "connect", "cursor")
        self.assertIn("warp-gate entry added", result.stdout)
        self.assertIn("cursor connected", result.stdout)

    def test_refusals_change_nothing(self):
        self.set_mode("single")
        self.sync("cursor")
        before = (self.hub.read_text(), self.path_of("cursor").read_bytes())
        for args, said in ((("connect",), "swe mcp gateway connect <harness...> [--json]"),
                           (("disconnect", "cursor", "--force"),
                            "swe mcp gateway disconnect <harness...> [--json]"),
                           (("connect", "cursor", "ghost"), "Unknown harness: ghost"),
                           (("disconnect", "swe"), "swe is the hub, not a harness to disconnect"),
                           (("connect", "cursor", "claude-desktop"),
                            "claude-desktop cannot hold the warp-gate entry: Claude Desktop "
                            "takes local servers only")):
            result = self.run_mcp("gateway", *args)
            self.assertEqual(result.returncode, 1, args)
            self.assertIn(said, result.stdout, args)
            result = self.run_mcp("gateway", *args, "--json")
            self.assertEqual((result.returncode, result.stdout), (1, ""), args)
            self.assertIn(said, result.stderr, args)
        self.assertEqual((self.hub.read_text(), self.path_of("cursor").read_bytes()), before)

    def test_a_harness_whose_file_cannot_be_written_is_left_as_it_was(self):
        self.give("claude", "cursor")
        self.set_mode("single")
        self.sync("claude", "cursor")
        broken = '{"mcpServers": {"warp-gate": {"url": "http://127.0.0.1:9100/mcp"}'
        self.path_of("cursor").write_text(broken)
        result = self.connect("disconnect", "claude", "cursor", ok=False)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        data = json.loads(result.stdout)["data"]
        self.assertEqual(data["synced"], ["claude"])
        self.assertEqual([f["harness"] for f in data["failed"]], ["cursor"])
        self.assertIn("cursor: not synced, so left as it was", result.stderr)
        # Its switch is back where it was; the one that synced moved.
        self.assertEqual(self.off_list(), {"claude": ["warp-gate"]})
        self.assertEqual(self.path_of("cursor").read_text(), broken)
        self.assertNotIn("warp-gate", self.servers("claude"))

    def test_connecting_a_harness_that_holds_its_own_server_of_that_name_fails(self):
        self.set_mode("single")
        own = {"command": "node", "args": ["/srv/my-gate.js"]}
        self.write("cursor", {"warp-gate": own})
        self.switch_off("cursor", "warp-gate")
        result = self.connect("connect", "cursor", ok=False)
        self.assertEqual(result.returncode, 1)
        data = json.loads(result.stdout)["data"]
        self.assertEqual(data["synced"], [])
        self.assertIn("its own server named warp-gate", data["failed"][0]["error"])
        self.assertEqual(data["harnesses"][0]["connected"], False)
        self.assertEqual(self.servers("cursor")["warp-gate"], own)

    def test_disconnect_leaves_out_a_copy_whose_key_has_no_value_and_names_it(self):
        self.give("cursor")
        self.edit_hub(lambda d: d["mcpServers"]["notes"].__setitem__(
            "env", {"K": "${MCP_NOTES_KEY}"}))
        self.set_mode("single")
        self.sync("cursor")
        hub_connected = self.hub.read_bytes()
        cursor_connected = self.path_of("cursor").read_bytes()
        data = self.connect("disconnect", "cursor")
        self.assertEqual(data["synced"], ["cursor"])
        self.assertEqual(data["targets"][0]["missing"], {"notes": ["MCP_NOTES_KEY"]})
        got = self.servers("cursor")
        self.assertEqual(got["api"]["command"], "node")
        self.assertNotIn("notes", got)
        self.assertNotIn("warp-gate", got)
        # Without --json too: a server the harness can no longer reach is
        # named. A connect now would keep notes off (the disconnect left
        # cursor without it), so go back to the connected state instead.
        self.hub.write_bytes(hub_connected)
        self.path_of("cursor").write_bytes(cursor_connected)
        result = self.run_mcp("gateway", "disconnect", "cursor")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("cursor: notes left out, no value for MCP_NOTES_KEY", result.stdout)

    def test_an_alias_names_the_harness(self):
        (self.home / ".swe" / "config" / "tools.json").write_text(json.dumps(
            {"claude": {"aliases": ["cc"]}, "cursor": {"aliases": ["cu"]}}) + "\n")
        self.set_mode("single")
        data = self.connect("disconnect", "cu", "cursor")
        self.assertEqual([row["harness"] for row in data["harnesses"]], ["cursor"])
        self.assertEqual(self.off_list(), {"cursor": ["warp-gate"]})


class ContractFixturesTest(SingleModeCase):
    """The two documents the Mac app's contract tests decode, byte for byte.
    Write them again with
    ``SWE_REFRESH_FIXTURES=1 python3 -m unittest tests.test_mcp_gateway_single.ContractFixturesTest``.
    """

    def check(self, name, result):
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        target = MAC_FIXTURES / name
        if os.environ.get("SWE_REFRESH_FIXTURES"):
            target.write_text(result.stdout)
        self.assertEqual(result.stdout, target.read_text(), f"{name} is not what swe prints")

    def test_sync_preview_in_single_mode(self):
        (self.home / ".swe" / "config" / "tools.json").write_text(json.dumps(
            {"claude": {}, "cursor": {}}) + "\n")
        self.sync("claude", "cursor", "claude-desktop")
        self.set_mode("single")
        self.switch_off("cursor", "warp-gate")
        self.check("swe-mcp-sync-single.json", self.run_mcp(
            "sync", "swe", "--all", "--force", "--dry-run", "--no-interactive", "--json"))

    def test_connect(self):
        self.give("cursor")
        self.set_mode("single")
        self.sync("cursor")
        self.run_mcp("gateway", "disconnect", "cursor")
        self.check("swe-mcp-gateway-connect.json",
                   self.run_mcp("gateway", "connect", "cursor", "--json"))


class GatePlanTest(unittest.TestCase):
    """``_gate_plan`` on its own: every answer it can give."""

    def plan(self, held, *, enabled=True, mode="single", off=False, selected=True,
             target="cursor", filters=None, named=False):
        from swe.mcp import cli

        servers = {} if held is None else {"warp-gate": held}
        plan = cli._gate_plan(target, servers,
                              {"enabled": enabled, "port": PORT, "mode": mode,
                               "filters": filters},
                              {target: ["warp-gate"]} if off else {}, selected)
        # Whether the entry in place names the harness (G39), and whether
        # the one it held did: checked here, then left out of each answer.
        self.assertEqual(plan.pop("named"), named)
        plan.pop("held_named")
        return plan

    def test_connected(self):
        self.assertEqual(self.plan(None), {"action": "added", "in_place": True, "wanted": True,
                                           "entry": GATE})
        self.assertEqual(self.plan(dict(GATE))["action"], "kept")
        moved = self.plan({"url": "http://127.0.0.1:7000/mcp", "timeout": 5})
        self.assertEqual((moved["action"], moved["entry"]), ("updated", {**GATE, "timeout": 5}))
        self.assertEqual(self.plan({"command": "node"}),
                         {"action": "conflict", "in_place": False, "wanted": True, "entry": None})

    def test_not_wanted(self):
        for kwargs in ({"mode": "per_server"}, {"enabled": False}, {"off": True},
                       {"target": "claude-desktop"}):
            plan = self.plan(dict(GATE), **kwargs)
            self.assertEqual((plan["action"], plan["in_place"], plan["wanted"]),
                             ("removed", False, False), kwargs)
        self.assertEqual(self.plan(None, off=True)["action"], "off")
        self.assertEqual(self.plan(None, target="claude-desktop")["action"], "unsupported")
        for kwargs in ({"mode": "per_server"}, {"enabled": False},
                       {"mode": "per_server", "off": True}):
            self.assertIsNone(self.plan(None, **kwargs)["action"], kwargs)
        # Its own server under the name stays, whatever the mode.
        self.assertIsNone(self.plan({"command": "node"}, mode="per_server")["action"])

    def test_not_selected_says_only_what_the_file_holds(self):
        self.assertEqual(self.plan(None, selected=False),
                         {"action": None, "in_place": False, "wanted": True, "entry": None})
        self.assertEqual(self.plan(dict(GATE), selected=False, mode="per_server"),
                         {"action": None, "in_place": True, "wanted": False, "entry": None})
        self.assertFalse(self.plan({"command": "node"}, selected=False)["in_place"])

    def test_the_entry_the_plan_writes_is_the_one_the_helpers_know(self):
        self.assertTrue(gateway.is_single_entry(self.plan(None)["entry"]))

    def test_the_entry_names_the_harness_for_a_gateway_that_filters(self):
        named = {"url": f"{GATE['url']}?for=cursor"}
        self.assertEqual(self.plan(None, filters=True, named=True)["entry"], named)
        self.assertEqual(self.plan(dict(GATE), filters=True, named=True)["action"], "updated")
        self.assertEqual(self.plan(dict(named), filters=True, named=True)["action"], "kept")
        # One that does not filters gets the plain entry back.
        self.assertEqual(self.plan(dict(named), filters=False)["entry"], GATE)
        # One that does not answer: the form the harness holds stays.
        self.assertEqual(self.plan(dict(named), named=True)["action"], "kept")
        self.assertEqual(self.plan(dict(GATE))["action"], "kept")
        # Not selected: what the file holds, named or not.
        self.assertTrue(self.plan(dict(named), selected=False, mode="per_server",
                                  named=True)["in_place"])


def _share_marks(cli, hub_before: dict, hub_after: dict, names, held: dict) -> dict:
    """What ``swe mcp gateway share`` puts on the off lists (G39) going from
    ``hub_before`` to ``hub_after``, added to ``hub_after``'s ``swe``
    block as the command writes it. Returns the marks."""
    marks = cli.share_kept_off(names, hub_before["mcpServers"],
                               gateway.settings_of(hub_after), held,
                               ((hub_before.get("swe") or {}).get("disabled") or {}))
    off = hub_after.setdefault("swe", {}).setdefault("disabled", {})
    for harness, kept in marks.items():
        off.setdefault(harness, []).extend(n for n in kept if n not in off[harness])
    return marks


def _without_share_marks(result: tuple, marks: dict) -> tuple:
    """A preview's (code, report, printed lines) with what a previewed
    share keeps off taken out: once the share has written those marks, a
    dry run finds them on the list already and has nothing to keep off."""
    import copy
    import re

    if not marks:
        return result
    code, report, out = result[0], copy.deepcopy(result[1]), result[2]
    for row in report.get("targets", []):
        row["gateway_kept_off"] = [n for n in row.get("gateway_kept_off", [])
                                   if n not in marks.get(row["name"], [])]
    phrase = r"would turn off [^,]+ to keep what it reaches \(\d+ of \d+[^)]*\)"
    out = re.sub(", " + phrase, "", out)
    out = re.sub(phrase + ", ", "", out)
    return (code, report, out, *result[3:])


def _one_harness(case: unittest.TestCase) -> None:
    """A hub and one harness (Cursor) under a temp home, with the sync
    code pointed at them, so a run stays in process."""
    from swe.mcp import cli

    case.cli = cli
    case.tmp = tempfile.TemporaryDirectory()
    case.addCleanup(case.tmp.cleanup)
    case.home = pathlib.Path(case.tmp.name)
    case.hub = case.home / ".swe" / "mcp.json"
    case.hub.parent.mkdir(parents=True)
    case.cursor = case.home / ".cursor" / "mcp.json"
    case.cursor.parent.mkdir()
    config_map = {"cursor": {"path": case.cursor, "key": "mcpServers", "label": "Cursor"}}
    for p in (patch.dict(os.environ, {"HOME": str(case.home), "PATH": SYSTEM_PATH}),
              patch.object(cli, "MCP_SOURCE_FILE", case.hub),
              patch.object(cli, "MCP_CONFIG_MAP", config_map),
              patch.object(cli, "_EXTRA_ALIASES", {}),
              patch.object(cli, "load_registry", return_value={"cursor": {}}),
              # What warp-gate says on /health: by default nothing answers,
              # what G27's rules were written for. A test sets ``health``.
              patch.object(gateway, "health_features", create=True,
                           side_effect=lambda port, *a, **k: getattr(case, "health", None))):
        p.start()
        case.addCleanup(p.stop)


class SyncInvariantsTest(unittest.TestCase):
    """Every combination of what one harness holds, what the gateway
    settings say, what the run selects and whether it is forced, against
    the rules a hub sync must keep whatever the combination:

    1. No loss. A shared server the harness could reach before the run
       (an entry of its own, or the gateway's entry) can be reached after.
    2. No second road by swe's hand. While the gateway is on, its entry
       and an entry for the same server sit side by side afterwards only
       when that entry is a definition the harness changed and the run was
       not told to overwrite it, or when they sat side by side before and
       the run was narrowed.
    3. Nothing of the harness's own goes without ``--force``: a definition
       it changed, or its own server under the gateway's name.
    4. The hub's servers are never changed.
    5. A run that is not narrowed settles the entry: it is there
       afterwards exactly when the settings ask for it and the name is
       free.
    6. No ``${NAME}`` with no value is ever written into a harness. A run
       that would have to hand out such a definition stops and writes
       nothing; the matrix runs once with the shared server's key stored
       and once without.
    7. In ``per_server`` mode a shared server goes out as its
       ``/mcp/<name>`` URL: whatever the run writes for it is that URL,
       and a run that selects it leaves that URL in the harness unless
       the harness holds a definition of its own and the run was not
       forced, or keeps the warp-gate entry that reaches it.
    8. Nothing the run writes reads as an edit to pull back into the hub
       (``matches_hub``, what ``discover`` asks).

    The shared server is a stdio server in half the runs and a hosted
    service reached at a URL (warp-gate's ``add`` of a hosted entry) in
    the other half: the gateway serves both, so the rules are the same.

    In process, one harness, so the 6,912 runs take a few seconds.
    """

    OWN = {"command": "node", "args": ["/srv/api.js"]}
    CHANGED = {"command": "node", "args": ["/srv/api-mine.js"]}
    # The hosted kind: the vendor's URL, and the harness's own edit of it.
    OWN_URL = {"url": "https://mcp.vendor.example/mcp"}
    CHANGED_URL = {"url": "https://mcp.vendor.example/mcp-mine"}
    FOREIGN = {"command": "node", "args": ["/srv/my-gate.js"]}
    HUB_GATE = {"command": "node", "args": ["/srv/hub-gate.js"]}
    API_URL = {"url": f"http://127.0.0.1:{PORT}/mcp/api"}

    def setUp(self):
        _one_harness(self)

    def defs(self, kind):
        """``(own, changed)`` definitions of the shared server's kind."""
        return ((self.OWN, self.CHANGED) if kind == "stdio"
                else (self.OWN_URL, self.CHANGED_URL))

    def run_case(self, gate, api, mode, off, hub_conflict, selection, force, keyed=True,
                 kind="stdio"):
        import io
        from contextlib import redirect_stderr, redirect_stdout

        own, changed = self.defs(kind)
        # Without its key the hub's definition cannot be handed to a
        # harness: the copy a harness holds is then its own business.
        hub_api = (dict(own) if keyed else
                   {**own, "env": {"K": "${MCP_API_KEY}"}} if kind == "stdio" else
                   {**own, "headers": {"Authorization": "Bearer ${MCP_API_KEY}"}})
        servers = {"api": {**hub_api, "shared": True},
                   "other": {"command": "node", "args": ["/srv/other.js"]}}
        if hub_conflict:
            servers["warp-gate"] = dict(self.HUB_GATE)
        hub = {"gateway": {"enabled": mode != "off", "port": PORT,
                           "mode": "single" if mode == "off" else mode},
               "mcpServers": servers}
        if off:
            hub["swe"] = {"disabled": {"cursor": ["warp-gate"]}}
        self.hub.write_text(json.dumps(hub))
        held = {}
        if gate != "none":
            held["warp-gate"] = dict(GATE if gate == "ours" else self.FOREIGN)
        if api != "none":
            held["api"] = dict({"url": self.API_URL, "same": own,
                                "changed": changed}[api])
        self.cursor.write_text(json.dumps({"mcpServers": held}))
        args = ["swe", "cursor", "--no-interactive", "--no-adopt", *selection]
        if force:
            args.append("--force")
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            code = self.cli._sync(args, None)
        after = json.loads(self.cursor.read_text())["mcpServers"]
        return code, held, after, json.loads(self.hub.read_text())["mcpServers"], servers

    def test_every_combination_keeps_the_rules(self):
        import itertools

        selections = {"all": (), "only api": ("--only=api",), "only other": ("--only=other",),
                      "only the entry": ("--only=warp-gate",),
                      "except the entry": ("--except=warp-gate",),
                      "except api": ("--except=api",)}
        broken = []
        runs = 0
        for kind, keyed, gate, api, mode, off, hub_conflict, picked, force in itertools.product(
                ("stdio", "url"), (True, False), ("none", "ours", "foreign"),
                ("none", "url", "same", "changed"), ("off", "per_server", "single"),
                (False, True), (False, True), selections, (False, True)):
            runs += 1
            case = (f"kind={kind} key={'stored' if keyed else 'missing'} entry={gate} "
                    f"api={api} gateway={mode} off={off} hub_conflict={hub_conflict} "
                    f"run={picked} force={force}")
            _, changed_def = self.defs(kind)
            code, before, after, hub_after, hub_before = self.run_case(
                gate, api, mode, off, hub_conflict, selections[picked], force, keyed, kind)
            # 6. no ${NAME} without a value reaches a harness
            if "${" in json.dumps(after):
                broken.append(f"unresolved key written: {case} -> {after.get('api')}")
            if code != 0:
                # A refusal, which only a missing key may cause, and
                # which writes nothing.
                if keyed or after != before:
                    broken.append(f"exit {code}: {case} -> {after}")
                continue
            entry_before = gateway.is_single_entry(before.get("warp-gate"))
            entry_after = gateway.is_single_entry(after.get("warp-gate"))
            # 1. no loss
            if (entry_before or "api" in before) and not (entry_after or "api" in after):
                broken.append(f"api lost: {case} -> {sorted(after)}")
            # 2. no second road by swe's hand
            if mode != "off" and entry_after and "api" in after:
                untouched = entry_before and after.get("api") == before.get("api")
                # With no key, even a copy equal to the hub's is not one
                # swe could have written.
                own_edit = api == "changed" or (api == "same" and not keyed)
                kept_edit = own_edit and after["api"] == before["api"] and not (
                    force and picked in ("all", "only api", "except the entry"))
                asked_about_both = picked == "all"
                if not (kept_edit or (untouched and not asked_about_both)):
                    broken.append(f"two roads: {case} -> {after}")
            # 3. the harness's own, without --force
            if not force:
                if api == "changed" and after.get("api") != changed_def:
                    broken.append(f"changed definition touched: {case} -> {after.get('api')}")
                if gate == "foreign" and after.get("warp-gate") != self.FOREIGN:
                    broken.append(f"own warp-gate touched: {case} -> {after.get('warp-gate')}")
            # 4. the hub
            if hub_after != hub_before:
                broken.append(f"hub changed: {case}")
            # 5. a full run settles the entry
            if picked == "all":
                wanted = (mode == "single" and not off and not hub_conflict
                          and gate != "foreign")
                if entry_after != wanted:
                    broken.append(f"entry {'left' if entry_after else 'missing'}: {case}")
            wrote = "api" in after and after["api"] != before.get("api")
            # 7. per_server: the shared server's road is its /mcp/<name> URL
            if mode == "per_server":
                if wrote and after["api"] != self.API_URL:
                    broken.append(f"not its gateway URL: {case} -> {after['api']}")
                # A narrowed run that keeps the warp-gate entry leaves the
                # server reached through it (rule 2).
                if picked in ("all", "only api", "except the entry") and not entry_after:
                    kept = api in ("same", "changed") and not force
                    if after.get("api") != (before["api"] if kept else self.API_URL):
                        broken.append(f"not settled to its gateway URL: {case} -> "
                                      f"{after.get('api')}")
            # 8. nothing written reads as an edit to pull into the hub
            if wrote and not gateway.matches_hub(
                    "api", hub_before["api"], after["api"],
                    gateway.settings_of(json.loads(self.hub.read_text()))):
                broken.append(f"reads as an edit: {case} -> {after['api']}")
        self.assertEqual(runs, 6912)
        self.assertEqual(broken, [], f"{len(broken)} of {runs} combinations broke a rule")


def _named_by(canonical) -> str | None:
    """The harness a ``warp-gate`` entry names (``/mcp?for=<harness>``),
    read here from the URL itself, never through swe's helpers."""
    from urllib.parse import parse_qs, urlsplit

    url = canonical.get("url") if isinstance(canonical, dict) else None
    if not isinstance(url, str):
        return None
    values = parse_qs(urlsplit(url).query).get("for")
    return values[0] if values and len(values) == 1 else None


def _single_held(canonical) -> bool:
    """A ``warp-gate`` entry at the gateway's one endpoint, named or not."""
    from urllib.parse import urlsplit

    url = canonical.get("url") if isinstance(canonical, dict) else None
    if not isinstance(url, str) or canonical.get("command"):
        return False
    parts = urlsplit(url)
    return parts.hostname == "127.0.0.1" and parts.path in ("/mcp", "/mcp/")


class HarnessReachInvariantsTest(unittest.TestCase):
    """G39: what a harness reaches through the one ``warp-gate`` entry once
    warp-gate filters by harness (its G22, ``/mcp?for=<harness>``).

    Every combination of what a URL-capable harness (Cursor) holds, its
    off list, the gateway settings, whether warp-gate says it filters
    (``features`` on ``/health``: lists ``harness``, has none, or does not
    answer), a hub server under the gateway's name, the selection
    (``--only``, ``--except``, ``--gateway-only``) and ``--force``. A
    command-only harness (Claude Desktop) is synced in the same run. Two
    shared servers: ``api``, started with a command, and ``svc``, a hosted
    service reached at a URL whose reads are ``ask``.

    What a harness reaches is worked out here from its file and the off
    list alone: an entry of its own for a server; or the ``warp-gate``
    entry, which reaches every shared server when it names no harness and,
    when it names this one, every shared server not on its off list.
    Entries are counted while present (a gateway URL whose gateway is off
    still counts), as G27's matrix counts them. The rules:

    1. No loss: whatever the harness reached before and is not turned off
       for after, it reaches after.
    2. Turned off means not reached: once the entry names the harness, a
       shared server is reached if and only if it is not on its off list,
       and swe never writes a road to one that is.
    3. A mode change keeps reach: a run that puts an entry in place where
       there was none, or takes a named entry out, leaves the harness
       reaching exactly what it reached before once the entry names it,
       whatever warp-gate said at the run. So for an entry that goes in,
       reach is checked again after a later full sync against a gateway
       that filters.
    4. The off list grows only by what the report names
       (``gateway_kept_off``): in the run that puts an entry in place,
       named or not, whatever the run's flags (a full or forced sync,
       ``--only``, ``--except``, ``--gateway-only``), each shared server
       the harness held no entry for and that was not off. What goes on it
       never depends on what warp-gate said; only the entry's ``?for=``
       does. Nothing else is added or taken away (no sync takes a name off
       an off list), and the dry run names the same servers. After a
       ``--gateway-only`` run, the full forced sync its dry run's
       ``catch_up`` describes changes no shared server's reach.
    5. The entry names the harness exactly when warp-gate says it filters
       (or, when warp-gate does not answer, when the entry the harness
       held named it): a run that settles the entry writes no
       ``?for=`` to a gateway that has not said so.
    6. No second road by swe's hand, nothing of the harness's own goes
       without ``--force``, the hub's servers do not change, and a run
       that is not narrowed leaves the entry exactly where the settings
       ask for it (G27's rules 2 to 5, read with the off list).
    7. Allow rules follow reach: the entry's discovery tools are allowed
       only while it reaches ``api`` (the one service with an ``allow``),
       and ``call_read_tool`` only while it reaches ``api`` and not
       ``svc``, whose reads are ``ask``, and warp-gate is known to
       withhold ``svc``: it said it filters by harness at the run (and
       confirmed its reload, which the stub always does).
    8. The command-only harness never holds the entry or a URL, keeps its
       own copy and its off list.
    """

    OWN = {"command": "node", "args": ["/srv/api.js"]}
    CHANGED = {"command": "node", "args": ["/srv/api-mine.js"]}
    SVC = {"url": "https://svc.example.com/mcp"}
    FOREIGN = {"command": "node", "args": ["/srv/my-gate.js"]}
    HUB_GATE = {"command": "node", "args": ["/srv/hub-gate.js"]}
    API_URL = {"url": f"http://127.0.0.1:{PORT}/mcp/api"}
    PLAIN = {"url": f"http://127.0.0.1:{PORT}/mcp"}
    NAMED = {"url": f"http://127.0.0.1:{PORT}/mcp?for=cursor"}
    SHARED = ("api", "svc")
    # What /health says at the run: lists harness, answers without it,
    # answers with no features key (an empty list once read), or nothing.
    FEATURES = {"harness": ["harness", "per_session"], "without": ["per_session"],
                "none": [], "down": None}
    DISCOVERY = "Mcp(warp-gate:list_services)"
    READ = "Mcp(warp-gate:call_read_tool)"

    def setUp(self):
        from swe.mcp import cli, permissions

        self.cli = cli
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = pathlib.Path(tmp.name)
        self.hub = self.home / ".swe" / "mcp.json"
        self.hub.parent.mkdir(parents=True)
        self.cursor = self.home / ".cursor" / "mcp.json"
        self.cursor.parent.mkdir()
        self.rules = self.home / ".cursor" / "cli-config.json"
        self.ledger = self.home / ".swe" / "data" / "mcp-permissions.json"
        self.desktop = self.home / DESKTOP
        self.desktop.parent.mkdir(parents=True)
        config_map = {
            "cursor": {"path": self.cursor, "key": "mcpServers", "label": "Cursor"},
            "claude-desktop": {"path": self.desktop, "key": "mcpServers",
                               "label": "Claude Desktop", "local_only": True}}
        self.answer = None
        for p in (patch.dict(os.environ, {"HOME": str(self.home), "PATH": SYSTEM_PATH}),
                  patch.object(cli, "MCP_SOURCE_FILE", self.hub),
                  patch.object(cli, "MCP_CONFIG_MAP", config_map),
                  patch.object(cli, "_EXTRA_ALIASES", {}),
                  patch.object(cli, "load_registry",
                               return_value={"cursor": {}, "claude-desktop": {}}),
                  patch.object(permissions, "kinds_from_gate", return_value=None),
                  patch.object(gateway, "health_features", create=True,
                               side_effect=lambda port, *a, **k: self.answer),
                  patch.object(gateway, "wait_for_reload", create=True)):
            p.start()
            self.addCleanup(p.stop)

    # -- the oracle --------------------------------------------------------

    def reach(self, held: dict, off: list) -> set:
        """The shared servers ``held`` (Cursor's servers, canonical)
        reaches, with ``off`` its off list."""
        out = {n for n in self.SHARED if isinstance(held.get(n), dict)}
        gate = held.get("warp-gate")
        if _single_held(gate):
            named = _named_by(gate)
            out |= {n for n in self.SHARED if named != "cursor" or n not in off}
        return out

    def given(self, held: dict, off: list) -> set:
        """What the harness is given: its own entries, and through any
        warp-gate entry each shared server not on its off list. The same as
        ``reach`` once the entry names the harness; a plain entry reaches
        more than it is given until then."""
        out = {n for n in self.SHARED if isinstance(held.get(n), dict)}
        if _single_held(held.get("warp-gate")):
            out |= {n for n in self.SHARED if n not in off}
        return out

    # -- one run -----------------------------------------------------------

    def write_state(self, case: dict) -> tuple[dict, dict]:
        servers = {"api": {**self.OWN, "shared": True}, "svc": {**self.SVC, "shared": True},
                   "other": {"command": "node", "args": ["/srv/other.js"]}}
        if case["conflict"]:
            servers["warp-gate"] = dict(self.HUB_GATE)
        mode = case["mode"]
        hub = {"gateway": {"enabled": mode != "off", "port": PORT,
                           "mode": "single" if mode == "off" else mode,
                           "services": {"svc": {"reads": "ask"}}},
               "mcpServers": servers}
        if case["off"]:
            hub["swe"] = {"disabled": {"cursor": list(case["off"])}}
        held = {}
        if case["entry"] != "none":
            held["warp-gate"] = dict({"plain": self.PLAIN, "named": self.NAMED,
                                      "foreign": self.FOREIGN}[case["entry"]])
        if case["api"] != "none":
            held["api"] = dict({"url": self.API_URL, "same": self.OWN,
                                "changed": self.CHANGED}[case["api"]])
        self.hub.write_text(json.dumps(hub))
        self.cursor.write_text(json.dumps({"mcpServers": held}))
        self.desktop.write_text(json.dumps({"mcpServers": {"api": dict(self.OWN)}}))
        for path in (self.rules, self.ledger):
            if path.exists():
                path.unlink()
        return hub, held

    def sync(self, case: dict, dry_run: bool = False):
        import io
        from contextlib import redirect_stderr, redirect_stdout

        args = ["swe", "cursor", "claude-desktop", "--no-interactive", "--no-adopt",
                *case["selection"], *(["--force"] if case["force"] else []),
                *(["--dry-run"] if dry_run else [])]
        report = {"source": None, "dry_run": dry_run, "selected": [], "targets": []}
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            code = self.cli._sync(args, report)
            if not code and dry_run and "--gateway-only" in args:
                # What the full forced sync would change on top (the
                # mode dialog's "Also out of sync" box).
                self.catch_up = self.cli._catch_up(args, report)
        rows = {row["name"]: row for row in report["targets"]}
        return code, rows

    def cases(self):
        import itertools

        selections = {"all": (), "only api": ("--only=api",),
                      "only the entry": ("--only=warp-gate",),
                      "except the entry": ("--except=warp-gate",),
                      "gateway-only": ("--gateway-only",)}
        for (features, mode, entry, api, svc_off, gate_off, conflict, picked,
             force) in itertools.product(
                self.FEATURES, ("off", "per_server", "single"),
                ("none", "plain", "named", "foreign"),
                ("none", "off", "url", "same", "changed"), (False, True), (False, True),
                (False, True), selections, (False, True)):
            if picked == "gateway-only" and force:
                continue  # --gateway-only takes no --force
            off = [n for n, on in (("warp-gate", gate_off), ("api", api == "off"),
                                   ("svc", svc_off)) if on]
            yield {"features": features, "mode": mode, "entry": entry,
                   "api": "none" if api == "off" else api, "off": off,
                   "conflict": conflict, "picked": picked,
                   "selection": selections[picked], "force": force}

    def test_every_combination_keeps_the_rules(self):
        handler = get_format_handler("standard")
        broken = []
        runs = 0
        for case in self.cases():
            runs += 1
            label = " ".join(f"{k}={v}" for k, v in case.items() if k != "selection")
            self.answer = self.FEATURES[case["features"]]
            hub_before, held = self.write_state(case)
            preview = None
            self.catch_up = None
            if case["picked"] in ("all", "gateway-only") and not case["force"]:
                _, preview = self.sync(case, dry_run=True)
                if json.loads(self.cursor.read_text())["mcpServers"] != held:
                    broken.append(f"the dry run wrote: {label}")
            code, rows = self.sync(case)
            after_raw = json.loads(self.cursor.read_text())["mcpServers"]
            after = {n: handler.parse(e) for n, e in after_raw.items()}
            before = {n: handler.parse(e) for n, e in held.items()}
            hub_after = json.loads(self.hub.read_text())
            off_before = set(case["off"])
            off_after = set(((hub_after.get("swe") or {}).get("disabled") or {})
                            .get("cursor", []))
            if code != 0:
                # Only --gateway-only under a hub server of the name refuses.
                if not (case["picked"] == "gateway-only" and case["conflict"]):
                    broken.append(f"exit {code}: {label}")
                elif after_raw != held or off_after != off_before:
                    broken.append(f"a refusal wrote: {label}")
                continue
            row = rows["cursor"]
            gate_before, gate_after = before.get("warp-gate"), after.get("warp-gate")
            single_before, single_after = _single_held(gate_before), _single_held(gate_after)
            named_before = single_before and _named_by(gate_before) == "cursor"
            named_after = single_after and _named_by(gate_after) == "cursor"
            reach_before = self.reach(before, sorted(off_before))
            reach_after = self.reach(after, sorted(off_after))
            gate_reach = ({n for n in self.SHARED if not named_after or n not in off_after}
                          if single_after and case["mode"] != "off" else set())
            # 1. no loss
            lost = (reach_before - off_after) - reach_after
            if lost:
                broken.append(f"lost {sorted(lost)}: {label} -> {sorted(after)}")
            # 2. turned off means not reached, once the entry names the harness
            if named_after:
                for name in off_after & set(self.SHARED):
                    if name in after and after.get(name) != before.get(name):
                        broken.append(f"wrote a road to {name}, which is off: {label}")
            # 3. a mode change keeps reach, whatever the run's flags
            added = single_after and not single_before
            removed = named_before and not single_after
            if ((named_after and added) or removed) and reach_after != reach_before:
                broken.append(f"reach {sorted(reach_before)} -> {sorted(reach_after)} as "
                              f"the entry {'went in' if added else 'went'}: {label}")
            # 4. the off list grows only by what the report names
            kept = row.get("gateway_kept_off")
            if kept is None:
                broken.append(f"no gateway_kept_off in the report: {label}")
                kept = []
            want_kept = sorted(n for n in self.SHARED
                               if added and n not in before and n not in off_before)
            if kept != want_kept or off_after != off_before | set(kept):
                broken.append(f"kept off {kept}, off list {sorted(off_before)} -> "
                              f"{sorted(off_after)}, want {want_kept}: {label}")
            if preview is not None and preview["cursor"].get("gateway_kept_off") != kept:
                broken.append(f"the dry run said {preview['cursor'].get('gateway_kept_off')}, "
                              f"the run kept {kept} off: {label}")
            # 5. the entry names the harness only for a gateway that says so
            if single_after and gate_after != gate_before:
                wants_name = (case["features"] == "harness"
                              or (case["features"] == "down" and named_before))
                if named_after != wants_name:
                    broken.append(f"entry {gate_after['url']}: {label}")
            # 6. G27's rules, read with the off list
            if gate_reach and "api" in after and "api" in gate_reach:
                untouched = single_before and after.get("api") == before.get("api")
                kept_edit = (case["api"] == "changed" and after["api"] == before["api"]
                             and not (case["force"] and case["picked"] in (
                                 "all", "only api", "except the entry")))
                if not (kept_edit or (untouched
                                      and case["picked"] not in ("all", "gateway-only"))):
                    broken.append(f"two roads to api: {label} -> {after}")
            if "svc" in after and "svc" in gate_reach:
                broken.append(f"two roads to svc: {label} -> {after}")
            if not case["force"]:
                if case["api"] == "changed" and after.get("api") != self.CHANGED:
                    broken.append(f"changed definition touched: {label}")
                if case["entry"] == "foreign" and after.get("warp-gate") != self.FOREIGN:
                    broken.append(f"own warp-gate touched: {label}")
            if hub_after["mcpServers"] != hub_before["mcpServers"]:
                broken.append(f"hub changed: {label}")
            if case["picked"] in ("all", "gateway-only"):
                wanted = (case["mode"] == "single" and "warp-gate" not in off_before
                          and not case["conflict"] and case["entry"] != "foreign")
                if single_after != wanted:
                    broken.append(f"entry {'left' if single_after else 'missing'}: {label}")
            # 7. allow rules follow reach
            rules = []
            if self.rules.exists():
                perms = json.loads(self.rules.read_text()).get("permissions") or {}
                rules = perms.get("allow") or []
            want_rules = set()
            if "api" in gate_reach:
                want_rules.add(self.DISCOVERY)
                if "svc" not in gate_reach and case["features"] == "harness":
                    want_rules.add(self.READ)
            got_rules = {r for r in rules if r in (self.DISCOVERY, self.READ)}
            if got_rules != want_rules:
                broken.append(f"rules {sorted(got_rules)}, reach {sorted(gate_reach)}: {label}")
            connected = (single_after and case["mode"] == "single" and not case["conflict"]
                         and "warp-gate" not in off_before)
            want_services = sorted(gate_reach) if connected else []
            if row["gateway_services"] != want_services:
                broken.append(f"gateway_services {row['gateway_services']}, want "
                              f"{want_services}: {label}")
            # The state this run left: the catch-up check below starts from
            # it, not from what the later sync of rule 3 leaves.
            left = {f: (f.read_text() if f.exists() else None)
                    for f in (self.cursor, self.hub, self.desktop, self.rules, self.ledger)}
            # 3, later: once warp-gate filters, an entry that went in at
            # this run reaches what the harness reached before it.
            if added:
                self.answer = self.FEATURES["harness"]
                later = dict(case, selection=(), force=False)
                self.sync(later)
                again = {n: handler.parse(e) for n, e in
                         json.loads(self.cursor.read_text())["mcpServers"].items()}
                off_again = set(((json.loads(self.hub.read_text()).get("swe") or {})
                                 .get("disabled") or {}).get("cursor", []))
                reach_again = self.reach(again, sorted(off_again))
                if off_again < off_after:
                    broken.append(f"a later sync took {sorted(off_after - off_again)} off the "
                                  f"off list: {label}")
                if reach_again != reach_before:
                    broken.append(f"reach {sorted(reach_before)} -> {sorted(reach_again)} "
                                  f"after a later sync with warp-gate filtering: {label}")
                self.answer = self.FEATURES[case["features"]]
            # 8. the command-only harness
            desk = json.loads(self.desktop.read_text())["mcpServers"]
            desk_off = ((hub_after.get("swe") or {}).get("disabled") or {}).get("claude-desktop")
            # Under a hub server of the gateway's name, that server is
            # synced to it like any other.
            if (_single_held(handler.parse(desk.get("warp-gate") or {}))
                    or any("url" in handler.parse(e) for e in desk.values())
                    or handler.parse(desk.get("api") or {}) != self.OWN or desk_off):
                broken.append(f"Claude Desktop: {desk}, off {desk_off}: {label}")
            # 4, the catch-up: the full forced sync after a --gateway-only
            # run changes reach by exactly the shared servers its preview's
            # catch_up row names for the harness.
            if self.catch_up is not None and not self.catch_up["error"]:
                for f, text in left.items():
                    if text is None:
                        f.unlink(missing_ok=True)
                    else:
                        f.write_text(text)
                named = {n for row in self.catch_up["targets"] if row["name"] == "cursor"
                         for n in row["added"] if n in self.SHARED}
                now = {n: handler.parse(e) for n, e in
                       json.loads(self.cursor.read_text())["mcpServers"].items()}
                off_now = set(((json.loads(self.hub.read_text()).get("swe") or {})
                               .get("disabled") or {}).get("cursor", []))
                reach_now = self.given(now, sorted(off_now))
                _, full_rows = self.sync(dict(case, selection=(), force=True))
                # And entry for entry, servers that are not shared included:
                # what the preview's catch_up row said the full run changes.
                said = next((row for row in self.catch_up["targets"]
                             if row["name"] == "cursor"),
                            {"added": [], "updated": [], "removed": []})
                did = full_rows.get("cursor") or {}
                done = {"added": sorted(did.get("added") or []),
                        "updated": sorted(did.get("updated") or []),
                        "removed": sorted({*(did.get("gateway_removed") or []),
                                           *(did.get("pruned") or [])})}
                if {k: sorted(said[k]) for k in done} != done:
                    broken.append(f"catch_up said {said}, the full sync did {done}: {label}")
                full = {n: handler.parse(e) for n, e in
                        json.loads(self.cursor.read_text())["mcpServers"].items()}
                off_full = set(((json.loads(self.hub.read_text()).get("swe") or {})
                                .get("disabled") or {}).get("cursor", []))
                reach_full = self.given(full, sorted(off_full))
                if reach_full - reach_now != named or reach_now - reach_full:
                    broken.append(f"catch_up named {sorted(named)}, the full sync went "
                                  f"{sorted(reach_now)} -> {sorted(reach_full)}: {label}")
        self.assertEqual(runs, 17280)
        from collections import Counter

        tally = Counter(line.split()[0] for line in broken)
        first = {}
        for line in broken:
            first.setdefault(line.split()[0], line)
        self.maxDiff = None
        self.assertEqual(list(first.values()), [],
                         f"{len(broken)} broke a rule in {runs} runs, by first word: "
                         f"{dict(tally)}")


class SyncAssumeTest(unittest.TestCase):
    """``--assume-*`` on a dry run: the preview of a gateway change that
    has not been made. One rule, over every combination of what the
    harness holds, what the hub stores, the change, the selection,
    ``--force`` and whether the shared server's key has a value:

        a dry run with the flags says exactly what a plain dry run says
        once the change is really in the hub, and writes nothing.

    "Says" is the exit status, the JSON report and every printed line.
    """

    OWN = SyncInvariantsTest.OWN
    CHANGED = SyncInvariantsTest.CHANGED
    FOREIGN = SyncInvariantsTest.FOREIGN
    HUB_GATE = SyncInvariantsTest.HUB_GATE
    API_URL = SyncInvariantsTest.API_URL

    # change -> (the flag, what it does to the hub document)
    CHANGES = {
        "gateway on": ("--assume-gateway=on",
                       lambda hub: hub["gateway"].update(enabled=True)),
        "gateway off": ("--assume-gateway=off",
                        lambda hub: hub["gateway"].update(enabled=False)),
        "mode single": ("--assume-mode=single",
                        lambda hub: hub["gateway"].update(mode="single")),
        "mode per_server": ("--assume-mode=per_server",
                            lambda hub: hub["gateway"].update(mode="per_server")),
        "share api": ("--assume-shared=api",
                      lambda hub: hub["mcpServers"]["api"].update(shared=True)),
        "unshare api": ("--assume-unshared=api",
                        lambda hub: hub["mcpServers"]["api"].pop("shared", None)),
    }

    def setUp(self):
        _one_harness(self)

    def write(self, hub: dict, held: dict) -> None:
        self.hub.write_text(json.dumps(hub))
        self.cursor.write_text(json.dumps({"mcpServers": held}))

    def dry_run(self, *flags):
        import io
        from contextlib import redirect_stderr, redirect_stdout

        report = {"source": None, "dry_run": True, "selected": [], "targets": []}
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(io.StringIO()):
            code = self.cli._sync(["swe", "cursor", "--no-interactive", "--dry-run", *flags],
                                  report)
        return code, report, out.getvalue()

    def test_a_preview_matches_the_dry_run_after_the_change(self):
        import copy
        import itertools

        selections = {"all": (), "only api": ("--only=api",),
                      "except the entry": ("--except=warp-gate",)}
        broken = []
        runs = 0
        kept_runs = 0
        for keyed, gate, api, enabled, mode, off, hub_conflict, change, picked, force in (
                itertools.product(
                    (True, False), ("none", "ours", "foreign"),
                    ("none", "url", "same", "changed"), (False, True),
                    ("per_server", "single"), (False, True), (False, True),
                    self.CHANGES, selections, (False, True))):
            runs += 1
            case = (f"key={'stored' if keyed else 'missing'} entry={gate} api={api} "
                    f"enabled={enabled} mode={mode} off={off} hub_conflict={hub_conflict} "
                    f"change={change} run={picked} force={force}")
            hub_api = dict(self.OWN) if keyed else {**self.OWN, "env": {"K": "${MCP_API_KEY}"}}
            if change != "share api":
                hub_api["shared"] = True
            servers = {"api": hub_api, "other": {"command": "node", "args": ["/srv/other.js"]}}
            if hub_conflict:
                servers["warp-gate"] = dict(self.HUB_GATE)
            hub = {"gateway": {"enabled": enabled, "port": PORT, "mode": mode},
                   "mcpServers": servers}
            if off:
                hub["swe"] = {"disabled": {"cursor": ["warp-gate"]}}
            held = {}
            if gate != "none":
                held["warp-gate"] = dict(GATE if gate == "ours" else self.FOREIGN)
            if api != "none":
                held["api"] = dict({"url": self.API_URL, "same": self.OWN,
                                    "changed": self.CHANGED}[api])
            flag, apply = self.CHANGES[change]
            flags = [*selections[picked], *(["--force"] if force else [])]

            # With a gateway that filters by harness (G39) too, where an
            # entry can go in: the preview names the same servers kept off.
            answers = [None]
            if keyed and not force and change in ("gateway on", "mode single",
                                                  "mode per_server"):
                answers.append(["harness"])
            for self.health in answers:
                self.write(hub, held)
                before = (self.hub.read_bytes(), self.cursor.read_bytes())
                previewed = self.dry_run(flag, *flags)
                if (self.hub.read_bytes(), self.cursor.read_bytes()) != before:
                    broken.append(f"the preview wrote a file: {case} health={self.health}")

                changed = copy.deepcopy(hub)
                apply(changed)
                # A share also turns the server off where the entry would
                # hand it to a harness never given it (G39); the preview
                # names those marks, the dry run after finds them in place.
                marks = (_share_marks(self.cli, hub, changed, ["api"], {"cursor": held})
                         if change == "share api" else {})
                previewed = _without_share_marks(previewed, marks)
                self.write(changed, held)
                real = self.dry_run(*flags)
                if previewed != real:
                    broken.append(f"preview differs: {case} health={self.health}\n  preview "
                                  f"{previewed[:2]}\n  real    {real[:2]}")
                kept_runs += self.health is not None and any(
                    row.get("gateway_entry") in ("added", "updated")
                    for row in real[1]["targets"])
            self.health = None
        self.assertEqual(runs, 13824)
        self.assertEqual(broken[:5], [], f"{len(broken)} of {runs} combinations differ")
        # The filtering half did put named entries in place. (A full sync
        # hands out what it was asked about, so these keep nothing off;
        # ScopedMatrixTest's --gateway-only runs do.)
        self.assertGreater(kept_runs, 0)

    def test_several_changes_in_one_preview(self):
        servers = {"api": dict(self.OWN), "other": {"command": "node", "args": ["/srv/other.js"]}}
        hub = {"gateway": {"enabled": False, "port": PORT, "mode": "per_server"},
               "mcpServers": servers}
        self.write(hub, {"api": dict(self.OWN)})
        code, report, _ = self.dry_run("--assume-gateway=on", "--assume-mode=single",
                                       "--assume-shared=api,other")
        self.assertEqual(code, 0)
        row = report["targets"][0]
        self.assertEqual(row["gateway_entry"], "added")
        self.assertEqual(row["gateway_services"], ["api", "other"])
        self.assertEqual(row["gateway_removed"], ["api"])
        # the stored hub still says off, per_server, nothing shared
        self.assertEqual(json.loads(self.hub.read_text()), hub)

    def refused(self, *args):
        import io
        from contextlib import redirect_stderr, redirect_stdout

        servers = {"api": {**self.OWN, "shared": True}}
        hub = {"gateway": {"enabled": True, "port": PORT, "mode": "per_server"},
               "mcpServers": servers}
        self.write(hub, {"api": dict(self.OWN)})
        before = (self.hub.read_bytes(), self.cursor.read_bytes())
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(io.StringIO()):
            code = self.cli._sync(list(args), None)
        self.assertEqual(code, 1, out.getvalue())
        self.assertEqual((self.hub.read_bytes(), self.cursor.read_bytes()), before)
        return out.getvalue()

    def test_refused_without_a_dry_run(self):
        said = self.refused("swe", "cursor", "--no-interactive", "--assume-mode=single")
        self.assertIn("--dry-run", said)
        self.assertIn("swe mcp gateway", said)

    def test_refused_from_another_source_than_the_hub(self):
        other = self.home / ".windsurf" / "mcp.json"
        other.parent.mkdir()
        other.write_text(json.dumps({"mcpServers": {}}))
        config_map = {**self.cli.MCP_CONFIG_MAP,
                      "windsurf": {"path": other, "key": "mcpServers", "label": "Windsurf"}}
        with patch.object(self.cli, "MCP_CONFIG_MAP", config_map), \
                patch.object(self.cli, "load_registry",
                             return_value={"cursor": {}, "windsurf": {}}):
            said = self.refused("cursor", "windsurf", "--no-interactive", "--dry-run",
                                "--assume-gateway=on")
            self.assertIn("previews a change to the hub", said)
            self.assertEqual(json.loads(other.read_text()), {"mcpServers": {}})
            # A source with no servers ends a sync early with exit 0; the
            # assumption it would have ignored is still refused, with no
            # report a caller could take for a preview.
            import io
            from contextlib import redirect_stderr, redirect_stdout

            self.cursor.write_text(json.dumps({"mcpServers": {}}))
            out = io.StringIO()
            with redirect_stdout(out), redirect_stderr(io.StringIO()):
                code = self.cli.cmd_sync(["cursor", "windsurf", "--dry-run",
                                          "--assume-gateway=on", "--json"])
            self.assertEqual(code, 1)
            self.assertEqual(out.getvalue(), "")

    def test_refused_for_a_value_or_a_name_it_does_not_know(self):
        base = ("swe", "cursor", "--no-interactive", "--dry-run")
        self.assertIn("on or off", self.refused(*base, "--assume-gateway=yes"))
        self.assertIn("per_server or single", self.refused(*base, "--assume-mode=one"))
        self.assertIn("Not in the hub: nope", self.refused(*base, "--assume-shared=nope"))
        self.assertIn("needs a server name", self.refused(*base, "--assume-unshared="))
        self.assertIn("Both shared and unshared: api",
                      self.refused(*base, "--assume-shared=api", "--assume-unshared=api"))
        self.assertIn("Unknown flag", self.refused(*base, "--assume-port=1"))

    def test_the_json_report_keeps_its_shape(self):
        import io
        from contextlib import redirect_stderr, redirect_stdout

        servers = {"api": {**self.OWN, "shared": True}}
        self.write({"gateway": {"enabled": False, "port": PORT, "mode": "single"},
                    "mcpServers": servers}, {})
        plain, assumed = io.StringIO(), io.StringIO()
        with redirect_stdout(plain), redirect_stderr(io.StringIO()):
            self.assertEqual(self.cli.cmd_sync(["swe", "cursor", "--dry-run", "--json"]), 0)
        with redirect_stdout(assumed), redirect_stderr(io.StringIO()):
            self.assertEqual(self.cli.cmd_sync(["swe", "cursor", "--dry-run", "--json",
                                                "--assume-gateway=on"]), 0)
        plain, assumed = json.loads(plain.getvalue()), json.loads(assumed.getvalue())
        self.assertEqual(sorted(plain["data"]), sorted(assumed["data"]))
        self.assertEqual(sorted(plain["data"]["targets"][0]),
                         sorted(assumed["data"]["targets"][0]))
        self.assertEqual(assumed["data"]["targets"][0]["gateway_entry"], "added")
        self.assertIsNone(plain["data"]["targets"][0]["gateway_entry"])

    def test_help_and_completion_name_the_flags(self):
        from swe.completion import get_completions

        offered = [name for name, _ in get_completions(["mcp", "sync", "swe", "--assume"])]
        self.assertEqual(offered, ["--assume-gateway=", "--assume-mode=",
                                   "--assume-shared=", "--assume-unshared="])
        for flag in offered:
            self.assertIn(flag.rstrip("="), self.cli.MCP_HELP["sync"])


class ForcedNoOpTest(unittest.TestCase):
    """``--force`` overwrites a definition the harness changed. Writing the
    definition it already holds changes nothing, so the report must not
    call it an update: a client's preview reads ``updated`` to say which
    entries a sync rewrites."""

    HUB = {"gateway": {"enabled": False, "port": PORT, "mode": "per_server"},
           "mcpServers": {"same": {"command": "node", "args": ["/srv/same.js"]},
                          "mine": {"command": "node", "args": ["/srv/hub.js"]},
                          "new": {"command": "node", "args": ["/srv/new.js"]}}}
    HELD = {"same": {"command": "node", "args": ["/srv/same.js"]},
            "mine": {"command": "node", "args": ["/srv/mine.js"]}}

    def setUp(self):
        _one_harness(self)
        self.hub.write_text(json.dumps(self.HUB))
        self.cursor.write_text(json.dumps({"mcpServers": self.HELD}))

    def sync(self, *flags):
        import io
        from contextlib import redirect_stderr, redirect_stdout

        report = {"source": None, "dry_run": "--dry-run" in flags, "selected": [], "targets": []}
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(io.StringIO()):
            code = self.cli._sync(["swe", "cursor", "--no-interactive", "--no-adopt", *flags], report)
        self.assertEqual(code, 0, out.getvalue())
        return report["targets"][0], out.getvalue()

    def test_a_forced_write_of_the_same_definition_is_not_an_update(self):
        for flags in (("--force", "--dry-run"), ("--force",)):
            row, said = self.sync(*flags)
            self.assertEqual((row["added"], row["updated"], row["skipped"]),
                             (["new"], ["mine"], []), flags)
            self.assertIn("1 would update" if "--dry-run" in flags else "1 updated", said)
        held = json.loads(self.cursor.read_text())["mcpServers"]
        self.assertEqual(held, self.HUB["mcpServers"])

    def test_a_forced_sync_with_nothing_to_change_says_so_and_writes_nothing(self):
        self.sync("--force")
        before = self.cursor.read_bytes()
        stamp = self.cursor.stat().st_mtime_ns
        for flags in (("--force", "--dry-run"), ("--force",)):
            row, said = self.sync(*flags)
            self.assertEqual((row["added"], row["updated"], row["skipped"]), ([], [], []), flags)
            self.assertIn("cursor: nothing changed", said)
        self.assertEqual(self.cursor.read_bytes(), before)
        self.assertEqual(self.cursor.stat().st_mtime_ns, stamp)

    def test_without_force_nothing_the_harness_holds_is_written(self):
        row, _ = self.sync()
        # As before: an entry the harness holds is left as it is, changed
        # or not, and listed as skipped.
        self.assertEqual((row["added"], row["updated"], row["skipped"]),
                         (["new"], [], ["mine", "same"]))
        self.assertEqual(json.loads(self.cursor.read_text())["mcpServers"]["mine"],
                         self.HELD["mine"])

    def test_a_shared_server_swapped_for_its_gateway_url_is_an_update(self):
        hub = json.loads(json.dumps(self.HUB))
        hub["gateway"]["enabled"] = True
        hub["mcpServers"]["same"]["shared"] = True
        self.hub.write_text(json.dumps(hub))
        row, _ = self.sync("--force", "--dry-run")
        # The command becomes the gateway's address: a real rewrite.
        self.assertEqual(row["updated"], ["mine", "same"])
        self.assertEqual(row["via_gateway"], ["same"])
        self.sync("--force")
        row, _ = self.sync("--force", "--dry-run")
        self.assertEqual(row["updated"], [])
        # Still what the harness reaches through the gateway, written or not.
        self.assertEqual(row["via_gateway"], ["same"])


class GatewayCompletionTest(unittest.TestCase):
    def names(self, *words):
        from swe.completion import get_completions

        return [name for name, _ in get_completions(list(words))]

    def test_subcommands_and_their_flags(self):
        subs = self.names("mcp", "gateway", "")
        for verb in ("status", "share", "unshare", "services", "tools", "set", "add", "update",
                     "login", "logout", "mode", "install", "uninstall", "connect", "disconnect"):
            self.assertIn(verb, subs)
        self.assertEqual(self.names("mcp", "gateway", "add", "so__hn", "--"),
                         ["--force", "--no-sign-in", "--no-browser", "--json"])
        self.assertEqual(self.names("mcp", "gateway", "login", "pd__wispr", "--"),
                         ["--no-browser", "--json", "--events"])
        self.assertEqual(self.names("mcp", "gateway", "logout", "pd__wispr", "--"),
                         ["--json", "--events"])
        self.assertEqual(self.names("mcp", "gateway", "update", "so__hn", "--"), ["--json"])
        self.assertEqual(self.names("mcp", "gateway", "share", "api", "--"), ["--force", "--json"])
        self.assertEqual(self.names("mcp", "gateway", "unshare", "api", "--"), ["--json"])
        self.assertEqual(self.names("mcp", "gateway", "mode", ""), ["per_server", "single"])
        self.assertEqual(self.names("mcp", "gateway", "mode", "s"), ["single"])
        self.assertEqual(self.names("mcp", "gateway", "set", "pd__notion", "--"),
                         ["--expose=", "--reads=", "--writes=", "--json"])
        self.assertEqual(self.names("mcp", "gateway", "tools", "pd__notion", "--"),
                         ["--schemas", "--refresh", "--json"])
        self.assertEqual(self.names("mcp", "gateway", "connect", "cursor", "--"), ["--json"])

    def test_connect_offers_harnesses_not_yet_named(self):
        registry = {"claude": {"aliases": ["cc"]}, "cursor": {}}
        with patch("swe.completion.load_registry", return_value=registry):
            self.assertEqual(sorted(self.names("mcp", "gateway", "connect", "")),
                             ["cc", "claude", "cursor"])
            self.assertEqual(self.names("mcp", "gateway", "disconnect", "claude", "cu"),
                             ["cursor"])

    def test_tools_and_set_offer_server_names(self):
        with patch("swe.completion._mcp_all_server_completions",
                   return_value=[("pd__notion", "server")]) as servers:
            self.assertEqual(self.names("mcp", "gateway", "tools", ""), ["pd__notion"])
            self.assertEqual(self.names("mcp", "gateway", "set", "pd"), ["pd__notion"])
        self.assertEqual(servers.call_count, 2)


if __name__ == "__main__":
    unittest.main()
