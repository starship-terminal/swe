"""Antigravity's MCP config moved from ~/.gemini/antigravity/ to
~/.gemini/config/ (docs: antigravity.google/docs/mcp). swe writes the new
file, reads an empty one as no servers, understands ``serverUrl``, and
names the servers still left in the old file without touching it.
"""

import io
import json
import os
import pathlib
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from swe.mcp import cli as cli_mod
from swe.mcp.formats import get_format_handler

SYSTEM_PATH = "/usr/bin:/bin"


class AntigravityDescriptorTest(unittest.TestCase):
    def test_gemini_target_is_the_new_config_path(self):
        cfg = cli_mod.MCP_CONFIG_MAP["gemini"]
        self.assertEqual(cfg["path"], Path.home() / ".gemini" / "config" / "mcp_config.json")
        self.assertEqual(cfg["key"], "mcpServers")
        self.assertEqual(cfg["legacy_paths"],
                         (Path.home() / ".gemini" / "antigravity" / "mcp_config.json",))
        self.assertTrue(cfg["empty_ok"])

    def test_only_antigravity_opts_in_to_empty_files(self):
        # An empty ~/.claude.json may be a truncate-then-write caught
        # halfway: it must still refuse, never read as no servers.
        opted = [n for n, cfg in cli_mod.MCP_CONFIG_MAP.items() if cfg.get("empty_ok")]
        self.assertEqual(opted, ["gemini"])


class EmptyConfigTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def test_empty_and_blank_files_read_as_no_servers_when_allowed(self):
        for text in ("", "\n  \n"):
            path = self.dir / "mcp_config.json"
            path.write_text(text)
            self.assertEqual(cli_mod.load_json(path, empty_ok=True), {})

    def test_empty_file_is_refused_by_default(self):
        path = self.dir / ".claude.json"
        path.write_text("")
        with self.assertRaises(cli_mod.CorruptConfigurationError):
            cli_mod.load_json(path)

    def test_malformed_file_is_still_refused(self):
        path = self.dir / "mcp_config.json"
        path.write_text("{not json")
        with self.assertRaises(cli_mod.CorruptConfigurationError):
            cli_mod.load_json(path, empty_ok=True)


class ServerUrlTest(unittest.TestCase):
    def test_server_url_reads_as_url(self):
        handler = get_format_handler("standard")
        raw = {"serverUrl": "https://api.example.com/mcp/", "headers": {"X": "1"}}
        self.assertEqual(handler.parse(raw),
                         {"url": "https://api.example.com/mcp/", "headers": {"X": "1"}})

    def test_url_wins_over_server_url(self):
        handler = get_format_handler("standard")
        self.assertEqual(handler.parse({"url": "https://a/mcp", "serverUrl": "https://b/mcp"}),
                         {"url": "https://a/mcp"})

    def test_overwrite_drops_a_stale_server_url(self):
        merged = cli_mod._merge_format_keys(
            {"serverUrl": "https://old/mcp", "disabled": False},
            {"url": "https://new/mcp"})
        self.assertEqual(merged, {"url": "https://new/mcp", "disabled": False})

    def test_overwrite_with_a_command_drops_the_remote_type(self):
        merged = cli_mod._merge_format_keys(
            {"serverUrl": "https://old/mcp", "type": "http"},
            {"command": "node", "args": ["/srv/docs.js"]})
        self.assertEqual(merged, {"command": "node", "args": ["/srv/docs.js"]})

    def test_mixed_format_normalize_keeps_a_server_url(self):
        from swe.mcp.formats import normalize_server

        for raw in ({"serverUrl": "https://x/mcp", "environment": {}},
                    {"serverUrl": "https://x/mcp", "type": "http"}):
            self.assertEqual(normalize_server(raw).get("url"), "https://x/mcp")
        self.assertEqual(normalize_server({"url": "https://a/mcp", "serverUrl": "https://b/mcp",
                                           "type": "http"})["url"], "https://a/mcp")

    def test_scan_counts_a_server_url_entry_as_remote(self):
        from swe.find.mcps import _kind, _looks_like_servers

        entry = {"serverUrl": "https://api.example.com/mcp/"}
        self.assertEqual(_kind(entry), "remote")
        self.assertTrue(_looks_like_servers({"remote": entry}))


