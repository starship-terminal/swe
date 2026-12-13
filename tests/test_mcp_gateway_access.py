"""G39: each harness reaches its own services through the one ``warp-gate``
entry (docs/specs/G38-mcp-two-panes.md, "Sync in single mode").

With warp-gate's G22 a harness's entry names it (``/mcp?for=<harness>``)
and warp-gate withholds what is on that harness's off list
(``swe.disabled.<harness>``). These tests hold swe's side of that:

- turning ``single`` mode on, and back, keeps what each harness reaches;
- ``enable`` and ``disable --for`` of a shared server change the off list
  and that harness's allow rules, in the order that never leaves a
  service reachable under a grant it should not have, and never touch
  the entry;
- ``swe mcp list --json`` says who is given each server (``given_to``);
- the commands around them (connect, disconnect, rename, remove,
  discover, share, unshare) keep the same rule: a connected harness
  reaches a shared server if and only if it is not turned off for it.

In process, against a temp home; nothing runs a real ``warp-gate``. What
the gateway says on ``/health`` and its tool index are stubs, except in
``HealthProbeTest``, which serves ``/health`` on a loopback port.
"""

from __future__ import annotations

import io
import json
import os
import pathlib
import stat
import tempfile
import threading
import unittest
from contextlib import redirect_stderr, redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from swe.mcp import gateway
from swe.mcp.codex_io import load_codex_servers
from swe.mcp.formats import get_format_handler

SYSTEM_PATH = "/usr/bin:/bin"
PORT = 9101
PLAIN = f"http://127.0.0.1:{PORT}/mcp"
SHARED = ("api", "docs", "svc")
# Stub tool index: ``api`` and ``docs`` have one read and one write each.
KINDS = {"api": {"get": "reads", "put": "writes"},
         "docs": {"find": "reads", "edit": "writes"},
         "svc": {"look": "reads", "send": "writes"}}
READ_RULE = "mcp__warp-gate__call_read_tool"
DISCOVERY_RULE = "mcp__warp-gate__list_services"


def named_by(url: str | None) -> str | None:
    if not isinstance(url, str):
        return None
    values = parse_qs(urlsplit(url).query).get("for")
    return values[0] if values and len(values) == 1 else None


def is_single(entry) -> bool:
    url = entry.get("url") if isinstance(entry, dict) else None
    if not isinstance(url, str) or entry.get("command"):
        return False
    parts = urlsplit(url)
    return parts.hostname == "127.0.0.1" and parts.path in ("/mcp", "/mcp/")


