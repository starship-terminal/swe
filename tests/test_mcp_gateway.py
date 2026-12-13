"""The MCP gateway's swe side: shared-server flags and daemon status.

The daemon itself is the standalone ``warp-gate`` package — its own repo
tests the server — so these tests cover what stays here: the
``swe.mcp.gateway`` helpers, ``swe mcp gateway share/unshare/status`` in
process, and the end-to-end ``python -m swe.mcp`` path against a
throwaway HOME, the way ``test_mcp_sync_integration`` does it.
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
from swe.remote import launchd

FAKE = pathlib.Path(__file__).resolve().parent / "fixtures" / "fake_stdio_mcp.py"
PROJECT_SRC = pathlib.Path(__file__).resolve().parents[1] / "src"
FAKE_GATE = pathlib.Path(__file__).resolve().parent / "fixtures" / "fake_warp_gate.py"
CAPTURED = pathlib.Path(__file__).resolve().parent / "fixtures" / "warp_gate"
MAC_FIXTURES = (pathlib.Path(__file__).resolve().parents[1] / "app" / "mac" / "Tests"
                / "SWECoreTests" / "Fixtures")
# swe runs whatever `warp-gate` PATH finds, and a developer's machine has
# the real one, whose `install` loads a LaunchAgent whatever HOME says. No
# test here may reach it: each one that can run a gateway command gets a
# PATH holding the system folders and, when it wants a warp-gate, the fake.
SYSTEM_PATH = "/usr/bin:/bin"


def fake_gate(folder: pathlib.Path) -> tuple[str, pathlib.Path]:
    """Put a ``warp-gate`` that runs ``fake_warp_gate.py`` under ``folder``.

    Returns the PATH to run with and the fake's work folder, which holds
    ``calls.jsonl`` and takes a ``reply.json``.
    """
    bin_dir = folder / "bin"
    work = folder / "fake-warp-gate"
    bin_dir.mkdir()
    work.mkdir()
    launcher = bin_dir / "warp-gate"
    launcher.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{FAKE_GATE}" "$@"\n')
    launcher.chmod(0o755)
    return f"{bin_dir}{os.pathsep}{SYSTEM_PATH}", work


def gate_calls(work: pathlib.Path) -> list[list[str]]:
    log = work / "calls.jsonl"
    return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []


class GatewayHelpersTest(unittest.TestCase):
    def test_unservable_follows_served(self):
        off = {"enabled": False, "oauth": []}
        cases = {
            "stdio": ({"command": "node"}, None),
            "hosted": ({"url": "https://h.example.com/mcp"}, None),
            "hosted http": ({"url": "https://h.example.com/mcp", "type": "http"}, None),
            "oauth false": ({"url": "https://h.example.com/mcp", "oauth": False}, None),
            "sse": ({"url": "https://h.example.com/sse", "type": "SSE "}, "sse"),
            "oauth": ({"url": "https://h.example.com/mcp", "oauth": {"clientId": "x"}}, "oauth"),
            "both": ({"command": "node", "url": "https://h.example.com/mcp"}, "invalid"),
            "neither": ({"type": "dev"}, "invalid"),
            "not a dict": ("node", "invalid"),
        }
        for label, (server, word) in cases.items():
            with self.subTest(label):
                self.assertEqual(gateway.unservable(server, off, "svc"), word)
                if word is None:
                    self.assertTrue(gateway.served({**server, "shared": True}, off, "svc"))
        signed = {"enabled": False, "oauth": ["svc"]}
        self.assertIsNone(gateway.unservable(cases["oauth"][0], signed, "svc"))
        # Both problems: warp-gate's order names the oauth key first.
        self.assertEqual(gateway.unservable(
            {**cases["sse"][0], "oauth": True}, off, "svc"), "oauth")
        # The marker clears the oauth key only: sse still refuses.
        self.assertEqual(gateway.unservable(
            {**cases["sse"][0], "oauth": True}, signed, "svc"), "sse")

    def test_unservable_words(self):
        self.assertIn("streamable HTTP", gateway.unservable_words("sse", "a"))
        self.assertIn("warp-gate login a", gateway.unservable_words("oauth", "a"))
        self.assertEqual(gateway.unservable_words("invalid", "a", {"command": "x", "url": "y"}),
                         "has both a command and a url")
        self.assertEqual(gateway.unservable_words("invalid", "a", {}), "has no command or url")

    def test_judge_service_only_takes_gating_away(self):
        from swe.mcp import gateway_commands as gc

        hub = {"web": {"url": "https://h.example.com/mcp"},
               "old": {"url": "https://h.example.com/sse", "type": "sse"},
               "repl": {"command": "node"}}
        settings = {"enabled": True, "oauth": []}
        row = {"id": "web", "gateable": True, "why_not": None}
        self.assertEqual(gc.judge_service(row, hub, settings), row)
        self.assertEqual(gc.judge_service({**row, "id": "old"}, hub, settings),
                         {"id": "old", "gateable": False, "why_not": "sse"})
        kept = {"id": "repl", "gateable": False, "why_not": "stateful"}
        self.assertEqual(gc.judge_service(kept, hub, settings), kept)
        self.assertEqual(gc.judge_service({**row, "id": "gone"}, hub, settings),
                         {**row, "id": "gone"})

    def test_settings_default_and_bad_port(self):
        self.assertEqual(gateway.settings_of(None),
                         {"enabled": False, "port": gateway.DEFAULT_PORT, "mode": "per_server",
                          "oauth": []})
        self.assertEqual(gateway.settings_of({"gateway": {"enabled": True, "port": 9100}}),
                         {"enabled": True, "port": 9100, "mode": "per_server", "oauth": []})
        for bad in (0, 70000, "9100", True):
            self.assertEqual(gateway.settings_of({"gateway": {"port": bad}})["port"],
                             gateway.DEFAULT_PORT)

    def test_settings_mode_is_per_server_unless_it_says_single(self):
        self.assertEqual(gateway.settings_of({"gateway": {"mode": "single"}})["mode"], "single")
        for other in ("per_server", "Single", "both", "", None, 1, True, ["single"]):
            self.assertEqual(gateway.settings_of({"gateway": {"mode": other}})["mode"],
                             "per_server", other)
        self.assertEqual(gateway.settings_of({"gateway": "single"})["mode"], "per_server")

    def test_the_single_entry_and_what_counts_as_one(self):
        self.assertEqual(gateway.single_entry(9100), {"url": "http://127.0.0.1:9100/mcp"})
        self.assertTrue(gateway.is_single_entry(gateway.single_entry(9100)))
        # Another loopback port still counts, as it does for a per-server
        # URL: the harness holds it until the next sync.
        self.assertTrue(gateway.is_single_entry({"url": "http://127.0.0.1:7000/mcp"}))
        self.assertTrue(gateway.is_single_entry({"url": "http://127.0.0.1:7000/mcp/"}))
        self.assertTrue(gateway.is_single_entry(
            {"url": "http://127.0.0.1:9100/mcp", "headers": {"Authorization": "Bearer x"}}))
        for other in ({"url": "http://127.0.0.1:9100/mcp/gh"},
                      {"url": "http://localhost:9100/mcp"},
                      {"url": "https://127.0.0.1:9100/mcp"},
                      {"url": "http://127.0.0.1:port/mcp"},
                      {"url": "http://127.0.0.1:9100/mcpx"},
                      {"url": "http://127.0.0.1:9100"},
                      {"command": "node", "url": "http://127.0.0.1:9100/mcp"},
                      {"command": "warp-gate"}, {"url": 3}, None, "http://127.0.0.1:9100/mcp"):
            self.assertFalse(gateway.is_single_entry(other), other)
        # The per-server check never takes the one endpoint for a server.
        self.assertFalse(gateway.is_gateway_entry("warp-gate", gateway.single_entry(9100)))

    def test_settings_list_the_services_warp_gate_signs_in_to(self):
        data = {"gateway": {"services": {
            "pd__wispr": {"auth": "oauth", "expose": "listed"}, "dv__github": {"auth": "key"},
            "so__hn": {"expose": "listed"}, "bad": "oauth", "also_bad": {"auth": ["oauth"]}}}}
        self.assertEqual(gateway.settings_of(data)["oauth"], ["pd__wispr"])
        for odd in ({"gateway": {"services": ["pd__wispr"]}}, {"gateway": {"services": None}}):
            self.assertEqual(gateway.settings_of(odd)["oauth"], [])

    def test_runs_on_gateway_needs_shared_and_enabled(self):
        on = {"enabled": True, "port": 9100}
        stdio = {"command": "node", "args": ["s.js"], "shared": True}
        self.assertTrue(gateway.runs_on_gateway(stdio, on))
        self.assertFalse(gateway.runs_on_gateway(stdio, {**on, "enabled": False}))
        self.assertFalse(gateway.runs_on_gateway({"command": "node"}, on))
        # A hosted service warp-gate reaches at its URL (its G15 add).
        hosted = {"url": "https://mcp.vendor.example/mcp", "shared": True}
        self.assertTrue(gateway.runs_on_gateway(hosted, on, "pd__wispr"))
        self.assertTrue(gateway.runs_on_gateway(hosted, on))
        self.assertFalse(gateway.runs_on_gateway(hosted, {**on, "enabled": False}))
        self.assertFalse(gateway.runs_on_gateway({"url": "https://x"}, on))
        keyed = {**hosted, "headers": {"Authorization": "Bearer ${MCP_X_KEY}"}}
        self.assertTrue(gateway.runs_on_gateway(keyed, on, "x"))
        # warp-gate keeps out an SSE service, and one with a harness's own
        # oauth key unless it runs that service's sign-in itself.
        self.assertFalse(gateway.runs_on_gateway({**hosted, "type": "sse"}, on, "pd__wispr"))
        self.assertTrue(gateway.runs_on_gateway({**hosted, "type": "http"}, on, "pd__wispr"))
        own_oauth = {**hosted, "oauth": {"clientId": "abc"}}
        self.assertFalse(gateway.runs_on_gateway(own_oauth, on, "pd__wispr"))
        self.assertFalse(gateway.runs_on_gateway(own_oauth, {**on, "oauth": ["pd__wispr"]}))
        self.assertTrue(gateway.runs_on_gateway(own_oauth, {**on, "oauth": ["pd__wispr"]},
                                                "pd__wispr"))
        self.assertTrue(gateway.runs_on_gateway({**hosted, "oauth": False}, on, "pd__wispr"))
        # Neither a command and a URL together, nor neither.
        self.assertFalse(gateway.runs_on_gateway(
            {"command": "node", "url": "https://x", "shared": True}, on))
        self.assertFalse(gateway.runs_on_gateway({"shared": True}, on))
        self.assertFalse(gateway.runs_on_gateway(None, on))

    def test_matches_hub_accepts_the_command_or_the_gateway_url(self):
        settings = {"enabled": False, "port": 9100}
        hub = {"command": "node", "args": ["s.js"], "shared": True}
        self.assertTrue(gateway.matches_hub("gh", hub, {"command": "node", "args": ["s.js"]}, settings))
        # Still ours after uninstall, so discover never pulls it into the hub.
        self.assertTrue(gateway.matches_hub("gh", hub, {"url": "http://127.0.0.1:9100/mcp/gh"}, settings))
        self.assertFalse(gateway.matches_hub("gh", hub, {"url": "http://127.0.0.1:9100/mcp/other"}, settings))
        # A URL left from before an unshare or a port change is still ours:
        # importing it would swap the hub's command for a dead URL.
        self.assertTrue(gateway.matches_hub("gh", {"command": "node", "args": ["s.js"]},
                                            {"url": "http://127.0.0.1:9100/mcp/gh"}, settings))
        self.assertTrue(gateway.matches_hub("gh", hub, {"url": "http://127.0.0.1:7000/mcp/gh"}, settings))
        # Over a hosted service's own URL too: the gateway calls that URL,
        # so importing its /mcp/<name> URL would point the hub at itself.
        hosted = {"url": "https://api.example/mcp", "shared": True}
        self.assertTrue(gateway.matches_hub("gh", hosted,
                                            {"url": "http://127.0.0.1:9100/mcp/gh"}, settings))
        self.assertTrue(gateway.matches_hub("gh", {"url": "https://api.example/mcp"},
                                            {"url": "http://127.0.0.1:7000/mcp/gh"}, settings))
        self.assertFalse(gateway.matches_hub("gh", hosted,
                                             {"url": "https://api.example/mcp-mine"}, settings))
        # Only over a definition the gateway can stand in for, and only a
        # loopback /mcp/<name> URL.
        for odd in ({"command": "node", "url": "https://api.example/mcp"}, {}, None):
            self.assertFalse(gateway.matches_hub("gh", odd,
                                                 {"url": "http://127.0.0.1:9100/mcp/gh"},
                                                 settings), odd)
        for url in ("http://127.0.0.1:9100/mcp/gh/x", "http://localhost:9100/mcp/gh",
                    "http://127.0.0.1:port/mcp/gh", "http://127.0.0.1:9100/gh"):
            self.assertFalse(gateway.matches_hub("gh", hub, {"url": url}, settings), url)

    def test_looks_stateful(self):
        self.assertTrue(gateway.looks_stateful("dv__playwright", {"command": "node"}))
        self.assertTrue(gateway.looks_stateful("web", {"command": "npx", "args": ["@playwright/mcp"]}))
        self.assertFalse(gateway.looks_stateful("dv__linear", {"command": "node", "args": ["l.js"]}))


class GatewayCommandsInProcessTest(unittest.TestCase):
    """The command handlers, run in-process against a throwaway HOME."""

    def setUp(self):
        from swe.mcp import cli as mcp_cli

        self.tmp = tempfile.TemporaryDirectory()
        self.home = pathlib.Path(self.tmp.name)
        self.hub = self.home / ".swe" / "mcp.json"
        self.hub.parent.mkdir(parents=True)
        self.hub.write_text(json.dumps({"mcpServers": {
            "api": {"command": sys.executable, "args": [str(FAKE)], "env": {"T": "${API_TOKEN}"}},
            "nokey": {"command": "node", "args": ["n.js"], "env": {"T": "${MISSING}"}, "shared": True},
            "web": {"url": "https://mcp.example.com/mcp", "shared": True},
            "dv__playwright": {"command": "node"},
        }}) + "\n")
        secrets = self.home / ".swe" / "secrets" / "mcp"
        secrets.mkdir(parents=True)
        (secrets / ".api_keys").write_text("export API_TOKEN='tok'\n")
        for p in (patch.dict(os.environ, {"HOME": str(self.home), "PATH": SYSTEM_PATH}),
                  patch.object(mcp_cli, "MCP_SOURCE_FILE", self.hub)):
            p.start()
            self.addCleanup(p.stop)

    def tearDown(self):
        self.tmp.cleanup()

    def run_cmd(self, *args):
        import io
        from contextlib import redirect_stderr, redirect_stdout

        from swe.mcp.gateway_commands import cmd_gateway

        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cmd_gateway(list(args))
        return code, out.getvalue(), err.getvalue()

    def hub_data(self):
        return json.loads(self.hub.read_text())

    def test_share_unshare_and_refusals(self):
        self.assertEqual(self.run_cmd("share", "api")[0], 0)
        self.assertIs(self.hub_data()["mcpServers"]["api"]["shared"], True)
        code, out, _ = self.run_cmd("share", "api")
        self.assertIn("already shared", out)
        self.assertEqual(self.run_cmd("share")[0], 1)
        self.assertEqual(self.run_cmd("share", "ghost")[0], 1)
        self.assertEqual(self.run_cmd("share", "dv__playwright")[0], 1)
        self.assertEqual(self.run_cmd("unshare", "api")[0], 0)
        self.assertNotIn("shared", self.hub_data()["mcpServers"]["api"])
        self.assertEqual(self.run_cmd("bogus")[0], 1)
        self.assertIn("swe mcp gateway share", self.run_cmd("help")[1])

    def test_serve_stays_warp_gates_own_command(self):
        code, out, _ = self.run_cmd("serve")
        self.assertEqual(code, 1)
        self.assertIn("Unknown gateway command: serve", out)

    def test_status_text_and_json(self):
        from swe.mcp import gateway_commands as gc

        self.run_cmd("share", "api")
        live = {"error": "cannot read the hub, keeping the last good servers: bad",
                "servers": [{"name": "api", "state": "running", "pid": 42, "uptime_s": 9,
                             "starts": 1, "error": None, "calls": 5,
                             "calls_by_tool": {"echo": 5}, "call_errors": 0,
                             "last_call": "2026-11-09T00:12:34"},
                            {"name": "nokey", "state": "error", "pid": None, "uptime_s": None,
                             "starts": 0, "error": "no value for MISSING"}]}
        with patch.object(gc, "_fetch", return_value=live), \
                patch.object(gc.launchd, "loaded_pid", return_value=(True, 7)):
            code, out, _ = self.run_cmd("status")
            self.assertEqual(code, 0)
            self.assertIn("running on http://127.0.0.1:8478", out)
            self.assertIn("pid 42, up 9s, 5 calls", out)
            self.assertIn("no value for MISSING", out)
            self.assertIn("keeping the last good servers", out)
            code, out, _ = self.run_cmd("status", "--json")
            rows = {r["name"]: r for r in json.loads(out)["data"]["servers"]}
            self.assertEqual(rows["api"]["pid"], 42)
            self.assertEqual(rows["api"]["calls"], 5)
            self.assertEqual(rows["api"]["calls_by_tool"], {"echo": 5})
            self.assertEqual(rows["api"]["last_call"], "2026-11-09T00:12:34")
            self.assertEqual(rows["nokey"]["calls"], 0)
            self.assertIsNone(rows["nokey"]["last_call"])
        with patch.object(gc, "_fetch", return_value=None):
            code, out, _ = self.run_cmd()
            self.assertIn("not installed", out)
            self.assertIn("down", out)

    def test_share_with_the_gateway_on_hints_a_sync_of_just_those(self):
        from swe.mcp import gateway_commands as gc

        gc._save_settings(enabled=True)
        code, out, _ = self.run_cmd("share", "api")
        self.assertEqual(code, 0)
        self.assertIn("swe mcp sync swe --all --only=api --gateway-only", out)

    def test_sharing_without_a_daemon_points_at_warp_gate(self):
        code, out, _ = self.run_cmd("share", "api")
        self.assertEqual(code, 0)
        self.assertIn("warp-gate install", out)


class GatewayCommandEdgeTest(unittest.TestCase):
    """_fetch and the in-between states of share and status. launchctl,
    the network and sleeps are all stubbed."""

    setUp = GatewayCommandsInProcessTest.setUp
    tearDown = GatewayCommandsInProcessTest.tearDown
    run_cmd = GatewayCommandsInProcessTest.run_cmd
    hub_data = GatewayCommandsInProcessTest.hub_data

    def gc(self):
        from swe.mcp import gateway_commands as gc

        return gc

    def test_fetch_reads_json_and_treats_garbage_as_nothing(self):
        import io

        gc = self.gc()

        def answering(body):
            return patch.object(gc.urllib.request, "urlopen",
                                return_value=io.BytesIO(body))

        with answering(b'{"ok": true}'):
            self.assertEqual(gc._fetch(9300, "/health"), {"ok": True})
        with answering(b""):
            self.assertIsNone(gc._fetch(9300, "/health"))
        with answering(b"<html>"):
            self.assertIsNone(gc._fetch(9300, "/health"))

    def _status(self, *, platform="darwin", plists=(), loaded=(False, None)):
        gc = self.gc()
        for label in plists:
            path = launchd.plist_path(label=label)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("<plist/>")
        with patch.object(gc.sys, "platform", platform), \
                patch.object(gc, "_fetch", return_value=None), \
                patch.object(gc.launchd, "loaded_pid", return_value=loaded) as pid:
            code, out, _ = self.run_cmd("status")
        self.assertEqual(code, 0)
        return out, pid

    def test_status_off_macos_never_asks_launchd(self):
        out, pid = self._status(platform="linux", plists=[self.gc().WARP_GATE_LABEL])
        pid.assert_not_called()
        self.assertIn("not installed", out)

    def test_status_of_a_warp_gate_plist_that_is_not_running(self):
        gc = self.gc()
        out, pid = self._status(plists=[gc.WARP_GATE_LABEL])
        self.assertEqual([c.kwargs["label"] for c in pid.call_args_list],
                         [gc.WARP_GATE_LABEL])
        self.assertIn("installed but not answering on port 8478", out)
        self.assertNotIn("retired", out)

    def test_status_of_a_legacy_agent_plist_that_is_not_running(self):
        gc = self.gc()
        out, pid = self._status(plists=[gc.LEGACY_LABELS[0]])
        self.assertEqual([c.kwargs["label"] for c in pid.call_args_list],
                         [gc.LEGACY_LABELS[0]])
        self.assertIn("installed but not answering on port 8478", out)
        self.assertIn("retired", out)
        self.assertIn("installed, but sync still writes commands", out)

    def test_status_enabled_without_an_agent_says_to_install_warp_gate(self):
        self.gc()._save_settings(enabled=True)
        out, _ = self._status()
        self.assertIn("no LaunchAgent runs it: warp-gate install", out)

    def test_status_with_nothing_shared(self):
        hub = self.hub_data()
        for server in hub["mcpServers"].values():
            server.pop("shared", None)
        self.hub.write_text(json.dumps(hub))
        out, _ = self._status()
        self.assertIn("no shared servers yet: swe mcp gateway share <server...>", out)


def _env(home: pathlib.Path, path: str = SYSTEM_PATH) -> dict:
    env = os.environ.copy()
    env["HOME"] = str(home)
    env["PATH"] = path
    env["PYTHONPATH"] = str(PROJECT_SRC) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    return env


class GatewayCliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = pathlib.Path(self.tmp.name)
        (self.home / ".swe" / "config").mkdir(parents=True)
        (self.home / ".swe" / "config" / "tools.json").write_text(
            json.dumps({"claude": {"aliases": ["cc"]}}) + "\n")
        self.hub = self.home / ".swe" / "mcp.json"
        self.hub.write_text(json.dumps({"mcpServers": {
            "api": {"command": "node", "args": ["/srv/api.js"], "env": {"TOKEN": "${API_TOKEN}"}},
            "dv__playwright": {"command": "node", "args": ["/srv/pw.js"]},
            "remote": {"url": "https://mcp.example.com/mcp"},
            "old": {"url": "https://old.example.com/sse", "type": "sse"},
            "signin": {"url": "https://signin.example.com/mcp", "oauth": {"clientId": "x"}},
            "both": {"command": "node", "url": "https://both.example.com/mcp"},
        }}) + "\n")
        secrets = self.home / ".swe" / "secrets" / "mcp"
        secrets.mkdir(parents=True)
        (secrets / ".api_keys").write_text("export API_TOKEN='tok'\n")
        self.claude = self.home / ".claude.json"
        self.claude.write_text(json.dumps({"mcpServers": {}}) + "\n")
        self.desktop = self.home / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json"
        self.desktop.parent.mkdir(parents=True)
        self.desktop.write_text(json.dumps({"mcpServers": {}}) + "\n")

    def tearDown(self):
        self.tmp.cleanup()

    def run_mcp(self, *args):
        return subprocess.run([sys.executable, "-m", "swe.mcp", *args], capture_output=True,
                              text=True, env=_env(self.home), timeout=60)

    def hub_data(self):
        return json.loads(self.hub.read_text())

    def enable(self, port=9100):
        data = self.hub_data()
        data["gateway"] = {"enabled": True, "port": port}
        self.hub.write_text(json.dumps(data) + "\n")

    def test_share_and_unshare(self):
        result = self.run_mcp("gateway", "share", "api")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIs(self.hub_data()["mcpServers"]["api"]["shared"], True)
        self.assertIn("warp-gate install", result.stdout)
        result = self.run_mcp("gateway", "unshare", "api")
        self.assertEqual(result.returncode, 0)
        self.assertNotIn("shared", self.hub_data()["mcpServers"]["api"])

    def test_share_takes_a_hosted_service_warp_gate_serves(self):
        self.enable()
        result = self.run_mcp("gateway", "share", "remote", "--json")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIs(self.hub_data()["mcpServers"]["remote"]["shared"], True)
        self.assertEqual(json.loads(result.stdout)["data"]["sync"],
                         "swe mcp sync swe --all --only=remote --gateway-only")
        # And sync then points the harness at the gateway, not the vendor.
        result = self.run_mcp("sync", "swe", "claude", "--only=remote", "--force")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(json.loads(self.claude.read_text())["mcpServers"]["remote"]["url"],
                         "http://127.0.0.1:9100/mcp/remote")

    def test_share_refuses_a_url_entry_warp_gate_does_not_serve(self):
        result = self.run_mcp("gateway", "share", "old", "signin")
        self.assertEqual(result.returncode, 1)
        self.assertIn("old uses the old SSE transport; warp-gate serves only streamable HTTP",
                      result.stderr)
        self.assertIn("signin needs an OAuth sign-in that warp-gate does not run for it yet: "
                      "sign in with warp-gate login signin", result.stderr)
        hub = self.hub_data()["mcpServers"]
        self.assertNotIn("shared", hub["old"])
        self.assertNotIn("shared", hub["signin"])

    def test_share_takes_a_url_entry_warp_gate_signs_in_to(self):
        data = self.hub_data()
        data["gateway"] = {"services": {"signin": {"auth": "oauth"}}}
        self.hub.write_text(json.dumps(data) + "\n")
        result = self.run_mcp("gateway", "share", "signin")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIs(self.hub_data()["mcpServers"]["signin"]["shared"], True)

    def test_share_refusals(self):
        result = self.run_mcp("gateway", "share", "nope")
        self.assertEqual(result.returncode, 1)
        self.assertIn("not in the hub: nope", result.stderr)
        result = self.run_mcp("gateway", "share", "api", "both")
        self.assertEqual(result.returncode, 1)
        self.assertIn("cannot share: both has both a command and a url", result.stderr)
        self.assertNotIn("shared", self.hub_data()["mcpServers"]["api"])
        result = self.run_mcp("gateway", "share", "dv__playwright")
        self.assertEqual(result.returncode, 1)
        self.assertIn("--force", result.stderr)
        self.assertNotIn("shared", self.hub_data()["mcpServers"]["dv__playwright"])
        result = self.run_mcp("gateway", "share", "dv__playwright", "--force")
        self.assertEqual(result.returncode, 0)

    def test_sync_writes_the_gateway_url_only_once_it_is_enabled(self):
        self.run_mcp("gateway", "share", "api")
        result = self.run_mcp("sync", "quiver", "claude", "--no-interactive")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        api = json.loads(self.claude.read_text())["mcpServers"]["api"]
        self.assertEqual(api["command"], "node")
        self.enable()
        result = self.run_mcp("sync", "quiver", "claude", "claude-desktop", "--no-interactive",
                              "--force", "--json")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        report = {t["name"]: t for t in json.loads(result.stdout)["data"]["targets"]}
        self.assertEqual(report["claude"]["via_gateway"], ["api"])
        claude = json.loads(self.claude.read_text())["mcpServers"]
        self.assertEqual(claude["api"], {"type": "http", "url": "http://127.0.0.1:9100/mcp/api"})
        self.assertEqual(claude["dv__playwright"]["command"], "node")
        # Claude Desktop takes no URL server, so it keeps the command.
        desktop = json.loads(self.desktop.read_text())["mcpServers"]
        self.assertEqual(desktop["api"]["env"], {"TOKEN": "tok"})

    def test_discover_and_list_read_the_gateway_url_as_the_hub_server(self):
        self.run_mcp("gateway", "share", "api")
        self.enable()
        self.run_mcp("sync", "quiver", "claude", "claude-desktop", "--no-interactive", "--force")
        result = self.run_mcp("discover", "--json")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        findings = json.loads(result.stdout)["data"]["findings"]
        self.assertNotIn("api", [f["name"] for f in findings])
        result = self.run_mcp("list", "--json")
        servers = json.loads(result.stdout)["data"]["servers"]
        api = next(s for s in servers if s["name"] == "api")
        self.assertEqual(sorted(api["harnesses"]), ["claude", "claude-desktop"])
        self.assertFalse(api["conflict"])

    def test_discover_apply_keeps_the_flag_on_a_real_edit(self):
        self.run_mcp("gateway", "share", "api")
        self.claude.write_text(json.dumps({"mcpServers": {
            "api": {"command": "node", "args": ["/srv/api-v2.js"], "env": {"TOKEN": "tok"}}}}) + "\n")
        result = self.run_mcp("discover", "--apply")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        api = self.hub_data()["mcpServers"]["api"]
        self.assertEqual(api["args"], ["/srv/api-v2.js"])
        self.assertIs(api["shared"], True)

    def test_status_json_lists_shared_servers(self):
        self.run_mcp("gateway", "share", "api")
        self.enable(port=1)  # nothing listens there
        result = self.run_mcp("gateway", "status", "--json")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        data = json.loads(result.stdout)["data"]
        self.assertEqual(data["port"], 1)
        self.assertFalse(data["reachable"])
        self.assertEqual([(r["name"], r["state"], r["url"]) for r in data["servers"]],
                         [("api", "down", "http://127.0.0.1:1/mcp/api")])

    def test_serve_stays_warp_gates_own_command(self):
        result = self.run_mcp("gateway", "serve")
        self.assertEqual(result.returncode, 1)
        self.assertIn("Unknown gateway command: serve", result.stdout)


class GatewaySettingsSaveTest(unittest.TestCase):
    setUp = GatewayCommandsInProcessTest.setUp
    tearDown = GatewayCommandsInProcessTest.tearDown
    hub_data = GatewayCommandsInProcessTest.hub_data

    def test_a_save_changes_only_the_keys_it_sets(self):
        from swe.mcp import gateway_commands as gc

        data = self.hub_data()
        data["gateway"] = {"enabled": False, "port": 9100, "mode": "single", "idle_minutes": 5,
                           "token": True, "services": {"api": {"expose": "listed"}},
                           "from_a_later_warp_gate": [1]}
        self.hub.write_text(json.dumps(data))
        self.assertEqual(gc._save_settings(enabled=True),
                         {"enabled": True, "port": 9100, "mode": "single", "oauth": []})
        self.assertEqual(self.hub_data()["gateway"],
                         {"enabled": True, "port": 9100, "mode": "single", "idle_minutes": 5,
                          "token": True, "services": {"api": {"expose": "listed"}},
                          "from_a_later_warp_gate": [1]})
        self.assertEqual(sorted(self.hub_data()["mcpServers"]),
                         ["api", "dv__playwright", "nokey", "web"])

    def test_a_first_save_writes_no_key_nobody_set(self):
        from swe.mcp import gateway_commands as gc

        self.assertEqual(gc._save_settings(mode="single"),
                         {"enabled": False, "port": gateway.DEFAULT_PORT, "mode": "single",
                          "oauth": []})
        self.assertEqual(self.hub_data()["gateway"], {"mode": "single"})
        # A gateway key that is not an object is replaced, not merged into.
        data = self.hub_data()
        data["gateway"] = "on"
        self.hub.write_text(json.dumps(data))
        gc._save_settings(enabled=True)
        self.assertEqual(self.hub_data()["gateway"], {"enabled": True})


class WarpGateCommandsTest(unittest.TestCase):
    """services, tools, set, mode, install and uninstall against the fake
    warp-gate: what swe passes it, and what swe prints from what it says."""

    def setUp(self):
        from swe.mcp import cli as mcp_cli

        GatewayCommandsInProcessTest.setUp(self)
        self.gate_path, self.work = fake_gate(self.home)
        self.claude = self.home / ".claude.json"
        self.cursor = self.home / ".cursor" / "mcp.json"
        self.desktop = self.home / "desktop.json"
        config_map = {
            "claude": {"path": self.claude, "key": "mcpServers", "label": "Claude Code",
                       "format": "claude"},
            "claude-desktop": {"path": self.desktop, "key": "mcpServers",
                               "label": "Claude Desktop", "local_only": True},
            "cursor": {"path": self.cursor, "key": "mcpServers", "label": "Cursor"},
            "codex": {"path": self.home / ".codex" / "config.toml", "key": "mcp_servers",
                      "label": "Codex", "format": "standard", "io_type": "toml_region"},
        }
        for p in (patch.dict(os.environ, {"PATH": self.gate_path,
                                          "FAKE_WARP_GATE_DIR": str(self.work)}),
                  patch.object(mcp_cli, "MCP_CONFIG_MAP", config_map),
                  patch.object(mcp_cli, "load_registry",
                               return_value={"claude": {"aliases": ["cc"]}, "cursor": {}})):
            p.start()
            self.addCleanup(p.stop)

    tearDown = GatewayCommandsInProcessTest.tearDown
    run_cmd = GatewayCommandsInProcessTest.run_cmd
    hub_data = GatewayCommandsInProcessTest.hub_data

    def calls(self):
        return gate_calls(self.work)

    def reply(self, sub, **reply):
        (self.work / "reply.json").write_text(json.dumps({sub: reply}))

    def set_gateway(self, **keys):
        data = self.hub_data()
        data["gateway"] = keys
        self.hub.write_text(json.dumps(data))

    def manifest_arg(self):
        return f"--manifest={self.hub}"

    # -- services ---------------------------------------------------------

    def test_services_json_is_warp_gates_data_plus_a_row_per_harness(self):
        self.claude.write_text(json.dumps({"mcpServers": {
            "warp-gate": {"type": "http", "url": "http://127.0.0.1:8478/mcp"},
            "api": {"type": "http", "url": "http://127.0.0.1:8478/mcp/api"}}}))
        self.desktop.write_text(json.dumps({"mcpServers": {
            "warp-gate": {"url": "http://127.0.0.1:8478/mcp"}}}))
        data = self.hub_data()
        data["swe"] = {"disabled": {"cursor": ["warp-gate", "api"], "claude": ["api"]}}
        self.hub.write_text(json.dumps(data))
        code, out, err = self.run_cmd("services", "--json")
        self.assertEqual((code, err), (0, ""))
        document = json.loads(out)
        self.assertEqual(document["schema"], 1)
        got = document["data"]
        captured = json.loads((CAPTURED / "services-output.json").read_text())["data"]
        # swe adds the host of a hub entry reached at a URL, and nothing else.
        captured["services"] = [{**row, "host": "mcp.example.com"} if row["id"] == "web" else row
                                for row in captured["services"]]
        self.assertIn("web", [row["id"] for row in captured["services"]])
        self.assertEqual({k: v for k, v in got.items() if k != "connected"}, captured)
        self.assertEqual(got["connected"], [
            {"harness": "claude", "connected": True, "supported": True,
             "why_not": None, "off": False},
            # Its file holds the entry, but a config that takes local
            # servers only cannot use one: never connected.
            {"harness": "claude-desktop", "connected": False, "supported": False,
             "why_not": "local servers only", "off": False},
            {"harness": "cursor", "connected": False, "supported": True,
             "why_not": None, "off": True},
            {"harness": "codex", "connected": False, "supported": True,
             "why_not": None, "off": False},
        ])
        self.assertEqual(self.calls(), [["services", "--json", self.manifest_arg()]])

    def test_a_per_server_url_or_another_server_named_warp_gate_is_not_connected(self):
        from swe.mcp import gateway_commands as gc

        self.claude.write_text(json.dumps({"mcpServers": {
            "warp-gate": {"command": "warp-gate", "args": ["bridge"]}}}))
        self.cursor.parent.mkdir()
        self.cursor.write_text(json.dumps({"mcpServers": {
            "warp-gate": {"url": "https://gate.example.com/mcp"},
            "api": {"url": "http://127.0.0.1:8478/mcp"}}}))
        rows = {row["harness"]: row["connected"] for row in gc.connection_rows()}
        self.assertEqual(rows, {"claude": False, "claude-desktop": False,
                                "cursor": False, "codex": False})

    def test_services_text_is_warp_gates_own_then_the_harnesses(self):
        self.claude.write_text(json.dumps({"mcpServers": {
            "warp-gate": {"type": "http", "url": "http://127.0.0.1:8478/mcp"}}}))
        data = self.hub_data()
        data["swe"] = {"disabled": {"cursor": ["warp-gate"]}}
        self.hub.write_text(json.dumps(data))
        code, out, _ = self.run_cmd("services")
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith((CAPTURED / "services-output.txt").read_text()))
        tail = out[len((CAPTURED / "services-output.txt").read_text()):]
        self.assertIn("Harnesses", tail)
        self.assertRegex(tail, r"claude +\S*connected")
        self.assertRegex(tail, r"claude-desktop +\S*cannot connect: local servers only")
        self.assertRegex(tail, r"cursor +\S*not connected, switched off")
        self.assertRegex(tail, r"codex +\S*not connected\S*\n")
        self.assertEqual(self.calls(), [["services", self.manifest_arg()]])

    def test_services_takes_no_argument(self):
        code, out, _ = self.run_cmd("services", "pd__notion")
        self.assertEqual(code, 1)
        self.assertIn("swe mcp gateway services [--json]", out)
        self.assertEqual(self.calls(), [])

    # -- tools ------------------------------------------------------------

    def test_tools_json_is_warp_gates_data(self):
        code, out, err = self.run_cmd("tools", "pd__notion", "--json")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(json.loads(out), json.loads((CAPTURED / "tools-output.json").read_text()))
        code, out, _ = self.run_cmd("tools", "--refresh", "pd__notion", "--schemas", "--json")
        self.assertEqual(code, 0)
        code, out, _ = self.run_cmd("tools", "pd__notion")
        self.assertEqual((code, out), (0, (CAPTURED / "tools-output.txt").read_text()))
        self.assertEqual(self.calls(), [
            ["tools", "pd__notion", "--json", self.manifest_arg()],
            ["tools", "pd__notion", "--json", "--refresh", "--schemas", self.manifest_arg()],
            ["tools", "pd__notion", self.manifest_arg()]])

    def test_tools_for_an_unknown_id_passes_warp_gates_refusal_on(self):
        code, out, err = self.run_cmd("tools", "ghost", "--json")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("not in the manifest: ghost", err)
        code, out, err = self.run_cmd("tools", "ghost")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("not in the manifest: ghost", err)

    def test_a_failed_refresh_still_prints_its_document_and_exits_1(self):
        failed = {"schema": 1, "data": {"service": "pd__notion", "indexed_at": None,
                                        "tools": None, "stale": False,
                                        "error": "no value for MCP_NOTION_TOKEN"}}
        self.reply("tools", stdout=json.dumps(failed), code=1)
        code, out, _ = self.run_cmd("tools", "pd__notion", "--refresh", "--json")
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out), failed)

    def test_tools_usage(self):
        for args in ((), ("a", "b"), ("pd__notion", "--port=1"), ("--refresh",)):
            code, out, _ = self.run_cmd("tools", *args)
            self.assertEqual(code, 1, args)
            self.assertIn("swe mcp gateway tools <id>", out)
        code, out, err = self.run_cmd("tools", "--json")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("swe mcp gateway tools <id>", err)
        self.assertEqual(self.calls(), [])

    # -- set --------------------------------------------------------------

    def test_set_runs_warp_gate_set_and_prints_what_was_asked(self):
        self.set_gateway(enabled=True, port=9100, idle_minutes=5)
        code, out, err = self.run_cmd("set", "pd__notion", "--expose=listed", "--json")
        self.assertEqual(code, 0, err)
        # What warp-gate reports, its defaults filled in. In per_server mode
        # an expose change writes no allow rule, so no sync has to follow.
        self.assertEqual(json.loads(out),
                         {"schema": 1, "data": {"service": "pd__notion", "expose": "listed",
                                                "reads": "allow", "writes": "ask",
                                                "changed": ["expose"], "sync": None}})
        self.assertEqual(self.hub_data()["gateway"],
                         {"enabled": True, "port": 9100, "idle_minutes": 5,
                          "services": {"pd__notion": {"expose": "listed"}}})
        code, out, _ = self.run_cmd("set", "--expose=on_demand", "pd__notion")
        self.assertEqual((code, out), (0, "pd__notion: on_demand\n"))
        self.assertEqual(self.calls(), [
            ["set", "pd__notion", "--expose=listed", "--json", self.manifest_arg()],
            ["set", "pd__notion", "--expose=on_demand", self.manifest_arg()]])

    def test_set_reads_and_writes_names_the_sync_that_writes_the_allow_rules(self):
        self.set_gateway(enabled=True, port=9100, mode="per_server")
        code, out, err = self.run_cmd("set", "pd__notion", "--reads=ask", "--writes=allow",
                                      "--json")
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["data"],
                         {"service": "pd__notion", "expose": "on_demand", "reads": "ask",
                          "writes": "allow", "changed": ["reads", "writes"],
                          "sync": "swe mcp sync swe --all --gateway-only"})
        self.assertEqual(self.hub_data()["gateway"]["services"],
                         {"pd__notion": {"reads": "ask", "writes": "allow"}})
        self.assertEqual(self.calls()[-1], ["set", "pd__notion", "--reads=ask",
                                            "--writes=allow", "--json", self.manifest_arg()])
        # Asking for what is already set changes nothing, so nothing follows.
        code, out, _ = self.run_cmd("set", "pd__notion", "--reads=ask", "--json")
        self.assertEqual(json.loads(out)["data"]["changed"], [])
        self.assertIsNone(json.loads(out)["data"]["sync"])
        # Nor does writing down the value a service already had by default.
        code, out, _ = self.run_cmd("set", "pd__notion", "--expose=on_demand", "--json")
        self.assertEqual((json.loads(out)["data"]["changed"], json.loads(out)["data"]["sync"]),
                         ([], None))
        code, out, _ = self.run_cmd("set", "pd__notion", "--writes=off")
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith("pd__notion: writes off\n"), out)
        self.assertIn("bring the harness allow rules in line: swe mcp sync swe --all "
                      "--gateway-only", out)

    def test_set_expose_in_single_mode_names_the_sync(self):
        # A listed service's tools get allow rules by name on the one
        # warp-gate entry, so in single mode expose matters to sync too.
        self.set_gateway(enabled=True, port=9100, mode="single")
        code, out, _ = self.run_cmd("set", "pd__notion", "--expose=listed", "--json")
        self.assertEqual(json.loads(out)["data"]["sync"], "swe mcp sync swe --all --gateway-only")

    def test_set_json_from_a_warp_gate_that_reports_expose_alone(self):
        self.set_gateway(enabled=True, port=9100,
                         services={"pd__notion": {"reads": "ask"}})
        self.reply("set", stdout=json.dumps({"schema": 1, "data": {"id": "pd__notion",
                                                                   "expose": "listed"}}))
        code, out, _ = self.run_cmd("set", "pd__notion", "--expose=listed", "--json")
        self.assertEqual(code, 0)
        data = json.loads(out)["data"]
        self.assertEqual((data["expose"], data["reads"], data["writes"]),
                         ("listed", "ask", "ask"))

    def test_set_with_the_gateway_off_names_no_sync(self):
        self.set_gateway(enabled=False, port=9100)
        code, out, _ = self.run_cmd("set", "pd__notion", "--reads=off", "--json")
        self.assertEqual((code, json.loads(out)["data"]["changed"]), (0, ["reads"]))
        self.assertIsNone(json.loads(out)["data"]["sync"])
        code, out, _ = self.run_cmd("set", "pd__notion", "--writes=allow")
        self.assertTrue(out.startswith("pd__notion: writes allow\n"), out)
        self.assertIn("the gateway is off, so sync writes no allow rules for it yet", out)
        self.assertNotIn("swe mcp sync", out)

    def test_set_says_it_worked_when_warp_gate_says_nothing(self):
        self.reply("set", code=0)
        code, out, _ = self.run_cmd("set", "pd__notion", "--expose=on_demand")
        self.assertEqual((code, out), (0, "pd__notion: on demand\n"))
        code, out, _ = self.run_cmd("set", "pd__notion", "--expose=listed", "--reads=ask")
        self.assertEqual((code, out), (0, "pd__notion: listed, reads ask\n"))

    def test_set_refuses_before_running_anything(self):
        usage = "swe mcp gateway set <id> [--expose=on_demand|listed] [--reads=allow|ask|off]"
        for args, said in ((("pd__notion",), usage),
                           (("--expose=listed",), usage),
                           (("a", "b", "--expose=listed"), usage),
                           (("pd__notion", "--expose=listed", "--force"), usage),
                           (("pd__notion", "--expose"), "write it as --expose=<value>"),
                           (("pd__notion", "--writes"), "write it as --writes=<value>"),
                           (("pd__notion", "--expose=always"),
                            "--expose takes on_demand or listed, not 'always'"),
                           (("pd__notion", "--reads=yes"),
                            "--reads takes allow, ask or off, not 'yes'"),
                           (("pd__notion", "--reads=ask", "--writes=never"),
                            "--writes takes allow, ask or off, not 'never'")):
            code, out, _ = self.run_cmd("set", *args)
            self.assertEqual(code, 1, args)
            self.assertIn(said, out, args)
        self.assertEqual(self.calls(), [])

    def test_set_passes_warp_gates_refusal_on(self):
        self.reply("set", stderr="not in the manifest: ghost\n", code=1)
        code, out, err = self.run_cmd("set", "ghost", "--expose=listed", "--json")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("not in the manifest: ghost", err)
        # Without --json a refusal is printed where swe prints the rest.
        code, out, err = self.run_cmd("set", "ghost", "--reads=ask")
        self.assertEqual(code, 1)
        self.assertIn("not in the manifest: ghost", out + err)

    def test_set_against_a_warp_gate_without_reads_says_to_update_it(self):
        self.reply("set", code=2, stderr="usage: warp-gate [-h]\nwarp-gate: error: "
                                         "unrecognized arguments: --reads=ask\n")
        for extra in ((), ("--json",)):
            code, out, err = self.run_cmd("set", "pd__notion", "--reads=ask", *extra)
            self.assertEqual(code, 1, extra)
            self.assertIn("the warp-gate on PATH does not take --reads=ask for `set`: update "
                          "warp-gate", out + err, extra)
        self.assertEqual(out, "")

    # -- mode -------------------------------------------------------------

    def test_mode_prints_and_writes_through_warp_gate(self):
        self.set_gateway(enabled=False, port=9100, idle_minutes=5)
        code, out, _ = self.run_cmd("mode")
        self.assertEqual((code, out), (0, "per_server\n"))
        code, out, _ = self.run_cmd("mode", "--json")
        self.assertEqual(json.loads(out), {"schema": 1, "data": {
            "mode": "per_server", "changed": False, "sync": None}})
        # Off, the mode changes nothing sync writes: no sync has to follow.
        code, out, _ = self.run_cmd("mode", "single", "--json")
        self.assertEqual(json.loads(out)["data"],
                         {"mode": "single", "changed": True, "sync": None})
        self.assertEqual(self.hub_data()["gateway"],
                         {"enabled": False, "port": 9100, "idle_minutes": 5, "mode": "single"})
        code, out, _ = self.run_cmd("mode", "single")
        self.assertIn("mode: single  (one warp-gate entry per harness)", out)
        self.assertIn("the gateway is off", out)
        self.assertEqual(self.calls(), [
            ["mode", "--json", self.manifest_arg()], ["mode", "--json", self.manifest_arg()],
            ["mode", "single", "--json", self.manifest_arg()],
            ["mode", "single", "--json", self.manifest_arg()]])

    def test_a_mode_write_with_the_gateway_on_names_the_sync_that_has_to_follow(self):
        self.set_gateway(enabled=True, mode="single")
        code, out, _ = self.run_cmd("mode", "single", "--json")
        # Already single: nothing was written, but the harness files may
        # still be behind, so the sync is named all the same.
        self.assertEqual(json.loads(out)["data"],
                         {"mode": "single", "changed": False,
                          "sync": "swe mcp sync swe --all --gateway-only"})
        code, out, _ = self.run_cmd("mode", "per_server")
        self.assertEqual(code, 0)
        self.assertIn("mode: per_server  (one entry per shared server)", out)
        self.assertIn("swe mcp sync swe --all --gateway-only", out)
        self.assertEqual(self.hub_data()["gateway"], {"enabled": True, "mode": "per_server"})
        code, out, _ = self.run_cmd("mode", "--json")
        self.assertEqual(json.loads(out)["data"],
                         {"mode": "per_server", "changed": False, "sync": None})

    def test_mode_usage(self):
        for args in (("both",), ("single", "per_server"), ("--force",)):
            code, out, _ = self.run_cmd("mode", *args)
            self.assertEqual(code, 1, args)
            self.assertIn("swe mcp gateway mode [per_server|single]", out)
        self.assertEqual(self.calls(), [])

    # -- install / uninstall ----------------------------------------------

    def test_install_and_uninstall_run_warp_gates_and_report_the_settings(self):
        self.set_gateway(mode="single", idle_minutes=5)
        code, out, err = self.run_cmd("install", "--json")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out), {"schema": 1, "data": {
            "enabled": True, "port": 8478, "mode": "single",
            "sync": "swe mcp sync swe --all --gateway-only"}})
        self.assertIn("installed /tmp/fake/com.starship-terminal.warp-gate.plist", err)
        self.assertEqual(self.hub_data()["gateway"],
                         {"mode": "single", "idle_minutes": 5, "enabled": True, "port": 8478})
        # Harnesses still hold gateway entries, so a sync has to follow.
        code, out, _ = self.run_cmd("uninstall", "--json")
        self.assertEqual(json.loads(out)["data"],
                         {"enabled": False, "port": 8478, "mode": "single",
                          "sync": "swe mcp sync swe --all --gateway-only"})
        # It was already off: nothing to bring in line.
        code, out, _ = self.run_cmd("uninstall", "--json")
        self.assertEqual(json.loads(out)["data"]["sync"], None)
        code, out, _ = self.run_cmd("install")
        self.assertEqual(code, 0)
        self.assertIn("point harnesses at it: swe mcp sync swe --all --force", out)
        code, out, _ = self.run_cmd("uninstall")
        self.assertIn("stopped the gateway", out)
        self.assertEqual(self.calls(), [["install", self.manifest_arg()],
                                        ["uninstall", self.manifest_arg()],
                                        ["uninstall", self.manifest_arg()],
                                        ["install", self.manifest_arg()],
                                        ["uninstall", self.manifest_arg()]])

    def test_a_failed_install_exits_1_with_warp_gates_reason(self):
        self.reply("install", stderr="launchctl could not load the gateway: boom\n", code=1)
        code, out, err = self.run_cmd("install", "--json")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("launchctl could not load the gateway: boom", err)
        self.reply("install", code=3)
        code, out, err = self.run_cmd("install")
        self.assertEqual(code, 1)
        self.assertIn("warp-gate install exited with status 3", err)

    def test_install_takes_no_argument(self):
        for verb in ("install", "uninstall"):
            code, out, _ = self.run_cmd(verb, "--port=9100")
            self.assertEqual(code, 1)
            self.assertIn(f"swe mcp gateway {verb} [--json]", out)
        self.assertEqual(self.calls(), [])

    # -- a warp-gate that is missing, old or broken -----------------------

    COMMANDS = (("services",), ("tools", "pd__notion"), ("set", "pd__notion", "--expose=listed"),
                ("mode",), ("mode", "single"), ("install",), ("uninstall",),
                ("add", "so__hn"), ("update", "pd__notion"))

    # -- add / update -----------------------------------------------------

    def test_add_passes_the_catalogue_id_on_and_names_the_sync(self):
        code, out, err = self.run_cmd("add", "so__hn", "--json")
        self.assertEqual(code, 0, out + err)
        data = json.loads(out)["data"]
        self.assertEqual(data, {
            "id": "so__hn", "source": "builtin", "on": True,
            "keys": [{"name": "MCP_HN_TOKEN", "saved": False}],
            "dir": "/srv/checkouts/mcp-hn",
            "sync": "swe mcp sync swe --all --only=so__hn --force"})
        self.assertEqual(self.calls(), [["add", "so__hn", "--json", self.manifest_arg()]])
        # warp-gate wrote the entry; swe wrote nothing of its own.
        self.assertIs(self.hub_data()["mcpServers"]["so__hn"]["shared"], True)
        # Its progress lines stay off stdout, which holds one document.
        self.assertIn("cloning", err)
        code, out, _ = self.run_cmd("add", "so__reddit", "--force", "--json")
        self.assertEqual(code, 0)
        self.assertEqual(self.calls()[-1],
                         ["add", "so__reddit", "--force", "--json", self.manifest_arg()])

    def test_a_failed_add_exits_1_with_the_step_and_the_log_and_no_document(self):
        before = self.hub.read_text()
        said = ("add so__hn: the build failed (npm install, exit 1). The hub is as it was. "
                "Log: ~/.warp-gate/logs/add-so__hn.log\n")
        self.reply("add", stderr=said, code=1)
        code, out, err = self.run_cmd("add", "so__hn", "--json")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("the build failed", err)
        self.assertIn("~/.warp-gate/logs/add-so__hn.log", err)
        self.assertEqual(self.hub.read_text(), before)
        # A document beside a failing status is still a failure.
        self.reply("add", stdout=json.dumps({"schema": 1, "data": {"id": "so__hn"}}), code=1)
        code, out, err = self.run_cmd("add", "so__hn", "--json")
        self.assertEqual((code, out), (1, ""))

    def test_add_and_update_refuse_a_schema_this_swe_does_not_read(self):
        for sub in ("add", "update"):
            with self.subTest(sub=sub):
                self.reply(sub, stdout=json.dumps({"schema": 2, "data": {"id": "so__hn"}}))
                code, out, err = self.run_cmd(sub, "so__hn", "--json")
                self.assertEqual((code, out), (1, ""))
                self.assertIn("printed schema 2; this swe reads schema 1", err)

    def test_add_without_json_prints_the_sync_after_warp_gates_own_output(self):
        code, out, err = self.run_cmd("add", "so__hn")
        self.assertEqual(code, 0, out + err)
        self.assertIn("swe mcp sync swe --all --only=so__hn --force", out)
        self.reply("add", code=1)
        code, out, _ = self.run_cmd("add", "so__hn")
        self.assertEqual(code, 1)
        self.assertNotIn("swe mcp sync", out)

    def test_the_named_sync_selects_only_the_names_it_is_given(self):
        from swe.mcp.gateway_commands import sync_command

        self.assertEqual(sync_command(["a", "b"]), "swe mcp sync swe --all --only=a,b --force")
        self.assertEqual(sync_command(["x*", "y?", "z[1]"]),
                         "swe mcp sync swe --all --only=x[*],y[?],z[[]1] --force")
        # A comma cannot be escaped in --only: the sync is not narrowed.
        self.assertEqual(sync_command(["a,b"]), "swe mcp sync swe --all --force")
        self.assertEqual(sync_command(["a"], gateway_only=True),
                         "swe mcp sync swe --all --only=a --gateway-only")
        # A name --only cannot hold: only the full sync hands it back.
        self.assertEqual(sync_command(["a,b"], gateway_only=True), "swe mcp sync swe --all --force")
        self.assertEqual(sync_command([], gateway_only=True), "swe mcp sync swe --all --force")
        self.assertEqual(sync_command([]), "swe mcp sync swe --all --force")

    def test_add_takes_one_catalogue_id_and_nothing_of_the_custom_form(self):
        before = self.hub.read_text()
        for args in ((), ("a", "b"), ("so__hn", "--off"), ("--name=mine", "--command=node"),
                     ("so__hn", "--key=K")):
            code, out, err = self.run_cmd("add", *args, "--json")
            self.assertEqual((code, out), (1, ""), args)
            self.assertIn("swe mcp gateway add <catalogue id> [--force] [--no-sign-in] "
                          "[--no-browser] [--json]", err, args)
        self.assertEqual(self.calls(), [])
        self.assertEqual(self.hub.read_text(), before)

    def test_update_passes_the_result_on(self):
        code, out, err = self.run_cmd("update", "pd__notion", "--json")
        self.assertEqual(code, 0, out + err)
        self.assertEqual(json.loads(out)["data"], {
            "id": "pd__notion", "dir": "/srv/checkouts/mcp-notion", "ref": "main",
            "commit": "0a1b2c3d4e5f", "previous": "f5e4d3c2b1a0", "changed": True,
            "restarted": True, "tools": 3, "error": None})
        self.assertEqual(self.calls(), [["update", "pd__notion", "--json", self.manifest_arg()]])
        self.reply("update", stderr="pd__notion: local changes in its checkout\n", code=1)
        code, out, err = self.run_cmd("update", "pd__notion", "--json")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("local changes in its checkout", err)
        for args in ((), ("a", "b"), ("pd__notion", "--port=1")):
            code, out, err = self.run_cmd("update", *args, "--json")
            self.assertEqual((code, out), (1, ""), args)
            self.assertIn("swe mcp gateway update <id> [--json]", err, args)

    def test_add_and_update_get_the_build_timeout_and_a_live_terminal(self):
        from swe.mcp import gateway_commands as gc

        seen = []
        real = subprocess.run

        def run(cmd, **kwargs):
            seen.append((cmd[1], kwargs["timeout"], "capture_output" in kwargs))
            return real(cmd, **kwargs)

        with patch.object(gc.subprocess, "run", side_effect=run):
            # add --json is relayed (no deadline of swe's own; warp-gate
            # bounds each build step), so a sign-in it runs shows its
            # address as it happens: no subprocess.run for it.
            code, out, _ = self.run_cmd("add", "so__hn", "--json")
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(out)["data"]["id"], "so__hn")
            self.run_cmd("update", "pd__notion", "--json")
            # Without --json the output is warp-gate's own, as it comes:
            # a clone and a build take minutes.
            code, _, _ = self.run_cmd("add", "so__x")
            self.assertEqual(code, 0)
            self.reply("update", code=1)
            code, _, _ = self.run_cmd("update", "pd__notion")
            self.assertEqual(code, 1)
        self.assertEqual(seen, [("update", 1800, True), ("add", 1800, False), ("update", 1800, False)])

    # -- share --json -----------------------------------------------------

    def test_share_and_unshare_json_name_what_changed_and_the_sync(self):
        self.set_gateway(enabled=True)
        code, out, err = self.run_cmd("share", "api", "--json")
        self.assertEqual(code, 0, out + err)
        # kept_off (G39): what the share turned off, {} outside single mode.
        self.assertEqual(json.loads(out)["data"], {
            "action": "share", "changed": ["api"], "kept_off": {},
            "sync": "swe mcp sync swe --all --only=api --gateway-only"})
        self.assertIs(self.hub_data()["mcpServers"]["api"]["shared"], True)
        code, out, _ = self.run_cmd("share", "api", "--json")
        self.assertEqual(json.loads(out)["data"],
                         {"action": "share", "changed": [], "kept_off": {}, "sync": None})
        # With the gateway off no harness file is behind.
        self.set_gateway(enabled=False)
        code, out, _ = self.run_cmd("unshare", "api", "--json")
        self.assertEqual(json.loads(out)["data"],
                         {"action": "unshare", "changed": ["api"], "kept_off": {},
                          "sync": None})
        self.assertNotIn("shared", self.hub_data()["mcpServers"]["api"])
        # A stateful-looking server is still refused without --force.
        code, out, err = self.run_cmd("share", "dv__playwright", "--json")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("keeps state per session", err)
        # A refusal prints no document.
        code, out, err = self.run_cmd("share", "ghost", "--json")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("not in the hub: ghost", err)
        code, out, err = self.run_cmd("share", "--json")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("swe mcp gateway share <server...> [--json]", err)
        # share never runs warp-gate.
        self.assertEqual(self.calls(), [])

    def test_each_command_says_so_and_exits_1_when_warp_gate_is_not_on_path(self):
        before = self.hub.read_text()
        with patch.dict(os.environ, {"PATH": str(self.home / "nothing-here")}):
            for args in self.COMMANDS:
                code, out, err = self.run_cmd(*args)
                self.assertEqual(code, 1, args)
                self.assertIn("warp-gate is not on PATH", out, args)
                self.assertIn("install it, then run this again", out, args)
                code, out, err = self.run_cmd(*args, "--json")
                self.assertEqual((code, out), (1, ""), args)
                self.assertIn("warp-gate is not on PATH", err, args)
        self.assertEqual(self.calls(), [])
        self.assertEqual(self.hub.read_text(), before)

    def test_a_warp_gate_too_old_for_the_command_is_named_as_that(self):
        usage = ("usage: warp-gate [-h] {serve,status,share,unshare,install,uninstall,doctor} ...\n"
                 "warp-gate: error: argument command: invalid choice: 'services' "
                 "(choose from serve, status)\n")
        self.reply("services", stderr=usage, code=2)
        for args in (("services",), ("services", "--json")):
            code, out, err = self.run_cmd(*args)
            self.assertEqual(code, 1)
            self.assertIn("the warp-gate on PATH has no `services` command: update warp-gate",
                          out + err)
            self.assertNotIn("usage:", out + err)
        self.reply("set", stderr=usage.replace("services", "set"), code=2)
        code, out, _ = self.run_cmd("set", "pd__notion", "--expose=listed")
        self.assertEqual(code, 1)
        self.assertIn("has no `set` command", out)

    def test_output_that_is_not_the_document_is_a_failure(self):
        for stdout, said in (("not json", "not json"), ("[1]", "[1]"), ('{"schema": 1}', "schema"),
                             ('{"schema": 1, "data": [1]}', "data"),
                             ("", "warp-gate services exited with status 0")):
            self.reply("services", stdout=stdout)
            code, out, err = self.run_cmd("services", "--json")
            self.assertEqual((code, out), (1, ""), stdout)
            self.assertIn(said, err, stdout)
        self.reply("mode", stdout=json.dumps({"schema": 2, "data": {"mode": "single"}}))
        code, out, err = self.run_cmd("mode", "--json")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("printed schema 2; this swe reads schema 1", err)
        self.reply("mode", stdout=json.dumps({"schema": 1, "data": {"mode": "single"}}), code=1)
        code, out, err = self.run_cmd("mode", "--json")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("warp-gate mode exited with status 1", err)

    def test_a_warp_gate_that_hangs_or_cannot_start(self):
        from swe.mcp import gateway_commands as gc

        with patch.object(gc.subprocess, "run",
                          side_effect=subprocess.TimeoutExpired("warp-gate", 60)):
            code, out, _ = self.run_cmd("services")
            self.assertEqual(code, 1)
            self.assertIn("warp-gate services did not finish in 60s", out)
        with patch.object(gc.subprocess, "run", side_effect=PermissionError("denied")):
            code, out, err = self.run_cmd("tools", "pd__notion", "--json")
            self.assertEqual((code, out), (1, ""))
            self.assertIn("could not run", err)
            self.assertIn("denied", err)

    def test_a_refresh_and_an_install_get_the_long_timeout(self):
        from swe.mcp import gateway_commands as gc

        seen = []
        real = subprocess.run

        def run(cmd, **kwargs):
            seen.append((cmd[1], kwargs["timeout"]))
            return real(cmd, **kwargs)

        with patch.object(gc.subprocess, "run", side_effect=run):
            self.run_cmd("tools", "pd__notion", "--json")
            self.run_cmd("tools", "pd__notion", "--refresh", "--json")
            self.run_cmd("install")
        self.assertEqual(seen, [("tools", 60), ("tools", 180), ("install", 180)])

    # -- status -----------------------------------------------------------

    def test_status_json_says_the_mode_the_endpoint_and_where_warp_gate_is(self):
        from swe.mcp import gateway_commands as gc

        self.set_gateway(enabled=True, port=9100, mode="single")
        with patch.object(gc, "_fetch", return_value=None):
            code, out, _ = self.run_cmd("status", "--json")
            data = json.loads(out)["data"]
            self.assertEqual((data["mode"], data["endpoint"]),
                             ("single", "http://127.0.0.1:9100/mcp"))
            self.assertEqual(data["binary"], str(self.home / "bin" / "warp-gate"))
            with patch.dict(os.environ, {"PATH": str(self.home / "nothing-here")}):
                code, out, _ = self.run_cmd("status", "--json")
            self.assertEqual(code, 0)
            self.assertIsNone(json.loads(out)["data"]["binary"])
        self.assertEqual(self.calls(), [])


class GatewayEndToEndTest(unittest.TestCase):
    """``python -m swe.mcp gateway ...`` against a throwaway HOME and the
    fake warp-gate, and the documents the Mac app's contract tests decode.

    Each ``swe-mcp-gateway-*.json`` under the Mac test fixtures is this
    class's output, byte for byte. After a deliberate change to a shape,
    write them again with
    ``SWE_REFRESH_FIXTURES=1 python3 -m unittest tests.test_mcp_gateway.GatewayEndToEndTest``
    and read the diff.
    """

    PORT = 58478  # the scratch port the captured warp-gate output was served on

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = pathlib.Path(self.tmp.name)
        self.path, self.work = fake_gate(self.home)
        (self.home / ".swe" / "config").mkdir(parents=True)
        (self.home / ".swe" / "config" / "tools.json").write_text(json.dumps(
            {"claude": {"aliases": ["cc"]}, "cursor": {"aliases": ["cu"]}}) + "\n")
        self.hub = self.home / ".swe" / "mcp.json"
        self.hub.write_text(json.dumps({
            "gateway": {"enabled": True, "port": self.PORT, "mode": "single",
                        "idle_minutes": 30, "services": {"pd__notion": {"expose": "listed"}}},
            "mcpServers": {
                "pd__notion": {"command": "node", "args": ["/srv/notion.js"],
                               "env": {"NOTION_TOKEN": "${MCP_NOTION_TOKEN}"}, "shared": True},
                "dv__linear": {"command": "node", "args": ["/srv/linear.js"],
                               "env": {"LINEAR_API_KEY": "${MCP_LINEAR_API_KEY}"}, "shared": True},
                "fixture__notes": {"command": "node", "args": ["/srv/notes.js"]},
            },
            "swe": {"disabled": {"cursor": ["warp-gate"]}},
        }) + "\n")
        (self.home / ".claude.json").write_text(json.dumps({"mcpServers": {
            "warp-gate": {"type": "http", "url": f"http://127.0.0.1:{self.PORT}/mcp"}}}) + "\n")
        (self.home / ".cursor").mkdir()
        (self.home / ".cursor" / "mcp.json").write_text(json.dumps({"mcpServers": {}}) + "\n")

    def tearDown(self):
        self.tmp.cleanup()

    def run_mcp(self, *args, path=None):
        env = _env(self.home, self.path if path is None else path)
        env["FAKE_WARP_GATE_DIR"] = str(self.work)
        return subprocess.run([sys.executable, "-m", "swe.mcp", *args], capture_output=True,
                              text=True, env=env, timeout=60)

    def gateway_key(self):
        return json.loads(self.hub.read_text())["gateway"]

    def check_fixture(self, name, *args, replace=()):
        """Run ``swe mcp gateway <args> --json`` and hold its stdout to the
        Mac fixture ``name``. ``replace`` swaps a run-specific string."""
        result = self.run_mcp("gateway", *args, "--json")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        text = result.stdout
        for old, new in replace:
            text = text.replace(old, new)
        target = MAC_FIXTURES / name
        if os.environ.get("SWE_REFRESH_FIXTURES"):
            target.write_text(text)
        self.assertEqual(text, target.read_text(), f"{name} is not what swe prints")
        return json.loads(text)["data"]

    def test_services(self):
        data = self.check_fixture("swe-mcp-gateway-services.json", "services")
        captured = json.loads((CAPTURED / "services-output.json").read_text())["data"]
        self.assertEqual({k: v for k, v in data.items() if k != "connected"}, captured)
        self.assertEqual({row["harness"]: (row["connected"], row["supported"], row["off"])
                          for row in data["connected"]},
                         {"claude": (True, True, False),
                          "claude-desktop": (False, False, False),
                          "cursor": (False, True, True),
                          "codex": (False, True, False)})
        self.assertEqual(gate_calls(self.work), [["services", "--json", f"--manifest={self.hub}"]])

    def test_tools(self):
        data = self.check_fixture("swe-mcp-gateway-tools.json", "tools", "pd__notion")
        self.assertEqual([tool["name"] for tool in data["tools"]],
                         ["API-get-self", "API-post-search", "API-patch-page"])

    def test_set(self):
        data = self.check_fixture("swe-mcp-gateway-set.json",
                                  "set", "pd__notion", "--expose=on_demand", "--reads=ask")
        self.assertEqual(data, {"service": "pd__notion", "expose": "on_demand", "reads": "ask",
                                "writes": "ask", "changed": ["expose", "reads"],
                                "sync": "swe mcp sync swe --all --gateway-only"})
        self.assertEqual(self.gateway_key()["services"],
                         {"pd__notion": {"expose": "on_demand", "reads": "ask"}})

    def test_mode(self):
        data = self.check_fixture("swe-mcp-gateway-mode.json", "mode", "per_server")
        self.assertEqual(data, {"mode": "per_server", "changed": True,
                                "sync": "swe mcp sync swe --all --gateway-only"})
        # Every key warp-gate keeps there is still there.
        self.assertEqual(self.gateway_key(), {
            "enabled": True, "port": self.PORT, "mode": "per_server", "idle_minutes": 30,
            "services": {"pd__notion": {"expose": "listed"}}})

    def test_install_and_uninstall(self):
        data = self.check_fixture("swe-mcp-gateway-install.json", "install")
        self.assertEqual(data, {"enabled": True, "port": self.PORT, "mode": "single",
                                "sync": "swe mcp sync swe --all --gateway-only"})
        result = self.run_mcp("gateway", "uninstall", "--json")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(json.loads(result.stdout)["data"],
                         {**data, "enabled": False})
        self.assertIs(self.gateway_key()["enabled"], False)

    def test_status(self):
        # No LaunchAgent under this HOME and nothing on the port: the
        # document a machine with warp-gate on PATH but not running prints.
        data = self.check_fixture(
            "swe-mcp-gateway-status.json", "status",
            replace=[(str(self.home / "bin" / "warp-gate"), "/usr/local/bin/warp-gate")])
        self.assertEqual((data["mode"], data["endpoint"], data["binary"], data["reachable"]),
                         ("single", f"http://127.0.0.1:{self.PORT}/mcp",
                          "/usr/local/bin/warp-gate", False))
        self.assertEqual([row["name"] for row in data["servers"]], ["dv__linear", "pd__notion"])

    def test_text_output(self):
        result = self.run_mcp("gateway", "services")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Notion          running    3 tools  listed", result.stdout)
        self.assertRegex(result.stdout, r"claude +\S*connected")
        result = self.run_mcp("gateway", "mode")
        self.assertEqual(result.stdout, "single\n")

    def test_without_warp_gate_on_path_each_command_exits_1(self):
        before = self.hub.read_text()
        for args in WarpGateCommandsTest.COMMANDS:
            result = self.run_mcp("gateway", *args, "--json", path=SYSTEM_PATH)
            self.assertEqual((result.returncode, result.stdout), (1, ""), args)
            self.assertIn("warp-gate is not on PATH", result.stderr, args)
        self.assertEqual(self.hub.read_text(), before)
        self.assertEqual(gate_calls(self.work), [])
        # status needs no warp-gate: it says the binary is missing.
        result = self.run_mcp("gateway", "status", "--json", path=SYSTEM_PATH)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIsNone(json.loads(result.stdout)["data"]["binary"])

    def test_add_update_and_share(self):
        data = self.check_fixture("swe-mcp-gateway-add.json", "add", "so__hn")
        self.assertEqual((data["id"], data["on"], data["sync"]),
                         ("so__hn", True, "swe mcp sync swe --all --only=so__hn --force"))
        self.assertIn("so__hn", json.loads(self.hub.read_text())["mcpServers"])
        data = self.check_fixture("swe-mcp-gateway-update.json", "update", "so__hn")
        self.assertEqual((data["changed"], data["restarted"], data["tools"]), (True, True, 3))
        data = self.check_fixture("swe-mcp-gateway-share.json", "unshare", "pd__notion")
        self.assertEqual(data, {"action": "unshare", "changed": ["pd__notion"], "kept_off": {},
                                "sync": "swe mcp sync swe --all --only=pd__notion --gateway-only"})

    def test_help_names_every_command(self):
        result = self.run_mcp("gateway", "help")
        self.assertEqual(result.returncode, 0)
        for verb in ("services", "tools <id>",
                     "set <id> [--expose=on_demand|listed] [--reads=allow|ask|off] "
                     "[--writes=allow|ask|off]",
                     "add <catalogue id>", "update <id>",
                     "mode [per_server|single]", "install", "uninstall"):
            self.assertIn(f"swe mcp gateway {verb}", result.stdout)


if __name__ == "__main__":
    unittest.main()