class AntigravitySyncTest(unittest.TestCase):
    """A hub sync into the gemini target, with temp paths for both files."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = pathlib.Path(tmp.name)
        self.hub = self.home / ".swe" / "mcp.json"
        self.hub.parent.mkdir(parents=True)
        self.hub.write_text(json.dumps({"mcpServers": {
            "docs": {"command": "node", "args": ["/srv/docs.js"]},
            "api": {"url": "https://api.example.com/mcp/"},
        }}))
        self.new = self.home / ".gemini" / "config" / "mcp_config.json"
        self.old = self.home / ".gemini" / "antigravity" / "mcp_config.json"
        self.new.parent.mkdir(parents=True)
        self.new.write_text("")  # what Antigravity's migration leaves
        config_map = {"gemini": {"path": self.new, "key": "mcpServers", "label": "Gemini",
                                 "legacy_paths": (self.old,), "empty_ok": True}}
        for p in (patch.dict(os.environ, {"HOME": str(self.home), "PATH": SYSTEM_PATH}),
                  patch.object(cli_mod, "MCP_SOURCE_FILE", self.hub),
                  patch.object(cli_mod, "MCP_CONFIG_MAP", config_map),
                  patch.object(cli_mod, "_EXTRA_ALIASES", {}),
                  patch.object(cli_mod, "load_registry", return_value={"gemini": {}})):
            p.start()
            self.addCleanup(p.stop)

    def sync(self, *extra):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli_mod.cmd_sync(["swe", "gemini", "--no-interactive", "--no-adopt", *extra])
        return code, out.getvalue(), err.getvalue()

    def test_sync_writes_the_empty_new_file(self):
        code, _out, _err = self.sync()
        self.assertEqual(code, 0)
        servers = json.loads(self.new.read_text())["mcpServers"]
        self.assertEqual(servers["api"], {"url": "https://api.example.com/mcp/"})
        self.assertEqual(servers["docs"], {"command": "node", "args": ["/srv/docs.js"]})
        self.assertFalse(self.old.exists())

    def test_sync_names_servers_left_in_the_old_file_and_keeps_it(self):
        self.old.parent.mkdir(parents=True)
        before = json.dumps({"mcpServers": {"docs": {"command": "node"},
                                            "mine": {"serverUrl": "https://x/mcp"}}})
        self.old.write_text(before)
        code, out, _err = self.sync()
        self.assertEqual(code, 0)
        self.assertIn("Gemini no longer reads", out)
        self.assertIn("2 server(s), left as they are: docs, mine", out)
        self.assertEqual(self.old.read_text(), before)
        self.assertIn("docs", json.loads(self.new.read_text())["mcpServers"])

    def test_the_note_strips_escape_sequences_from_names(self):
        self.old.parent.mkdir(parents=True)
        self.old.write_text(json.dumps({"mcpServers": {"\u001b[2Jx": {"command": "x"}}}))
        code, out, _err = self.sync()
        self.assertEqual(code, 0)
        note = next(line for line in out.splitlines() if "left as they are" in line)
        self.assertNotIn("\x1b[2J", note)

    def test_json_report_lists_the_legacy_file(self):
        self.old.parent.mkdir(parents=True)
        self.old.write_text(json.dumps({"mcpServers": {"mine": {"command": "x"}}}))
        code, out, _err = self.sync("--json", "--dry-run")
        self.assertEqual(code, 0)
        report = json.loads(out)["data"]
        self.assertEqual(report["legacy_configs"], [{
            "name": "gemini", "label": "Gemini", "path": str(self.old),
            "moved_to": str(self.new), "servers": ["mine"]}])
        self.assertEqual(self.new.read_text(), "")  # a dry run writes nothing

    def test_discover_does_not_call_the_empty_file_unreadable(self):
        from swe.mcp.discover import _unreadable_tools

        self.assertEqual(_unreadable_tools({"gemini": {}}), set())

    def test_no_note_without_an_old_file(self):
        code, out, _err = self.sync("--json")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["data"]["legacy_configs"], [])


class RetiredConfigsTest(unittest.TestCase):
    def test_an_alias_of_the_live_file_is_not_retired(self):
        with tempfile.TemporaryDirectory() as tmp:
            old = Path(tmp) / "old.json"
            old.write_text("{}")
            new = Path(tmp) / "new.json"
            new.symlink_to(old)
            config_map = {"gemini": {"path": new, "key": "mcpServers", "legacy_paths": (old,)}}
            with patch.object(cli_mod, "MCP_CONFIG_MAP", config_map):
                self.assertEqual(cli_mod.retired_configs(), [])
            new.unlink()
            with patch.object(cli_mod, "MCP_CONFIG_MAP", config_map):
                self.assertEqual([r["path"] for r in cli_mod.retired_configs()], [old])


class FindMcpsTest(unittest.TestCase):
    def test_the_retired_file_is_not_listed_as_unmanaged(self):
        from swe.find.commands import _is_retired

        with tempfile.TemporaryDirectory() as tmp:
            old = Path(tmp) / "mcp_config.json"
            old.write_text("{}")
            config_map = {"gemini": {"path": Path(tmp) / "new.json", "key": "mcpServers",
                                     "legacy_paths": (old,)}}
            with patch.object(cli_mod, "MCP_CONFIG_MAP", config_map):
                self.assertTrue(_is_retired(old))
                self.assertFalse(_is_retired(Path(tmp) / "new.json"))


class LegacyFileDiscoveryTest(unittest.TestCase):
    """`swe find` still lists the old file, but discover never adopts from
    it: a stale copy there must not overwrite the hub or undo a removal."""

    def run_discover(self, hub_servers, legacy_servers, registry, legacy_text=None,
                     live_servers=None, lock_legacy_dir=False, live_is_link=False):
        from swe.mcp import discover

        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            hub = home / ".swe" / "mcp.json"
            hub.parent.mkdir(parents=True)
            hub.write_text(json.dumps({"mcpServers": hub_servers}))
            new = home / ".gemini" / "config" / "mcp_config.json"
            old = home / ".gemini" / "antigravity" / "mcp_config.json"
            new.parent.mkdir(parents=True)
            new.write_text(json.dumps({"mcpServers": live_servers}) if live_servers else "")
            old.parent.mkdir(parents=True)
            if legacy_text is not None:
                old.write_text(legacy_text)
            elif legacy_servers is not None:
                old.write_text(json.dumps({"mcpServers": legacy_servers}))
            if live_is_link:
                new.unlink()
                new.symlink_to(old)
            config_map = {"gemini": {"path": new, "key": "mcpServers", "label": "Gemini",
                                     "legacy_paths": (old,), "empty_ok": True}}
            if lock_legacy_dir:
                old.parent.chmod(0)
            with redirect_stderr(io.StringIO()), patch.dict(os.environ, {"HOME": str(home), "PATH": SYSTEM_PATH}), \
                    patch.object(cli_mod, "MCP_CONFIG_MAP", config_map), \
                    patch.object(cli_mod, "_EXTRA_ALIASES", {}), \
                    patch.object(discover, "MCP_SOURCE_FILE", hub), \
                    patch.object(cli_mod, "MCP_SOURCE_FILE", hub), \
                    patch.object(discover, "load_registry", return_value=registry):
                try:
                    return {f.name: f.status for f in discover.discover_mcp_servers()}
                finally:
                    old.parent.chmod(0o755)

    def test_stale_legacy_copy_never_changes_or_restores_the_hub(self):
        for registry in ({}, {"gemini": {}}):
            found = self.run_discover(
                {"docs": {"command": "node", "args": ["new.js"]}},
                {"docs": {"command": "node", "args": ["old.js"]}, "removed": {"command": "x"}},
                registry)
            self.assertNotIn("removed", found, registry)
            self.assertNotEqual(found.get("docs"), "changed", registry)

    def test_an_unreadable_legacy_file_stops_orphan_detection(self):
        found = self.run_discover({"docs": {"command": "node"}}, {}, {"gemini": {}},
                                  legacy_text="{not json")
        self.assertNotIn("docs", found)

    def test_a_missing_legacy_file_leaves_orphan_detection_on(self):
        found = self.run_discover({"docs": {"command": "node"}}, None, {"gemini": {}})
        self.assertEqual(found.get("docs"), "orphaned")

    @unittest.skipIf(os.geteuid() == 0, "root reads a folder it cannot list")
    def test_a_legacy_file_in_an_unlistable_folder_stops_orphan_detection(self):
        found = self.run_discover({"docs": {"command": "node"}}, {"docs": {"command": "node"}},
                                  {"gemini": {}}, lock_legacy_dir=True)
        self.assertNotIn("docs", found)

    def test_a_legacy_single_gateway_entry_holds_the_shared_servers(self):
        found = self.run_discover(
            {"api": {"command": "node", "args": ["api.js"], "shared": True}},
            {"warp-gate": {"url": "http://127.0.0.1:8478/mcp"}}, {"gemini": {}})
        self.assertNotIn("api", found)

    def test_legacy_file_is_read_before_the_live_scan(self):
        # A sync writing the live file mid-discover must not orphan a
        # server only the retired file held when discover started.
        from swe.mcp import discover

        calls = []
        real = discover._legacy_state

        def spy():
            calls.append("legacy")
            return real()

        real_canonical = discover.get_tool_servers_canonical

        def canonical(tool):
            calls.append("live")
            return real_canonical(tool)

        with patch.object(discover, "_legacy_state", spy), \
                patch.object(discover, "get_tool_servers_canonical", canonical):
            self.run_discover({"docs": {"command": "node"}}, {"docs": {"command": "node"}},
                              {"gemini": {}})
        self.assertEqual(calls[0], "legacy")
        self.assertEqual(calls.count("legacy"), 1)

    def test_legacy_names_still_count_after_a_narrowed_sync(self):
        # `sync --only=docs` wrote docs to the new file; kept is still only
        # in the retired one and must not read as orphaned.
        found = self.run_discover({"docs": {"command": "node"}, "kept": {"command": "x"}},
                                  {"kept": {"command": "x"}}, {"gemini": {}},
                                  live_servers={"docs": {"command": "node"}})
        self.assertNotIn("kept", found)

    def test_an_unreadable_legacy_file_counts_beside_a_written_new_file(self):
        found = self.run_discover({"docs": {"command": "node"}, "kept": {"command": "x"}},
                                  {}, {"gemini": {}}, legacy_text="{not json",
                                  live_servers={"docs": {"command": "node"}})
        self.assertNotIn("kept", found)

    def test_a_blank_legacy_file_stops_orphan_detection(self):
        for text in ("", "  \n"):
            found = self.run_discover({"docs": {"command": "node"}}, None, {"gemini": {}},
                                      legacy_text=text)
            self.assertNotIn("docs", found, repr(text))

    def test_a_live_file_linked_to_the_old_one_is_live(self):
        # Antigravity reads the linked file, so its entries are live edits
        # discovery can offer, even with gemini unregistered.
        found = self.run_discover({"docs": {"command": "node", "args": ["new.js"]}},
                                  {"docs": {"command": "node", "args": ["edited.js"]},
                                   "mine": {"serverUrl": "https://x/mcp"}},
                                  {}, live_is_link=True)
        self.assertEqual(found.get("mine"), "new")
        self.assertEqual(found.get("docs"), "changed")

    def test_a_server_only_in_the_legacy_file_is_not_orphaned(self):
        found = self.run_discover({"docs": {"command": "node"}},
                                  {"docs": {"command": "node"}}, {"gemini": {}})
        self.assertNotIn("docs", found)

    def test_scan_reads_the_old_antigravity_file(self):
        from swe.find.mcps import scan_configs

        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            old = home / ".gemini" / "antigravity" / "mcp_config.json"
            old.parent.mkdir(parents=True)
            old.write_text(json.dumps({"mcpServers": {"mine": {"serverUrl": "https://x/mcp"}}}))
            found = [f for f in scan_configs(home, scope="global") if f.path == old]
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0].harness, "gemini")
        self.assertEqual(found[0].remote, ["mine"])


if __name__ == "__main__":
    unittest.main()