class AccessCase(unittest.TestCase):
    """A hub with three shared services and one server of its own, and
    four harnesses: Claude Code (rules in ``~/.claude/settings.json``),
    Cursor (rules in ``~/.cursor/cli-config.json``), Codex (rules inside
    its entries) and Claude Desktop (local servers only)."""

    FEATURES = ["harness", "per_session"]

    def setUp(self):
        from swe.mcp import cli, permissions

        self.cli = cli
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = pathlib.Path(tmp.name)
        self.hub = self.home / ".swe" / "mcp.json"
        self.hub.parent.mkdir(parents=True)
        self.paths = {
            "claude": self.home / ".claude.json",
            "cursor": self.home / ".cursor" / "mcp.json",
            "codex": self.home / ".codex" / "config.toml",
            "claude-desktop": self.home / "Library/Application Support/Claude/config.json",
        }
        for path in self.paths.values():
            path.parent.mkdir(parents=True, exist_ok=True)
        self.claude_rules = self.home / ".claude" / "settings.json"
        config_map = {
            "claude": {"path": self.paths["claude"], "key": "mcpServers",
                       "label": "Claude Code", "format": "claude"},
            "cursor": {"path": self.paths["cursor"], "key": "mcpServers", "label": "Cursor"},
            "codex": {"path": self.paths["codex"], "key": "mcp_servers", "label": "Codex",
                      "format": "codex", "io_type": "toml_region"},
            "claude-desktop": {"path": self.paths["claude-desktop"], "key": "mcpServers",
                               "label": "Claude Desktop", "local_only": True},
        }
        self.features = list(self.FEATURES)
        registry = {name: {} for name in config_map}
        for p in (patch.dict(os.environ, {"HOME": str(self.home), "PATH": SYSTEM_PATH}),
                  patch.object(cli, "MCP_SOURCE_FILE", self.hub),
                  patch.object(cli, "MCP_CONFIG_MAP", config_map),
                  patch.object(cli, "_EXTRA_ALIASES", {}),
                  patch.object(cli, "load_registry", return_value=registry),
                  patch.object(permissions, "kinds_from_gate",
                               side_effect=lambda sid: KINDS.get(sid)),
                  patch.object(gateway, "health_features", create=True,
                               side_effect=lambda port, *a, **k: self.features)):
            p.start()
            self.addCleanup(p.stop)
        self.write_hub(mode="per_server")

    # -- state ---------------------------------------------------------------

    def write_hub(self, mode="single", enabled=True, off=None, services=None, extra=None):
        servers = {"api": {"command": "node", "args": ["/srv/api.js"], "shared": True},
                   "docs": {"command": "node", "args": ["/srv/docs.js"], "shared": True},
                   "svc": {"url": "https://svc.example.com/mcp", "shared": True},
                   "notes": {"command": "node", "args": ["/srv/notes.js"]}}
        servers.update(extra or {})
        hub = {"gateway": {"enabled": enabled, "port": PORT, "mode": mode,
                           "services": services or {}},
               "mcpServers": servers}
        if off:
            hub["swe"] = {"disabled": off}
        self.hub.write_text(json.dumps(hub) + "\n")

    def hub_data(self) -> dict:
        return json.loads(self.hub.read_text())

    def edit_hub(self, change) -> None:
        data = self.hub_data()
        change(data)
        self.hub.write_text(json.dumps(data) + "\n")

    def off(self) -> dict:
        return (self.hub_data().get("swe") or {}).get("disabled") or {}

    def write(self, harness: str, servers: dict) -> None:
        path = self.paths[harness]
        if harness == "codex":
            from swe.mcp.cli import get_tool_saver
            get_tool_saver("codex")(servers, path)
            return
        path.write_text(json.dumps({"mcpServers": servers}) + "\n")

    def servers(self, harness: str) -> dict:
        path = self.paths[harness]
        if not path.exists():
            return {}
        if harness == "codex":
            raw = load_codex_servers(path)
        else:
            raw = json.loads(path.read_text()).get("mcpServers", {})
        fmt = {"claude": "claude", "codex": "standard"}.get(harness, "standard")
        handler = get_format_handler(fmt)
        return {name: handler.parse(entry) for name, entry in raw.items()}

    def reach(self, harness: str, names=None) -> set:
        """What ``harness`` reaches of ``names`` (the shared services, by
        default), from its file and the off list alone."""
        held = self.servers(harness)
        shared = {n for n, s in self.hub_data()["mcpServers"].items() if gateway.is_shared(s)}
        out = {n for n in (shared if names is None else names) if n in held}
        gate = held.get("warp-gate")
        if is_single(gate) and self.hub_data()["gateway"]["enabled"]:
            off = set(self.off().get(harness, []))
            named = named_by(gate["url"]) == harness
            out |= {n for n in shared if not named or n not in off}
        return out

    def rules(self) -> list:
        if not self.claude_rules.exists():
            return []
        return (json.loads(self.claude_rules.read_text()).get("permissions") or {}).get(
            "allow") or []

    # -- running swe -------------------------------------------------------

    def run_cli(self, *argv) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = self.cli.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def sync(self, *flags) -> dict:
        report = {"source": None, "dry_run": "--dry-run" in flags, "selected": [], "targets": []}
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(io.StringIO()):
            code = self.cli._sync(["swe", "--all", "--no-interactive", "--no-adopt", *flags],
                                  report)
        self.assertEqual(code, 0, out.getvalue())
        return {row["name"]: row for row in report["targets"]}

    def given(self) -> dict:
        code, out, err = self.run_cli("list", "--json")
        self.assertEqual(code, 0, err)
        rows = json.loads(out)["data"]["servers"]
        return {row["name"]: row for row in rows}

    def go_single(self, **holdings) -> dict:
        """Per-server entries for what each harness is given, then the mode
        change to ``single`` with its sync. Returns that sync's report."""
        for harness, names in holdings.items():
            self.write(harness, {n: {"url": f"http://127.0.0.1:{PORT}/mcp/{n}"} for n in names})
        self.edit_hub(lambda d: d["gateway"].update(mode="single"))
        return self.sync("--gateway-only")


class ModeChangeTest(AccessCase):
    def test_turning_single_mode_on_and_back_keeps_what_each_harness_reaches(self):
        self.write("claude", {"api": {"url": f"http://127.0.0.1:{PORT}/mcp/api"}})
        self.write("cursor", {"docs": {"url": f"http://127.0.0.1:{PORT}/mcp/docs"},
                              "svc": {"url": f"http://127.0.0.1:{PORT}/mcp/svc"}})
        before = {h: self.reach(h) for h in ("claude", "cursor")}
        # The dialog's preview: per harness, the shared servers turned off
        # to keep its reach.
        preview = self.sync("--gateway-only", "--dry-run", "--assume-mode=single")
        self.assertEqual(preview["claude"]["gateway_kept_off"], ["docs", "svc"])
        self.assertEqual(preview["cursor"]["gateway_kept_off"], ["api"])
        self.assertEqual(preview["codex"]["gateway_kept_off"], ["api", "docs", "svc"])
        self.assertEqual(preview["claude-desktop"]["gateway_kept_off"], [])
        self.assertEqual(self.off(), {})
        self.edit_hub(lambda d: d["gateway"].update(mode="single"))
        report = self.sync("--gateway-only")
        for harness in ("claude", "cursor"):
            self.assertEqual(report[harness]["gateway_kept_off"],
                             preview[harness]["gateway_kept_off"])
            self.assertEqual(self.servers(harness)["warp-gate"],
                             {"url": f"{PLAIN}?for={harness}"})
            self.assertEqual(self.reach(harness), before[harness], harness)
        self.assertEqual(self.off(), {"claude": ["docs", "svc"], "cursor": ["api"],
                                      "codex": ["api", "docs", "svc"]})
        # And back: an entry per shared server each is given, nothing more.
        self.edit_hub(lambda d: d["gateway"].update(mode="per_server"))
        self.sync("--gateway-only")
        self.assertEqual(sorted(self.servers("claude")), ["api"])
        self.assertEqual(sorted(self.servers("cursor")), ["docs", "svc"])
        for harness in ("claude", "cursor"):
            self.assertEqual(self.reach(harness), before[harness], harness)

    def test_the_text_report_says_what_it_keeps_off(self):
        self.write("claude", {"api": {"url": f"http://127.0.0.1:{PORT}/mcp/api"}})
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(io.StringIO()):
            self.cli._sync(["swe", "claude", "--no-interactive", "--gateway-only", "--dry-run",
                            "--assume-mode=single"], None)
        self.assertIn("would turn off docs, svc to keep what it reaches (1 of 3)", out.getvalue())

    def test_a_full_sync_in_single_mode_keeps_what_it_never_held_off(self):
        self.write("claude", {"api": {"url": f"http://127.0.0.1:{PORT}/mcp/api"}})
        self.edit_hub(lambda d: d["gateway"].update(mode="single"))
        report = self.sync()
        self.assertEqual(report["claude"]["gateway_kept_off"], ["docs", "svc"])
        # A second full sync has nothing to keep off: the entry is in place.
        self.assertEqual(self.sync()["claude"]["gateway_kept_off"], [])
        self.assertEqual(self.reach("claude"), {"api"})

    def test_a_server_already_off_is_not_kept_off_twice(self):
        self.write_hub(mode="per_server", off={"claude": ["docs"]})
        self.write("claude", {"api": {"url": f"http://127.0.0.1:{PORT}/mcp/api"}})
        report = self.go_single()
        self.assertEqual(report["claude"]["gateway_kept_off"], ["svc"])
        self.assertEqual(self.off()["claude"], ["docs", "svc"])


class EntryFormTest(AccessCase):
    def test_the_entry_names_the_harness_only_for_a_gateway_that_says_so(self):
        self.write_hub(mode="single")
        for features, url in ((["harness"], f"{PLAIN}?for=claude"), ([], PLAIN),
                              (["per_session"], PLAIN)):
            with self.subTest(features=features):
                self.features = features
                self.write("claude", {})
                self.sync()
                self.assertEqual(self.servers("claude")["warp-gate"], {"url": url})

    def test_a_gateway_that_does_not_answer_keeps_the_form_each_harness_holds(self):
        self.write_hub(mode="single")
        self.sync()
        self.features = None
        self.write("cursor", {})
        report = self.sync()
        self.assertEqual(self.servers("claude")["warp-gate"], {"url": f"{PLAIN}?for=claude"})
        self.assertEqual(report["claude"]["gateway_entry"], "kept")
        # A new entry is written in the form every gateway reads.
        self.assertEqual(self.servers("cursor")["warp-gate"], {"url": PLAIN})
        self.assertEqual(report["cursor"]["gateway_kept_off"], [])

    def test_an_older_gateway_gets_the_plain_entry_back(self):
        self.write_hub(mode="single")
        self.sync()
        self.features = []
        report = self.sync()
        self.assertEqual(report["claude"]["gateway_entry"], "updated")
        self.assertEqual(self.servers("claude")["warp-gate"], {"url": PLAIN})

    def test_the_token_header_rides_on_the_named_entry(self):
        token = "sk-test-" + "x" * 40
        (self.home / ".warp-gate").mkdir()
        (self.home / ".warp-gate" / "token").write_text(token + "\n")
        self.write_hub(mode="single")
        self.edit_hub(lambda d: d["gateway"].update(token=True))
        self.sync()
        entry = self.servers("claude")["warp-gate"]
        self.assertEqual(entry["url"], f"{PLAIN}?for=claude")
        self.assertEqual(entry["headers"], {"Authorization": f"Bearer {token}"})

    def test_an_entry_naming_another_harness_is_set_right(self):
        self.write_hub(mode="single")
        self.write("claude", {"warp-gate": {"type": "http", "url": f"{PLAIN}?for=cursor"}})
        report = self.sync()
        self.assertEqual(report["claude"]["gateway_entry"], "updated")
        self.assertEqual(self.servers("claude")["warp-gate"], {"url": f"{PLAIN}?for=claude"})


class ToggleTest(AccessCase):
    def setUp(self):
        super().setUp()
        self.go_single(claude=["api", "docs"], cursor=["api"])

    def entry_bytes(self, harness: str):
        return json.loads(self.paths[harness].read_text())["mcpServers"]["warp-gate"]

    def test_disable_for_a_connected_harness_changes_its_off_list_and_rules_only(self):
        entry = self.entry_bytes("claude")
        self.assertIn(DISCOVERY_RULE, self.rules())
        code, out, err = self.run_cli("disable", "api", "--for=claude", "--json")
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["data"], {"name": "api", "disabled_in": ["claude"]})
        self.assertEqual(self.entry_bytes("claude"), entry)
        self.assertEqual(sorted(self.off()["claude"]), ["api", "svc"])
        self.assertEqual(self.reach("claude"), {"docs"})
        self.assertEqual(self.off()["cursor"], ["docs", "svc"])
        # The rules now follow docs alone: still a read service, still allowed.
        self.assertIn(READ_RULE, self.rules())

    def test_enable_for_a_connected_harness_changes_its_off_list_and_rules_only(self):
        entry = self.entry_bytes("cursor")
        code, out, err = self.run_cli("enable", "docs", "--for=cursor", "--json")
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["data"], {"name": "docs", "enabled_in": ["cursor"]})
        self.assertEqual(self.entry_bytes("cursor"), entry)
        self.assertEqual(self.off()["cursor"], ["svc"])
        self.assertEqual(self.reach("cursor"), {"api", "docs"})

    def test_a_bare_disable_reaches_every_harness_given_the_server(self):
        code, _, err = self.run_cli("disable", "api")
        self.assertEqual(code, 0, err)
        for harness in ("claude", "cursor"):
            self.assertNotIn("api", self.reach(harness), harness)
        code, _, err = self.run_cli("enable", "api")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.reach("claude"), {"api", "docs"})
        self.assertEqual(self.reach("cursor"), {"api"})
        # Codex never had it, so the master switch did not touch it.
        self.assertIn("api", self.off()["codex"])

    def test_enabling_an_ask_service_takes_the_read_grant_away_before_it_is_reachable(self):
        # claude reaches api and docs, every read allow: call_read_tool is
        # allowed. svc's reads are ask, so reaching it must take that away
        # before svc leaves the off list.
        self.edit_hub(lambda d: d["gateway"]["services"].update(svc={"reads": "ask"}))
        self.sync("--gateway-only")
        self.assertIn(READ_RULE, self.rules())
        seen = []
        original = self.cli._mark_enabled

        def mark_enabled(harness, name):
            seen.append(READ_RULE in self.rules())
            original(harness, name)

        with patch.object(self.cli, "_mark_enabled", mark_enabled):
            code, _, err = self.run_cli("enable", "svc", "--for=claude")
        self.assertEqual(code, 0, err)
        self.assertEqual(seen, [False])
        self.assertNotIn(READ_RULE, self.rules())
        self.assertIn("svc", self.reach("claude"))

    def test_disabling_an_ask_service_adds_the_read_grant_only_once_it_is_withheld(self):
        self.edit_hub(lambda d: d["gateway"]["services"].update(svc={"reads": "ask"}))
        self.run_cli("enable", "svc", "--for=claude")
        self.assertNotIn(READ_RULE, self.rules())
        seen = []
        original = self.cli._mark_disabled

        def mark_disabled(harness, name, raw):
            seen.append(READ_RULE in self.rules())
            original(harness, name, raw)

        with patch.object(self.cli, "_mark_disabled", mark_disabled):
            code, _, err = self.run_cli("disable", "svc", "--for=claude")
        self.assertEqual(code, 0, err)
        self.assertEqual(seen, [False])
        self.assertIn(READ_RULE, self.rules())

    def test_a_rules_file_that_cannot_be_written_leaves_the_off_list_and_fails(self):
        self.edit_hub(lambda d: d["gateway"]["services"].update(svc={"reads": "ask"}))
        self.sync("--gateway-only")
        before_off = self.off()
        before_file = self.paths["claude"].read_bytes()
        self.claude_rules.write_text("[]\n")  # not an object: the rules cannot go in
        for argv in (("enable", "svc", "--for=claude"), ("disable", "api", "--for=claude")):
            with self.subTest(argv=argv):
                code, out, err = self.run_cli(*argv)
                self.assertEqual(code, 1)
                self.assertIn(str(self.claude_rules), out + err)
                self.assertEqual(self.off(), before_off)
                self.assertEqual(self.paths["claude"].read_bytes(), before_file)

    def test_a_read_only_rules_file_leaves_the_off_list(self):
        self.edit_hub(lambda d: d["gateway"]["services"].update(svc={"reads": "ask"}))
        self.sync("--gateway-only")
        before_off = self.off()
        self.claude_rules.chmod(stat.S_IRUSR)
        self.addCleanup(self.claude_rules.chmod, stat.S_IRUSR | stat.S_IWUSR)
        code, out, err = self.run_cli("enable", "svc", "--for=claude")
        self.assertEqual(code, 1)
        self.assertIn(str(self.claude_rules), out + err)
        self.assertEqual(self.off(), before_off)

    def test_codex_keeps_its_approvals_in_line(self):
        # Codex held nothing, so it reaches nothing and is allowed nothing.
        self.assertEqual(self.reach("codex"), set())
        self.assertNotIn("call_read_tool", self.paths["codex"].read_text())
        code, _, err = self.run_cli("enable", "docs", "--for=codex")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.reach("codex"), {"docs"})
        # Its approvals sit in the entry's own table; the URL stays.
        self.assertIn("call_read_tool", self.paths["codex"].read_text())
        self.assertEqual(self.servers("codex")["warp-gate"]["url"], f"{PLAIN}?for=codex")
        code, _, err = self.run_cli("disable", "docs", "--for=codex")
        self.assertEqual(code, 0, err)
        self.assertNotIn("call_read_tool", self.paths["codex"].read_text())

    def test_a_plain_entry_reaches_every_service_and_has_nothing_to_switch(self):
        self.features = []
        self.sync("--gateway-only")
        self.assertEqual(self.servers("claude")["warp-gate"], {"url": PLAIN})
        self.assertEqual(self.reach("claude"), set(SHARED))
        code, _, err = self.run_cli("disable", "api", "--for=claude")
        self.assertEqual(code, 1)
        self.assertIn("not defined", err + _)
        self.assertEqual(self.given()["api"]["given_to"], ["claude", "cursor", "codex"])


class GivenToTest(AccessCase):
    def test_given_to_reads_entries_and_the_named_entry(self):
        self.write("claude-desktop", {"notes": {"command": "node", "args": ["/srv/notes.js"]}})
        self.go_single(claude=["api"], cursor=["docs"])
        rows = self.given()
        self.assertEqual(rows["api"]["given_to"], ["claude"])
        self.assertEqual(rows["api"]["harnesses"], [])
        self.assertEqual(sorted(rows["api"]["disabled_in"]), ["codex", "cursor"])
        self.assertEqual(rows["docs"]["given_to"], ["cursor"])
        self.assertEqual(rows["notes"]["given_to"], ["claude-desktop"])
        self.assertEqual(rows["warp-gate"]["given_to"], ["claude", "cursor", "codex"])
        for row in rows.values():
            self.assertNotIn("swe", row["given_to"])

    def test_a_server_added_to_the_hub_alone_is_neither_given_nor_off(self):
        self.go_single(claude=["api"])
        code, _, err = self.run_cli("add", "fresh", "--", "node", "/srv/fresh.js")
        self.assertEqual(code, 0, err)
        rows = self.given()
        self.assertEqual(rows["fresh"]["given_to"], [])
        self.assertEqual(rows["fresh"]["disabled_in"], [])
        self.assertEqual(rows["fresh"]["harnesses"], [])

    def test_a_shared_service_added_later_is_given_to_every_connected_harness(self):
        self.go_single(claude=["api"], cursor=["docs"])
        self.edit_hub(lambda d: d["mcpServers"].update(
            more={"command": "node", "args": ["/srv/more.js"], "shared": True}))
        self.assertEqual(self.given()["more"]["given_to"], ["claude", "cursor", "codex"])

    def test_with_the_gateway_off_an_entry_reaches_nothing(self):
        self.go_single(claude=["api"])
        self.edit_hub(lambda d: d["gateway"].update(enabled=False))
        self.assertEqual(self.given()["api"]["given_to"], [])


class NeighbourCommandsTest(AccessCase):
    """The commands that read or change the same state as sync, run in
    ``single`` mode with a gateway that filters, each followed by the sync
    it asks for. After each: every connected harness reaches a shared
    server if and only if it is not turned off for it, and reach changes
    only as the command says."""

    def setUp(self):
        super().setUp()
        self.go_single(claude=["api", "docs"], cursor=["api"])

    def assert_rule(self, label: str) -> None:
        off = self.off()
        services = {n for n, s in self.hub_data()["mcpServers"].items()
                    if gateway.is_shared(s)}
        for harness in ("claude", "cursor", "codex"):
            gate = self.servers(harness).get("warp-gate")
            if not is_single(gate):
                continue
            self.assertEqual(named_by(gate["url"]), harness, label)
            held = self.servers(harness)
            reached = {n for n in services if n in held} | {
                n for n in services if n not in off.get(harness, [])}
            self.assertEqual(reached, services - set(off.get(harness, [])),
                             f"{label}: {harness}")

    def test_connect_and_disconnect_keep_reach(self):
        before = self.reach("cursor")
        code, _, err = self.run_cli("gateway", "disconnect", "cursor")
        self.assertEqual(code, 0, err)
        self.assertNotIn("warp-gate", self.servers("cursor"))
        self.assertEqual(self.reach("cursor"), before)
        code, _, err = self.run_cli("gateway", "connect", "cursor")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.reach("cursor"), before)
        self.assert_rule("connect")

    def test_connecting_a_harness_that_held_nothing_keeps_it_holding_nothing(self):
        self.run_cli("gateway", "disconnect", "codex")
        self.write("codex", {})
        code, _, err = self.run_cli("gateway", "connect", "codex")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.reach("codex"), set())
        self.assert_rule("connect, nothing held")

    def test_rename_and_remove_carry_the_off_list(self):
        code, _, err = self.run_cli("rename", "docs", "pages")
        self.assertEqual(code, 0, err)
        self.sync()
        self.assertIn("pages", self.off()["cursor"])
        self.assertIn("pages", self.reach("claude"))
        self.assertNotIn("pages", self.reach("cursor"))
        self.assert_rule("rename")
        code, _, err = self.run_cli("remove", "pages")
        self.assertEqual(code, 0, err)
        self.sync()
        self.assertFalse(any("pages" in names for names in self.off().values()))
        self.assert_rule("remove")

    def test_discover_prune_keeps_a_service_only_the_entry_reaches(self):
        code, _, err = self.run_cli("discover", "--apply", "--prune")
        self.assertEqual(code, 0, err)
        self.assertIn("svc", self.hub_data()["mcpServers"])
        self.assert_rule("discover --prune")

    def test_unshare_hands_each_harness_its_own_copy_of_what_it_reached(self):
        before = {h: self.reach(h) for h in ("claude", "cursor")}
        code, _, err = self.run_cli("gateway", "unshare", "api")
        self.assertEqual(code, 0, err)
        self.sync("--gateway-only", "--only=api")
        for harness in ("claude", "cursor"):
            self.assertEqual(self.reach(harness, set(SHARED)), before[harness], harness)
        self.assertEqual(self.servers("claude")["api"]["command"], "node")
        self.assertNotIn("api", self.servers("codex"))
        self.assert_rule("unshare")
        code, _, err = self.run_cli("gateway", "share", "api")
        self.assertEqual(code, 0, err)
        self.sync("--gateway-only", "--only=api")
        for harness in ("claude", "cursor"):
            self.assertEqual(self.reach(harness), before[harness], harness)
        self.assert_rule("share")

    def test_toggles_keep_the_rule(self):
        for argv in (("disable", "docs", "--for=claude"), ("enable", "svc", "--for=cursor"),
                     ("enable", "docs", "--for=claude"), ("disable", "api")):
            code, _, err = self.run_cli(*argv)
            self.assertEqual(code, 0, f"{argv}: {err}")
            self.assert_rule(" ".join(argv))
            self.sync()
            self.assert_rule(" ".join(argv) + ", then a sync")


class HealthProbeTest(unittest.TestCase):
    """``gateway.health_features`` against a real loopback server."""

    def serve(self, body: bytes | None):
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                if body is None or self.path != "/health":
                    self.send_response(404)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server.server_address[1]

    def test_what_health_says(self):
        cases = {b'{"ok": true, "version": "0.1.0", "features": ["harness", "per_session"]}':
                 ["harness", "per_session"],
                 b'{"ok": true, "version": "0.1.0"}': [],
                 b'{"ok": true, "features": "harness"}': [],
                 b"not json": None,
                 b"[1, 2]": None}
        for body, want in cases.items():
            with self.subTest(body=body):
                self.assertEqual(gateway.health_features(self.serve(body)), want)

    def test_nothing_answering(self):
        import socket

        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        self.assertEqual(gateway.health_features(port), None)
        self.assertEqual(gateway.filters_by_harness(None), None)
        self.assertEqual(gateway.filters_by_harness([]), False)
        self.assertEqual(gateway.filters_by_harness(["harness"]), True)


class EntryHelpersTest(unittest.TestCase):
    def test_the_named_entry(self):
        self.assertEqual(gateway.single_url(8478, "claude"), "http://127.0.0.1:8478/mcp?for=claude")
        self.assertEqual(gateway.single_url(8478), "http://127.0.0.1:8478/mcp")
        entry = gateway.single_entry(8478, harness="qwen-code")
        self.assertTrue(gateway.is_single_entry(entry))
        self.assertEqual(gateway.entry_harness(entry), "qwen-code")
        self.assertIsNone(gateway.entry_harness(gateway.single_entry(8478)))
        # Any other query is not a name; a doubled or empty one names nobody.
        for url in ("http://127.0.0.1:1/mcp?x=1", "http://127.0.0.1:1/mcp?for=",
                    "http://127.0.0.1:1/mcp?for=a&for=b", "http://127.0.0.1:1/mcp?for=-x"):
            with self.subTest(url=url):
                self.assertTrue(gateway.is_single_entry({"url": url}))
                self.assertIsNone(gateway.entry_harness({"url": url}))
        # A harness name warp-gate would refuse gets the plain entry.
        self.assertEqual(gateway.single_url(1, "bad name"), "http://127.0.0.1:1/mcp")
        # A per-server URL with the query is still that server's entry.
        self.assertFalse(gateway.is_single_entry({"url": "http://127.0.0.1:1/mcp/api?for=c"}))


if __name__ == "__main__":
    unittest.main()
